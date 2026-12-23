"""Validate and append local, structured task reports for dashboard import.

This module has no platform client. Callers supply one report already returned
by an authorized local source. The inbox is private local JSONL and every row
is revalidated when read.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROVIDERS = {"claude", "codex", "gemini", "dot", "muse"}
ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
REPO_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}\Z")
LABEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}\Z")
SHA_RE = re.compile(r"(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})\Z")
UNSAFE_TEXT_RE = re.compile(
    r"(?:/Users/|/home/|/private/|file:|https?://|[\w.+-]+@[\w.-]+|"
    r"\b(?:token|password|secret|api[_-]?key|authorization)\s*[:=]|"
    r"\b(?:gh[pousr]_|github_pat_|sk-|AKIA|AIza|xox[baprs]-))",
    re.I,
)
STATES = {
    "RUNNING": "IN_PROGRESS", "IN_PROGRESS": "IN_PROGRESS",
    "BLOCKED": "BLOCKED", "REPORTED": "REPORTED", "PASS": "REPORTED",
    "COMPLETED": "REPORTED", "ACCEPTED": "REPORTED", "FAILED": "FAILED",
    "NOT_RUN": "NOT_RUN", "UNKNOWN": "UNKNOWN",
}
FIELDS = {
    "event_id", "repo", "task_id", "attempt", "revision", "scope",
    "source_provider", "actor", "executor", "model", "model_ref",
    "observed_at", "published_at", "source_ref", "state", "summary",
    "blocker", "next_step", "verification", "evidence", "not_run",
}


def _timestamp(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:[.][0-9]+)?(?:Z|[+-][0-9]{2}:[0-9]{2})", value):
        raise ValueError("timestamp must be an ISO-8601 string with timezone")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError as exc:
        raise ValueError("invalid ISO-8601 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("timestamp timezone is required")
    return value


def _label(value: Any, name: str, *, required: bool = False) -> str | None:
    if value is None and not required:
        return None
    if not isinstance(value, str) or not LABEL_RE.fullmatch(value.strip()):
        raise ValueError(f"invalid {name}")
    result = value.strip()
    if result.lower() in {"unknown", "none", "null"}:
        return None
    return result


def _safe_text(value: Any, name: str, *, required: bool = False) -> str | None:
    if value is None and not required:
        return None
    if not isinstance(value, str):
        raise ValueError(f"invalid {name}")
    value = " ".join(value.split())
    if not value or len(value) > 280 or UNSAFE_TEXT_RE.search(value):
        raise ValueError(f"unsafe or invalid {name}")
    return value


def _event_id(event: dict[str, Any]) -> str:
    identity = {key: event[key] for key in (
        "repo", "task_id", "attempt", "revision", "scope", "source_provider",
        "source_ref", "observed_at", "state", "summary", "blocker", "next_step",
        "actor", "executor", "model", "model_ref", "evidence", "not_run",
    )}
    raw = json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return "report-" + hashlib.sha256(raw).hexdigest()


def normalize_report(report: dict[str, Any], published_at: str) -> dict[str, Any]:
    """Return a safe dashboard event. Metadata is accepted only when explicit."""
    if not isinstance(report, dict):
        raise ValueError("report must be an object")
    repo, task_id, attempt = report.get("repo"), report.get("task_id"), report.get("attempt")
    revision, scope = report.get("revision"), report.get("scope")
    provider = report.get("source_provider")
    source_ref = report.get("source_ref")
    if not isinstance(repo, str) or not REPO_RE.fullmatch(repo):
        raise ValueError("repo is required")
    if not isinstance(task_id, str) or not ID_RE.fullmatch(task_id):
        raise ValueError("task_id is required")
    if type(attempt) is not int or attempt < 1:
        raise ValueError("attempt must be a positive integer")
    if not isinstance(revision, str) or not SHA_RE.fullmatch(revision):
        raise ValueError("revision must be a commit or content SHA")
    if not isinstance(scope, str) or not ID_RE.fullmatch(scope):
        raise ValueError("scope is required")
    if report.get("synthetic") or report.get("is_synthetic"):
        raise ValueError("synthetic reports need an isolated trial")
    if not isinstance(provider, str) or provider not in PROVIDERS:
        raise ValueError("source_provider is required")
    if not isinstance(source_ref, str) or not ID_RE.fullmatch(source_ref):
        raise ValueError("safe source_ref is required")
    state_raw = report.get("state")
    if not isinstance(state_raw, str) or state_raw.upper() not in STATES:
        raise ValueError("unsupported state")
    state = STATES[state_raw.upper()]
    observed = _timestamp(report.get("observed_at"))
    published = _timestamp(published_at)
    observed_dt = datetime.fromisoformat(
        observed[:-1] + "+00:00" if observed.endswith("Z") else observed
    )
    published_dt = datetime.fromisoformat(
        published[:-1] + "+00:00" if published.endswith("Z") else published
    )
    if observed_dt > published_dt:
        raise ValueError("observed_at cannot be after published_at")
    summary = _safe_text(report.get("summary"), "summary", required=True)
    blocker = _safe_text(report.get("blocker"), "blocker")
    next_step = _safe_text(report.get("next_step"), "next_step")
    if state == "BLOCKED" and (not blocker or not next_step):
        raise ValueError("blocked report needs blocker and next_step")

    actor = _label(report.get("actor"), "actor")
    executor = _label(report.get("executor"), "executor")
    # Model claims are not accepted without a separate, trusted proof register.
    # No model proof is read from this report or inferred from the provider.
    evidence = report.get("evidence", [])
    not_run = report.get("not_run", [])
    if not isinstance(evidence, list) or len(evidence) > 20:
        raise ValueError("evidence must be a short list")
    if not isinstance(not_run, list) or len(not_run) > 30:
        raise ValueError("not_run must be a short list")
    evidence_safe = [_safe_text(item, "evidence item", required=True) for item in evidence]
    not_run_safe = [_safe_text(item, "not_run item", required=True) for item in not_run]
    event = {
        "event_id": "", "repo": repo, "task_id": task_id, "attempt": attempt,
        "revision": revision.lower(), "scope": scope, "source_provider": provider,
        "actor": actor, "executor": executor, "model": None, "model_ref": None,
        "observed_at": observed, "published_at": published, "source_ref": source_ref,
        "state": state, "summary": summary, "blocker": blocker,
        "next_step": next_step, "verification": None,
        "evidence": evidence_safe, "not_run": not_run_safe,
    }
    event["event_id"] = _event_id(event)
    return event


def _validate_stored(event: Any) -> dict[str, Any]:
    if not isinstance(event, dict) or set(event) != FIELDS:
        raise ValueError("invalid inbox event shape")
    excluded = {"event_id", "published_at", "model", "model_ref", "verification"}
    source = {key: event[key] for key in FIELDS if key not in excluded}
    normalized = normalize_report(source, event["published_at"])
    if normalized != event:
        raise ValueError("inbox event changed or failed validation")
    return normalized


def read_inbox(path: Path) -> list[dict[str, Any]]:
    """Read and validate every JSONL row. Reject tampered or duplicate IDs."""
    path = Path(path)
    if path.is_symlink() or path.resolve() != path.absolute():
        raise ValueError("unsafe inbox path")
    if path.exists() and (path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077):
        raise ValueError("private inbox required")
    if not path.is_file():
        if not path.exists():
            return []
        raise ValueError("inbox must be a regular file")
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        try:
            event = _validate_stored(json.loads(line))
        except (json.JSONDecodeError, ValueError, TypeError) as exc:
            raise ValueError(f"invalid inbox line {line_number}: {exc}") from exc
        if event["event_id"] in seen:
            raise ValueError(f"duplicate inbox event id at line {line_number}")
        seen.add(event["event_id"])
        rows.append(event)
    return rows


def append_once(path: Path, event: dict[str, Any]) -> str:
    """Append once under an advisory lock. Return ``created`` or ``duplicate``."""
    path = Path(path)
    event = _validate_stored(event)
    if path.is_symlink() or path.resolve() != path.absolute():
        raise ValueError("inbox symlink is not allowed")
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        with os.fdopen(os.dup(descriptor), "r+", encoding="utf-8") as file:
            file.seek(0)
            current = read_inbox(path)
            for prior in current:
                if prior["event_id"] == event["event_id"]:
                    if {**prior, "published_at": event["published_at"]} != event:
                        raise ValueError("event_id collision with different contents")
                    return "duplicate"
            file.seek(0, os.SEEK_END)
            file.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
            file.flush()
            os.fsync(file.fileno())
        return "created"
    finally:
        os.close(descriptor)


def _cli() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    append = sub.add_parser("append", help="validate and append a local JSON report")
    append.add_argument("report", type=Path)
    append.add_argument("--inbox", type=Path, required=True)
    append.add_argument("--published-at", help="override import time (ISO-8601 with timezone)")
    read = sub.add_parser("read", help="validate and print local inbox events")
    read.add_argument("--inbox", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "append":
            report = json.loads(args.report.read_text(encoding="utf-8"))
            imported_at = args.published_at or datetime.now(timezone.utc).isoformat()
            event = normalize_report(report, imported_at)
            print(append_once(args.inbox, event))
        else:
            print(json.dumps(read_inbox(args.inbox), ensure_ascii=False, indent=2))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
