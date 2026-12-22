#!/usr/bin/env python3
"""Multi-agent handoff claim and lease bridge over tools.claims.Coordinator.

Keys every handoff lock as ``<task_id>:<artifact_version>`` and pins the
SQLite coordinator identity via an external identity file (fail-closed).
Never modifies tools/claims.py and never dispatches external side effects.
"""

import argparse
import errno
import json
import os
import re
import sqlite3
import stat
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Sequence, Tuple

if __package__ in (None, ""):
    from claims import ClaimError, Coordinator
else:
    from tools.claims import ClaimError, Coordinator

Clock = Callable[[], float]

TASK_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}")
ARTIFACT_VERSION_RE = re.compile(r"v[1-9][0-9]{0,8}")
AGENT_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
IDEMPOTENCY_KEY_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:@#/-]{0,127}")
IDENTITY_RE = re.compile(r"[0-9a-f]{32}")

_LEASE_FIELDS = ("task", "holder", "generation", "lease_id", "expires_at")
_LEASE_META_FIELDS = ("task_id", "artifact_version", "coordinator_identity")
_ALLOWED_LEASE_KEYS = frozenset(_LEASE_FIELDS) | frozenset(_LEASE_META_FIELDS)
_DEFAULT_TTL = 300
_MAX_IDENTITY_BYTES = 128


def _validate_pattern(value: Any, pattern: re.Pattern, label: str) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f"invalid_{label}")
    return value


def validate_task_id(task_id: Any) -> str:
    return _validate_pattern(task_id, TASK_ID_RE, "task_id")


def validate_artifact_version(artifact_version: Any) -> str:
    return _validate_pattern(artifact_version, ARTIFACT_VERSION_RE, "artifact_version")


def validate_agent_id(agent_id: Any) -> str:
    return _validate_pattern(agent_id, AGENT_ID_RE, "agent_id")


def validate_idempotency_key(idempotency_key: Any) -> str:
    return _validate_pattern(idempotency_key, IDEMPOTENCY_KEY_RE, "idempotency_key")


def build_claim_key(task_id: str, artifact_version: str) -> str:
    """Validate task_id and artifact_version (vN) and return ``task_id:artifact_version``."""
    tid = validate_task_id(task_id)
    ver = validate_artifact_version(artifact_version)
    key = f"{tid}:{ver}"
    if len(key) > 128:
        raise ValueError("invalid_claim_key")
    return key


def _normalize_path(value: Any, label: str, *, allow_empty_error_as_claim: bool = False) -> Path:
    if not isinstance(value, (str, os.PathLike)):
        raise ValueError(f"invalid_{label}")
    text = os.fspath(value)
    if not isinstance(text, str) or text == "":
        if allow_empty_error_as_claim:
            raise ClaimError("unsafe_path")
        raise ValueError(f"invalid_{label}")
    return Path(text).absolute()


def _read_identity_file(identity_path: Path) -> str:
    if identity_path.is_symlink():
        raise ClaimError("unsafe_identity_path")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(identity_path), flags)
    except FileNotFoundError:
        raise ClaimError("missing_identity_file")
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ClaimError("unsafe_identity_path")
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ClaimError("unsafe_identity_path")
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, _MAX_IDENTITY_BYTES + 1 - total)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > _MAX_IDENTITY_BYTES:
                raise ClaimError("invalid_identity_file")
    finally:
        os.close(fd)
    raw = b"".join(chunks)
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError as exc:
        raise ClaimError("invalid_identity_file") from exc
    if text.endswith("\n"):
        text = text[:-1]
    if not IDENTITY_RE.fullmatch(text):
        raise ClaimError("invalid_identity_file")
    return text


def _write_identity_file_exclusive(identity_path: Path, identity: str) -> str:
    if not IDENTITY_RE.fullmatch(identity):
        raise ClaimError("invalid_coordinator")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(identity_path), flags, 0o600)
    except FileExistsError:
        existing = _read_identity_file(identity_path)
        if existing != identity:
            raise ClaimError("coordinator_changed")
        return existing
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ClaimError("unsafe_identity_path")
        raise
    try:
        data = (identity + "\n").encode("ascii")
        view = memoryview(data)
        written = 0
        while written < len(data):
            written += os.write(fd, view[written:])
        os.fsync(fd)
    finally:
        os.close(fd)
    return identity


