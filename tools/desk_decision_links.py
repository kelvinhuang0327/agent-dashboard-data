"""Join only explicit versioned references in a local preview."""
from typing import Any

from .task_decision_links_preview import task_revision


def _task_key(row: Any) -> tuple[str, str, int] | None:
    if not isinstance(row, dict) or row.get("kind", "task") != "task":
        return None
    repo, code = row.get("repo"), row.get("code")
    if not isinstance(repo, str) or not repo or not isinstance(code, str) or not code:
        return None
    attempt = row.get("attempt")
    if type(attempt) is not int or attempt < 1:
        return None
    return repo, code, attempt


def _decision_states(link: dict[str, Any], decision: dict[str, Any]) -> dict[str, Any]:
    status = decision.get("status")
    reply_state = link.get("reply_state")
    if reply_state is None:
        reply_state = decision.get("reply_state")
    recommendation = decision.get("recommendation")
    reason = decision.get("recommendation_reason")
    return {
        "decision_status": status,
        "awaiting_ruling": status in {"pending", "blocked", "pending_acceptance"},
        "suggestion": recommendation,
        "suggested_reason": reason,
        "replied": reply_state in {"replied", "answered"},
        "owner_confirmed": link.get("owner_confirmed") is True,
        "ruled": status in {"decided", "ruled"},
    }


def build_preview(task_rows: list[Any], decisions: list[Any], links: list[Any], *,
                  source_pins: dict[str, str] | None = None) -> dict[str, Any]:
    """Build a summary using only explicit task keys, decision ids and versions."""
    task_index: dict[tuple[str, str, int], list[str | None]] = {}
    for row in task_rows:
        key = _task_key(row)
        if key is not None:
            task_index.setdefault(key, []).append(task_revision(row.get("revision")))

    decision_index: dict[str, list[dict[str, Any]]] = {}
    for row in decisions:
        if isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"]:
            decision_index.setdefault(row["id"], []).append(row)

    by_task: dict[tuple[str, str, int], list[dict[str, Any]]] = {}
    invalid: list[dict[str, str]] = []
    for index, link in enumerate(links):
        if not isinstance(link, dict):
            invalid.append({"index": str(index), "reason": "link_not_object"})
            continue
        key = _task_key(link)
        decision_id = link.get("decision_id")
        version = link.get("ruling_version")
        if (key is None or not isinstance(decision_id, str) or not decision_id
                or not isinstance(version, str) or not version):
            invalid.append({
                "index": str(index),
                "reason": "explicit_task_decision_version_required",
            })
            continue
        by_task.setdefault(key, []).append(link)

    associations: list[dict[str, Any]] = []
    for key, task_links in sorted(by_task.items(), key=lambda item: item[0]):
        repo, code, attempt = key
        for link in task_links:
            decision_id = link["decision_id"]
            versions = decision_index.get(decision_id, [])
            state = "linked"
            reason = None
            decision = versions[0] if len(versions) == 1 else None
            revisions = task_index.get(key, [])
            revision = task_revision(link.get("revision"))
            if len(revisions) != 1:
                state, reason = "ambiguous", "task_identity_not_unique"
            elif len(task_links) != 1:
                state, reason = "ambiguous", "multiple_links_for_task"
            elif not revision or not revisions[0]:
                state, reason = "unmatched", "task_revision_required"
            elif revision != revisions[0]:
                state, reason = "stale", "task_revision_mismatch"
            elif decision is None:
                state, reason = "unmatched", "decision_id_missing_or_duplicated"
            elif decision.get("version") != link["ruling_version"]:
                state, reason = "stale", "ruling_version_mismatch"
            item: dict[str, Any] = {
                "repo": repo,
                "code": code,
                "attempt": attempt,
                "revision": revision,
                "decision_id": decision_id,
                "ruling_version": link["ruling_version"],
                "state": state,
                "reason": reason,
            }
            if state == "linked" and decision is not None:
                item.update(_decision_states(link, decision))
            associations.append(item)

    counts = {
        "linked": sum(item["state"] == "linked" for item in associations),
        "ambiguous": sum(item["state"] == "ambiguous" for item in associations),
        "stale": sum(item["state"] == "stale" for item in associations),
        "unmatched": sum(item["state"] == "unmatched" for item in associations),
        "awaiting_ruling": sum(item.get("awaiting_ruling") is True for item in associations),
        "suggested": sum(item.get("suggestion") is not None for item in associations),
        "replied": sum(item.get("replied") is True for item in associations),
        "owner_confirmed": sum(item.get("owner_confirmed") is True for item in associations),
        "ruled": sum(item.get("ruled") is True for item in associations),
    }
    return {
        "mode": "explicit_links_only",
        "source_pins": source_pins or {},
        "counts": {
            "tasks": sum(map(len, task_index.values())),
            "decisions": len(decisions),
            "explicit_links": len(links),
            **counts,
            "invalid_links": len(invalid),
        },
        "associations": associations,
        "invalid_links": invalid,
    }
