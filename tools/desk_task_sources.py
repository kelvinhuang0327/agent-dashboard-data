"""Read exact, locally pinned task packets from configured repositories.

Only explicitly reviewed task identities are imported. A status result may not
fill a field unless the same source provides it directly.
"""

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path

from .desk_rounds import clean, read
from .validate import _unique

INDEX = "extra-task-sources.json"
SHA = re.compile(r"[0-9a-f]{64}\Z")
TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)\Z")
EXECUTION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
PROVIDERS = {"codex", "claude", "gemini", "dot", "muse"}
DEFAULT_TTL_SECONDS = 3600


def _valid_time(value):
    if not isinstance(value, str) or TIME.fullmatch(value) is None:
        return False
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return parsed.tzinfo is not None and parsed.utcoffset() is not None


def _expiry(observed):
    if not _valid_time(observed):
        return None
    return (datetime.fromisoformat(observed.replace("Z", "+00:00"))
            + timedelta(seconds=DEFAULT_TTL_SECONDS)).isoformat(timespec="seconds")


def _source_file(workspace, name, fingerprint):
    if not isinstance(name, str) or not isinstance(fingerprint, str) or not SHA.fullmatch(fingerprint):
        raise ValueError("invalid task source reference")
    relative = Path(name)
    path = workspace / relative
    if (relative.is_absolute() or ".." in relative.parts or not relative.parts
            or path.resolve() != path.absolute() or path.is_symlink()):
        raise ValueError("unsafe task source path")
    return _pinned_text(path, fingerprint)


def _gaps(fields):
    return [{"field": field, "reason": "原始任務紀錄未提供可核實資料。",
             "next": "只在同一 task_id 與工作版本的來源回報明示後補上。"}
            for field in fields]


def _fable_result(entry, packet_text, packet_ref, data_text, result_ref):
    task_id = entry["task_id"]
    data = json.loads(data_text, object_pairs_hook=_unique)
    if (not re.search(r"(?m)^TASK_ID:\s*" + re.escape(task_id) + r"\s*$", packet_text)
            or data.get("task_id") != task_id
            or data.get("task_lifecycle_state") != "COMPLETED"):
        raise ValueError("Fable result does not match pinned task packet")
    observed = data.get("observed_at") if _valid_time(data.get("observed_at")) else None
    completed = data.get("completed_at") if _valid_time(data.get("completed_at")) else None
    provider = data.get("source_provider")
    provider = provider if isinstance(provider, str) and provider in PROVIDERS else None
    actor = clean(data.get("actor")) or None
    executor = clean(data.get("executor")) or None
    missing = [name for name, value in (("平台", provider), ("回報者", actor),
                                         ("執行者", executor), ("模型", None),
                                         ("回報時間", observed)) if value is None]
    missing.extend(("attempt／revision", "獨立驗收證據"))
    note = "固定 Fable 結果標記為 COMPLETED；這是交付回報，未由此推定獨立驗收通過。"
    if not observed:
        note += "原始觀測時間缺失，狀態只作最後已知資料。"
    state = "reported" if observed else "last"
    return {
        "repo": entry["repo"], "code": task_id, "title": clean(task_id), "state": state,
        **({"last_state": "reported"} if not observed else {}),
        "kind": "task", "origin_kind": "individual_report", "provider": provider,
        "actor": actor, "executor": executor, "model": None, "observed": observed,
        "until": _expiry(observed), "completed_at": completed, "published": None, "blocker": "",
        "next": "補同一任務版本的獨立驗收證據與缺失來源欄位；不得重跑已完成任務。",
        "attempt": None, "refs": [
            {"file": entry["packet"], "sha": packet_ref["sha"]},
            {"file": entry["result"], "sha": result_ref["sha"]}],
        "metadata_gaps": _gaps(missing), "not_run": [], "note": note,
    }


