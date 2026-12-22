"""Portable, fail-closed model evidence binding for DASH11 P4.

The caller supplies a registry plus an independently configured source pin.
Self-reported event fields never create a registry entry.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any

_SHA_REF = re.compile(r"sha256:[0-9a-f]{64}\Z")
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}\Z")
_ENTRY_FIELDS = (
    "repo", "task_id", "attempt", "revision", "scope", "source_ref",
    "observed_at", "model", "model_ref", "verifier", "result", "evidence",
)


def _nonblank(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _canonical_entries_sha256(entries: Any) -> str | None:
    if not isinstance(entries, list) or any(not isinstance(row, dict) for row in entries):
        return None
    try:
        raw = json.dumps(entries, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError):
        return None
    return hashlib.sha256(raw).hexdigest()


def _trusted_entries(registry: Any, trusted_source_pins: Any) -> list[dict[str, Any]]:
    if not isinstance(registry, Mapping) or not isinstance(trusted_source_pins, Mapping):
        return []
    source_ref = registry.get("source_ref")
    source_sha256 = registry.get("sha256")
    entries = registry.get("entries")
    actual = _canonical_entries_sha256(entries)
    if (not isinstance(entries, list) or not _nonblank(source_ref) or not isinstance(source_sha256, str)
            or not re.fullmatch(r"[0-9a-f]{64}", source_sha256)
            or actual != source_sha256
            or trusted_source_pins.get(source_ref) != source_sha256):
        return []
    return entries


def _valid_entry(row: Mapping[str, Any]) -> bool:
    if set(row) != set(_ENTRY_FIELDS):
        return False
    if any(not _nonblank(row.get(key)) for key in
           ("repo", "task_id", "revision", "scope", "source_ref", "observed_at", "verifier")):
        return False
    if type(row.get("attempt")) is not int or row["attempt"] < 1:
        return False
    if not isinstance(row.get("model"), str) or not _MODEL.fullmatch(row["model"]):
        return False
    if not isinstance(row.get("model_ref"), str) or not _SHA_REF.fullmatch(row["model_ref"]):
        return False
    evidence = row.get("evidence")
    return (row.get("result") == "PASS" and isinstance(evidence, list) and bool(evidence)
            and all(isinstance(ref, str) and _SHA_REF.fullmatch(ref) for ref in evidence))


def reviewed_model_for_event(
    event: Mapping[str, Any], registry: Any, trusted_source_pins: Any,
) -> dict[str, Any] | None:
    """Return exactly one independently pinned proof bound to this observation."""
    if not isinstance(event, Mapping):
        return None
    identity = {key: event.get(key) for key in
                ("repo", "task_id", "attempt", "revision", "scope", "source_ref", "observed_at")}
    if (not all(_nonblank(identity[key]) for key in
                ("repo", "task_id", "revision", "scope", "source_ref", "observed_at"))
            or type(identity["attempt"]) is not int or identity["attempt"] < 1):
        return None
    entries = _trusted_entries(registry, trusted_source_pins)
    matches = [row for row in entries if isinstance(row, Mapping)
               and all(row.get(key) == value for key, value in identity.items())]
    if len(matches) != 1:
        return None
    proof = matches[0]
    if not _valid_entry(proof):
        return None
    peers = {value.casefold() for value in (event.get("actor"), event.get("executor"))
             if isinstance(value, str)}
    if proof["verifier"].casefold() in peers:
        return None
    # If the event supplies either field, require exact agreement; no source_ref fallback.
    if event.get("model") not in (None, proof["model"]):
        return None
    if event.get("model_ref") not in (None, proof["model_ref"]):
        return None
    return dict(proof)


def project_model_evidence(
    event: Mapping[str, Any], registry: Any, trusted_source_pins: Any,
) -> dict[str, Any]:
    """Attach proof fields from the trusted index, or remove all model claims."""
    output = dict(event)
    proof = reviewed_model_for_event(event, registry, trusted_source_pins)
    if proof is None:
        output["model"] = None
        output.pop("model_ref", None)
        output.pop("model_evidence", None)
        return output
    output["model"] = proof["model"]
    output["model_ref"] = proof["model_ref"]
    output["model_evidence"] = dict(proof)
    return output


def verified_model_fields(
    event: Mapping[str, Any], registry: Any = None, trusted_source_pins: Any = None,
) -> tuple[str | None, str | None]:
    """Projection-side guard; stored proof must still match the external register."""
    proof = event.get("model_evidence")
    trusted = reviewed_model_for_event(event, registry, trusted_source_pins)
    if not isinstance(proof, Mapping) or trusted is None or dict(proof) != trusted:
        return None, None
    if event.get("model") != trusted["model"] or event.get("model_ref") != trusted["model_ref"]:
        return None, None
    return trusted["model"], trusted["model_ref"]


def project_inbox_rows(events: Any, registry: Any, trusted_source_pins: Any) -> list[dict[str, Any]]:
    """Enrich normalized, already-read inbox rows immediately before projection."""
    if not isinstance(events, list):
        return []
    return [project_model_evidence(event, registry, trusted_source_pins)
            for event in events if isinstance(event, Mapping)]
