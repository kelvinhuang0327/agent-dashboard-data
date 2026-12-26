"""Project validated private inbox events into the dashboard public event shape."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

from .desk_model_proofs import reviewed_model_for_event
from .desk_report_inbox import read_inbox
from .task_events import validate_event


def _digest(event: dict[str, Any]) -> str:
    raw = json.dumps(event, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def _safe_event(row: dict[str, Any]) -> dict[str, Any]:
    """Drop private prose while retaining the hash of the source event."""
    state = row["state"]
    marker = {"FAILED": "failed-", "NOT_RUN": "not_run-"}.get(state, "")
    if state in {"FAILED", "NOT_RUN"}:
        state = "UNKNOWN"
    source_hash = _digest(row)
    return {
        "event_id": "inbox-" + marker + source_hash[:32],
        "task_id": row["task_id"],
        "attempt": row["attempt"],
        "repo": row["repo"],
        "source_provider": row["source_provider"],
        "source_ref": "sha256:" + source_hash,
        "actor": row["actor"],
        "executor": row["executor"],
        "coordinator": None,
        "model": None,
        "observed_at": row["observed_at"],
        "published_at": row["published_at"],
        "state": state,
        "summary": {"FAILED": f"來源明示執行失敗 · {row['task_id']}，詳情保留於本機。",
                    "NOT_RUN": f"來源明示未執行 · {row['task_id']}，詳情保留於本機。"}.get(
                        row["state"], f"{row['source_provider'].title()} 回報 · {row['task_id']} · 第 {row['attempt']} 次。詳情保留於本機。"),
        "blocker": (
            "本機回報已記錄阻塞原因。" if state == "BLOCKED" else None
        ),
        "next_step": (
            "請查看本機回報的解除條件。" if state == "BLOCKED" else None
        ),
        "evidence": [],
        "not_run": ["來源明示未執行"] if row["state"] == "NOT_RUN" else [],
        "verification": None,
        "revision": row["revision"],
        "scope": row["scope"],
    }


def inbox_events(private_dir: Path, allowed_repos: set[str], *,
                 model_pins=None, proofs=None, warnings: list[str] | None = None,
                 skipped_repos: Counter[str] | None = None) -> list[dict[str, Any]]:
    """Read fixed ``task-reports.jsonl`` and return contract-validated events.

    Missing inbox means no events. All accepted fields are revalidated against
    the candidate's unchanged ``validate_event``; private prose never enters
    the projected public event.
    """
    private_dir = Path(private_dir)
    if private_dir.is_symlink() or not private_dir.is_dir():
        if not private_dir.exists():
            return []
        raise ValueError("private_dir must be a regular directory")
    path = private_dir / "task-reports.jsonl"
    if path.is_symlink():
        raise ValueError("inbox symlink is not allowed")
    rows = read_inbox(path)
    registry = None
    if model_pins and proofs is not None:
        from .desk_rounds import read
        from .validate import _unique
        registry = json.loads(read(private_dir / "reviewed-models.json")[0], object_pairs_hook=_unique)
    output = []
    seen: set[str] = set()
    skipped: Counter[str] = Counter()
    for row in rows:
        if row["repo"] not in allowed_repos:
            skipped[row["repo"]] += 1
            continue
        event = _safe_event(row)
        validate_event(event)
        if event["event_id"] in seen:
            raise ValueError("duplicate projected inbox event")
        seen.add(event["event_id"])
        if registry and proofs is not None:
            proof = reviewed_model_for_event(row, registry, model_pins)
            if proof:
                # The public observation points to the digest of the exact, already-bound private row.
                public = {k: v for k, v in proof.items() if k != "scope"}
                proofs[_digest(event)] = dict(public, source_ref=event["source_ref"])
        output.append(event)
    if warnings is not None:
        for repo, count in sorted(skipped.items()):
            warnings.append(f"{count} 筆回報未顯示：{repo} 不在 repo 清單")
    if skipped_repos is not None:
        skipped_repos.update(skipped)
    return output
