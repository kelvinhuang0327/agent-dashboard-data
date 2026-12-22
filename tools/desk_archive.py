"""Read historical result and metadata pairs without promoting gates to acceptance."""
import json
import re
from pathlib import Path

from .desk_rounds import read
from .validate import _unique

STATUS = {
    "COMPLETED": ("reported", "來源記錄完成，尚缺獨立驗收。"),
    "REPLAN_REQUIRED": ("replan", "來源要求重新規劃。"),
    "FAILED_RATE_LIMIT": ("failed", "來源記錄用量限制導致失敗。"),
}


def _pinned(root, name, sha):
    if not isinstance(name, str) or Path(name).is_absolute() or ".." in Path(name).parts:
        raise ValueError("unsafe archive path")
    body, ref = read(root / name)
    if ref["sha"] != sha:
        raise ValueError("archive source changed")
    return body


def historical_rows(workspace, spec):
    """The discovery timestamp, task creation and local file times are not observations."""
    repo, commit = spec["repo"], spec["commit"]
    if repo != "PersonalHealthOS" or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("unknown archive")
    records = _pinned(workspace, spec["index"], spec["sha256"])
    seen, uids, rows = set(), set(), []
    for line in records.splitlines():
        entry = json.loads(line, object_pairs_hook=_unique)
        if not isinstance(entry, dict):
            raise ValueError("invalid archive record")
        if entry.get("repo") != repo:
            continue
        number, meta = entry["task_id"], entry["meta_ref"]
        match = re.fullmatch(r"runtime/agent_orchestrator/tasks/([0-9]{8})/([0-9]{14})-[^/]+-meta[.]json", meta)
        if (not match or match[1] != match[2][:8] or match[2] in uids or type(number) is not int
                or number <= 0 or number in seen or entry["repo_sha"] != commit):
            raise ValueError("archive identity mismatch")
        seen.add(number)
        uids.add(match[2])
        result = meta.removesuffix("-meta.json") + "-result.json"
        if entry["source_ref"] != f"{repo}@{commit[:12]}:{result}":
            raise ValueError("archive pair mismatch")
        refs = []
        for name, key in [(meta, "meta_sha256"), (result, "sha256")]:
            refs.append({"file": name, "sha": entry[key]})
        m, r = [json.loads(_pinned(workspace, str(Path(spec["root"]) / ref["file"]), ref["sha"]),
                           object_pairs_hook=_unique) for ref in refs]
        if (not isinstance(m, dict) or not isinstance(r, dict)
                or str(m["task_uid"]) != match[2] or type(r["task_id"]) is not int or r["task_id"] != number
                or ("task_id" in m and (type(m["task_id"]) is not int or m["task_id"] != number))
                or r["status"] != entry["state"] or r["status"] not in STATUS):
            raise ValueError("invalid historical result")
        provider = m.get("worker_provider")
        if (provider not in ("codex", "copilot-daemon") or provider != entry["source_provider"]
                or r.get("provider", provider) != provider):
            raise ValueError("worker mismatch")
        prior, note = STATUS[r["status"]]
        if "task_id" not in m:
            provider = None
            note += "結果有代號，配對的中繼資料缺代號，平台暫留未知。"
        rows.append(dict(repo=repo, code=str(number), title=f"歷史任務 #{number}", kind="task",
                         origin_kind="task_ledger", state="last", last_state=prior, archived=True,
                         provider=provider, actor=None, executor=None, model=None, attempt=None,
                         observed=None, until=None, published=None, refs=refs, note=note,
                         blocker="", next="補原回報與版本，核對後續處置。"))
    if not rows or len(rows) != spec["count"]:
        raise ValueError("archive incomplete")
    return rows