def open_coordinator(
    db_path: Any,
    identity_file: Any,
    *,
    clock: Clock = time.time,
    allow_create: bool = False,
) -> Coordinator:
    """Open Coordinator pinned to ``identity_file``.

    Only initializes the DB and writes ``identity_file`` when ``allow_create``
    is True, ``identity_file`` does not exist, and ``db_path`` does not already
    contain data. All subsequent opens pass ``expected_identity`` fail-closed.
    """
    if isinstance(db_path, str) and db_path in ("", ":memory:"):
        raise ClaimError("unsafe_path")
    db = _normalize_path(db_path, "db_path", allow_empty_error_as_claim=True)
    id_path = _normalize_path(identity_file, "identity_file")

    if db.is_symlink():
        raise ClaimError("unsafe_path")
    if id_path.is_symlink():
        raise ClaimError("unsafe_identity_path")

    if id_path.exists():
        pinned = _read_identity_file(id_path)
        return Coordinator(db, clock=clock, expected_identity=pinned)

    if not allow_create:
        raise ClaimError("missing_identity_file")

    if db.exists() and (not db.is_file() or db.stat().st_size > 0):
        raise ClaimError("missing_identity_file")

    if not id_path.parent.is_dir():
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(id_path.parent))

    coord = Coordinator(db, clock=clock)
    _write_identity_file_exclusive(id_path, coord.identity)
    return coord


def _extract_lease(
    lease: Any,
    task_id: str,
    artifact_version: str,
    expected_identity: str,
) -> Dict[str, Any]:
    if not isinstance(lease, dict):
        raise ClaimError("invalid_lease")
    keys = set(lease.keys())
    if not set(_LEASE_FIELDS).issubset(keys) or not keys.issubset(_ALLOWED_LEASE_KEYS):
        raise ClaimError("invalid_lease")
    if "task_id" in lease and lease["task_id"] != task_id:
        raise ClaimError("fenced")
    if "artifact_version" in lease and lease["artifact_version"] != artifact_version:
        raise ClaimError("fenced")
    if "coordinator_identity" in lease and lease["coordinator_identity"] != expected_identity:
        raise ClaimError("coordinator_changed")
    expected_task = f"{task_id}:{artifact_version}"
    if lease["task"] != expected_task:
        raise ClaimError("fenced")
    return {field: lease[field] for field in _LEASE_FIELDS}


def _enrich(
    payload: Dict[str, Any],
    task_id: str,
    artifact_version: str,
    coordinator_identity: str,
) -> Dict[str, Any]:
    out = dict(payload)
    out["task_id"] = task_id
    out["artifact_version"] = artifact_version
    out["coordinator_identity"] = coordinator_identity
    return out


def acquire_handoff_claim(
    db_path: Any,
    identity_file: Any,
    task_id: str,
    artifact_version: str,
    agent_id: str,
    ttl: int = _DEFAULT_TTL,
    expected_generation: int = 0,
    *,
    clock: Clock = time.time,
) -> Dict[str, Any]:
    """Acquire a handoff lease for ``task_id:artifact_version``."""
    tid = validate_task_id(task_id)
    ver = validate_artifact_version(artifact_version)
    holder = validate_agent_id(agent_id)
    key = build_claim_key(tid, ver)
    coord = open_coordinator(db_path, identity_file, clock=clock, allow_create=True)
    lease = coord.claim(key, holder, ttl, expected_generation=expected_generation)
    return _enrich(lease, tid, ver, coord.identity)


