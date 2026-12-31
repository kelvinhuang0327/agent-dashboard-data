"""DASH14-P3 exact task-to-ruling link preview.

A syntactically valid link is only a preview until an independently authorized
index supplies a matching, content-pinned evidence summary.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any

_SHA_REF = re.compile(r"sha256:[0-9a-f]{64}\Z")
_REVISION = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")


def task_revision(value: Any) -> str | None:
    return value if isinstance(value, str) and _REVISION.fullmatch(value) else None


def _attempt(value: Any) -> int | None:
    if type(value) is int and value > 0:
        return value
    return None


def _clean_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def _task_key(row: Any) -> tuple[str, str, int] | None:
    if not isinstance(row, Mapping) or row.get("kind", "task") != "task":
        return None
    repo, code, attempt = row.get("repo"), row.get("code"), _attempt(row.get("attempt"))
    if not _clean_text(repo) or not _clean_text(code) or attempt is None:
        return None
    return repo, code, attempt


def _summary_pin(summary: Any) -> str | None:
    if not isinstance(summary, Mapping):
        return None
    try:
        encoded = json.dumps(summary, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError):
        return None
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _evidence_index(rows: Any) -> tuple[dict[str, list[tuple[Mapping[str, Any], bool]]], int]:
    indexed: dict[str, list[tuple[Mapping[str, Any], bool]]] = {}
    invalid = 0
    if not isinstance(rows, list):
        return indexed, 0 if rows is None else 1
    for row in rows:
        if not isinstance(row, Mapping):
            invalid += 1
            continue
        ref, summary = row.get("evidence_ref"), row.get("summary")
        if (not isinstance(ref, str) or not _SHA_REF.fullmatch(ref)
                or not isinstance(summary, Mapping)):
            invalid += 1
            continue
        digest = _summary_pin(summary)
        indexed.setdefault(ref, []).append((summary, digest == ref))
    return indexed, invalid


def _summary_matches(summary: Mapping[str, Any], key: tuple[str, str, int],
                     revision: str, decision_id: str, version: str) -> bool:
    return (
        summary.get("repo") == key[0]
        and summary.get("code") == key[1]
        and _attempt(summary.get("attempt")) == key[2]
        and summary.get("revision") == revision
        and summary.get("decision_id") == decision_id
        and summary.get("ruling_version") == version
    )


def build_preview(task_rows: list[Any], decisions: list[Any], links: list[Any], *,
                  evidence_index: list[Any] | None = None) -> dict[str, Any]:
    """Join explicit links only after verifying their indexed evidence summary.

    ``evidence_index`` must be built by the caller from an independently
    authorized source. Each row is ``{"evidence_ref": "sha256:<hex>",
    "summary": {repo, code, attempt, revision, decision_id, ruling_version, ...}}``;
    the pin is SHA-256 over canonical UTF-8 JSON of ``summary``. Missing evidence
    remains ``unverified`` and never becomes a navigable association.
    """
    task_index: dict[tuple[str, str, int], list[str | None]] = {}
    for row in task_rows:
        key = _task_key(row)
        if key is not None:
            task_index.setdefault(key, []).append(task_revision(row.get("revision")))

    decision_index: dict[str, list[Mapping[str, Any]]] = {}
    for row in decisions:
        if isinstance(row, Mapping) and _clean_text(row.get("id")):
            decision_index.setdefault(row["id"], []).append(row)

    evidence_by_ref, invalid_evidence = _evidence_index(evidence_index)
    grouped: dict[tuple[str, str, int], list[dict[str, Any]]] = {}
    invalid_links: list[dict[str, str]] = []
    for position, link in enumerate(links):
        key = _task_key(link)
        decision_id = link.get("decision_id") if isinstance(link, Mapping) else None
        version = link.get("ruling_version") if isinstance(link, Mapping) else None
        evidence_ref = link.get("evidence_ref") if isinstance(link, Mapping) else None
        if key is None:
            invalid_links.append({
                "index": str(position),
                "reason": "task_repo_code_positive_attempt_required",
            })
            continue
        if not _clean_text(decision_id):
            invalid_links.append({"index": str(position), "reason": "decision_id_required"})
            continue
        if not _clean_text(version):
            invalid_links.append({"index": str(position), "reason": "ruling_version_required"})
            continue
        if not isinstance(evidence_ref, str) or not _SHA_REF.fullmatch(evidence_ref):
            invalid_links.append({"index": str(position), "reason": "pinned_evidence_required"})
            continue
        grouped.setdefault(key, []).append({
            "repo": key[0], "code": key[1], "attempt": key[2],
            "revision": task_revision(link.get("revision")),
            "decision_id": decision_id, "ruling_version": version,
            "evidence_ref": evidence_ref,
        })

    associations: list[dict[str, Any]] = []
    for key, candidates in sorted(grouped.items()):
        for candidate in candidates:
            ref_rows = evidence_by_ref.get(candidate["evidence_ref"], [])
            state, reason = "linked", None
            evidence_digest = candidate["evidence_ref"][7:]
            revisions = task_index.get(key, [])
            if len(revisions) != 1:
                state, reason = "ambiguous", "task_identity_missing_or_ambiguous"
            elif len(candidates) != 1:
                state, reason = "ambiguous", "multiple_decisions_for_task"
            elif not candidate["revision"] or not revisions[0]:
                state, reason = "unverified", "task_revision_required"
            elif candidate["revision"] != revisions[0]:
                state, reason = "stale", "task_revision_mismatch"
            elif len(ref_rows) > 1:
                state, reason = "ambiguous", "evidence_reference_duplicated"
            elif not ref_rows:
                state, reason = "unverified", "independent_evidence_missing"
            elif not ref_rows[0][1]:
                state, reason = "unverified", "evidence_summary_pin_mismatch"
            elif not _summary_matches(ref_rows[0][0], key, candidate["revision"], candidate["decision_id"],
                                      candidate["ruling_version"]):
                state, reason = "unverified", "evidence_identity_mismatch"
            else:
                decisions_for_id = decision_index.get(candidate["decision_id"], [])
                decision = decisions_for_id[0] if len(decisions_for_id) == 1 else None
                if decision is None:
                    state, reason = "unmatched", "decision_missing_or_ambiguous"
                elif decision.get("version") != candidate["ruling_version"]:
                    state, reason = "stale", "ruling_version_mismatch"
            item: dict[str, Any] = {**candidate, "state": state, "reason": reason}
            if state == "linked":
                item.update({"evidence_verified": True, "evidence_summary_sha256": evidence_digest,
                             "decision_status": decision.get("status")})
            associations.append(item)

    counts = {
        "tasks": sum(map(len, task_index.values())),
        "decisions": len(decisions),
        "explicit_links": len(links),
        "linked": sum(row["state"] == "linked" for row in associations),
        "ambiguous": sum(row["state"] == "ambiguous" for row in associations),
        "stale": sum(row["state"] == "stale" for row in associations),
        "unmatched": sum(row["state"] == "unmatched" for row in associations),
        "unverified": sum(row["state"] == "unverified" for row in associations),
        "invalid_links": len(invalid_links),
        "invalid_evidence_index_rows": invalid_evidence,
    }
    return {"mode": "explicit_links_only", "counts": counts,
            "associations": associations, "invalid_links": invalid_links}
