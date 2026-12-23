"""Compare pinned task roster editions without promoting historical rows to active status."""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


def _edition(name: str, sha256: str, rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    if not isinstance(name, str) or not name.strip():
        raise ValueError("edition name is required")
    if not isinstance(sha256, str) or not _SHA256.fullmatch(sha256):
        raise ValueError("edition SHA-256 is invalid")
    tasks: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, Mapping):
            raise ValueError("edition row is invalid")
        if row.get("kind", "task") != "task":
            continue
        repo, code = row.get("repo"), row.get("code")
        if not isinstance(repo, str) or not repo or not isinstance(code, str) or not code:
            raise ValueError("task identity is incomplete")
        key = repo, code
        if key in tasks:
            raise ValueError("task identity is duplicated")
        tasks[key] = dict(row)
    return {"name": name, "sha256": sha256, "tasks": tasks}


def compare_editions(
    baseline_name: str,
    baseline_sha256: str,
    baseline_rows: Sequence[Mapping[str, Any]],
    candidate_name: str,
    candidate_sha256: str,
    candidate_rows: Sequence[Mapping[str, Any]],
    *,
    candidate_fresh: bool = False,
) -> dict[str, Any]:
    """Return an edition diff. Historical membership does not imply current validity."""
    baseline = _edition(baseline_name, baseline_sha256, baseline_rows)
    candidate = _edition(candidate_name, candidate_sha256, candidate_rows)
    before, after = baseline["tasks"], candidate["tasks"]
    added, removed = after.keys() - before.keys(), before.keys() - after.keys()
    changed = [key for key in before.keys() & after.keys()
               if before[key].get("state") != after[key].get("state")]
    extras = []
    for repo, code in sorted(added):
        row = after[(repo, code)]
        extras.append({
            "repo": repo,
            "code": code,
            "historical_state": row.get("state", "unknown"),
            "current_validity": "unknown",
            "requires_current_evidence": True,
        })
    return {
        "read_only": True,
        "baseline": {"name": baseline_name, "sha256": baseline_sha256,
                     "task_count": len(before)},
        "candidate": {
            "name": candidate_name,
            "sha256": candidate_sha256,
            "task_count": len(after),
            "freshness": "source_verified" if candidate_fresh else "historical_or_unverified",
        },
        "diff": {"added": len(added), "removed": len(removed), "state_changed": len(changed),
                 "added_rows": extras,
                 "removed_ids": [{"repo": repo, "code": code} for repo, code in sorted(removed)],
                 "changed_ids": [{"repo": repo, "code": code} for repo, code in sorted(changed)]},
        "warning": (
            None if candidate_fresh
            else "來源版本未驗證為目前有效資料。版本差異不能更新目前任務狀態。"
        ),
    }
