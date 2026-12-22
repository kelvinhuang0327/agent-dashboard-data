#!/usr/bin/env python3
"""Integrated end-to-end handoff workflow CLI chaining HF1/HF2/HF3/HF4.

Layout under <root>:
  tasks/<task_id>/                           # HF1 one-writer packet (verified strictly)
  state-logs/<task_id>.jsonl                 # append-only HF2 header log
  signals/<task_id>-untrusted-signals.json   # append-only HF3 data-plane quarantine
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from typing import Optional

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tools import handoff_actor_auth as actor_auth  # noqa: E402
from tools import handoff_packet as hp  # noqa: E402
from tools import handoff_review_bridge as rb  # noqa: E402
from tools import handoff_state as hs  # noqa: E402
from tools import untrusted_signals as us  # noqa: E402

ARTIFACT_ROLES = ("prompt", "output")
TARGET_ROLES = ("output", "prompt")
NON_HUMAN_OWNERS = frozenset({
    "agent", "dot", "duet", "muse", "codex", "claude", "gemini",
    "bot", "ci", "github-actions", "actions", "self", "worker",
})
DEFAULT_ROLE_STATE = {
    "prompt": "IN_PROGRESS",
    "output": "REPORTED",
}
DECISION_NEXT_STATE = {
    "PASS_TO_HUMAN": "READY_FOR_HUMAN",
    "REWORK": "IN_PROGRESS",
}


class WorkflowError(ValueError):
    """Workflow error carrying a suggested CLI exit code and optional details."""

    def __init__(self, message: str, *, exit_code: int = 2, details: Optional[dict] = None) -> None:
        super().__init__(message)
        self.exit_code = exit_code
        self.details = details


class _ReviewOwnerError(WorkflowError, rb.ReviewError):
    """Owner self-review violation satisfying both WorkflowError and ReviewError contracts."""


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _check_no_symlink(path: str, label: str) -> None:
    if os.path.islink(path):
        raise WorkflowError(f"symlink not allowed: {label}")


def _state_log_dir(root: str) -> str:
    _check_no_symlink(root, "root")
    sdir = os.path.join(root, "state-logs")
    _check_no_symlink(sdir, "state-logs")
    return sdir


def state_log_path(root: str, task_id: str) -> str:
    hp._check_id(task_id, "task_id")
    path = os.path.join(_state_log_dir(root), f"{task_id}.jsonl")
    _check_no_symlink(path, "state-log")
    return path


def _signals_dir(root: str) -> str:
    _check_no_symlink(root, "root")
    sdir = os.path.join(root, "signals")
    _check_no_symlink(sdir, "signals")
    return sdir


def signals_path(root: str, task_id: str) -> str:
    hp._check_id(task_id, "task_id")
    path = os.path.join(_signals_dir(root), f"{task_id}-untrusted-signals.json")
    _check_no_symlink(path, "signals file")
    return path


def _format_header(fields: dict) -> str:
    lines = ["---"]
    for key in hs.REQUIRED + hs.OPTIONAL:
        if key in fields and fields[key] is not None:
            lines.append(f"{key}: {fields[key]}")
    lines.append("---")
    lines.append("")
    return "\n".join(lines)


def _build_header(
    *,
    task_id: str,
    attempt: int,
    state: str,
    current_owner: str,
    artifact_version: str,
    updated_at: str,
    ttl_minutes: int,
    stop_after: str,
    actor_kind: Optional[str] = None,
    blocker: Optional[str] = None,
    next_step: Optional[str] = None,
) -> dict:
    fields = {
        "task_id": task_id,
        "attempt": attempt,
        "state": state,
        "current_owner": current_owner,
        "artifact_version": artifact_version,
        "updated_at": updated_at,
        "ttl_minutes": ttl_minutes,
        "stop_after": stop_after,
        "actor_kind": actor_kind,
        "blocker": blocker,
        "next_step": next_step,
    }
    return hs.parse_header(_format_header(fields))


def _append_state(
    root: str,
    task_id: str,
    header: dict,
    *,
    event_type: str,
    artifact: Optional[dict] = None,
    extra: Optional[dict] = None,
) -> tuple[str, dict]:
    sdir = _state_log_dir(root)
    os.makedirs(sdir, exist_ok=True)
    path = state_log_path(root, task_id)
    record = {
        "event_type": event_type,
        "recorded_at": _now(),
        "header": header,
    }
    if artifact is not None:
        record["artifact"] = {
            "file": artifact["file"],
            "role": artifact["role"],
            "version": artifact["version"],
            "owner": artifact["owner"],
            "sha256": artifact["sha256"],
        }
    if extra:
        record.update(extra)
    line = (json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    fd = os.open(path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o644)
    with os.fdopen(fd, "wb") as fh:
        fh.write(line)
    return path, record


def load_state_log(root: str, task_id: str) -> tuple[list[dict], dict]:
    path = state_log_path(root, task_id)
    if not os.path.isfile(path):
        raise WorkflowError(f"state log not found for task: {task_id}")
    records: list[dict] = []
    with open(path, encoding="utf-8") as fh:
        for lineno, raw in enumerate(fh, start=1):
            line = raw.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError as exc:
                raise WorkflowError(f"malformed state log at line {lineno}: {exc}") from None
            if not isinstance(rec, dict) or not isinstance(rec.get("header"), dict):
                raise WorkflowError(f"malformed state log entry at line {lineno}")
            # Re-validate key constraints via HF2 parser/dedupe
            header = rec["header"]
            try:
                parsed = hs.parse_header(_format_header(header))
            except ValueError as exc:
                raise WorkflowError(f"invalid state header at line {lineno}: {exc}") from None
            if parsed["task_id"] != task_id:
                raise WorkflowError(f"state log task_id mismatch at line {lineno}")
            rec = dict(rec)
            rec["header"] = parsed
            records.append(rec)
    if not records:
        raise WorkflowError(f"state log is empty for task: {task_id}")
    hs.dedupe_events([r["header"] for r in records])
    return records, records[-1]


def _find_manifest_entry(manifest: dict, role: str, version: str) -> dict:
    for entry in manifest["entries"]:
        if entry.get("role") == role and entry.get("version") == version:
            return entry
    raise WorkflowError(f"artifact not found in manifest: ({role}, {version})")


def _sha256_file(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _verify_optional_auth(
    *,
    attestation_path: Optional[str],
    key_path: Optional[str],
    auth_now: Optional[str],
    actor: str,
    task_id: str,
    attempt: int,
    role: str,
    version: str,
    content: bytes,
) -> None:
    if (attestation_path is None) != (key_path is None):
        raise WorkflowError("--attestation and --key must be provided together")
    if attestation_path is None:
        if auth_now is not None:
            raise WorkflowError("--auth-now requires --attestation and --key")
        return

    try:
        assert key_path is not None
        key_bytes = actor_auth.load_key(key_path)
        _check_no_symlink(attestation_path, "attestation")
        with open(attestation_path, encoding="utf-8") as stream:
            envelope = json.load(stream, object_pairs_hook=actor_auth._unique_object)
        actor_auth.verify_attestation(
            envelope,
            key_bytes=key_bytes,
            expected_actor=actor,
            expected_task_id=task_id,
            expected_attempt=attempt,
            expected_role=role,
            expected_version=version,
            expected_sha256=hashlib.sha256(content).hexdigest(),
            now_iso=auth_now or datetime.now(timezone.utc).isoformat(
                timespec="seconds"
            ).replace("+00:00", "Z"),
        )
    except (actor_auth.AuthError, actor_auth.KeyfileError, OSError, ValueError, UnicodeError) as exc:
        raise WorkflowError(f"attestation verification failed: {exc}") from None


def start_task(
    root: str,
    task_id: str,
    *,
    owner: str,
    brief: str,
    stop_after: str,
    header_text: Optional[str] = None,
    updated_at: Optional[str] = None,
    ttl_minutes: int = 60,
    attempt: int = 1,
    artifact_version: str = "v1",
    actor_kind: str = "human",
) -> dict:
    """Validate brief isolation (HF3) and DRAFT header (HF2), then init HF1 packet and state log."""
    hp._check_id(task_id, "task_id")
    hp._check_id(owner, "owner")
    if not stop_after or not stop_after.strip():
        raise WorkflowError("stop_after must be non-empty")

    # HF3 brief isolation check before creating any directory or file
    brief_problems = us.verify_brief_isolation(brief)
    formatted_brief = f"---\ntask_id: {task_id}\nstop_after: {stop_after.strip()}\n---\n{brief.strip()}\n"
    if not brief_problems:
        brief_problems = us.verify_brief_isolation(formatted_brief)
    if brief_problems:
        raise WorkflowError(
            "brief isolation failed",
            exit_code=1,
            details={"problems": brief_problems},
        )

    # HF2 8-line state header validation; initial state must be DRAFT
    if header_text is not None:
        header = hs.parse_header(header_text)
        if header["task_id"] != task_id:
            raise WorkflowError(f"header task_id {header['task_id']!r} != {task_id!r}")
    else:
        header = _build_header(
            task_id=task_id,
            attempt=attempt,
            state="DRAFT",
            current_owner=owner,
            artifact_version=artifact_version,
            updated_at=updated_at or _now(),
            ttl_minutes=ttl_minutes,
            stop_after=stop_after.strip(),
            actor_kind=actor_kind,
        )
    if header["state"] != "DRAFT":
        raise WorkflowError(f"initial state must be DRAFT, got {header['state']!r}")

    slog = state_log_path(root, task_id)
    if os.path.exists(slog):
        raise WorkflowError(f"state log already exists for task: {task_id}")

    manifest = hp.init(root, task_id, owner, brief, stop_after)
    slog, record = _append_state(
        root,
        task_id,
        header,
        event_type="task_started",
        artifact=manifest["entries"][0],
    )
    return {
        "task_id": task_id,
        "manifest": manifest,
        "header": header,
        "state_log_path": slog,
        "state_record": record,
    }


def capture_signal(
    root: str,
    task_id: str,
    text: str,
    *,
    source_platform: str,
    source_id: str,
    captured_at: str,
    strict: bool = False,
) -> tuple[dict, bool]:
    """Wrap external text as DATA ONLY and append to data-plane signals file.

    Returns (record, blocked_by_strict). Even when blocked_by_strict is True,
    the signal is still safely quarantined in signals/<task_id>-untrusted-signals.json.
    """
    pdir = hp.packet_dir(root, task_id)
    if not os.path.isdir(pdir):
        raise WorkflowError(f"packet not found: {task_id}")
    record = us.wrap_signal(
        text,
        source_platform=source_platform,
        source_id=source_id,
        captured_at=captured_at,
    )
    sdir = _signals_dir(root)
    os.makedirs(sdir, exist_ok=True)
    out_path = signals_path(root, task_id)
    us.append_signal(out_path, record)
    blocked = bool(strict and any(f["severity"] == "high" for f in record["findings"]))
    return record, blocked


def submit_artifact(
    root: str,
    task_id: str,
    *,
    owner: str,
    role: str,
    version: str,
    content: bytes,
    ext: str = ".md",
    next_state: Optional[str] = None,
    actor_kind: str = "agent",
    attempt: Optional[int] = None,
    updated_at: Optional[str] = None,
    ttl_minutes: Optional[int] = None,
    blocker: Optional[str] = None,
    next_step: Optional[str] = None,
    attestation_path: Optional[str] = None,
    key_path: Optional[str] = None,
    auth_now: Optional[str] = None,
) -> dict:
    """Validate HF2 transition, record immutable HF1 prompt/output artifact, append state log."""
    if role not in ARTIFACT_ROLES:
        raise WorkflowError(f"submit-artifact only allows roles {ARTIFACT_ROLES}, got {role!r}")
    _, latest = load_state_log(root, task_id)
    prev = latest["header"]

    target_state = next_state or DEFAULT_ROLE_STATE[role]
    if target_state == "PUBLISHED":
        raise WorkflowError("use human-publish to transition a task to PUBLISHED")

    nxt = _build_header(
        task_id=task_id,
        attempt=prev["attempt"] if attempt is None else attempt,
        state=target_state,
        current_owner=owner,
        artifact_version=version,
        updated_at=updated_at or _now(),
        ttl_minutes=prev["ttl_minutes"] if ttl_minutes is None else ttl_minutes,
        stop_after=prev["stop_after"],
        actor_kind=actor_kind,
        blocker=blocker,
        next_step=next_step,
    )
    hs.validate_transition(prev, nxt, actor_kind=actor_kind)

    _verify_optional_auth(
        attestation_path=attestation_path,
        key_path=key_path,
        auth_now=auth_now,
        actor=owner,
        task_id=task_id,
        attempt=nxt["attempt"],
        role=role,
        version=version,
        content=content,
    )

    entry = hp.record_artifact(root, task_id, owner, role, version, content, ext=ext)
    slog, record = _append_state(
        root,
        task_id,
        nxt,
        event_type="artifact_submitted",
        artifact=entry,
    )
    return {
        "task_id": task_id,
        "artifact": entry,
        "header": nxt,
        "state_log_path": slog,
        "state_record": record,
    }


def submit_review(
    root: str,
    task_id: str,
    review_text: str,
    *,
    target_version: str,
    repo: str,
    published_at: str,
    target_role: str = "output",
    review_version: Optional[str] = None,
    next_state: Optional[str] = None,
    actor_kind: str = "agent",
    updated_at: Optional[str] = None,
    ttl_minutes: Optional[int] = None,
    model: Optional[str] = None,
    model_ref: Optional[str] = None,
    revision: Optional[str] = None,
    synthetic: bool = False,
    ext: str = ".md",
    attestation_path: Optional[str] = None,
    key_path: Optional[str] = None,
    auth_now: Optional[str] = None,
) -> dict:
    """Verify HF4 review binding against HF1 manifest, write review artifact, emit task-event."""
    if target_role not in TARGET_ROLES:
        raise WorkflowError(f"invalid target_role: {target_role!r}")

    review = rb.parse_review(review_text)
    _, latest = load_state_log(root, task_id)
    prev = latest["header"]

    pdir = hp.packet_dir(root, task_id)
    manifest = hp._load_manifest(pdir)
    target_entry = _find_manifest_entry(manifest, target_role, target_version)

    target_path = os.path.join(pdir, target_entry["file"])
    _check_no_symlink(target_path, target_entry["file"])
    if not os.path.isfile(target_path):
        raise WorkflowError(f"target artifact missing on disk: {target_entry['file']}")
    actual_sha = _sha256_file(target_path)
    if actual_sha != target_entry["sha256"]:
        raise WorkflowError(f"target artifact sha256 mismatch on disk: {target_entry['file']}")

    # Cross-check review PRODUCER/REVIEWER against manifest owner BEFORE verify_review_binding or any write
    target_owner_raw = target_entry.get("owner")
    if not isinstance(target_owner_raw, str) or not target_owner_raw.strip():
        raise WorkflowError(f"target artifact missing owner in manifest: ({target_role}, {target_version})")
    target_owner = rb.canonical_actor(target_owner_raw)
    if rb.canonical_actor(review["producer"]) != target_owner:
        raise WorkflowError(
            f"review PRODUCER {review['producer']!r} does not match manifest owner {target_owner_raw!r}"
        )
    if rb.canonical_actor(review["reviewer"]) == target_owner:
        raise _ReviewOwnerError(
            f"review REVIEWER {review['reviewer']!r} cannot match manifest owner {target_owner_raw!r}"
        )

    # Binding check against HF1 manifest + latest attempt; forbids self-review and CI
    rb.verify_review_binding(
        review,
        expected_task_id=task_id,
        expected_attempt=prev["attempt"],
        expected_version=target_version,
        expected_sha256=target_entry["sha256"],
    )

    # Generate public-safe task-event BEFORE writing anything
    task_event = rb.to_task_event(
        review,
        repo=repo,
        published_at=published_at,
        model=model,
        model_ref=model_ref,
        revision=revision,
        synthetic=synthetic,
    )
    if task_event.get("state") != "REPORTED":
        raise WorkflowError(f"peer review must emit REPORTED, got {task_event.get('state')!r}")

    rev_ver = review_version or target_version
    desired_state = next_state or DECISION_NEXT_STATE[review["decision"]]
    if desired_state == "PUBLISHED":
        raise WorkflowError("use human-publish to transition a task to PUBLISHED")

    nxt = _build_header(
        task_id=task_id,
        attempt=prev["attempt"],
        state=desired_state,
        current_owner=review["reviewer"],
        artifact_version=rev_ver,
        updated_at=updated_at or published_at,
        ttl_minutes=prev["ttl_minutes"] if ttl_minutes is None else ttl_minutes,
        stop_after=prev["stop_after"],
        actor_kind=actor_kind,
    )
    hs.validate_transition(prev, nxt, actor_kind=actor_kind)

    _verify_optional_auth(
        attestation_path=attestation_path,
        key_path=key_path,
        auth_now=auth_now,
        actor=review["reviewer"],
        task_id=task_id,
        attempt=prev["attempt"],
        role="review",
        version=review_version or target_version,
        content=review_text.encode("utf-8"),
    )

    entry = hp.record_artifact(
        root,
        task_id,
        review["reviewer"],
        "review",
        rev_ver,
        review_text.encode("utf-8"),
        ext=ext,
    )
    slog, record = _append_state(
        root,
        task_id,
        nxt,
        event_type="review_submitted",
        artifact=entry,
        extra={
            "review_decision": review["decision"],
            "target_role": target_role,
            "target_version": target_version,
            "target_sha256": target_entry["sha256"],
            "task_event_id": task_event["event_id"],
        },
    )
    return {
        "task_id": task_id,
        "artifact": entry,
        "review": review,
        "task_event": task_event,
        "header": nxt,
        "state_log_path": slog,
        "state_record": record,
    }


def human_publish(
    root: str,
    task_id: str,
    *,
    owner: str,
    actor_kind: str,
    version: Optional[str] = None,
    note: str = "Approved by human for publication.\n",
    updated_at: Optional[str] = None,
    ttl_minutes: Optional[int] = None,
    ext: str = ".md",
) -> dict:
    """Record human approval and move task from READY_FOR_HUMAN to PUBLISHED."""
    if actor_kind != "human":
        raise WorkflowError("human-publish requires actor_kind='human'")
    hp._check_id(owner, "owner")
    if owner.lower() in NON_HUMAN_OWNERS:
        raise WorkflowError(f"non-human actor {owner!r} may not call human-publish")

    _, latest = load_state_log(root, task_id)
    prev = latest["header"]
    if prev["state"] != "READY_FOR_HUMAN":
        raise WorkflowError(
            f"human-publish requires current state READY_FOR_HUMAN, got {prev['state']!r}"
        )

    approval_version = version or prev["artifact_version"]
    nxt = _build_header(
        task_id=task_id,
        attempt=prev["attempt"],
        state="PUBLISHED",
        current_owner=owner,
        artifact_version=approval_version,
        updated_at=updated_at or _now(),
        ttl_minutes=prev["ttl_minutes"] if ttl_minutes is None else ttl_minutes,
        stop_after=prev["stop_after"],
        actor_kind="human",
    )
    hs.validate_transition(prev, nxt, actor_kind="human")

    entry = hp.record_artifact(
        root,
        task_id,
        owner,
        "approval",
        approval_version,
        note.encode("utf-8"),
        ext=ext,
    )
    slog, record = _append_state(
        root,
        task_id,
        nxt,
        event_type="human_published",
        artifact=entry,
    )
    return {
        "task_id": task_id,
        "artifact": entry,
        "header": nxt,
        "state_log_path": slog,
        "state_record": record,
    }


def audit(root: str, task_id: str, *, now_iso: Optional[str] = None) -> dict:
    """Run HF1 verify + HF2 effective_state + HF3 verify_brief_isolation in one pass."""
    now = now_iso or _now()
    # Validate now_iso eagerly so bad timestamps fail as usage error (exit 2)
    hs.parse_time(now, "now")
    pdir = hp.packet_dir(root, task_id)

    packet_problems = hp.verify(root, task_id)

    state_problems: list[str] = []
    state_info: Optional[dict] = None
    latest_header: Optional[dict] = None
    state_count = 0
    try:
        records, latest = load_state_log(root, task_id)
        state_count = len(records)
        latest_header = latest["header"]
        state_info = hs.effective_state(latest_header, now)
        if state_info["effective_state"] == "STALE":
            state_problems.append(
                f"state is STALE (last_known_state={state_info['last_known_state']}, stale_at={state_info['stale_at']})"
            )
    except (WorkflowError, ValueError, OSError) as exc:
        state_problems.append(str(exc))

    brief_problems: list[str] = []
    brief_file: Optional[str] = None
    try:
        manifest = hp._load_manifest(pdir)
        brief_entries = [e for e in manifest["entries"] if e.get("role") == "brief"]
        if len(brief_entries) != 1:
            brief_problems.append(f"expected exactly 1 brief entry, found {len(brief_entries)}")
        else:
            brief_file = brief_entries[0]["file"]
            bpath = os.path.join(pdir, brief_file)
            _check_no_symlink(bpath, brief_file)
            with open(bpath, encoding="utf-8") as fh:
                brief_text = fh.read()
            brief_problems = us.verify_brief_isolation(brief_text)
    except (hp.PacketError, WorkflowError, ValueError, OSError) as exc:
        brief_problems.append(str(exc))

    signals_summary = {"present": False, "count": 0, "high_severity_count": 0}
    try:
        spath = signals_path(root, task_id)
        if os.path.isfile(spath):
            with open(spath, encoding="utf-8") as fh:
                items = json.load(fh)
            if isinstance(items, list):
                signals_summary = {
                    "present": True,
                    "count": len(items),
                    "high_severity_count": sum(
                        1 for it in items
                        if isinstance(it, dict)
                        and any(f.get("severity") == "high" for f in it.get("findings", []))
                    ),
                }
    except (WorkflowError, ValueError, OSError):
        pass

    ok = not packet_problems and not state_problems and not brief_problems
    return {
        "task_id": task_id,
        "checked_at": now,
        "ok": ok,
        "packet": {
            "ok": not packet_problems,
            "problems": packet_problems,
        },
        "state": {
            "ok": not state_problems,
            "log_entries": state_count,
            "effective_state": state_info["effective_state"] if state_info else None,
            "last_known_state": state_info["last_known_state"] if state_info else None,
            "stale_at": state_info["stale_at"] if state_info else None,
            "latest_header": latest_header,
            "problems": state_problems,
        },
        "brief_isolation": {
            "ok": not brief_problems,
            "file": brief_file,
            "problems": brief_problems,
        },
        "signals": signals_summary,
    }


def _read_text_arg(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    _check_no_symlink(path, path)
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _read_bytes_arg(path: str) -> tuple[bytes, str]:
    if path == "-":
        return sys.stdin.buffer.read(), ".md"
    _check_no_symlink(path, path)
    with open(path, "rb") as fh:
        data = fh.read()
    ext = (os.path.splitext(path)[1] or ".md").lower()
    return data, ext


def _print_json(obj: dict) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("start-task", help="Verify brief & DRAFT header, init HF1 packet & state log")
    s.add_argument("root")
    s.add_argument("task_id")
    s.add_argument("--owner", required=True)
    s.add_argument("--stop-after", required=True)
    bg = s.add_mutually_exclusive_group(required=True)
    bg.add_argument("--brief")
    bg.add_argument("--brief-file")
    s.add_argument("--header-file")
    s.add_argument("--ttl-minutes", type=int, default=60)
    s.add_argument("--attempt", type=int, default=1)
    s.add_argument("--version", default="v1")
    s.add_argument("--updated-at")
    s.add_argument("--actor-kind", default="human", choices=["agent", "human"])

    c = sub.add_parser("capture-signal", help="Wrap external text into data-plane signals JSON")
    c.add_argument("root")
    c.add_argument("task_id")
    c.add_argument("--platform", required=True)
    c.add_argument("--source-id", required=True)
    c.add_argument("--captured-at", required=True)
    tg = c.add_mutually_exclusive_group()
    tg.add_argument("--text")
    tg.add_argument("--input", default="-")
    c.add_argument("--strict", action="store_true")

    a = sub.add_parser("submit-artifact", help="Validate transition and record prompt/output artifact")
    a.add_argument("root")
    a.add_argument("task_id")
    a.add_argument("--owner", required=True)
    a.add_argument("--role", required=True, choices=list(ARTIFACT_ROLES))
    a.add_argument("--version", required=True)
    a.add_argument("--input", required=True, help="file path or - for stdin")
    a.add_argument("--next-state")
    a.add_argument("--actor-kind", default="agent", choices=["agent", "human"])
    a.add_argument("--attempt", type=int)
    a.add_argument("--ttl-minutes", type=int)
    a.add_argument("--updated-at")
    a.add_argument("--blocker")
    a.add_argument("--next-step")
    a.add_argument("--attestation")
    a.add_argument("--key")
    a.add_argument("--auth-now")

    r = sub.add_parser("submit-review", help="Verify review binding, record review, emit task-event")
    r.add_argument("root")
    r.add_argument("task_id")
    r.add_argument("--target-role", default="output", choices=list(TARGET_ROLES))
    r.add_argument("--target-version", required=True)
    r.add_argument("--review-version")
    r.add_argument("--input", required=True, help="review markdown file or - for stdin")
    r.add_argument("--repo", required=True)
    r.add_argument("--published-at", required=True)
    r.add_argument("--next-state")
    r.add_argument("--actor-kind", default="agent", choices=["agent", "human"])
    r.add_argument("--updated-at")
    r.add_argument("--ttl-minutes", type=int)
    r.add_argument("--model")
    r.add_argument("--model-ref")
    r.add_argument("--revision")
    r.add_argument("--synthetic", action="store_true")
    r.add_argument("--attestation")
    r.add_argument("--key")
    r.add_argument("--auth-now")

    h = sub.add_parser("human-publish", help="Human-only READY_FOR_HUMAN -> PUBLISHED approval")
    h.add_argument("root")
    h.add_argument("task_id")
    h.add_argument("--owner", required=True)
    h.add_argument("--actor-kind", required=True)
    h.add_argument("--version")
    ng = h.add_mutually_exclusive_group()
    ng.add_argument("--note")
    ng.add_argument("--input")
    h.add_argument("--updated-at")
    h.add_argument("--ttl-minutes", type=int)

    au = sub.add_parser("audit", help="Run HF1 verify + HF2 effective_state + HF3 brief isolation")
    au.add_argument("root")
    au.add_argument("task_id")
    au.add_argument("--now")

    return p


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.cmd == "start-task":
            brief = args.brief if args.brief is not None else _read_text_arg(args.brief_file)
            header_text = _read_text_arg(args.header_file) if args.header_file else None
            res = start_task(
                args.root,
                args.task_id,
                owner=args.owner,
                brief=brief,
                stop_after=args.stop_after,
                header_text=header_text,
                updated_at=args.updated_at,
                ttl_minutes=args.ttl_minutes,
                attempt=args.attempt,
                artifact_version=args.version,
                actor_kind=args.actor_kind,
            )
            _print_json(res)
            return 0

        if args.cmd == "capture-signal":
            text = args.text if args.text is not None else _read_text_arg(args.input)
            rec, blocked = capture_signal(
                args.root,
                args.task_id,
                text,
                source_platform=args.platform,
                source_id=args.source_id,
                captured_at=args.captured_at,
                strict=args.strict,
            )
            _print_json(rec)
            return 1 if blocked else 0

        if args.cmd == "submit-artifact":
            data, ext = _read_bytes_arg(args.input)
            res = submit_artifact(
                args.root,
                args.task_id,
                owner=args.owner,
                role=args.role,
                version=args.version,
                content=data,
                ext=ext,
                next_state=args.next_state,
                actor_kind=args.actor_kind,
                attempt=args.attempt,
                updated_at=args.updated_at,
                ttl_minutes=args.ttl_minutes,
                blocker=args.blocker,
                next_step=args.next_step,
                attestation_path=args.attestation,
                key_path=args.key,
                auth_now=args.auth_now,
            )
            _print_json(res)
            return 0

        if args.cmd == "submit-review":
            review_text = _read_text_arg(args.input)
            ext = ".md" if args.input == "-" else (os.path.splitext(args.input)[1] or ".md").lower()
            res = submit_review(
                args.root,
                args.task_id,
                review_text,
                target_role=args.target_role,
                target_version=args.target_version,
                review_version=args.review_version,
                repo=args.repo,
                published_at=args.published_at,
                next_state=args.next_state,
                actor_kind=args.actor_kind,
                updated_at=args.updated_at,
                ttl_minutes=args.ttl_minutes,
                model=args.model,
                model_ref=args.model_ref,
                revision=args.revision,
                synthetic=args.synthetic,
                ext=ext,
                attestation_path=args.attestation,
                key_path=args.key,
                auth_now=args.auth_now,
            )
            _print_json(res)
            return 0

        if args.cmd == "human-publish":
            if args.input is not None:
                data, ext = _read_bytes_arg(args.input)
                note = data.decode("utf-8")
            else:
                note = args.note if args.note is not None else "Approved by human for publication.\n"
                ext = ".md"
            res = human_publish(
                args.root,
                args.task_id,
                owner=args.owner,
                actor_kind=args.actor_kind,
                version=args.version,
                note=note,
                updated_at=args.updated_at,
                ttl_minutes=args.ttl_minutes,
                ext=ext,
            )
            _print_json(res)
            return 0

        if args.cmd == "audit":
            report = audit(args.root, args.task_id, now_iso=args.now)
            _print_json(report)
            return 0 if report["ok"] else 1

        raise WorkflowError(f"unknown command: {args.cmd}")
    except WorkflowError as exc:
        err = {"error": str(exc)}
        if exc.details:
            err.update(exc.details)
        print(json.dumps(err, ensure_ascii=False), file=sys.stderr)
        return exc.exit_code
    except (hp.PacketError, rb.ReviewError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
