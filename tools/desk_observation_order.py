"""Deterministically select one status observation per repo/task identity.

The function is intentionally standalone so the dashboard integrator can wire it
without changing the candidate worktree.  ``rows`` are task inventory rows;
``prior`` and ``evidence`` may be lists of observations or mappings containing an
``items``/``events`` list.  An observation is bound by its exact repo, full task
code, and positive attempt before its original, timezone-aware ``observed_at``
is compared.  Import/publication/update times are never treated as observations.
"""

# Chinese user-facing diagnostics intentionally use full-width punctuation.
# ruff: noqa: RUF001

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from typing import Any

_STATE_ALIASES = {
    "IN_PROGRESS": "running", "RUNNING": "running", "STARTED": "running",
    "進行中": "running", "BLOCKED": "blocked", "阻塞": "blocked",
    "REPORTED": "reported", "已回報待驗": "reported", "ACCEPTED": "accepted",
    "已驗收": "accepted", "WITHDRAWN": "withdrawn", "撤回": "withdrawn",
    "SUPERSEDED": "withdrawn", "已取代": "withdrawn", "UNKNOWN": "unknown",
    "尚無回報": "unknown", "LAST": "last", "最後已知": "last",
    "REGISTERED": "registered", "已登記": "registered", "UNVERIFIED": "unverified",
    "驗收證據不足": "unverified", "REFUTED": "refuted", "驗收未通過": "refuted",
    "FAILED": "failed", "失敗": "failed", "INCOMPLETE": "incomplete",
    "CONFLICT": "conflict", "衝突": "conflict", "NOT_RUN": "not_run",
    "SKIPPED": "skipped",
}
_FIELDS = (
    "state", "summary", "blocker", "next_step", "actor", "executor", "provider",
    "model", "revision", "version", "verification", "observed_at", "stale_at",
    "last_known_state", "not_run",
    "conflicting_fields", "field_gaps",
)
_OBSERVATION_FIELDS = tuple(field for field in _FIELDS if field != "observed_at")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_SAFE_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$")
_ACTIVE = {"running"}
_PLACEHOLDER = {"unknown", "registered"}