def _historical_blocked_result(entry, packet_text, packet_ref, data_text, result_ref):
    """Project a pinned historical BLOCKED result with day-only observation precision."""
    task_id = entry["task_id"]
    data = json.loads(data_text, object_pairs_hook=_unique)
    if (not re.search(r"(?m)^TASK_ID:\s*" + re.escape(task_id) + r"\s*$", packet_text)
            or data.get("task_id") != task_id
            or data.get("packet_sha256") != entry["packet_sha256"]
            or data.get("task_lifecycle_state") != "BLOCKED"):
        raise ValueError("historical blocked result does not match pinned task packet")
    preflight = data.get("preflight")
    raw_date = preflight.get("observed_at") if isinstance(preflight, dict) else None
    match = re.match(r"^(\d{4}-\d{2}-\d{2})\s+Asia/Taipei(?:;|$)", raw_date) \
        if isinstance(raw_date, str) else None
    if match is None:
        raise ValueError("historical blocked result requires a day-precision observation")
    observed_date = date.fromisoformat(match.group(1)).isoformat()
    issue = data.get("process_signal", {}).get("issue", {})
    blocker = clean(issue.get("evidence")) if isinstance(issue, dict) else ""
    unlock = clean(issue.get("smallest_fix")) if isinstance(issue, dict) else ""
    return {
        "repo": entry["repo"], "code": task_id, "title": clean(task_id), "state": "last",
        "last_state": "blocked", "kind": "task", "origin_kind": "individual_report",
        "provider": None, "actor": None, "executor": None, "model": None,
        "observed": None, "observed_date": observed_date, "date_precision": "day",
        "until": None, "completed_at": None, "published": None, "blocker": blocker,
        "next": unlock or "原始回報未提供可核實的解除條件。",
        "attempt": None, "refs": [
            {"file": entry["packet"], "sha": packet_ref["sha"]},
            {"file": entry["result"], "sha": result_ref["sha"]}],
        "metadata_gaps": _gaps(("平台", "回報者", "執行者", "模型", "精確回報時間",
                                "attempt／revision", "獨立驗收證據")),
        "not_run": [], "note": "固定結果證明該日曾為 BLOCKED。日期只有日粒度，不能表示目前仍阻塞。",
    }


def _execution_history(entry, workspace):
    task_id = entry["task_id"]
    records = entry["records"]
    if not isinstance(records, list) or not records:
        raise ValueError("empty Fable execution history")
    parsed = []
    refs = []
    seen = set()
    for item in records:
        if not isinstance(item, dict) or set(item) != {"file", "sha256"}:
            raise ValueError("invalid Fable execution reference")
        raw, ref = _source_file(workspace, item["file"], item["sha256"])
        data = json.loads(raw, object_pairs_hook=_unique)
        execution_id = data.get("execution_id")
        start, end = data.get("started_at"), data.get("ended_at")
        if (data.get("task_id") != task_id or not isinstance(execution_id, str)
                or not EXECUTION_ID.fullmatch(execution_id) or execution_id in seen
                or data.get("status") != "COMPLETED" or not _valid_time(start)
                or not _valid_time(end)):
            raise ValueError("Fable execution record identity or status is invalid")
        seen.add(execution_id)
        if datetime.fromisoformat(end.replace("Z", "+00:00")) < datetime.fromisoformat(
                start.replace("Z", "+00:00")):
            raise ValueError("Fable execution timestamps are reversed")
        parsed.append((datetime.fromisoformat(end.replace("Z", "+00:00")), end, execution_id))
        refs.append({"file": item["file"], "sha": ref["sha"]})
    latest = max(parsed, key=lambda item: item[0])
    return {
        "repo": entry["repo"], "code": task_id, "title": clean(task_id), "state": "last",
        "last_state": "reported",
        "kind": "task", "origin_kind": "individual_report", "provider": None, "actor": None,
        "executor": None, "model": None, "observed": None, "until": None,
        "completed_at": latest[1], "published": None, "blocker": "",
        "next": "補任務級觀測時間、執行者／模型證據與獨立驗收；保留既有執行紀錄，不重跑。",
        "attempt": None, "refs": refs,
        "metadata_gaps": _gaps(("平台", "回報者", "執行者", "模型", "回報時間",
                                "attempt／revision", "獨立驗收證據")),
        "not_run": [],
        "note": f"固定執行帳本含 {len(parsed)} 筆紀錄；最新執行標記 COMPLETED。這不是獨立驗收。",
    }


def _pinned_text(path, expected):
    raw, ref = read(path)
    if ref["sha"] != expected:
        raise ValueError("task source fingerprint changed")
    return raw, ref


