#!/usr/bin/env python3
"""Standalone offline validator and dry-run batch checker for public task-event v1.

Zero external dependencies (Python standard library only). Compatible with
Python 3.9.6 and 3.14.4. Validating an event never grants approval, dispatches
work, or proves live repository state.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import re
import sys
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

PROVIDERS: Tuple[str, ...] = ("codex", "claude", "gemini", "dot", "muse")
STATES: Tuple[str, ...] = ("IN_PROGRESS", "BLOCKED", "REPORTED", "ACCEPTED", "UNKNOWN")
LAST_KNOWN_STATES: Tuple[str, ...] = ("IN_PROGRESS", "BLOCKED", "REPORTED")
DEFAULT_PUBLIC_REPOS: Tuple[str, ...] = ("kelvinhuang0327/agent-dashboard-data",)

REQUIRED_FIELDS: Tuple[str, ...] = (
    "event_id",
    "task_id",
    "attempt",
    "repo",
    "source_provider",
    "source_ref",
    "actor",
    "model",
    "observed_at",
    "published_at",
    "state",
    "summary",
    "blocker",
    "next_step",
    "evidence",
    "not_run",
    "verification",
)
OPTIONAL_FIELDS: Tuple[str, ...] = (
    "model_ref",
    "stale_at",
    "last_known_state",
    "revision",
    "scope",
    "metrics",
    "synthetic",
    "adapter",
)
ALLOWED_FIELDS = frozenset(REQUIRED_FIELDS) | frozenset(OPTIONAL_FIELDS)

VERIFICATION_FIELDS = frozenset(
    ("task_id", "attempt", "revision", "scope", "verifier", "result", "evidence")
)
METRIC_REQUIRED_FIELDS = frozenset(
    ("name", "before", "after", "unit", "scope", "source_pin")
)
METRIC_ALLOWED_FIELDS = METRIC_REQUIRED_FIELDS | frozenset(("denominator",))
ADAPTER_FIELDS = frozenset(
    ("version", "reported_status", "source_digest", "redactions", "dropped_lines")
)

FORBIDDEN_IDS = frozenset(("unknown", "unknown-task", "none", "manual:gemini-import"))
FORBIDDEN_MODELS = frozenset(("unknown", "null", "none"))
FORBIDDEN_VERIFIERS = frozenset(
    ("self", "worker", "ci", "github-actions", "actions", "bot", "unknown", "none")
)
FORBIDDEN_BLOCKER_PLACEHOLDER = "Blocked (reason not specified in manual report)"
ADAPTER_START_STATUSES = frozenset(("IN_PROGRESS", "RUNNING", "STARTED"))

_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}$")
_REPO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
_ACTOR_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,79}$")
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
_PIN_RE = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")
_TIME_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])$"
)
_REPORTED_STATUS_RE = re.compile(r"^[A-Z_]{1,32}$")
_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_BLOB_40HEX_RE = re.compile(r"/blob/[0-9a-f]{40}/")
_LINK_RE = re.compile(
    r"https://github\.com/([\w.-]+/[\w.-]+)/"
    r"(?:commit/[0-9a-f]{40}|(?:pull|issues)/[1-9][0-9]*(?:#issuecomment-[0-9]+)?"
    r"|actions/runs/[1-9][0-9]*|blob/[0-9a-f]{40}/[\w.-]+(?:/[\w.-]+)*(?:#L\d+(?:-L\d+)?)?)"
)
_PRIVATE_RE = re.compile(
    r"(?i)(?:/(?:Users|home|Volumes|private|tmp|var/folders)/|~[/\\]|[a-z]:\\Users\\"
    r"|(?:file|ssh|smb)://|[\w.+-]+@[\w.-]+\.[a-z]{2,}"
    r"|\b(?:gh[pousr]_|github_pat_|sk-)[\w-]{12,}|-----BEGIN [A-Z ]*PRIVATE KEY"
    r"|\b(?:password|access_token|api[_-]?key|secret|authorization)\s*[:=]\s*\S+"
    r"|\bbearer\s+[\w.-]{6,})"
)
_UNSAFE_RE = re.compile(
    r"[<>@\\`]|(?:^|[^0-9])\/|\/(?![0-9])|%[a-f0-9]{2}|(?:mailto|javascript|data|file):"
    r"|\b(?:user(?:name)?|account|login|token|password|secret|api[_-]?key|authorization)\s*[:=]"
    r"|\b(?:gh[pousr]_|github_pat_|sk-|AKIA|AIza|xox[baprs]-)[\w-]+|\bBearer\s+"
    r"|(?:\d{1,3}\.){3}\d{1,3}|\b(?:localhost|[\w-]+\.(?:local|internal|lan|com|net|org))\b"
    r"|(?:帳號|密碼|金鑰)\s*[:=]",
    re.IGNORECASE,
)
_REPORT_LABEL_RE = re.compile(
    r"(?:^|\s)(?:STATUS|CHANGED|VERIFIED|NOT RUN|SYSTEM|ASSISTANT|USER)\s*:",
    re.IGNORECASE,
)
_BRANCH_SAFE_RE = re.compile(r"(?<=branch )(?:claude|codex|gemini)/[a-z0-9-]+\b")


def _no_duplicate_keys(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _reject_nonfinite(token: str) -> Any:
    raise ValueError(f"non-finite JSON number: {token}")


def _load_json(path: Path) -> Any:
    text = path.read_text(encoding="utf-8")
    return json.loads(
        text,
        object_pairs_hook=_no_duplicate_keys,
        parse_constant=_reject_nonfinite,
    )


def _parse_timestamp(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not _TIME_RE.fullmatch(value):
        raise ValueError(f"{field}: expected ISO-8601 timestamp with explicit timezone")
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field}: invalid timestamp") from exc
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"{field}: missing timezone offset")
    return dt


def _check_keys(
    obj: Any,
    *,
    required: Iterable[str],
    allowed: Iterable[str],
    path: str,
) -> None:
    if not isinstance(obj, dict):
        raise ValueError(f"{path}: expected object")
    keys = set(obj.keys())
    allowed_set = set(allowed)
    missing = sorted(set(required) - keys)
    if missing:
        raise ValueError(f"{path}: missing required field(s): {', '.join(missing)}")
    extra = sorted(keys - allowed_set)
    if extra:
        raise ValueError(f"{path}: unexpected field(s): {', '.join(extra)}")


def _check_regex(value: Any, pattern: re.Pattern, field: str) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f"{field}: malformed value")
    return value


def _check_public_text(value: Any, field: str, *, reference: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field}: expected string")
    if len(value) > 280:
        raise ValueError(f"{field}: exceeds max length 280")
    normalized = unicodedata.normalize("NFKC", value)
    sanitized = _BRANCH_SAFE_RE.sub("branch-name", normalized)
    sanitized = sanitized.replace("schema/task-event.schema.json", "event-schema")
    if not sanitized.strip() or not sanitized.isprintable():
        raise ValueError(f"{field}: empty or non-printable text")
    if not reference and _REPORT_LABEL_RE.search(sanitized):
        raise ValueError(f"{field}: forged report label rejected")
    if _PRIVATE_RE.search(sanitized) or _UNSAFE_RE.search(sanitized):
        raise ValueError(f"{field}: unsafe or private text rejected")
    return value


def _check_evidence_list(
    urls: Any,
    field: str,
    public_repos: frozenset,
    *,
    min_items: int = 0,
) -> List[str]:
    if not isinstance(urls, list):
        raise ValueError(f"{field}: expected array")
    if len(urls) < min_items:
        raise ValueError(f"{field}: requires at least {min_items} item(s)")
    checked: List[str] = []
    for idx, url in enumerate(urls):
        if not isinstance(url, str):
            raise ValueError(f"{field}[{idx}]: expected string URL")
        match = _LINK_RE.fullmatch(url)
        if not match or match.group(1) not in public_repos or "/." in url or _PRIVATE_RE.search(url):
            raise ValueError(f"{field}[{idx}]: unapproved or unpinned public evidence URL")
        checked.append(url)
    return checked


def _check_int(value: Any, field: str, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ValueError(f"{field}: expected integer >= {minimum}")
    return value


def _check_number(value: Any, field: str, *, exclusive_min: Optional[float] = None) -> float:
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"{field}: expected finite number")
    if exclusive_min is not None and value <= exclusive_min:
        raise ValueError(f"{field}: expected number > {exclusive_min}")
    return value


def _strict_equal(left: Any, right: Any) -> bool:
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return (
            left.keys() == right.keys()
            and all(_strict_equal(left[k], right[k]) for k in left)
        )
    if isinstance(left, list):
        return len(left) == len(right) and all(
            _strict_equal(a, b) for a, b in zip(left, right)
        )
    return left == right


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _validate_metrics(metrics: Any) -> None:
    if not isinstance(metrics, list):
        raise ValueError("metrics: expected array")
    for idx, item in enumerate(metrics):
        path = f"metrics[{idx}]"
        _check_keys(
            item,
            required=METRIC_REQUIRED_FIELDS,
            allowed=METRIC_ALLOWED_FIELDS,
            path=path,
        )
        _check_public_text(item["name"], f"{path}.name")
        _check_number(item["before"], f"{path}.before")
        _check_number(item["after"], f"{path}.after")
        if "denominator" in item:
            _check_number(item["denominator"], f"{path}.denominator", exclusive_min=0)
        _check_public_text(item["unit"], f"{path}.unit")
        _check_public_text(item["scope"], f"{path}.scope")
        _check_regex(item["source_pin"], _PIN_RE, f"{path}.source_pin")


def _validate_adapter(event: Dict[str, Any]) -> None:
    info = event["adapter"]
    _check_keys(info, required=ADAPTER_FIELDS, allowed=ADAPTER_FIELDS, path="adapter")
    if info["version"] != "claude-adapter/0.1":
        raise ValueError("adapter.version: expected 'claude-adapter/0.1'")
    _check_regex(info["reported_status"], _REPORTED_STATUS_RE, "adapter.reported_status")
    _check_regex(info["source_digest"], _DIGEST_RE, "adapter.source_digest")
    _check_int(info["redactions"], "adapter.redactions", minimum=0)
    _check_int(info["dropped_lines"], "adapter.dropped_lines", minimum=0)
    if (
        event["source_provider"] != "claude"
        or event["source_ref"] != "claude-report:" + info["source_digest"]
        or event["event_id"] != "claude-" + info["source_digest"][7:39]
    ):
        raise ValueError("adapter: inconsistent export reference")
    if event["state"] == "IN_PROGRESS" and info["reported_status"] not in ADAPTER_START_STATUSES:
        raise ValueError("adapter.reported_status: no start report for IN_PROGRESS")


def _validate_verification(
    event: Dict[str, Any],
    reviews: Sequence[Any],
    public_repos: frozenset,
) -> Optional[Dict[str, Any]]:
    review = event["verification"]
    if review is None:
        return None
    _check_keys(
        review,
        required=VERIFICATION_FIELDS,
        allowed=VERIFICATION_FIELDS,
        path="verification",
    )
    _check_regex(review["task_id"], _ID_RE, "verification.task_id")
    _check_public_text(review["task_id"], "verification.task_id")
    _check_int(review["attempt"], "verification.attempt", minimum=1)
    _check_regex(review["revision"], _PIN_RE, "verification.revision")
    _check_public_text(review["scope"], "verification.scope")
    _check_regex(review["verifier"], _ID_RE, "verification.verifier")
    _check_public_text(review["verifier"], "verification.verifier")
    if review["result"] not in ("PASS", "FAIL"):
        raise ValueError("verification.result: expected 'PASS' or 'FAIL'")
    review_urls = _check_evidence_list(
        review["evidence"], "verification.evidence", public_repos, min_items=1
    )
    if not any(_BLOB_40HEX_RE.search(url) for url in review_urls):
        raise ValueError("verification.evidence: requires at least one /blob/<40hex>/ link")

    for key in ("task_id", "attempt", "revision", "scope"):
        if key not in event or not _strict_equal(review[key], event[key]):
            raise ValueError(f"verification.{key}: does not match event {key}")

    actor = event["actor"]
    if not actor:
        raise ValueError("verification: event.actor required to prove independent verifier")
    verifier_lower = review["verifier"].lower()
    disallowed = set(FORBIDDEN_VERIFIERS) | {actor.lower(), event["source_provider"]}
    if verifier_lower in disallowed:
        raise ValueError("verification.verifier: independent verifier required")

    expected_entry = {"repo": event["repo"], **review}
    if not any(_strict_equal(entry, expected_entry) for entry in reviews):
        raise ValueError("verification: unregistered external review")
    return review


def _normalize_public_repos(public_repos: Iterable[str]) -> frozenset:
    if isinstance(public_repos, (str, bytes)):
        raise ValueError("public_repos: expected iterable of 'owner/repo' strings")
    items = list(public_repos)
    if any(not isinstance(r, str) or not r for r in items):
        raise ValueError("public_repos: entries must be non-empty strings")
    return frozenset(items)


def _normalize_reviews(reviews: Iterable[Any]) -> List[Any]:
    if isinstance(reviews, (str, bytes, dict)):
        raise ValueError("reviews: expected iterable of review objects")
    return list(reviews)


def validate_task_event(
    event: Dict[str, Any],
    *,
    reviews: Iterable[Any] = (),
    public_repos: Iterable[str] = DEFAULT_PUBLIC_REPOS,
    synthetic: bool = False,
) -> Dict[str, Any]:
    """Validate a single task-event v1 dict and return a detached deep copy.

    Raises ValueError on any schema, safety, temporal, or verification violation.
    """
    if type(synthetic) is not bool:
        raise ValueError("synthetic: expected boolean")
    repo_allowlist = _normalize_public_repos(public_repos)
    review_list = _normalize_reviews(reviews)

    _check_keys(event, required=REQUIRED_FIELDS, allowed=ALLOWED_FIELDS, path="event")

    event_id = _check_regex(event["event_id"], _ID_RE, "event_id")
    _check_public_text(event_id, "event_id")
    task_id = _check_regex(event["task_id"], _ID_RE, "task_id")
    _check_public_text(task_id, "task_id")
    _check_int(event["attempt"], "attempt", minimum=1)
    repo = _check_regex(event["repo"], _REPO_RE, "repo")
    _check_public_text(repo, "repo")

    provider = event["source_provider"]
    if not isinstance(provider, str) or provider not in PROVIDERS:
        raise ValueError(f"source_provider: must be one of {', '.join(PROVIDERS)}")

    source_ref = _check_regex(event["source_ref"], _ID_RE, "source_ref")
    _check_public_text(source_ref, "source_ref", reference=True)

    for key, val in (("task_id", task_id), ("repo", repo), ("source_ref", source_ref)):
        if val.lower() in FORBIDDEN_IDS:
            raise ValueError(f"{key}: forbidden placeholder {val!r}")

    actor = event["actor"]
    if actor is not None:
        _check_regex(actor, _ACTOR_RE, "actor")
        _check_public_text(actor, "actor")

    model = event["model"]
    if model is not None:
        _check_regex(model, _MODEL_RE, "model")
        _check_public_text(model, "model")
        if model.lower() in FORBIDDEN_MODELS:
            raise ValueError("model: forbidden placeholder value")
        if "model_ref" not in event:
            raise ValueError("model_ref: required when model is non-null")

    if "model_ref" in event:
        model_ref = _check_regex(event["model_ref"], _ID_RE, "model_ref")
        _check_public_text(model_ref, "model_ref", reference=True)

    observed_dt = _parse_timestamp(event["observed_at"], "observed_at")
    published_dt = _parse_timestamp(event["published_at"], "published_at")
    if observed_dt > published_dt:
        raise ValueError("observed_at: must not be after published_at")

    if "stale_at" in event:
        _parse_timestamp(event["stale_at"], "stale_at")

    state = event["state"]
    if not isinstance(state, str) or state not in STATES:
        raise ValueError(f"state: must be one of {', '.join(STATES)}")

    if "last_known_state" in event:
        if state != "UNKNOWN":
            raise ValueError("last_known_state: only allowed when state == 'UNKNOWN'")
        if not isinstance(event["last_known_state"], str) or event["last_known_state"] not in LAST_KNOWN_STATES:
            raise ValueError(
                f"last_known_state: must be one of {', '.join(LAST_KNOWN_STATES)}"
            )

    _check_public_text(event["summary"], "summary")

    blocker = event["blocker"]
    if blocker is not None:
        _check_public_text(blocker, "blocker")
    next_step = event["next_step"]
    if next_step is not None:
        _check_public_text(next_step, "next_step")
    if state == "BLOCKED" and (
        not blocker or not next_step or blocker == FORBIDDEN_BLOCKER_PLACEHOLDER
    ):
        raise ValueError("BLOCKED state requires non-empty blocker and next_step")

    _check_evidence_list(event["evidence"], "evidence", repo_allowlist, min_items=0)

    not_run = event["not_run"]
    if not isinstance(not_run, list):
        raise ValueError("not_run: expected array")
    for idx, item in enumerate(not_run):
        _check_public_text(item, f"not_run[{idx}]")

    if "revision" in event:
        _check_regex(event["revision"], _PIN_RE, "revision")
    if "scope" in event:
        _check_public_text(event["scope"], "scope")

    if "metrics" in event:
        _validate_metrics(event["metrics"])

    if "synthetic" in event:
        if type(event["synthetic"]) is not bool:
            raise ValueError("synthetic: expected boolean")
    if event.get("synthetic", False) is not synthetic:
        raise ValueError("synthetic flag mismatch: synthetic and public data must stay separate")

    if "adapter" in event:
        _validate_adapter(event)

    review = _validate_verification(event, review_list, repo_allowlist)
    is_accepted = state == "ACCEPTED"
    has_pass = review is not None and review["result"] == "PASS"
    if is_accepted != has_pass:
        raise ValueError("state == 'ACCEPTED' requires and implies verification.result == 'PASS'")

    return deepcopy(event)


def _content_without_published_at(event: Dict[str, Any]) -> str:
    return _canonical_json({k: v for k, v in event.items() if k != "published_at"})


def _content_without_envelope(event: Dict[str, Any]) -> str:
    return _canonical_json(
        {k: v for k, v in event.items() if k not in ("event_id", "published_at")}
    )


def _compute_expiry(event: Dict[str, Any], ttl_seconds: int) -> datetime:
    observed_dt = _parse_timestamp(event["observed_at"], "observed_at")
    ttl_end = observed_dt + timedelta(seconds=ttl_seconds)
    if "stale_at" in event:
        return min(ttl_end, _parse_timestamp(event["stale_at"], "stale_at"))
    return ttl_end


def check_batch(
    events: Iterable[Dict[str, Any]],
    *,
    now_iso: str,
    ttl_seconds: int = 3600,
    reviews: Iterable[Any] = (),
    public_repos: Iterable[str] = DEFAULT_PUBLIC_REPOS,
    synthetic: bool = False,
) -> Dict[str, Any]:
    """Dry-run validation, deduplication, conflict detection, and TTL projection."""
    now_dt = _parse_timestamp(now_iso, "now_iso")
    _check_int(ttl_seconds, "ttl_seconds", minimum=1)
    if isinstance(events, (str, bytes, dict)):
        raise ValueError("events: expected iterable of event objects")
    raw_events = list(events)
    repo_allowlist = _normalize_public_repos(public_repos)
    review_list = _normalize_reviews(reviews)

    by_event_id: Dict[str, Dict[str, Any]] = {}
    task_repo: Dict[str, str] = {}
    by_slot: Dict[Tuple[str, int, str], Tuple[str, str]] = {}
    deduplicated_count = 0

    for raw in raw_events:
        validated = validate_task_event(
            raw,
            reviews=review_list,
            public_repos=repo_allowlist,
            synthetic=synthetic,
        )
        eid = validated["event_id"]
        tid = validated["task_id"]
        repo = validated["repo"]
        slot = (
            tid,
            validated["attempt"],
            _parse_timestamp(validated["observed_at"], "observed_at")
            .astimezone(timezone.utc)
            .isoformat(),
        )
        body_no_pub = _content_without_published_at(validated)
        body_no_env = _content_without_envelope(validated)

        if eid in by_event_id:
            prev = by_event_id[eid]
            if _content_without_published_at(prev) != body_no_pub:
                raise ValueError(f"event_id conflict: {eid!r}")
            deduplicated_count += 1
            prev_pub = _parse_timestamp(prev["published_at"], "published_at")
            cur_pub = _parse_timestamp(validated["published_at"], "published_at")
            if cur_pub < prev_pub:
                by_event_id[eid] = validated
            continue

        prev_repo = task_repo.get(tid)
        if prev_repo is not None and prev_repo != repo:
            raise ValueError(f"task_id {tid!r} reused across repos: {prev_repo!r} vs {repo!r}")
        task_repo[tid] = repo

        prev_slot = by_slot.get(slot)
        if prev_slot is not None and prev_slot[1] != body_no_env:
            raise ValueError(
                f"conflicting events for (task_id={tid!r}, attempt={validated['attempt']}, "
                f"observed_at={validated['observed_at']!r})"
            )
        by_slot[slot] = (eid, body_no_env)
        by_event_id[eid] = validated

    projected: List[Dict[str, Any]] = []
    for event in sorted(
        by_event_id.values(),
        key=lambda e: (
            e["task_id"],
            e["attempt"],
            _parse_timestamp(e["observed_at"], "observed_at"),
            e["event_id"],
        ),
    ):
        expiry_dt = _compute_expiry(event, ttl_seconds)
        state = event["state"]
        if state != "ACCEPTED" and now_dt >= expiry_dt:
            effective_state = "STALE"
            bucket = "HISTORY"
            is_stale = True
            last_known: Optional[str] = (
                event["last_known_state"]
                if state == "UNKNOWN" and "last_known_state" in event
                else state
            )
        else:
            effective_state = state
            bucket = "ACTIVE"
            is_stale = False
            last_known = event.get("last_known_state")

        projected.append(
            {
                "event_id": event["event_id"],
                "task_id": event["task_id"],
                "attempt": event["attempt"],
                "repo": event["repo"],
                "source_provider": event["source_provider"],
                "state": state,
                "effective_state": effective_state,
                "bucket": bucket,
                "stale": is_stale,
                "last_known_state": last_known,
                "observed_at": event["observed_at"],
                "published_at": event["published_at"],
                "expires_at": expiry_dt.isoformat(),
                "event": deepcopy(event),
            }
        )

    return {
        "now": now_dt.isoformat(),
        "ttl_seconds": ttl_seconds,
        "synthetic": synthetic,
        "total_input": len(raw_events),
        "accepted_count": len(projected),
        "deduplicated_count": deduplicated_count,
        "events": projected,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_val = sub.add_parser("validate", help="Validate a single task-event JSON file")
    p_val.add_argument("json_file", type=Path)
    p_val.add_argument("--reviews", type=Path, default=None)
    p_val.add_argument("--synthetic", action="store_true")

    p_batch = sub.add_parser(
        "batch-check", help="Dry-run validate and project a JSON array of task events"
    )
    p_batch.add_argument("json_file", type=Path)
    p_batch.add_argument("--now", required=True, help="ISO-8601 timestamp with timezone")
    p_batch.add_argument("--ttl-seconds", type=int, default=3600)
    p_batch.add_argument("--reviews", type=Path, default=None)
    p_batch.add_argument("--synthetic", action="store_true")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "batch-check":
        if args.ttl_seconds < 1:
            print("error: --ttl-seconds must be >= 1", file=sys.stderr)
            return 2
        try:
            _parse_timestamp(args.now, "--now")
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2

    try:
        payload = _load_json(args.json_file)
        reviews_raw = _load_json(args.reviews) if args.reviews is not None else []
    except (OSError, json.JSONDecodeError, UnicodeDecodeError, RecursionError) as exc:
        print(f"io/parse error: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"invalid JSON: {exc}", file=sys.stderr)
        return 1

    try:
        if not isinstance(reviews_raw, list) or any(not isinstance(item, dict) for item in reviews_raw):
            raise ValueError("reviews file must be a JSON array of objects")
        if args.command == "validate":
            result = validate_task_event(payload, reviews=reviews_raw, synthetic=args.synthetic)
            print(json.dumps({"ok": True, "event_id": result["event_id"], "state": result["state"]}))
            return 0
        result = check_batch(
            payload,
            now_iso=args.now,
            ttl_seconds=args.ttl_seconds,
            reviews=reviews_raw,
            synthetic=args.synthetic,
        )
        print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=2))
        return 0
    except ValueError as exc:
        print(f"validation failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
