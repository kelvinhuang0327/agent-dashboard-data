"""Extract public-safe task fields from one pinned, selected observation.

The function intentionally does not inherit fields from ``prior``.  Callers
must bind each report to a complete repo/task/attempt/version identity before
passing it here.  Raw report text, local paths, URLs, and account details are
never returned.

Minimal source envelope (fill these from the original report; do not infer
unknown values)::

    {
      "repo": "agent-dashboard-data", "task_id": "task-code",
      "attempt": 1, "version": "<40-hex-commit>", "selected": true,
      "source_sha256": "<64-hex-report-sha256>",
      "payload": {
        "state": "REPORTED", "source_provider": "codex",
        "actor": "Codex", "observed_at": "2026-12-19T09:00:00+08:00",
        "model": null, "model_ref": null
      }
    }
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta
from typing import Any


PROVIDERS = {"claude", "codex", "gemini", "dot", "muse"}
CODE = re.compile(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*\Z")
REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}\Z")
SAFE_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,47}\Z")
SAFE_VERSION = re.compile(r"(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64}|sha256:[a-fA-F0-9]{64})\Z")
SHA256 = re.compile(r"[a-fA-F0-9]{64}\Z")
SAFE_REF = re.compile(
    r"(?:sha256:[a-fA-F0-9]{64}|report-sha256:[a-fA-F0-9]{64})\Z"
)

_ALIASES = {
    "repo": "repo",
    "task_id": "code",
    "task_code": "code",
    "code": "code",
    "attempt": "attempt",
    "version": "version",
    "revision": "version",
    "source_provider": "provider",
    "provider": "provider",
    "platform": "provider",
    "actor": "actor",
    "executor": "executor",
    "worker": "executor",
    "coordinator": "coordinator",
    "verifier": "verifier",
    "model": "model",
    "verified_model": "model",
    "model_ref": "model_ref",
    "model_verified": "model_verified",
    "observed_at": "observed_at",
    "observed_at_utc": "observed_at",
    "state": "state",
    "status": "state",
    "source_ref": "source_ref",
    "source_sha256": "source_sha256",
}


def _identity(value: dict[str, Any]) -> tuple[str, str, int, str] | None:
    repo = value.get("repo")
    code = value.get("code", value.get("task_id", value.get("task_code")))
    attempt = value.get("attempt")
    version = value.get("version", value.get("revision"))
    if not isinstance(repo, str) or not REPO.fullmatch(repo):
        return None
    if not isinstance(code, str) or not CODE.fullmatch(code):
        return None
    if type(attempt) is not int or attempt < 1:
        return None
    if not isinstance(version, str) or not SAFE_VERSION.fullmatch(version):
        return None
    return repo, code, attempt, version


def _timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    try:
        parsed = datetime.fromisoformat(raw[:-1] + "+00:00" if raw.endswith("Z") else raw)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def _safe_ref(value: Any, fallback_sha: Any = None) -> tuple[str | None, str | None]:
    if isinstance(value, str) and SAFE_REF.fullmatch(value):
        return value, value.rsplit(":", 1)[-1].rsplit("@", 1)[-1]
    if isinstance(fallback_sha, str) and SHA256.fullmatch(fallback_sha):
        return "sha256:" + fallback_sha.lower(), fallback_sha.lower()
    return None, None


def _field_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not SAFE_LABEL.fullmatch(cleaned):
        return None
    return cleaned


def _parse_markdown(raw: str) -> dict[str, Any]:
    """Parse isolated key/value lines or one explicit Markdown table row."""
    result: dict[str, Any] = {}
    ambiguous: set[str] = set()

    def assign(mapped: str | None, value: str) -> None:
        if not mapped or not value or mapped in ambiguous:
            return
        if mapped in result:
            result.pop(mapped, None)
            ambiguous.add(mapped)
            return
        result[mapped] = value

    lines = raw.splitlines()
    in_fence = False
    table_header: list[str] | None = None
    for line in lines:
        if line.strip().startswith("```"):
            in_fence = not in_fence
            table_header = None
            continue
        if in_fence:
            continue
        stripped = line.strip()
        if not stripped:
            table_header = None
            continue
        if stripped.startswith("|") and stripped.endswith("|"):
            cells = [cell.strip() for cell in stripped.strip("|").split("|")]
            normalized = [re.sub(r"[^a-z0-9]+", "_", cell.lower()).strip("_") for cell in cells]
            if all(re.fullmatch(r":?-{3,}:?", cell or "-") for cell in cells):
                continue
            if any(_ALIASES.get(key) in {"repo", "code", "attempt", "version", "state"}
                   for key in normalized):
                table_header = normalized
                continue
            if table_header is not None and len(cells) == len(table_header):
                row = dict(zip(table_header, cells))
                for key, value in row.items():
                    mapped = _ALIASES.get(key)
                    assign(mapped, value)
                table_header = None
            continue
        table_header = None
        match = re.fullmatch(r"(?:[-*]\s*)?([A-Za-z][A-Za-z0-9 _-]*)\s*[:=]\s*(.*?)\s*", stripped)
        if not match:
            continue
        key = re.sub(r"[^a-z0-9]+", "_", match.group(1).lower()).strip("_")
        mapped = _ALIASES.get(key)
        assign(mapped, match.group(2).strip().strip("`"))
    return result


def _payload(evidence: dict[str, Any]) -> dict[str, Any]:
    body = evidence.get("payload", evidence.get("content", evidence.get("report")))
    if body is None:
        # A structured event may place fields directly on its envelope.
        return evidence
    if isinstance(body, dict):
        return body
    if not isinstance(body, str):
        return {}
    try:
        decoded = json.loads(body)
    except (json.JSONDecodeError, TypeError):
        return _parse_markdown(body)
    return decoded if isinstance(decoded, dict) else {}


def _canonical_payload(value: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, item in value.items():
        normalized = re.sub(r"[^a-z0-9]+", "_", str(key).lower()).strip("_")
        mapped = _ALIASES.get(normalized)
        if mapped is not None:
            if mapped == "model_verified" and isinstance(item, str):
                if item.strip().lower() == "true":
                    item = True
                elif item.strip().lower() == "false":
                    item = False
            result[mapped] = item
    return result


def _valid_provider(value: Any) -> str | None:
    if isinstance(value, str) and value.strip().lower() in PROVIDERS:
        return value.strip().lower()
    return None


def _empty_item(row: dict[str, Any]) -> dict[str, Any]:
    identity = _identity(row)
    if identity is None:
        repo = row.get("repo") if isinstance(row.get("repo"), str) and REPO.fullmatch(row["repo"]) else None
        code = row.get("code", row.get("task_id", row.get("task_code")))
        code = code if isinstance(code, str) and CODE.fullmatch(code) else None
        attempt = row.get("attempt") if type(row.get("attempt")) is int and row["attempt"] > 0 else None
        version = row.get("version", row.get("revision"))
        version = version if isinstance(version, str) and SAFE_VERSION.fullmatch(version) else None
    else:
        repo, code, attempt, version = identity
    return {
        "repo": repo,
        "code": code,
        "attempt": attempt,
        "version": version,
        "state": "UNKNOWN",
        "last_known_state": None,
        "stale": False,
        "provider": None,
        "actor": None,
        "executor": None,
        "coordinator": None,
        "verifier": None,
        "model": None,
        "observed_at": None,
        "source": {"ref": None, "sha256": None},
        "gaps": [],
    }


def _add_gap(item: dict[str, Any], field: str, reason: str, next_step: str) -> None:
    item["gaps"].append({"field": field, "reason": reason, "next_step": next_step})


def _apply_observation(item: dict[str, Any], evidence: dict[str, Any], now: datetime | None) -> None:
    raw_payload = _payload(evidence)
    payload = _canonical_payload(raw_payload)
    expected = (item["repo"], item["code"], item["attempt"], item["version"])
    embedded = {
        "repo": payload.get("repo"),
        "code": payload.get("code"),
        "attempt": payload.get("attempt"),
        "version": payload.get("version"),
    }
    # The report may carry only the task code; any identity it does carry must
    # agree with its separately pinned envelope.
    checks = (("repo", 0), ("code", 1), ("attempt", 2), ("version", 3))
    for key, index in checks:
        embedded_value = embedded[key]
        if embedded_value is not None and str(embedded_value) != str(expected[index]):
            return

    raw_state = payload.get("state")
    state = raw_state.strip().upper() if isinstance(raw_state, str) else ""
    if state == "COMPLETED":
        state = "REPORTED"
    acceptance_unproven = state == "ACCEPTED" and not _has_independent_acceptance(raw_payload, payload, item)
    if acceptance_unproven:
        state = "REPORTED"
    if state in {"IN_PROGRESS", "BLOCKED", "REPORTED", "ACCEPTED", "UNKNOWN"}:
        item["state"] = state

    observed = _timestamp(payload.get("observed_at"))
    item["observed_at"] = observed.isoformat() if observed else None
    provider = _valid_provider(payload.get("provider"))
    actor = _field_text(payload.get("actor"))
    executor = _field_text(payload.get("executor"))
    coordinator = _field_text(payload.get("coordinator"))
    verifier = _field_text(payload.get("verifier"))

    model_name = _field_text(payload.get("model"))
    model_ref, _ = _safe_ref(payload.get("model_ref"))
    model_verified = payload.get("model_verified") is True
    model = model_name if model_name and model_ref and model_verified else None

    source_ref, source_sha = _safe_ref(evidence.get("source_ref"), evidence.get("source_sha256"))
    if source_sha is None:
        embedded_ref, embedded_sha = _safe_ref(payload.get("source_ref"), payload.get("source_sha256"))
        source_ref = source_ref or embedded_ref
        source_sha = source_sha or embedded_sha
    item["source"] = {"ref": source_ref, "sha256": source_sha}

    ttl = evidence.get("ttl_seconds")
    expired = False
    if observed and now and type(ttl) is int and 0 < ttl <= 86400:
        expired = now > observed + timedelta(seconds=ttl)
    offline = evidence.get("offline") is True
    stale = offline or expired
    item["stale"] = stale
    if stale:
        item["last_known_state"] = item["state"]
        item["state"] = "UNKNOWN"
        item["provider"] = item["actor"] = item["executor"] = None
        item["coordinator"] = item["verifier"] = item["model"] = None
        reason = "來源離線或觀測已超過來源時效。"
        for field in ("provider", "actor", "executor", "coordinator", "verifier", "model"):
            _add_gap(item, field, reason, "取得同一 task attempt/version 的新狀態回報。")
        if observed is None:
            _add_gap(item, "observed_at", "來源時間缺少時區或格式無法判讀。", "從原始回報補含時區的觀測時間。")
        return

    item["provider"] = provider
    item["actor"] = actor
    item["executor"] = executor
    item["coordinator"] = coordinator
    item["verifier"] = verifier
    item["model"] = model
    reasons = {
        "provider": (provider, "來源平台未在此觀測中明示。", "補來源平台欄位。"),
        "actor": (actor, "來源未明示實際回覆者。", "補安全的執行者代稱。"),
        "executor": (executor, "來源未明示實際執行者。", "補安全的執行者代稱。"),
        "coordinator": (coordinator, "來源未明示協調者。", "有明確角色時補協調者代稱。"),
        "verifier": (verifier, "來源未明示驗收者。", "獨立驗收時補驗收者代稱與驗收證據。"),
        "model": (model, "缺少已核實的精確模型及可核對 model_ref。", "只在來源明示且可核對 model_ref 時補值。"),
    }
    for field, (value, reason, next_step) in reasons.items():
        if value is None:
            raw_value = payload.get(field)
            if raw_value is not None and field in {"provider", "actor", "executor", "coordinator", "verifier"}:
                reason = "來源值不符合安全輸出格式，已遮罩。"
            _add_gap(item, field, reason, next_step)
    if observed is None:
        _add_gap(item, "observed_at", "原始觀測時間缺少時區或格式無法判讀。", "從原始回報補含時區的觀測時間。")
    if source_sha is None:
        ref_was_provided = evidence.get("source_ref") is not None or evidence.get("source_sha256") is not None
        _add_gap(item, "source", "來源固定點不符合安全輸出格式，已遮罩。" if ref_was_provided
                 else "來源缺少可追溯的安全固定點。", "提供回報 SHA-256 或安全的公開固定點。")
    if acceptance_unproven:
        _add_gap(item, "verification", "來源自報驗收，但沒有相符的獨立通過證據。",
                 "補本 task attempt/version 的獨立驗收者、時間與固定證據。")


def _has_independent_acceptance(raw_payload: dict[str, Any], payload: dict[str, Any],
                                item: dict[str, Any]) -> bool:
    review = raw_payload.get("verification")
    if not isinstance(review, dict) or review.get("result") != "PASS":
        return False
    if (review.get("task_id", review.get("code")) != item["code"]
            or review.get("attempt") != item["attempt"]
            or review.get("revision", review.get("version")) != item["version"]):
        return False
    verifier = _field_text(review.get("verifier"))
    observed = _timestamp(payload.get("observed_at"))
    verified_at = _timestamp(review.get("verified_at"))
    if not verifier or not observed or verified_at != observed:
        return False
    if verifier.lower() in {
        str(payload.get("actor", "")).lower(), str(payload.get("executor", "")).lower(),
        str(payload.get("provider", "")).lower(), "ci", "github-actions", "actions", "bot",
    }:
        return False
    refs = review.get("evidence")
    if not isinstance(refs, list) or not refs:
        return False
    return all(
        isinstance(record, dict) and _safe_ref(record.get("ref"))[0] is not None
        for record in refs
    )


def extract(context: dict[str, Any]) -> dict[str, Any]:
    """Extract selected task metadata without guessing or inheriting old fields.

    ``context`` is JSON-serializable and may contain ``rows``, ``prior``,
    ``evidence``, ``now`` and ``selected_event_ids``.  Evidence must be marked
    ``selected: true`` or selected by an explicit row/context event ID.
    """
    if not isinstance(context, dict):
        raise TypeError("context must be a JSON-serializable object")
    rows = context.get("rows", [])
    evidence_rows = context.get("evidence", [])
    if not isinstance(rows, list) or not isinstance(evidence_rows, list):
        raise ValueError("rows and evidence must be arrays")
    try:
        json.dumps(context, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError("context must be JSON-serializable") from exc

    now = _timestamp(context.get("now"))
    chosen_by_row = context.get("selected_event_ids", {})
    if not isinstance(chosen_by_row, dict):
        chosen_by_row = {}
    items: list[dict[str, Any]] = []
    warnings: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            warnings.append("略過非物件任務列。")
            continue
        item = _empty_item(row)
        identity = _identity(row)
        if identity is None:
            _add_gap(item, "identity", "Repo、完整 task_id、attempt 或版本固定點不完整。", "補齊同一任務的完整身分後再對應回報。")
            warnings.append("有任務列缺少完整身分，未採用來源事件。")
            items.append(item)
            continue

        selected_id = row.get("selected_event_id", chosen_by_row.get(row.get("code", row.get("task_id"))))
        candidates: list[dict[str, Any]] = []
        for ev in evidence_rows:
            if not isinstance(ev, dict) or _identity(ev) != identity:
                continue
            is_selected = ev.get("selected") is True or (
                isinstance(selected_id, str) and ev.get("event_id") == selected_id
            )
            if is_selected:
                candidates.append(ev)
        if len(candidates) == 1:
            _apply_observation(item, candidates[0], now)
        elif len(candidates) > 1:
            _add_gap(item, "observation", "同一身分有多筆被選定觀測，無法唯一判定。", "只選定一筆同 attempt/version 的狀態觀測。")
            warnings.append("有任務列的選定觀測不唯一，欄位保留未知。")
        else:
            _add_gap(item, "observation", "沒有完整身分相符且已選定的來源觀測。", "補同 Repo、task_id、attempt、版本的來源回報並明確選定。")
        items.append(item)
    return {"items": items, "warnings": warnings}


def report_sha256(raw: bytes) -> str:
    """Return a source digest without retaining its content."""
    return hashlib.sha256(raw).hexdigest()