def _clean(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    result = value.strip()
    return result or None


def _attempt(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value > 0:
        return value
    if isinstance(value, str) and value.isdecimal() and int(value) > 0:
        return int(value)
    return None


def _instant(value: Any) -> datetime | None:
    """Parse only an explicit offset-bearing timestamp."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def _state(record: dict[str, Any]) -> str | None:
    value = record.get("state", record.get("status"))
    if not isinstance(value, str):
        return None
    value = value.strip()
    return _STATE_ALIASES.get(value.upper(), _STATE_ALIASES.get(value, value.lower()))


def _refs(record: dict[str, Any]) -> list[dict[str, str]]:
    """Retain safe source identifiers and content pins, never local paths."""
    raw_refs = record.get("source_refs", record.get("refs", []))
    if not isinstance(raw_refs, list):
        raw_refs = [raw_refs]
    if record.get("source_ref") or record.get("source_sha256") or record.get("event_id"):
        raw_refs = [*raw_refs, record]
    result: set[tuple[tuple[str, str], ...]] = set()
    for raw in raw_refs:
        if not isinstance(raw, dict):
            continue
        item: dict[str, str] = {}
        for key in ("source_ref", "event_id"):
            value = _clean(raw.get(key))
            if value and _SAFE_REF.fullmatch(value):
                item[key] = value
        digest = raw.get("source_sha256", raw.get("sha256", raw.get("sha")))
        if isinstance(digest, str) and _SHA256.fullmatch(digest):
            item["source_sha256"] = digest
        if item:
            result.add(tuple(sorted(item.items())))
    return [dict(pairs) for pairs in sorted(result)]


def _collection(value: Any, keys: tuple[str, ...]) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    if isinstance(value, dict):
        for key in keys:
            nested = value.get(key)
            if isinstance(nested, list):
                return [item for item in nested if isinstance(item, dict)]
    return []


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _record(repo: str, code: str, attempt: int, source: str,
            raw: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {"repo": repo, "code": code, "attempt": attempt, "_source": source}
    state = _state(raw)
    if state is not None:
        result["state"] = state
    # Accept the legacy ``observed`` alias only; never use *_utc/update/import times.
    observed = raw.get("observed_at", raw.get("observed"))
    instant = _instant(observed)
    result["observed_at"] = instant.isoformat() if instant is not None else None
    for field in _FIELDS:
        if field in {"state", "observed_at"}:
            continue
        value = raw.get(field)
        if value is None and field == "next_step":
            value = raw.get("next")
        if value is None and field == "provider":
            value = raw.get("source_provider")
        if value is None and field == "revision":
            value = raw.get("revision", raw.get("version"))
        if value is not None:
            result[field] = value
    result["source_refs"] = _refs(raw)
    result["_timestamp"] = instant
    result["_raw_state"] = state
    return result


def _semantic_key(record: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(_canonical(record.get(field)) for field in _OBSERVATION_FIELDS)


def _candidate_is_observation(record: dict[str, Any], source: str) -> bool:
    if not record.get("state"):
        return False
    # Inventory is not an execution report.  A real report on a row must carry
    # an attempt and a source reference.  A registered/unknown attempt is still
    # an identity anchor: it supersedes older attempts but carries no execution
    # metadata or acceptance into the new attempt.
    if source == "rows":
        return bool(record.get("attempt") and (
            record["state"] in _PLACEHOLDER or record.get("source_refs")))
    return True


def _strip_placeholder_fields(item: dict[str, Any]) -> None:
    if item.get("state") in _PLACEHOLDER:
        for field in ("executor", "actor", "provider", "model", "revision", "version",
                      "verification", "summary", "blocker", "next_step", "stale_at",
                      "last_known_state"):
            item.pop(field, None)
        item["observed_at"] = None


def _merge_refs(records: list[dict[str, Any]]) -> list[dict[str, str]]:
    merged: set[tuple[tuple[str, str], ...]] = set()
    for record in records:
        merged.update(tuple(sorted(ref.items())) for ref in record.get("source_refs", []))
    return [dict(pairs) for pairs in sorted(merged)]


def _conflict(repo: str, code: str, attempt: int, records: list[dict[str, Any]],
              reason: str) -> dict[str, Any]:
    fields = set()
    for record in records:
        for key in ("conflicting_fields", "field_gaps"):
            values = record.get(key)
            if isinstance(values, list):
                fields.update(value for value in values if isinstance(value, str))
    for field in _OBSERVATION_FIELDS:
        values = {_canonical(record.get(field)) for record in records}
        if len(values) > 1:
            fields.add(field)
    item: dict[str, Any] = {
        "repo": repo, "code": code, "attempt": attempt, "state": "conflict",
        "observed_at": None, "source_refs": _merge_refs(records),
        "conflicting_fields": sorted(fields), "field_gaps": sorted(fields),
        "warning": reason, "display_state": "conflict", "fresh": False,
    }
    instants = {record["observed_at"] for record in records}
    if len(instants) == 1:
        item["observed_at"] = next(iter(instants))
    for field in _OBSERVATION_FIELDS:
        values = {_canonical(record.get(field)): record.get(field) for record in records}
        if len(values) == 1 and field not in fields:
            value = next(iter(values.values()))
            if value is not None:
                item[field] = value
        elif field in fields:
            # Explicit nulls make a disputed value visibly missing to consumers.
            item[field] = None
    item["state"] = "conflict"
    item["display_state"] = "conflict"
    return item


def _select_attempt(repo: str, code: str, attempt: int,
                    records: list[dict[str, Any]]) -> tuple[dict[str, Any], list[str]]:
    warnings: list[str] = []
    # Exact duplicate delivery is idempotent.  Keep all distinct pins for traceability.
    dedup: dict[str, dict[str, Any]] = {}
    for record in records:
        key = _canonical({k: v for k, v in record.items() if k != "_timestamp"})
        if key not in dedup:
            dedup[key] = record
        else:
            prior = dedup[key]
            prior["source_refs"] = _merge_refs([prior, record])
    records = list(dedup.values())

    conflicted = [record for record in records if record.get("state") == "conflict"]
    ordinary = [record for record in records if record.get("state") != "conflict"]
    timed = [record for record in ordinary if record["_timestamp"] is not None]
    untimed = [record for record in ordinary if record["_timestamp"] is None]

    # Any unorderable record with different state/fields can invalidate a timed
    # winner.  Placeholder rows do not enter this function as observations.
    if untimed and timed and any(
        _semantic_key(a) != _semantic_key(b) for a in untimed for b in timed
    ):
        return _conflict(repo, code, attempt, [*ordinary, *conflicted],
                         "同一 attempt 有缺少可比觀測時間的矛盾回報。"), [
                             "觀測時間缺失或無時區，無法安全排序；保留衝突。"]
    if len(untimed) > 1 and any(_semantic_key(a) != _semantic_key(b)
                                for i, a in enumerate(untimed) for b in untimed[i + 1:]):
        return _conflict(repo, code, attempt, [*ordinary, *conflicted],
                         "同一 attempt 的無時間回報欄位矛盾。"), [
                             "觀測時間缺失或無時區，無法安全排序；保留衝突。"]

    # A stored conflict is cleared only by a strictly later, explicitly timed
    # observation of the same attempt.  An untimed late arrival cannot clear it.
    if conflicted:
        conflict_times = [_instant(record.get("observed_at")) for record in conflicted]
        latest_conflict = max(
            (stamp for stamp in conflict_times if stamp is not None), default=None
        )
        latest_ordinary = max((record["_timestamp"] for record in timed), default=None)
        if latest_conflict is None or latest_ordinary is None or latest_ordinary <= latest_conflict:
            return _conflict(repo, code, attempt, [*ordinary, *conflicted],
                             "既有衝突缺乏可排序的後續觀測，不能清除。"), [
                                 "既有衝突仍保留，後到資料未提供可證明較新的觀測時間。"]
        # Strictly newer same-attempt evidence supersedes the prior conflict.
        warnings.append("較新的同 attempt 觀測已取代可定序的舊衝突。")

    if timed:
        latest = max(record["_timestamp"] for record in timed)
        winners = [record for record in timed if record["_timestamp"] == latest]
        if len(winners) > 1 and any(_semantic_key(winners[0]) != _semantic_key(other)
                                    for other in winners[1:]):
            return _conflict(repo, code, attempt, winners,
                             "同一 observed_at 的狀態或欄位互相矛盾。"), [
                                 "同一觀測時刻的回報有矛盾欄位；保留缺件與所有來源。"]
        winner = min(winners, key=_canonical)
        result = {key: value for key, value in winner.items()
                  if not key.startswith("_") and key != "_timestamp"}
        result["source_refs"] = _merge_refs(winners)
        _strip_placeholder_fields(result)
        if untimed:
            result["warnings"] = ["存在無法定序的同 attempt 記錄；只保留與選定觀測一致的欄位。"]
            warnings.extend(result["warnings"])
        return result, warnings

    if untimed:
        first = min(untimed, key=_canonical)
        result = {key: value for key, value in first.items()
                  if not key.startswith("_") and key != "_timestamp"}
        result["source_refs"] = _merge_refs(untimed)
        _strip_placeholder_fields(result)
        result["warnings"] = ["缺少帶時區的 observed_at；保留最後已知狀態，不宣稱目前執行中。"]
        warnings.extend(result["warnings"])
        return result, warnings
    # This is reachable only for a malformed empty attempt group.
    return _conflict(repo, code, attempt, records, "沒有可用觀測。"), ["沒有可用觀測。"]


def _freshness(item: dict[str, Any], now: Any,
               source_ttl_seconds: Any) -> list[str]:
    warnings: list[str] = []
    state = item.get("state")
    observed = _instant(item.get("observed_at"))
    now_at = _instant(now)
    deadline = _instant(item.get("stale_at", item.get("until", item.get("valid_until"))))
    if deadline is None and observed is not None:
        ttl = source_ttl_seconds
        if isinstance(source_ttl_seconds, dict):
            provider = item.get("provider")
            ttl = source_ttl_seconds.get(provider)
        if isinstance(ttl, (int, float)) and not isinstance(ttl, bool) and ttl >= 0:
            deadline = observed + timedelta(seconds=ttl)
    fresh: bool | None = None
    if now_at is not None and deadline is not None:
        fresh = now_at < deadline
    elif observed is None:
        fresh = False
        warnings.append("缺少含時區的 observed_at；未以發布、更新或匯入時間代替。")
    item["fresh"] = fresh
    item["display_state"] = state
    if state in _ACTIVE and fresh is not True:
        item["display_state"] = "last"
        item["last_state"] = state
        warnings.append("進行中觀測無法證明仍有效，僅顯示最後已知狀態。")
    elif fresh is False and state not in {"conflict", "unknown", "registered"}:
        item["display_state"] = "last"
        item.setdefault("last_state", state)
    return warnings


def _gap_reasons(item: dict[str, Any]) -> list[dict[str, str]]:
    gaps: list[dict[str, str]] = []
    if not item.get("attempt"):
        gaps.append({"field": "attempt", "reason": "缺少可唯一對應的正整數 attempt。"})
    if not item.get("source_refs"):
        gaps.append({
            "field": "source_ref",
            "reason": "缺少可安全引用的來源識別或 SHA-256 固定點。",
        })
    if not item.get("observed_at") and item.get("state") not in {"registered", "unknown"}:
        gaps.append({
            "field": "observed_at",
            "reason": "缺少含時區的原始狀態觀測時間；未使用發布、更新或匯入時間代替。",
        })
    for field in item.get("field_gaps", []):
        if isinstance(field, str) and not any(gap["field"] == field for gap in gaps):
            gaps.append({"field": field, "reason": "同一觀測的來源欄位矛盾，保留缺件。"})
    return gaps


def choose(context: dict[str, Any]) -> dict[str, Any]:
    """Return deterministic selected items and warnings from JSON-like inputs.

    Required identity is exact ``repo`` plus full ``code``/``task_id`` and a
    positive attempt for every observation.  Registration rows remain useful as
    placeholders, but their executor/model/verification fields are never mixed
    into a selected report.  Verification is copied only from the selected
    attempt and observation.
    """
    if not isinstance(context, dict):
        raise TypeError("context must be a dictionary")
    rows = _collection(context.get("rows", []), ("items", "rows"))
    prior = _collection(context.get("prior", []), ("items", "rows", "events"))
    evidence = _collection(context.get("evidence", []), ("items", "events", "rows"))
    warnings: set[str] = set()
    base: dict[tuple[str, str], list[dict[str, Any]]] = {}
    candidates: dict[tuple[str, str], dict[int, list[dict[str, Any]]]] = {}
    for source, collection in (("rows", rows), ("prior", prior), ("evidence", evidence)):
        for raw in collection:
            repo = _clean(raw.get("repo"))
            code = _clean(raw.get("code", raw.get("task_id")))
            if not repo or not code:
                warnings.add("缺 repo 或完整 task code 的記錄未採用。")
                continue
            key = (repo, code)
            attempt = _attempt(raw.get("attempt"))
            record = _record(repo, code, attempt or 0, source, raw)
            if source == "rows":
                base.setdefault(key, []).append(record)
            if attempt is None:
                if source != "rows" or _candidate_is_observation(record, source):
                    warnings.add(f"{repo}/{code} 的回報缺少有效 attempt，未用來覆蓋狀態。")
                continue
            if _candidate_is_observation(record, source):
                candidates.setdefault(key, {}).setdefault(attempt, []).append(record)

    keys = sorted(set(base) | set(candidates))
    items: list[dict[str, Any]] = []
    for repo, code in keys:
        attempts = candidates.get((repo, code), {})
        if attempts:
            chosen_attempt = max(attempts)
            item, notes = _select_attempt(repo, code, chosen_attempt, attempts[chosen_attempt])
            warnings.update(notes)
        else:
            inventory = base.get((repo, code), [])
            states = {state for record in inventory if isinstance((state := record.get("state")), str)}
            observed_states = states - _PLACEHOLDER
            if "conflict" in states or len(observed_states) > 1:
                item = _conflict(repo, code, 0, inventory, "任務底冊中的狀態互相矛盾。")
                item["attempt"] = None
                warnings.add(f"{repo}/{code} 的底冊狀態互相矛盾，保留衝突。")
            elif inventory:
                selected = min(inventory, key=_canonical)
                item = {
                    key: value for key, value in selected.items()
                    if not key.startswith("_") and key not in {
                        "executor", "actor", "model", "provider", "verification"
                    }
                }
                item["attempt"] = selected.get("attempt") or None
                item["source_refs"] = _merge_refs(inventory)
                item["fresh"] = False
                if observed_states:
                    stale_state = sorted(observed_states)[0]
                    item["last_state"] = stale_state
                    item["state"] = "unknown"
                    warnings.add(f"{repo}/{code} 的底冊狀態缺 attempt 或可追溯回報，保留未知。")
                else:
                    item["state"] = "registered" if "registered" in states else "unknown"
                item["display_state"] = item["state"]
                # Preserve task title only; no status metadata may leak from a placeholder.
                for raw in rows:
                    if (raw.get("repo") == repo and raw.get("code", raw.get("task_id")) == code
                            and _clean(raw.get("title"))):
                        item["title"] = _clean(raw.get("title"))
                        break
            else:
                continue
        # Add only stable inventory title/registration context. Never merge report fields.
        for raw in rows:
            if raw.get("repo") == repo and raw.get("code", raw.get("task_id")) == code:
                if _clean(raw.get("title")):
                    item.setdefault("title", _clean(raw.get("title")))
                registered = raw.get("registered_at", raw.get("registered"))
                if registered and not item.get("registered_at"):
                    item["registered_at"] = registered
        if item.get("state") != "conflict":
            warnings.update(_freshness(item, context.get("now"), context.get("source_ttl_seconds")))
        item["gap_reasons"] = _gap_reasons(item)
        items.append(item)
    items.sort(key=lambda item: (item.get("repo", ""), item.get("code", "")))
    return {"items": items, "warnings": sorted(warnings)}
