"""Read-only, per-task field gap and additive delta report.

Rows are a fixed shared task projection. Events and proof registries are
caller-supplied local evidence; this module never reads or writes files.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

try:
    from .desk_event_fields import normalize_event
    from .desk_model_proofs import reviewed_model_for_event
except ImportError:  # direct import when tools/ is on sys.path
    from desk_event_fields import normalize_event
    from desk_model_proofs import reviewed_model_for_event


FIELDS = ("provider", "executor", "actor", "model", "verifier", "observed_at")
FIELD_LABELS = {
    "provider": "平台",
    "executor": "執行者",
    "actor": "回報者",
    "model": "模型",
    "verifier": "驗收者",
    "observed_at": "帶時區回報時間",
}
CORE_FOUR = ("provider", "actor", "model", "observed_at")
_UNKNOWN = {"", "unknown", "未知", "n/a", "null", "none", "未提供", "待補", "不明"}


def _identity_value(row: Mapping[str, Any], key: str) -> Any:
    if key == "code":
        return row.get("code", row.get("task_id", row.get("task_code")))
    if key == "revision":
        return row.get("revision", row.get("version"))
    return row.get(key)


def _is_aware_timestamp(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    raw = value.strip()
    try:
        timestamp = datetime.fromisoformat(raw[:-1] + "+00:00" if raw.endswith("Z") else raw)
    except ValueError:
        return False
    return timestamp.tzinfo is not None and timestamp.utcoffset() is not None


def _present(field: str, value: Any) -> bool:
    if field == "observed_at":
        return _is_aware_timestamp(value)
    if not isinstance(value, str):
        return False
    return value.strip().casefold() not in _UNKNOWN


def _baseline_value(row: Mapping[str, Any], field: str) -> Any:
    return row.get("observed") if field == "observed_at" else row.get(field)


def _event_code(event: Mapping[str, Any]) -> Any:
    return event.get("task_id", event.get("task_code", event.get("code")))


def _event_revision(event: Mapping[str, Any]) -> Any:
    return event.get("revision", event.get("version"))


def _canonical_event(event: Mapping[str, Any]) -> dict[str, Any]:
    result = dict(event)
    if "task_id" not in result:
        result["task_id"] = _event_code(event)
    if "revision" not in result:
        result["revision"] = _event_revision(event)
    return result


def _matching_events(
    row: Mapping[str, Any], events: Sequence[Mapping[str, Any]],
) -> list[Mapping[str, Any]]:
    repo = _identity_value(row, "repo")
    code = _identity_value(row, "code")
    attempt = _identity_value(row, "attempt")
    revision = _identity_value(row, "revision")
    if not isinstance(repo, str) or not isinstance(code, str):
        return []
    if type(attempt) is not int or attempt < 1 or not isinstance(revision, str):
        return []
    return [
        event for event in events
        if event.get("selected") is True
        and event.get("repo") == repo
        and _event_code(event) == code
        and event.get("attempt") == attempt
        and _event_revision(event) == revision
    ]


def _matching_verification(
    event: Mapping[str, Any], proofs: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    matches = [
        proof for proof in proofs
        if proof.get("repo") == event.get("repo")
        and proof.get("task_id", proof.get("code")) == _event_code(event)
        and proof.get("attempt") == event.get("attempt")
        and proof.get("revision", proof.get("version")) == _event_revision(event)
        and proof.get("scope") == event.get("scope")
    ]
    return dict(matches[0]) if len(matches) == 1 else None


def compare_fields(
    rows: Sequence[Mapping[str, Any]],
    events: Sequence[Mapping[str, Any]],
    *,
    model_registry: Any = None,
    trusted_source_pins: Any = None,
    reviewed_verifications: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Return fixed-row gaps and safe additions without persisting any data.

    The caller passes one frozen task-row list, selected source events, a
    locally trusted model registry/pin mapping, and already-reviewed verifier
    proofs. Plans and summaries are ignored when their kind is explicit.
    Duplicate repo/code rows fail closed because they make the denominator
    and per-task delta ambiguous.
    """
    if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
        raise TypeError("rows must be a sequence of mappings")
    if not isinstance(events, Sequence) or isinstance(events, (str, bytes)):
        raise TypeError("events must be a sequence of mappings")
    if not isinstance(reviewed_verifications, Sequence):
        raise TypeError("reviewed_verifications must be a sequence")

    task_rows: list[Mapping[str, Any]] = []
    ignored = 0
    seen: set[tuple[str, str]] = set()
    for row in rows:
        if not isinstance(row, Mapping):
            raise TypeError("each row must be a mapping")
        if row.get("kind") in {"plan", "summary"}:
            ignored += 1
            continue
        repo, code = _identity_value(row, "repo"), _identity_value(row, "code")
        if not isinstance(repo, str) or not repo.strip() or not isinstance(code, str) or not code.strip():
            raise ValueError("each task row needs a repo and code")
        key = repo, code
        if key in seen:
            raise ValueError(f"duplicate repo/code row: {repo}/{code}")
        seen.add(key)
        task_rows.append(row)

    event_rows = [event for event in events if isinstance(event, Mapping)]
    verification_rows = [proof for proof in reviewed_verifications if isinstance(proof, Mapping)]
    items: list[dict[str, Any]] = []
    per_field = {
        field: {
            "baseline_present": 0,
            "candidate_eligible": 0,
            "addable": 0,
            "after_present": 0,
            "missing_after": 0,
            "conflict": 0,
        }
        for field in FIELDS
    }

    for row in task_rows:
        repo, code = _identity_value(row, "repo"), _identity_value(row, "code")
        exact = _matching_events(row, event_rows)
        event = exact[0] if len(exact) == 1 else None
        normalized: dict[str, Any] | None = None
        if event is not None:
            canonical = _canonical_event(event)
            model_proof = reviewed_model_for_event(canonical, model_registry, trusted_source_pins)
            if model_proof is not None:
                # The event adapter accepts the verified proof fields without registry-only scope.
                model_proof = {key: model_proof[key] for key in (
                    "model", "model_ref", "source_ref", "repo", "task_id", "attempt",
                    "revision", "observed_at", "verifier", "result", "evidence",
                )}
            verification = _matching_verification(canonical, verification_rows)
            normalized = normalize_event(
                canonical,
                selected=True,
                reviewed_model=model_proof,
                reviewed_verification=verification,
            )

        addable: list[dict[str, str]] = []
        missing: list[dict[str, str]] = []
        conflicts: list[dict[str, str]] = []
        details: dict[str, dict[str, bool]] = {}
        for field in FIELDS:
            baseline = _baseline_value(row, field)
            baseline_ok = _present(field, baseline)
            candidate = None
            reason = "沒有唯一、完整且選定的同 task/attempt/revision 來源事件。"
            if normalized is not None:
                candidate_entry = normalized["fields"][field]
                candidate = candidate_entry["value"]
                reason = candidate_entry["reason"] or "來源欄位已存在於固定資料。"
            candidate_ok = _present(field, candidate)
            if baseline_ok:
                after = baseline
                conflict = candidate_ok and candidate != baseline
            else:
                after = candidate if candidate_ok else None
                conflict = False
            can_add = not baseline_ok and candidate_ok
            if baseline_ok:
                per_field[field]["baseline_present"] += 1
            if candidate_ok:
                per_field[field]["candidate_eligible"] += 1
            if can_add:
                per_field[field]["addable"] += 1
                addable.append({"field": field, "value": str(candidate)})
            if conflict:
                per_field[field]["conflict"] += 1
                conflicts.append({"field": field, "candidate_value": str(candidate)})
            after_ok = _present(field, after)
            if after_ok:
                per_field[field]["after_present"] += 1
            else:
                per_field[field]["missing_after"] += 1
                missing.append({"field": field, "reason": reason})
            details[field] = {
                "baseline_present": baseline_ok,
                "candidate_eligible": candidate_ok,
                "after_present": after_ok,
            }

        items.append({
            "repo": repo,
            "code": code,
            "event_state": (
                "unique_selected" if event is not None
                else "ambiguous_selected" if len(exact) > 1
                else "missing_exact_selected"
            ),
            "fields": details,
            "addable": addable,
            "conflicts": conflicts,
            "missing": missing,
        })

    def intersection_count(fields: Sequence[str], *, after: bool) -> int:
        key = "after_present" if after else "baseline_present"
        return sum(all(item["fields"][field][key] for field in fields) for item in items)

    return {
        "schema": "dash14.private-field-delta.v1",
        "row_count": len(items),
        "ignored_plan_or_summary_rows": ignored,
        "field_labels": dict(FIELD_LABELS),
        "fields": per_field,
        "intersection": {
            "four_fields": list(CORE_FOUR),
            "baseline_present": intersection_count(CORE_FOUR, after=False),
            "after_additions": intersection_count(CORE_FOUR, after=True),
            "all_six_baseline_present": intersection_count(FIELDS, after=False),
            "all_six_after_additions": intersection_count(FIELDS, after=True),
        },
        "items": items,
    }