def rows(private_dir, workspace, allowed_repos):
    """Return allowlisted, public-safe projections of explicit local task packets."""
    index_path = private_dir / INDEX
    if not index_path.exists():
        return []
    if index_path.stat().st_uid != private_dir.stat().st_uid or index_path.stat().st_mode & 0o077:
        raise ValueError("private task source index required")
    raw, _ = read(index_path)
    index = json.loads(raw, object_pairs_hook=_unique)
    if index != {"format": 1, "tasks": index.get("tasks")} or not isinstance(index["tasks"], list):
        raise ValueError("invalid local task source index")
    result = []
    seen = set()
    for entry in index["tasks"]:
        if not isinstance(entry, dict):
            raise ValueError("invalid task source entry")
        source_format = entry.get("source_format", "status-result-v1")
        if source_format == "fable-execution-history-v1":
            if set(entry) != {"repo", "task_id", "source_format", "records"}:
                raise ValueError("invalid execution-history source entry")
        elif source_format in {"status-result-v1", "fable-method-result-v2", "fable-historical-blocked-v1"}:
            expected = {"repo", "task_id", "packet", "packet_sha256", "result", "result_sha256"}
            if source_format != "status-result-v1":
                expected.add("source_format")
            if set(entry) != expected:
                raise ValueError("invalid task source entry")
        else:
            raise ValueError("unsupported task source format")
        repo, task_id = entry["repo"], entry["task_id"]
        if repo not in allowed_repos or not clean(repo) or not isinstance(task_id, str) or not clean(task_id):
            raise ValueError("task source identity is not allowed")
        key = repo, task_id
        if key in seen:
            raise ValueError("duplicate task source identity")
        seen.add(key)
        if source_format == "fable-execution-history-v1":
            result.append(_execution_history(entry, workspace))
            continue

        packet_text, packet_ref = _source_file(workspace, entry["packet"], entry["packet_sha256"])
        data_text, result_ref = _source_file(workspace, entry["result"], entry["result_sha256"])
        if source_format == "fable-method-result-v2":
            result.append(_fable_result(entry, packet_text, packet_ref, data_text, result_ref))
            continue
        if source_format == "fable-historical-blocked-v1":
            result.append(_historical_blocked_result(entry, packet_text, packet_ref, data_text, result_ref))
            continue
        result_data = json.loads(data_text, object_pairs_hook=_unique)
        if (not re.search(r"(?m)^TASK_ID:\s*" + re.escape(task_id) + r"\s*$", packet_text)
                or result_data.get("task_id") != task_id
                or result_data.get("packet_sha256") != entry["packet_sha256"]
                or result_data.get("status") != "COMPLETED"):
            raise ValueError("task result does not match pinned packet")
        completed = result_data.get("completed_at")
        if completed is not None and (not isinstance(completed, str) or not TIME.fullmatch(completed)):
            completed = None
        observed = result_data.get("observed_at") if _valid_time(result_data.get("observed_at")) else None
        checks = result_data.get("acceptance")
        passed = sum(1 for item in checks if isinstance(item, dict) and item.get("status") == "PASS") \
            if isinstance(checks, list) else 0
        remaining = clean(result_data.get("exact_remaining_work"))
        fallback = result_data.get("model_fallback")
        executor = clean(fallback.get("worker")) if isinstance(fallback, dict) else ""
        summary = (f"本機候選完成，來源記錄 {passed}/{len(checks) if isinstance(checks, list) else 0} 項自驗通過。"
                   "仍待獨立驗收；完整 CI 未執行。")
        reported_state = "reported" if observed else "last"
        result.append({
            "repo": repo, "code": task_id, "title": clean(task_id), "state": reported_state,
            **({"last_state": "reported"} if not observed else {}),
            "kind": "task", "origin_kind": "individual_report",
            "provider": None, "actor": None, "executor": executor or None, "model": None,
            "observed": observed, "until": _expiry(observed), "completed_at": completed, "published": None,
            "blocker": "", "next": remaining or "補同一候選版本的獨立審查與 CI 結果。",
            "attempt": None, "refs": [
                {"file": entry["packet"], "sha": packet_ref["sha"]},
                {"file": entry["result"], "sha": result_ref["sha"]}],
            "metadata_gaps": [
                {"field": field, "reason": "原任務與結果未提供此欄位。",
                 "next": "只在同一任務回報能核實時補上。"}
                for field in ("平台", "回報者", "模型", "回報時間")]
                + ([] if executor else [{"field": "執行者", "reason": "原任務與結果未提供此欄位。",
                                        "next": "只在同一任務回報能核實時補上。"}]),
            "not_run": ["code review", "full CI suite"],
            "note": summary,
        })
    return result
