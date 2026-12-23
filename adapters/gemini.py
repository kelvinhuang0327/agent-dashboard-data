#!/usr/bin/env python3
"""Read-only Gemini task-status adapter and manual import entrypoint.

Converts Gemini manual inputs, snapshot exports, or /fable-method v2 reports
into the shared task-event contract without claiming live platform polling.
Public outputs never include raw conversations, full logs, secrets, or local paths.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any

SOURCE_PROVIDER = "gemini"
DEFAULT_TTL_SECONDS = 3600

VALID_STATES = frozenset({
    "in_progress",
    "blocked",
    "pending_acceptance",
    "accepted",
    "unknown",
})

_STATE_ALIASES = {
    "in_progress": "in_progress",
    "running": "in_progress",
    "working": "in_progress",
    "active": "in_progress",
    "blocked": "blocked",
    "pending_acceptance": "pending_acceptance",
    "reported": "pending_acceptance",
    "pass": "pending_acceptance",
    "delivered": "pending_acceptance",
    "accepted": "accepted",
    "approved": "accepted",
    "unknown": "unknown",
    "not_run": "unknown",
    "not run": "unknown",
    "offline": "unknown",
    "missing": "unknown",
    "stale": "unknown",
}

_LOCAL_PATH_RE = re.compile(
    r"(?:~?/Users/[^\s\"'`,;)]+|~?/home/[^\s\"'`,;)]+|[A-Za-z]:\\[^\s\"'`,;)]+|file://[^\s\"'`,;)]+|~/\.[^\s\"'`,;)]+)"
)
_PRIVATE_URL_RE = re.compile(
    r"https?://(?:localhost|127\.0\.0\.1|0\.0\.0\.0|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+)(?::\d+)?[^\s\"'`,;)]*"
)
_SECRET_RE = re.compile(
    r"\b(?:ghp_[A-Za-z0-9_]{10,}|github_pat_[A-Za-z0-9_]{10,}|sk-[A-Za-z0-9_-]{10,}|AIza[0-9A-Za-z_-]{20,})\b"
    r"|Bearer\s+[A-Za-z0-9._-]{10,}",
    re.IGNORECASE,
)
_TS_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])$"
)
_IDENTITY_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,79}$")
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
_REVISION_RE = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")
_SHA256_REF_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


def parse_timestamp(value: str | None) -> datetime | None:
    """Parse an ISO-8601 timestamp with explicit timezone; return None if invalid."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not _TS_RE.fullmatch(text):
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def sanitize_text(value: str | None) -> str | None:
    """Redact local paths, private URLs, and credential-like tokens from public text."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return ""
    text = _SECRET_RE.sub("[REDACTED_SECRET]", text)
    text = _PRIVATE_URL_RE.sub("[REDACTED_PRIVATE_URL]", text)
    text = _LOCAL_PATH_RE.sub("[REDACTED_LOCAL_PATH]", text)
    return text


def sanitize_list(items: list[Any] | None) -> list[str]:
    """Sanitize a list of strings, dropping empty entries after redaction."""
    if not items:
        return []
    cleaned: list[str] = []
    for item in items:
        if item is None:
            continue
        sanitized = sanitize_text(str(item))
        if sanitized:
            cleaned.append(sanitized)
    return cleaned


def _stable_event_id(
    task_id: str,
    attempt: int,
    observed_at: str | None,
    state: str,
    source_ref: str,
) -> str:
    payload = json.dumps(
        [SOURCE_PROVIDER, task_id, attempt, observed_at or "", state, source_ref],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
    return f"{SOURCE_PROVIDER}-{digest}"


def _normalize_state(raw_state: str | None) -> str:
    if not isinstance(raw_state, str):
        return "unknown"
    key = raw_state.strip().lower().replace("-", "_")
    return _STATE_ALIASES.get(key, "unknown")


def _normalize_identity(value: Any) -> str | None:
    """Keep an explicitly supplied public identity; never invent a fallback."""
    if not isinstance(value, str):
        return None
    identity = sanitize_text(value)
    if identity and _IDENTITY_RE.fullmatch(identity):
        return identity
    return None


def _verified_model_metadata(
    raw: dict[str, Any],
    *,
    task_id: str,
    attempt: int,
    repo: str,
    source_ref: str,
    observed_at: str | None,
    actor: str | None,
    executor: str | None,
) -> tuple[str | None, dict[str, Any] | None]:
    """Accept a model only with evidence bound to this exact report identity."""
    proof = raw.get("model_evidence")
    if not isinstance(proof, dict):
        return None, None

    model = sanitize_text(raw.get("model"))
    proof_model = sanitize_text(proof.get("model"))
    model_ref = proof.get("model_ref")
    revision = proof.get("revision")
    proof_observed = proof.get("observed_at")
    verifier = _normalize_identity(proof.get("verifier"))
    evidence = proof.get("evidence")
    if (
        not model
        or not _MODEL_RE.fullmatch(model)
        or proof_model != model
        or not isinstance(model_ref, str)
        or not _SHA256_REF_RE.fullmatch(model_ref)
        or not isinstance(revision, str)
        or not _REVISION_RE.fullmatch(revision)
        or not observed_at
        or proof_observed != observed_at
        or not verifier
        or verifier.lower() in {value.lower() for value in (actor, executor) if value}
        or str(proof.get("result", "")).upper() != "PASS"
        or proof.get("source_ref") != source_ref
        or proof.get("repo") != repo
        or proof.get("task_id") != task_id
        or isinstance(proof.get("attempt"), bool)
        or not isinstance(proof.get("attempt"), int)
        or proof.get("attempt") != attempt
        or not isinstance(evidence, list)
        or not evidence
        or any(not isinstance(item, str) or not _SHA256_REF_RE.fullmatch(item) for item in evidence)
    ):
        return None, None

    normalized_proof = {
        "model": model,
        "model_ref": model_ref,
        "source_ref": source_ref,
        "repo": repo,
        "task_id": task_id,
        "attempt": attempt,
        "revision": revision,
        "observed_at": observed_at,
        "verifier": verifier,
        "result": "PASS",
        "evidence": list(evidence),
    }
    return model, normalized_proof


def _has_valid_acceptance(
    verification: dict[str, Any] | None,
    attempt: int,
    *,
    actor: str | None = None,
    executor: str | None = None,
) -> bool:
    """Return True only when formal acceptance matches this exact attempt with evidence."""
    if not isinstance(verification, dict):
        return False
    if str(verification.get("result", "")).strip().lower() != "accepted":
        return False
    verifier = sanitize_text(verification.get("verifier"))
    if not verifier or verifier.lower() in {"unknown", "none", "self"}:
        return False
    if verifier.lower() in {value.lower() for value in (actor, executor) if value}:
        return False
    evidence = sanitize_list(verification.get("evidence"))
    if not evidence:
        return False
    ver_attempt = verification.get("attempt", attempt)
    if ver_attempt != attempt:
        return False
    return True


def _normalize_verification(
    raw_verification: dict[str, Any] | None,
    attempt: int,
    *,
    actor: str | None = None,
    executor: str | None = None,
) -> dict[str, Any]:
    if not isinstance(raw_verification, dict):
        return {
            "verifier": None,
            "result": "unverified",
            "evidence": [],
            "attempt": attempt,
        }
    verifier = sanitize_text(raw_verification.get("verifier")) or None
    raw_result = str(raw_verification.get("result", "unverified")).strip().lower()
    if raw_result not in {"accepted", "rejected", "unverified"}:
        raw_result = "unverified"
    evidence = sanitize_list(raw_verification.get("evidence"))
    ver_attempt = raw_verification.get("attempt", attempt)
    if isinstance(ver_attempt, bool) or not isinstance(ver_attempt, int) or ver_attempt < 1:
        ver_attempt = attempt
    if raw_result == "accepted" and not _has_valid_acceptance(
        {"verifier": verifier, "result": raw_result, "evidence": evidence, "attempt": ver_attempt},
        attempt,
        actor=actor,
        executor=executor,
    ):
        raw_result = "unverified"
    return {
        "verifier": verifier,
        "result": raw_result,
        "evidence": evidence,
        "attempt": ver_attempt,
    }


def _normalize_metrics(raw_metrics: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_metrics, list):
        return []
    normalized: list[dict[str, Any]] = []
    for item in raw_metrics:
        if not isinstance(item, dict):
            continue
        entry = {
            "name": sanitize_text(item.get("name")) or "metric",
            "before": item.get("before"),
            "after": item.get("after"),
            "unit": sanitize_text(item.get("unit")) or "",
            "scope": sanitize_text(item.get("scope")) or "",
            "source_pin": sanitize_text(item.get("source_pin")) or "",
        }
        normalized.append(entry)
    return normalized


def normalize_gemini_event(
    raw: dict[str, Any],
    *,
    now: str | datetime | None = None,
    published_at: str | None = None,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
) -> dict[str, Any]:
    """Convert a raw Gemini manual/export record into a shared task-event dict.

    Enforces:
    - model is null unless exact model evidence is bound to this event
    - actor and executor are preserved independently and never fabricated
    - missing or stale observed_at never reports in_progress
    - accepted requires matching-attempt formal verification with evidence
    - deterministic event_id for idempotent re-imports
    - public-safe redaction of local paths, private URLs, and secrets
    """
    now_dt = (
        now
        if isinstance(now, datetime)
        else parse_timestamp(now) or datetime.now(timezone.utc).astimezone()
    )
    pub_ts = published_at or now_dt.isoformat(timespec="seconds")
    if parse_timestamp(pub_ts) is None:
        raise ValueError("published_at must be an ISO-8601 timestamp with timezone")

    task_id = sanitize_text(raw.get("task_id")) or "unknown-task"
    attempt_raw = raw.get("attempt", 1)
    attempt = attempt_raw if isinstance(attempt_raw, int) and attempt_raw >= 1 else 1
    repo = sanitize_text(raw.get("repo")) or "unknown"
    actor = _normalize_identity(raw.get("actor"))
    executor = _normalize_identity(raw.get("executor"))

    obs_raw = raw.get("observed_at")
    obs_dt = parse_timestamp(obs_raw)
    observed_at = obs_raw.strip() if (isinstance(obs_raw, str) and obs_dt is not None) else None

    source_ref = sanitize_text(raw.get("source_ref")) or "manual:gemini-import"
    raw_state = _normalize_state(raw.get("state"))
    verification = _normalize_verification(
        raw.get("verification"), attempt, actor=actor, executor=executor
    )
    model, model_evidence = _verified_model_metadata(
        raw,
        task_id=task_id,
        attempt=attempt,
        repo=repo,
        source_ref=source_ref,
        observed_at=observed_at,
        actor=actor,
        executor=executor,
    )

    is_stale = False
    if obs_dt is None:
        is_stale = True
    elif ttl_seconds >= 0 and (now_dt - obs_dt).total_seconds() > ttl_seconds:
        is_stale = True

    last_known_state: str | None = None
    state = raw_state

    # Guard 1: accepted requires matching-attempt formal verification with evidence.
    if state == "accepted" and not _has_valid_acceptance(
        verification, attempt, actor=actor, executor=executor
    ):
        state = "pending_acceptance"

    # Guard 2: missing or stale observation cannot remain in_progress.
    if state == "in_progress" and is_stale:
        last_known_state = "in_progress"
        state = "unknown"
    elif obs_dt is None and state == "unknown":
        last_known_state = None

    summary = sanitize_text(raw.get("summary")) or (
        "No live Gemini report available; manual import or last-known state only."
        if state == "unknown"
        else f"Gemini task {task_id} status: {state}."
    )
    blocker = sanitize_text(raw.get("blocker")) or None
    if state == "blocked" and not blocker:
        blocker = "Blocked (reason not specified in manual report)"

    next_step = sanitize_text(raw.get("next_step")) or None
    evidence = sanitize_list(raw.get("evidence"))
    not_run = sanitize_list(raw.get("not_run"))
    if state == "unknown" and not not_run:
        not_run = ["live Gemini source unavailable or stale"]

    event_id = sanitize_text(raw.get("event_id")) or _stable_event_id(
        task_id=task_id,
        attempt=attempt,
        observed_at=observed_at,
        state=state,
        source_ref=source_ref,
    )

    event: dict[str, Any] = {
        "event_id": event_id,
        "task_id": task_id,
        "attempt": attempt,
        "repo": repo,
        "source_provider": SOURCE_PROVIDER,
        "actor": actor,
        "executor": executor,
        "model": model,
        "observed_at": observed_at,
        "published_at": pub_ts,
        "source_ref": source_ref,
        "state": state,
        "last_known_state": last_known_state,
        "stale": is_stale,
        "summary": summary,
        "blocker": blocker,
        "next_step": next_step,
        "evidence": evidence,
        "not_run": not_run,
        "verification": verification,
        "is_synthetic": bool(raw.get("is_synthetic", False)),
    }
    if model_evidence is not None:
        event["model_ref"] = model_evidence["model_ref"]
        event["revision"] = model_evidence["revision"]
        event["model_evidence"] = model_evidence
    metrics = _normalize_metrics(raw.get("metrics"))
    if metrics:
        event["metrics"] = metrics
    return event


def parse_fable_v2_report(
    text: str,
    *,
    task_id: str,
    repo: str,
    observed_at: str | None,
    attempt: int = 1,
    actor: str | None = None,
    executor: str | None = None,
    source_ref: str = "manual:fable-v2-report",
    model: str | None = None,
    is_synthetic: bool = False,
) -> dict[str, Any]:
    """Parse a /fable-method v2 text report into a raw dict for normalize_gemini_event."""
    fields: dict[str, str] = {}
    for line in text.splitlines():
        match = re.match(
            r"^\s*(STATUS|SOURCE\s*\+\s*PIN|CHANGED|VERIFIED|NOT\s+RUN|NEXT)\s*:\s*(.+?)\s*$",
            line,
            re.IGNORECASE,
        )
        if match:
            key = re.sub(r"\s+", " ", match.group(1).upper())
            fields[key] = match.group(2).strip()

    status_raw = fields.get("STATUS", "NOT RUN").upper()
    if "BLOCKED" in status_raw:
        state = "blocked"
    elif "IN_PROGRESS" in status_raw or "RUNNING" in status_raw:
        state = "in_progress"
    elif "PASS" in status_raw:
        state = "pending_acceptance"
    else:
        state = "unknown"

    changed = fields.get("CHANGED", "")
    verified = fields.get("VERIFIED", "")
    not_run_raw = fields.get("NOT RUN", "")
    next_step = fields.get("NEXT", "")
    source_pin = fields.get("SOURCE + PIN", "")

    summary_parts = [p for p in (changed, verified) if p]
    summary = "; ".join(summary_parts) if summary_parts else f"Fable v2 report ({status_raw})"

    evidence = [verified] if verified else []
    if source_pin:
        evidence.append(source_pin)
    not_run = [not_run_raw] if not_run_raw else []

    return {
        "task_id": task_id,
        "attempt": attempt,
        "repo": repo,
        "actor": actor,
        "executor": executor,
        "model": model,
        "observed_at": observed_at,
        "source_ref": source_ref,
        "state": state,
        "summary": summary,
        "blocker": next_step if state == "blocked" else None,
        "next_step": next_step or None,
        "evidence": evidence,
        "not_run": not_run,
        "is_synthetic": is_synthetic,
    }


def load_and_normalize(
    input_path: Path | None = None,
    *,
    raw_text: str | None = None,
    input_format: str = "auto",
    task_id: str | None = None,
    repo: str | None = None,
    observed_at: str | None = None,
    now: str | None = None,
    published_at: str | None = None,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
) -> list[dict[str, Any]]:
    """Load JSON or /fable-method v2 text and return normalized task-event dicts."""
    if raw_text is None:
        if input_path is None:
            raise ValueError("either input_path or raw_text is required")
        raw_text = input_path.read_text(encoding="utf-8")

    fmt = input_format
    if fmt == "auto":
        stripped = raw_text.lstrip()
        fmt = "json" if stripped.startswith(("{", "[")) else "fable_v2"

    if fmt == "json":
        parsed = json.loads(raw_text)
        records = parsed if isinstance(parsed, list) else [parsed]
        return [
            normalize_gemini_event(
                rec, now=now, published_at=published_at, ttl_seconds=ttl_seconds
            )
            for rec in records
        ]

    if fmt == "fable_v2":
        raw = parse_fable_v2_report(
            raw_text,
            task_id=task_id or "unknown-task",
            repo=repo or "unknown",
            observed_at=observed_at,
        )
        return [
            normalize_gemini_event(
                raw, now=now, published_at=published_at, ttl_seconds=ttl_seconds
            )
        ]

    raise ValueError(f"unsupported input format: {fmt}")


def _build_cli() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Read-only Gemini manual task-status import adapter."
    )
    parser.add_argument("--input", type=Path, help="Path to JSON or /fable-method v2 report")
    parser.add_argument(
        "--format",
        choices=("auto", "json", "fable_v2"),
        default="auto",
        help="Input format (default: auto)",
    )
    parser.add_argument("--task-id", help="Task ID (used for fable_v2 or --manual)")
    parser.add_argument("--repo", help="Repo name (used for fable_v2 or --manual)")
    parser.add_argument("--state", help="Manual state (in_progress, blocked, pending_acceptance, accepted, unknown)")
    parser.add_argument("--summary", help="Manual summary")
    parser.add_argument("--blocker", help="Manual blocker reason")
    parser.add_argument("--next-step", help="Manual next step")
    parser.add_argument("--observed-at", help="Observation timestamp with timezone")
    parser.add_argument("--published-at", help="Publish/import timestamp with timezone")
    parser.add_argument("--now", help="Reference timestamp for staleness check")
    parser.add_argument("--ttl-seconds", type=int, default=DEFAULT_TTL_SECONDS)
    parser.add_argument("--manual", action="store_true", help="Build a single event from CLI flags")
    parser.add_argument("--synthetic", action="store_true", help="Mark event as synthetic")
    parser.add_argument("--output", type=Path, help="Optional output JSON path")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_cli()
    args = parser.parse_args(argv)

    if args.manual:
        raw = {
            "task_id": args.task_id or "manual-gemini-task",
            "repo": args.repo or "unknown",
            "state": args.state or "unknown",
            "summary": args.summary,
            "blocker": args.blocker,
            "next_step": args.next_step,
            "observed_at": args.observed_at,
            "is_synthetic": args.synthetic,
        }
        events = [
            normalize_gemini_event(
                raw,
                now=args.now,
                published_at=args.published_at,
                ttl_seconds=args.ttl_seconds,
            )
        ]
    elif args.input is not None:
        events = load_and_normalize(
            args.input,
            input_format=args.format,
            task_id=args.task_id,
            repo=args.repo,
            observed_at=args.observed_at,
            now=args.now,
            published_at=args.published_at,
            ttl_seconds=args.ttl_seconds,
        )
    else:
        raw_text = sys.stdin.read()
        events = load_and_normalize(
            raw_text=raw_text,
            input_format=args.format,
            task_id=args.task_id,
            repo=args.repo,
            observed_at=args.observed_at,
            now=args.now,
            published_at=args.published_at,
            ttl_seconds=args.ttl_seconds,
        )

    rendered = json.dumps(events, ensure_ascii=False, indent=2) + "\n"
    if args.output is not None:
        args.output.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