def renew_handoff_claim(
    db_path: Any,
    identity_file: Any,
    task_id: str,
    artifact_version: str,
    lease: Dict[str, Any],
    ttl: int = _DEFAULT_TTL,
    *,
    clock: Clock = time.time,
) -> Dict[str, Any]:
    """Renew an active handoff lease, rotating its lease_id token."""
    tid = validate_task_id(task_id)
    ver = validate_artifact_version(artifact_version)
    coord = open_coordinator(db_path, identity_file, clock=clock, allow_create=False)
    raw_lease = _extract_lease(lease, tid, ver, coord.identity)
    renewed = coord.renew(raw_lease, ttl)
    return _enrich(renewed, tid, ver, coord.identity)


def complete_handoff_claim(
    db_path: Any,
    identity_file: Any,
    task_id: str,
    artifact_version: str,
    lease: Dict[str, Any],
    idempotency_key: str,
    result: Any,
    *,
    clock: Clock = time.time,
) -> Dict[str, Any]:
    """Complete a handoff claim with idempotent receipt verification."""
    tid = validate_task_id(task_id)
    ver = validate_artifact_version(artifact_version)
    idem_key = validate_idempotency_key(idempotency_key)
    coord = open_coordinator(db_path, identity_file, clock=clock, allow_create=False)
    raw_lease = _extract_lease(lease, tid, ver, coord.identity)
    receipt = coord.complete(raw_lease, idem_key, result)
    return _enrich(receipt, tid, ver, coord.identity)


def release_handoff_claim(
    db_path: Any,
    identity_file: Any,
    task_id: str,
    artifact_version: str,
    lease: Dict[str, Any],
    *,
    clock: Clock = time.time,
) -> Dict[str, Any]:
    """Release an active handoff lease so another agent can take over at generation + 1."""
    tid = validate_task_id(task_id)
    ver = validate_artifact_version(artifact_version)
    key = build_claim_key(tid, ver)
    coord = open_coordinator(db_path, identity_file, clock=clock, allow_create=False)
    raw_lease = _extract_lease(lease, tid, ver, coord.identity)
    coord.release(raw_lease)
    status = coord.status(key)
    return _enrich(status, tid, ver, coord.identity)


def inspect_handoff_claim(
    db_path: Any,
    identity_file: Any,
    task_id: str,
    artifact_version: str,
    *,
    idempotency_key: Optional[str] = None,
    clock: Clock = time.time,
) -> Dict[str, Any]:
    """Inspect current claim status (never discloses lease_id) and optional receipt."""
    tid = validate_task_id(task_id)
    ver = validate_artifact_version(artifact_version)
    idem_key = None if idempotency_key is None else validate_idempotency_key(idempotency_key)
    key = build_claim_key(tid, ver)
    coord = open_coordinator(db_path, identity_file, clock=clock, allow_create=False)
    status = coord.status(key)
    out = _enrich(status, tid, ver, coord.identity)
    if idem_key is not None:
        out["receipt"] = coord.receipt(key, idem_key)
    return out


class _JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        _emit({"error": "invalid_arguments", "detail": message}, stream=sys.stderr)
        raise SystemExit(2)


def _unique_object_pairs(pairs: Sequence[Tuple[str, Any]]) -> Dict[str, Any]:
    obj: Dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key: {key!r}")
        obj[key] = value
    return obj


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"invalid JSON constant: {token}")


def _load_json(raw: str, label: str) -> Any:
    try:
        return json.loads(
            raw,
            object_pairs_hook=_unique_object_pairs,
            parse_constant=_reject_json_constant,
        )
    except ValueError as exc:
        raise ValueError(f"invalid_{label}_json: {exc}") from exc


def _load_json_arg(inline: Optional[str], file_path: Optional[str], label: str) -> Any:
    if inline is not None:
        return _load_json(inline, label)
    assert file_path is not None
    raw = Path(file_path).read_text(encoding="utf-8")
    return _load_json(raw, label)


