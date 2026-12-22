"""Count task verdict deltas without trusting unpinned or duplicate receipts."""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from tools.desk_acceptance_index import build_verified_acceptance_index

_IDENTITY = ("repo", "code", "attempt", "revision", "scope")
_FRESHNESS = ("fresh", "last", "missing")


def _instant(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        result = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if result.tzinfo is None or result.utcoffset() is None:
        return None
    return result


def _identity(row: Mapping[str, Any]) -> tuple[Any, ...] | None:
    repo, code, revision, scope = (row.get(key) for key in ("repo", "code", "revision", "scope"))
    attempt = row.get("attempt")
    if not isinstance(repo, str) or not isinstance(code, str):
        return None
    if not isinstance(revision, str) or not isinstance(scope, str):
        return None
    if not repo.strip() or not code.strip() or not revision.strip() or not scope.strip():
        return None
    if type(attempt) is not int or attempt < 1:
        return None
    return repo.strip(), code.strip(), attempt, revision.strip(), scope.strip()


def freshness(row: Mapping[str, Any], as_of: datetime) -> str:
    """Use the row's already TTL-capped observation interval, never refresh it."""
    if row.get("offline") is True:
        return "last"
    observed = _instant(row.get("observed_at", row.get("observed")))
    until = _instant(row.get("stale_at", row.get("until")))
    if observed is None or until is None or until <= observed:
        return "missing"
    if observed > as_of or as_of >= until:
        return "last"
    return "fresh"


def _raw_registrations(registry: Any) -> list[Mapping[str, Any]]:
    if not isinstance(registry, Mapping) or not isinstance(registry.get("registrations"), list):
        return []
    return [row for row in registry["registrations"] if isinstance(row, Mapping)]


def _registration_identity(row: Mapping[str, Any]) -> tuple[Any, ...] | None:
    return _identity(row)


def _peers(row: Mapping[str, Any]) -> set[str]:
    return {value.strip().casefold() for key in ("actor", "executor", "worker", "reporter")
            if isinstance((value := row.get(key)), str) and value.strip()}


def _source_outcome(state: Any) -> str:
    if state == "reported":
        return "pending_verification"
    if state in ("unverified", "missing", "accepted"):
        return "missing_evidence"
    if state == "refuted":
        return "refuted"
    if state == "failed":
        return "failed"
    return "other"


def summarize_verdict_delta(
    rows: Any,
    registry: Any,
    trusted_source_pins: Any,
    *,
    as_of: str,
) -> dict[str, Any]:
    """Classify source rows and exact trusted verdicts; duplicate rows count once.

    `rows` must be the task rows produced by the caller's current projection.
    `registry` is passed to the candidate's pinned acceptance-index gate; caller
    built indexes are never accepted as proof.
    """
    at = _instant(as_of)
    if at is None:
        raise ValueError("as_of must be a timezone-aware timestamp")
    if not isinstance(rows, list):
        raise ValueError("rows must be a list")

    verified = build_verified_acceptance_index(registry, trusted_source_pins)
    index_rows = [row for row in verified.get("index", []) if isinstance(row, Mapping)]
    raw_rows = _raw_registrations(registry)
    outcome_counts: Counter[str] = Counter()
    freshness_counts: Counter[str] = Counter()
    source_states: Counter[str] = Counter()
    seen: set[tuple[Any, ...]] = set()
    duplicate_task_rows = 0
    duplicate_verdicts = 0
    identity_conflicts = 0
    self_verification_rejected = 0
    rejected_receipts = len(verified.get("rejected", []))

    for row in rows:
        if not isinstance(row, Mapping):
            outcome_counts["missing_evidence"] += 1
            freshness_counts["missing"] += 1
            continue
        key = _identity(row)
        if key is not None and key in seen:
            duplicate_task_rows += 1
            continue
        if key is not None:
            seen.add(key)

        state = row.get("state")
        if not isinstance(state, str):
            state = "unknown"
        source_states[state] += 1
        freshness_counts[freshness(row, at)] += 1
        matches = [item for item in index_rows
                   if tuple(item.get(field) for field in _IDENTITY) == key] if key else []
        raw_exact = [item for item in raw_rows if key and _registration_identity(item) == key]
        if len(matches) > 1:
            duplicate_verdicts += 1
            outcome_counts[_source_outcome(state)] += 1
            continue
        if len(matches) == 1:
            registration = matches[0]
            verified_at = _instant(registration.get("verified_at"))
            observed = _instant(row.get("observed_at", row.get("observed")))
            if verified_at is None or observed is None or not observed <= verified_at <= at:
                outcome_counts[_source_outcome(state)] += 1
                rejected_receipts += 1
                continue
            result = registration.get("result")
            verdict = ({"PASS": "accepted", "NOT_MET": "refuted", "FAIL": "failed"}.get(result)
                       if isinstance(result, str) else None)
            outcome_counts[verdict or _source_outcome(state)] += 1
            continue

        if key:
            identity_conflicts += sum(
                1 for item in raw_rows
                if item.get("repo") == key[0] and item.get("code") == key[1]
                and _registration_identity(item) is not None
                and _registration_identity(item) != key
            )
            for item in raw_exact:
                verifier = item.get("verifier")
                if isinstance(verifier, str) and verifier.strip().casefold() in _peers(item):
                    self_verification_rejected += 1
        outcome_counts[_source_outcome(state)] += 1

    return {
        "rows": sum(outcome_counts.values()),
        "outcomes": {name: outcome_counts[name] for name in (
            "accepted", "pending_verification", "missing_evidence", "refuted", "failed", "other"
        )},
        "freshness": {name: freshness_counts[name] for name in _FRESHNESS},
        "source_states": dict(sorted(source_states.items())),
        "receipts": {
            "trusted_index_rows": len(index_rows),
            "rejected": rejected_receipts,
            "identity_conflicts": identity_conflicts,
            "self_verification_rejected": self_verification_rejected,
            "duplicate_verdicts": duplicate_verdicts,
            "duplicate_task_rows": duplicate_task_rows,
        },
    }
