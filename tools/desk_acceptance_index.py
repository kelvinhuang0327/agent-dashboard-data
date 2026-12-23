"""Portable external-index gate and attempt-bound acceptance projection (DASH11 L4)."""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any

_FIELDS = ("repo", "code", "attempt", "revision", "scope", "result", "verifier",
           "role", "actor", "executor", "worker", "reporter", "evidence_ref", "verified_at")
_SHA = re.compile(r"^[0-9a-f]{64}$")
_EVIDENCE = re.compile(r"^.+:sha256:[0-9a-f]{64}$")


def registrations_sha256(registrations: Any) -> str | None:
    """Digest only trust-bearing registration fields in deterministic order."""
    if not isinstance(registrations, list) or any(not isinstance(row, dict) for row in registrations):
        return None
    rows = [{key: row[key] for key in _FIELDS if key in row} for row in registrations]
    try:
        raw = json.dumps(rows, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError):
        return None
    return hashlib.sha256(raw).hexdigest()


def _text(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()


def _zoned(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.isoformat()


def build_verified_acceptance_index(registry: Any, trusted_source_pins: Any) -> dict[str, Any]:
    """Return verified registrations only when registry hash matches an external pin."""
    empty = {"index": [], "rejected": [{"reason": "registry_missing_or_untrusted"}]}
    if not isinstance(registry, Mapping) or not isinstance(trusted_source_pins, Mapping):
        return empty
    source_ref = _text(registry.get("source_ref"))
    source_sha = registry.get("source_sha256")
    rows = registry.get("registrations")
    digest = registrations_sha256(rows)
    if (source_ref is None or not isinstance(source_sha, str) or not _SHA.fullmatch(source_sha)
            or digest != source_sha or trusted_source_pins.get(source_ref) != source_sha):
        return empty
    if not isinstance(rows, list):
        return empty

    conflicts: dict[tuple[Any, ...], set[str]] = {}
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        attempt = row.get("attempt")
        values = tuple(_text(row.get(k)) for k in ("repo", "code"))
        revision, scope = _text(row.get("revision")), _text(row.get("scope"))
        result = _text(row.get("result"))
        if (all(values) and type(attempt) is int and attempt > 0 and revision and scope and result):
            key = (*values, attempt, revision, scope)
            conflicts.setdefault(key, set()).add(result.upper())
    conflict_keys = {key for key, vals in conflicts.items()
                     if "PASS" in vals and any(value != "PASS" for value in vals)}

    index: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for pos, row in enumerate(rows):
        if not isinstance(row, Mapping):
            rejected.append({"position": pos, "reason": "registration_not_object"})
            continue
        repo, code = _text(row.get("repo")), _text(row.get("code"))
        revision, scope, verifier = (_text(row.get(k)) for k in ("revision", "scope", "verifier"))
        attempt = row.get("attempt")
        result = row.get("result")
        role = _text(row.get("role"))
        evidence_ref = _text(row.get("evidence_ref"))
        verified_at = _zoned(row.get("verified_at"))
        reasons: list[str] = []
        if not (repo and code and revision and scope and verifier):
            reasons.append("identity_or_verifier_missing")
        if type(attempt) is not int or attempt < 1:
            reasons.append("attempt_must_be_positive_integer")
        if result not in ("PASS", "FAIL", "NOT_MET"):
            reasons.append("unsupported_result")
        if role is None or role.casefold() != "independent":
            reasons.append("role_not_independent")
        peers = {peer.casefold() for peer in
                 (_text(row.get(key)) for key in ("actor", "executor", "worker", "reporter"))
                 if peer is not None}
        if verifier is not None and verifier.casefold() in peers:
            reasons.append("verifier_matches_worker")
        if evidence_ref is None or not _EVIDENCE.fullmatch(evidence_ref):
            reasons.append("evidence_pin_missing_or_invalid")
        if verified_at is None:
            reasons.append("verified_at_missing_or_unzoned")
        if reasons:
            rejected.append({"position": pos, "reason": ",".join(reasons)})
            continue
        key = (repo, code, attempt, revision, scope)
        if key in conflict_keys:
            rejected.append({"position": pos, "reason": "conflicting_verdicts"})
            continue
        index.append({"repo": repo, "code": code, "attempt": attempt,
                      "revision": revision, "scope": scope, "result": result,
                      "verifier": verifier, "evidence_ref": evidence_ref,
                      "verified_at": verified_at, "source_ref": source_ref,
                      "source_sha256": source_sha})
    return {"index": index, "rejected": rejected}


def acceptance_for(event: Mapping[str, Any], registry: Any,
                   trusted_source_pins: Any) -> dict[str, Any]:
    """Resolve through an externally pinned registry; never trust a caller-built index."""
    verified_index = build_verified_acceptance_index(registry, trusted_source_pins)["index"]
    identity = tuple(event.get(key) for key in ("repo", "code", "attempt", "revision", "scope"))
    repo, code, attempt, revision, scope = identity
    if not (isinstance(repo, str) and repo.strip() and isinstance(code, str) and code.strip()
            and type(attempt) is int and attempt > 0 and isinstance(revision, str) and revision.strip()
            and isinstance(scope, str) and scope.strip()):
        return {"state": "unverified", "reason": "incomplete_exact_binding", "registration": None}
    if not isinstance(verified_index, list) or not verified_index:
        return {"state": "unverified", "reason": "empty_verified_index", "registration": None}
    matches = [row for row in verified_index if isinstance(row, Mapping)
               and tuple(row.get(key) for key in ("repo", "code", "attempt", "revision", "scope")) == identity]
    if len(matches) != 1:
        return {"state": "unverified", "reason": "no_unique_exact_registration", "registration": None}
    row = matches[0]
    state = "accepted" if row.get("result") == "PASS" else "not_pass"
    return {"state": state, "reason": None, "registration": dict(row)}


def summarize_new_evidence(events: Any, registry: Any, trusted_source_pins: Any) -> dict[str, Any]:
    """Count only supplied delta events; baseline work is not re-run or inferred."""
    counts = {"accepted": 0, "not_pass": 0, "pending": 0, "missing_evidence": 0}
    if not isinstance(events, list):
        return {**counts, "total": 0}
    for event in events:
        if not isinstance(event, Mapping):
            counts["missing_evidence"] += 1
            continue
        result = acceptance_for(event, registry, trusted_source_pins)
        if result["state"] == "accepted":
            counts["accepted"] += 1
        elif result["state"] == "not_pass":
            counts["not_pass"] += 1
        elif result["reason"] == "incomplete_exact_binding":
            counts["missing_evidence"] += 1
        else:
            counts["pending"] += 1
    counts["total"] = len(events)
    return counts
