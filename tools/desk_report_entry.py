"""Module and CLI boundary for reviewed, structured four-slot reports.

This accepts one report object already assembled by an authorized local caller.
It never reads platform conversations, credentials, or source transcripts.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    from .desk_atomic_export import SLOTS, write_export
except ImportError:  # also supports direct loading of this standalone module
    from desk_atomic_export import SLOTS, write_export

PROVIDERS = {
    "codex": "codex",
    "claude1": "claude",
    "claude2": "claude",
    "gemini": "gemini",
}
ENVELOPE_KEYS = {"slot", "source_provider", "repo_owner", "export_dir", "fields"}
FIELD_KEYS = {
    "repo",
    "task_id",
    "attempt",
    "revision",
    "scope",
    "observed_at",
    "source_ref",
    "status",
    "summary",
    "actor",
    "executor",
    "blocker",
    "next_step",
    "evidence",
    "not_run",
}
IDENTITY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")
REPO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
REVISION = re.compile(r"^(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$")
TIME = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])$"
)
PIN = re.compile(r"^sha256:[0-9a-fA-F]{64}$")
PRIVATE = re.compile(
    r"(?:~?/(?:Users|home|private|tmp|var|Volumes|Library)/|[A-Za-z]:\\|file://|"
    r"https?://|[\w.+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|"
    r"\b(?:gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,}|sk-[A-Za-z0-9_-]{16,}|"
    r"AIza[0-9A-Za-z_-]{20,}|Bearer\s+[A-Za-z0-9._-]{10,})\b|"
    r"\b(?:password|passwd|token|secret|api[_-]?key)\s*[=:]\s*\S+)",
    re.IGNORECASE,
)
STATUS = {"IN_PROGRESS", "BLOCKED", "REPORTED", "NOT_RUN", "FAILED"}


def _clean_text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 280:
        raise ValueError(f"invalid {name}")
    cleaned = " ".join(value.split())
    if PRIVATE.search(cleaned):
        raise ValueError("private text refused")
    return cleaned


def _timestamp(value: Any) -> str:
    if not isinstance(value, str) or not TIME.fullmatch(value):
        raise ValueError("observation time with timezone required")
    try:
        parsed = datetime.fromisoformat(
            value[:-1] + "+00:00" if value.endswith("Z") else value
        )
    except ValueError as exc:
        raise ValueError("invalid observation time") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("observation time with timezone required")
    if parsed > datetime.now(parsed.tzinfo):
        raise ValueError("observation time cannot be in the future")
    return value


def _optional_identity(value: Any, label: str) -> str | None:
    if value is None:
        return None
    if (
        not isinstance(value, str)
        or not IDENTITY.fullmatch(value)
        or value.lower() in {"unknown", "none", "null"}
    ):
        raise ValueError(f"invalid {label}")
    return value


def _raw(request: dict[str, Any]) -> tuple[str, dict[str, Any], str, str]:
    if set(request) != ENVELOPE_KEYS:
        raise ValueError("invalid report envelope")
    slot = request.get("slot")
    if slot not in SLOTS:
        raise ValueError("unknown slot")
    provider = request.get("source_provider")
    if provider != PROVIDERS[slot]:
        raise ValueError("source does not match slot")
    owner = request.get("repo_owner")
    if not isinstance(owner, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,39}", owner):
        raise ValueError("invalid Repo owner")
    destination = request.get("export_dir")
    if not isinstance(destination, str) or not Path(destination).is_absolute():
        raise ValueError("explicit private destination required")
    fields = request.get("fields")
    if not isinstance(fields, dict) or set(fields) - FIELD_KEYS:
        raise ValueError("unsupported source fields")
    required = (
        "repo",
        "task_id",
        "attempt",
        "revision",
        "scope",
        "observed_at",
        "source_ref",
        "status",
        "summary",
    )
    if any(name not in fields for name in required):
        raise ValueError("required source field missing")
    if not isinstance(fields["repo"], str) or not REPO.fullmatch(fields["repo"]):
        raise ValueError("invalid Repo")
    if not isinstance(fields["task_id"], str) or not IDENTITY.fullmatch(
        fields["task_id"]
    ):
        raise ValueError("invalid task id")
    if type(fields["attempt"]) is not int or fields["attempt"] < 1:
        raise ValueError("invalid attempt")
    if not isinstance(fields["revision"], str) or not REVISION.fullmatch(
        fields["revision"]
    ):
        raise ValueError("invalid revision")
    scope = _clean_text(fields["scope"], "scope")
    if not IDENTITY.fullmatch(scope):
        raise ValueError("invalid scope")
    observed = _timestamp(fields["observed_at"])
    if not isinstance(fields["source_ref"], str) or not PIN.fullmatch(
        fields["source_ref"]
    ):
        raise ValueError("invalid source pin")
    status = fields["status"]
    if not isinstance(status, str) or status.upper().replace(" ", "_") not in STATUS:
        raise ValueError("unsupported status")
    status = status.upper().replace(" ", "_")
    summary = _clean_text(fields["summary"], "summary")
    blocker = (
        _clean_text(fields["blocker"], "blocker")
        if fields.get("blocker") is not None
        else None
    )
    next_step = (
        _clean_text(fields["next_step"], "next step")
        if fields.get("next_step") is not None
        else None
    )
    if status == "BLOCKED" and (not blocker or not next_step):
        raise ValueError("blocked status needs blocker and next step")
    if status != "BLOCKED" and blocker:
        raise ValueError("blocker is only valid for blocked status")
    actor = _optional_identity(fields.get("actor"), "actor")
    executor = _optional_identity(fields.get("executor"), "executor")
    if slot in {"claude1", "claude2"}:
        alias = "Claude1" if slot == "claude1" else "Claude2"
        other = "Claude2" if slot == "claude1" else "Claude1"
        if alias not in (actor, executor) or other in (actor, executor):
            raise ValueError("Claude slot needs its exact alias in actor or executor")
    evidence = fields.get("evidence", [])
    not_run = fields.get("not_run", [])
    if (
        not isinstance(evidence, list)
        or len(evidence) > 20
        or any(
            not isinstance(value, str) or not PIN.fullmatch(value) for value in evidence
        )
    ):
        raise ValueError("evidence must use public SHA-256 pins")
    if not isinstance(not_run, list) or len(not_run) > 30:
        raise ValueError("invalid NOT RUN list")
    not_run = [_clean_text(value, "NOT RUN reason") for value in not_run]
    if status == "NOT_RUN" and not not_run:
        raise ValueError("NOT RUN requires a reason")

    common: dict[str, Any] = {
        "repo": fields["repo"],
        "task_id": fields["task_id"],
        "attempt": fields["attempt"],
        "revision": fields["revision"].lower(),
        "scope": scope,
        "observed_at": observed,
        "source_ref": fields["source_ref"].lower(),
        "summary": summary,
        "actor": actor,
        "executor": executor,
        "evidence": list(evidence),
        "not_run": not_run,
        "source_provider": provider,
    }
    if status == "BLOCKED":
        common.update(blocker=blocker, next_step=next_step)
    elif next_step:
        common["next_step"] = next_step
    if slot == "codex":
        normalized = {
            "IN_PROGRESS": "IN_PROGRESS",
            "BLOCKED": "BLOCKED",
            "REPORTED": "REPORTED",
            "NOT_RUN": "NOT RUN",
            "FAILED": "FAILED",
        }[status]
        raw = dict(common, status_text=f"STATUS: {normalized}")
        if status == "BLOCKED":
            raw.update(blocker=blocker, next_step=next_step)
    elif slot == "gemini":
        normalized = {
            "IN_PROGRESS": "in_progress",
            "BLOCKED": "blocked",
            "REPORTED": "pending_acceptance",
            "NOT_RUN": "NOT_RUN",
            "FAILED": "FAILED",
        }[status]
        raw = dict(common, state=normalized)
        if status == "BLOCKED":
            raw.update(blocker=blocker, next_step=next_step)
    else:
        alias = "Claude1" if slot == "claude1" else "Claude2"
        header = [
            "---",
            "format: claude-task-report/v1",
            f"task_id: {fields['task_id']}",
            f"attempt: {fields['attempt']}",
            f"repo: {owner}/{fields['repo']}",
        ]
        if actor:
            header.append(f"actor: {actor}")
        if executor:
            header.append(f"executor: {executor}")
        claude_status = {"REPORTED": "PASS"}.get(status, status.replace("_", " "))
        header.extend(
            (
                f"observed_at: {observed}",
                "---",
                f"STATUS: {claude_status}",
                f"SUMMARY: {summary}",
                f"SOURCE + PIN: {fields['source_ref']}",
            )
        )
        if status == "BLOCKED":
            header.extend((f"BLOCKER: {blocker}", f"NEXT: {next_step}"))
        if next_step and status != "BLOCKED":
            header.append(f"NEXT: {next_step}")
        if status == "NOT_RUN":
            header.extend(f"NOT RUN: {reason}" for reason in not_run)
        raw = {
            "repo": fields["repo"],
            "repo_owner": owner,
            "revision": fields["revision"].lower(),
            "scope": scope,
            "source_provider": "claude",
            "report": "\n".join(header) + "\n",
        }
        if alias not in (actor, executor):
            raise ValueError("Claude slot needs its exact alias in actor or executor")
    return slot, raw, owner, destination


def submit(
    request: dict[str, Any], *, candidate_root: str | Path | None = None
) -> dict[str, str]:
    """Validate and export one structured report; never returns private paths."""
    if not isinstance(request, dict):
        return {"result": "rejected", "reason": "JSON object required"}
    try:
        slot, raw, owner, destination = _raw(request)
        result, _path = write_export(
            slot,
            raw,
            owner=owner,
            export_dir=destination,
            candidate_root=candidate_root,
        )
        return {"result": result}
    except (ValueError, OSError, TypeError, KeyError) as exc:
        reason = str(exc)
        allowed = {
            "unknown slot",
            "source does not match slot",
            "private text refused",
            "observation time with timezone required",
            "required source field missing",
            "unsupported source fields",
            "blocked status needs blocker and next step",
            "NOT RUN requires a reason",
            "Claude slot needs its exact alias in actor or executor",
            "synthetic or malformed exports are refused",
            "wrong export source",
            "candidate converter rejected the export",
            "task identity, scope, revision and observation are required",
            "task identity, scope, revision and observation must be explicit",
            "existing export conflicts with this task identity",
        }
        return {
            "result": "rejected",
            "reason": reason if reason in allowed else "source validation failed",
        }


def main() -> int:
    raw = sys.stdin.buffer.read(8193)
    if len(raw) > 8192:
        print(json.dumps({"result": "rejected", "reason": "input too large"}))
        return 2
    try:
        request = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        print(json.dumps({"result": "rejected", "reason": "invalid JSON"}))
        return 2
    result = submit(request)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["result"] in {"created", "duplicate"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