def _emit(payload: Dict[str, Any], stream: Any = None) -> None:
    target = sys.stdout if stream is None else stream
    target.write(json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n")


def _add_common_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--db", required=True, help="Path to dedicated coordinator SQLite file")
    parser.add_argument("--identity-file", required=True, help="Path to coordinator identity pin file")
    parser.add_argument("--task-id", required=True, help="Task identifier")
    parser.add_argument("--artifact-version", required=True, help="Artifact version (vN)")


def _add_lease_args(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--lease-json", help="Lease object as inline JSON")
    group.add_argument("--lease-file", help="Path to JSON file containing the lease object")


def _build_parser() -> _JsonArgumentParser:
    parser = _JsonArgumentParser(
        prog="handoff_lease",
        description="Multi-agent handoff claim and lease CLI over tools.claims.Coordinator.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_acquire = sub.add_parser("acquire", help="Acquire a handoff lease")
    _add_common_args(p_acquire)
    p_acquire.add_argument("--agent-id", required=True, help="Claiming agent identifier")
    p_acquire.add_argument("--ttl", type=int, default=_DEFAULT_TTL, help="Lease TTL in seconds (1..3600)")
    p_acquire.add_argument(
        "--expected-generation",
        type=int,
        default=0,
        help="Expected current generation (default 0)",
    )

    p_renew = sub.add_parser("renew", help="Renew an active handoff lease")
    _add_common_args(p_renew)
    _add_lease_args(p_renew)
    p_renew.add_argument("--ttl", type=int, default=_DEFAULT_TTL, help="New TTL in seconds (1..3600)")

    p_complete = sub.add_parser("complete", help="Complete a handoff lease with an idempotent receipt")
    _add_common_args(p_complete)
    _add_lease_args(p_complete)
    p_complete.add_argument("--idempotency-key", required=True, help="Unique completion idempotency key")
    result_group = p_complete.add_mutually_exclusive_group(required=True)
    result_group.add_argument("--result-json", help="Result payload as inline JSON")
    result_group.add_argument("--result-file", help="Path to JSON file containing the result payload")

    p_release = sub.add_parser("release", help="Release an active handoff lease")
    _add_common_args(p_release)
    _add_lease_args(p_release)

    p_status = sub.add_parser("status", help="Inspect claim status without disclosing lease_id")
    _add_common_args(p_status)
    p_status.add_argument("--idempotency-key", default=None, help="Optional idempotency key to include receipt")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "acquire":
            out = acquire_handoff_claim(
                args.db,
                args.identity_file,
                args.task_id,
                args.artifact_version,
                args.agent_id,
                ttl=args.ttl,
                expected_generation=args.expected_generation,
            )
        elif args.command == "renew":
            lease = _load_json_arg(args.lease_json, args.lease_file, "lease")
            out = renew_handoff_claim(
                args.db,
                args.identity_file,
                args.task_id,
                args.artifact_version,
                lease,
                ttl=args.ttl,
            )
        elif args.command == "complete":
            lease = _load_json_arg(args.lease_json, args.lease_file, "lease")
            result = _load_json_arg(args.result_json, args.result_file, "result")
            out = complete_handoff_claim(
                args.db,
                args.identity_file,
                args.task_id,
                args.artifact_version,
                lease,
                args.idempotency_key,
                result,
            )
        elif args.command == "release":
            lease = _load_json_arg(args.lease_json, args.lease_file, "lease")
            out = release_handoff_claim(
                args.db,
                args.identity_file,
                args.task_id,
                args.artifact_version,
                lease,
            )
        elif args.command == "status":
            out = inspect_handoff_claim(
                args.db,
                args.identity_file,
                args.task_id,
                args.artifact_version,
                idempotency_key=args.idempotency_key,
            )
        else:
            raise ValueError(f"unknown_command: {args.command}")
    except ClaimError as exc:
        _emit({"error": str(exc)}, stream=sys.stderr)
        return 1
    except sqlite3.Error as exc:
        _emit({"error": "sqlite_error", "detail": str(exc)}, stream=sys.stderr)
        return 1
    except (ValueError, OSError) as exc:
        _emit({"error": "invalid_input_or_io", "detail": str(exc)}, stream=sys.stderr)
        return 2
    _emit(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
