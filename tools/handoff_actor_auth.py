#!/usr/bin/env python3
"""Local HMAC attestations. Keep each actor's key private and bind keys externally."""
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import sys
import unicodedata


class AuthError(ValueError):
    """An attestation or its expected context is invalid."""


class KeyfileError(ValueError):
    """A key file is inaccessible or unsafe."""


_FIELDS = frozenset(("schema_version", "alg", "actor", "canonical_actor", "task_id", "attempt", "role", "version", "artifact_sha256", "signed_at", "expires_at", "signature"))
_ACTORS = frozenset(("human", "dot", "duet", "claude", "muse", "codex", "gemini"))
_HEX = re.compile(r"[0-9a-fA-F]+\Z")
_MAX_ENVELOPE_BYTES = 64 * 1024
_MAX_KEYFILE_BYTES = 4097
_MAX_TTL_SECONDS = 30 * 24 * 60 * 60


def _canonical_actor(actor):
    if not isinstance(actor, str) or actor != actor.strip() or actor != actor.lower() or actor not in _ACTORS:
        raise AuthError("invalid actor")
    return "claude" if actor == "duet" else actor


def _instant(value):
    if not isinstance(value, str):
        raise AuthError("timestamp must be an ISO 8601 string")
    try:
        dt = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
        if dt.tzinfo is None or dt.utcoffset() is None:
            raise ValueError("timezone required")
        return dt.astimezone(timezone.utc)
    except (ValueError, OverflowError) as exc:
        raise AuthError("invalid timestamp") from exc


def _context(actor, task_id, attempt, role, version, sha):
    canonical = _canonical_actor(actor)
    if any(not _valid_context_text(s) for s in (task_id, role, version)):
        raise AuthError("invalid context")
    if type(attempt) is not int or attempt < 1:
        raise AuthError("attempt must be a positive integer")
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise AuthError("invalid artifact SHA-256")
    return canonical


def _valid_context_text(value):
    return (
        isinstance(value, str)
        and bool(value)
        and value == value.strip()
        and not any(unicodedata.category(char) == "Cc" for char in value)
        and "/" not in value
        and "\\" not in value
        and ".." not in value
    )


def _key(key_bytes):
    if not isinstance(key_bytes, bytes) or len(key_bytes) < 32:
        raise AuthError("key must contain at least 32 bytes")
    return key_bytes


def _payload(envelope):
    return json.dumps(envelope, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("utf-8")


def init_keyfile(path):
    parent_fd = None
    fd = None
    try:
        parent_fd, name = _open_parent_directory(path)
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=parent_fd)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
            raise KeyfileError("key file must be regular and private")
        with os.fdopen(fd, "w", encoding="ascii") as stream:
            fd = None
            stream.write(secrets.token_hex(32) + "\n")
    except (OSError, ValueError) as exc:
        if isinstance(exc, KeyfileError):
            raise
        raise KeyfileError("cannot create key file") from exc
    finally:
        if fd is not None:
            os.close(fd)
        if parent_fd is not None:
            os.close(parent_fd)


def load_key(path):
    parent_fd = None
    fd = None
    try:
        parent_fd, name = _open_parent_directory(path)
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
            raise KeyfileError("key file must be regular and private")
        data = os.read(fd, _MAX_KEYFILE_BYTES + 1)
        if len(data) > _MAX_KEYFILE_BYTES:
            raise KeyfileError("key file is too large")
        value = data.decode("ascii").strip()
        if len(value) < 64 or len(value) > 4096 or len(value) % 2 or not _HEX.fullmatch(value):
            raise KeyfileError("invalid key format")
        return bytes.fromhex(value)
    except (OSError, ValueError, UnicodeError) as exc:
        if isinstance(exc, KeyfileError):
            raise
        raise KeyfileError("cannot read key file") from exc
    finally:
        if fd is not None:
            os.close(fd)
        if parent_fd is not None:
            os.close(parent_fd)


def _open_parent_directory(path):
    """Open a path's parent by walking directory descriptors without following links."""
    raw_path = os.fspath(path)
    if not isinstance(raw_path, str) or not raw_path:
        raise OSError("invalid path")
    normalized = os.path.normpath(raw_path)
    parent, name = os.path.split(normalized)
    if not name or name in (".", ".."):
        raise OSError("invalid file path")
    parent_path = parent or (os.path.sep if os.path.isabs(normalized) else ".")
    resolved_parent = os.path.abspath(parent_path)
    current = os.path.sep
    for part in [item for item in resolved_parent.split(os.path.sep) if item]:
        current = os.path.join(current, part)
        info = os.lstat(current)
        if stat.S_ISLNK(info.st_mode):
            # macOS exposes these standard temporary/system directories via aliases.
            if current in ("/var", "/tmp") and os.path.realpath(current) == "/private" + current:
                resolved_parent = os.path.realpath(current) + resolved_parent[len(current):]
                break
            raise OSError("parent path must not contain symlinks")
        if not stat.S_ISDIR(info.st_mode):
            raise OSError("parent path must contain only directories")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(os.path.sep, flags)
    try:
        parts = [part for part in resolved_parent.split(os.path.sep) if part and part != "."]
        for part in parts:
            next_fd = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        return fd, name
    except BaseException:
        os.close(fd)
        raise


def sign_attestation(*, key_bytes, actor, task_id, attempt, role, version, artifact_sha256, signed_at, ttl_seconds=3600):
    canonical = _context(actor, task_id, attempt, role, version, artifact_sha256)
    start = _instant(signed_at)
    if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= _MAX_TTL_SECONDS:
        raise AuthError("TTL must be between 1 and 2592000 seconds")
    try:
        expires = (start + timedelta(seconds=ttl_seconds)).isoformat().replace("+00:00", "Z")
    except OverflowError as exc:
        raise AuthError("invalid TTL") from exc
    result = {"schema_version": 1, "alg": "HMAC-SHA256", "actor": actor, "canonical_actor": canonical, "task_id": task_id, "attempt": attempt, "role": role, "version": version, "artifact_sha256": artifact_sha256, "signed_at": signed_at, "expires_at": expires}
    result["signature"] = hmac.new(_key(key_bytes), _payload(result), hashlib.sha256).hexdigest()
    return result


def verify_attestation(envelope, *, key_bytes, expected_actor, expected_task_id, expected_attempt, expected_role, expected_version, expected_sha256, now_iso):
    canonical = _context(expected_actor, expected_task_id, expected_attempt, expected_role, expected_version, expected_sha256)
    if not isinstance(envelope, dict) or set(envelope) != _FIELDS:
        raise AuthError("invalid envelope fields")
    signature = envelope["signature"]
    if not isinstance(signature, str) or not re.fullmatch(r"[0-9a-f]{64}", signature):
        raise AuthError("invalid signature")
    unsigned = {k: v for k, v in envelope.items() if k != "signature"}
    try:
        actual = hmac.new(_key(key_bytes), _payload(unsigned), hashlib.sha256).hexdigest()
    except (TypeError, ValueError, OverflowError) as exc:
        raise AuthError("invalid envelope") from exc
    if not hmac.compare_digest(actual, signature):
        raise AuthError("signature mismatch")
    if type(envelope["schema_version"]) is not int or envelope["schema_version"] != 1 or envelope["alg"] != "HMAC-SHA256":
        raise AuthError("unsupported envelope")
    _context(envelope["actor"], envelope["task_id"], envelope["attempt"], envelope["role"], envelope["version"], envelope["artifact_sha256"])
    if (envelope["actor"] != expected_actor or envelope["canonical_actor"] != canonical or _canonical_actor(envelope["actor"]) != canonical or envelope["task_id"] != expected_task_id or envelope["attempt"] != expected_attempt or envelope["role"] != expected_role or envelope["version"] != expected_version or envelope["artifact_sha256"] != expected_sha256):
        raise AuthError("attestation context mismatch")
    start, end, now = _instant(envelope["signed_at"]), _instant(envelope["expires_at"]), _instant(now_iso)
    if not start <= now < end:
        raise AuthError("attestation outside validity period")
    return True


def _unique_object(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError("duplicate JSON key")
        result[k] = v
    return result


def _load_envelope(path):
    fd = None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise AuthError("envelope must be a regular file")
        if info.st_size > _MAX_ENVELOPE_BYTES:
            raise AuthError("envelope is too large")
        chunks = []
        size = 0
        while True:
            chunk = os.read(fd, min(8192, _MAX_ENVELOPE_BYTES + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
            if size > _MAX_ENVELOPE_BYTES:
                raise AuthError("envelope is too large")
        data = b"".join(chunks)
        if data.startswith(b"\xef\xbb\xbf"):
            raise AuthError("UTF-8 BOM is not allowed")
        return json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object)
    except AuthError:
        raise
    except (OSError, ValueError, UnicodeError) as exc:
        raise AuthError("invalid envelope JSON") from exc
    finally:
        if fd is not None:
            os.close(fd)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    init = subs.add_parser("init-key")
    init.add_argument("--key", required=True)
    for command in ("sign", "verify"):
        sub = subs.add_parser(command)
        sub.add_argument("--key", required=True)
        for field in ("actor", "task-id", "role", "version", "sha256"):
            sub.add_argument("--" + field, required=True)
        sub.add_argument("--attempt", required=True, type=int)
        if command == "sign":
            sub.add_argument("--signed-at", required=True)
            sub.add_argument("--ttl-seconds", type=int, default=3600)
        else:
            sub.add_argument("--envelope", required=True)
            sub.add_argument("--now", required=True)
    args = parser.parse_args(argv)
    if args.command != "init-key":
        try:
            _context(args.actor, args.task_id, args.attempt, args.role, args.version, args.sha256)
            _instant(args.signed_at if args.command == "sign" else args.now)
            if args.command == "sign" and not 1 <= args.ttl_seconds <= _MAX_TTL_SECONDS:
                raise AuthError("TTL must be between 1 and 2592000 seconds")
        except AuthError as exc:
            parser.error(str(exc))
    try:
        if args.command == "init-key":
            init_keyfile(args.key)
        else:
            key = load_key(args.key)
            if args.command == "sign":
                envelope = sign_attestation(key_bytes=key, actor=args.actor, task_id=args.task_id, attempt=args.attempt, role=args.role, version=args.version, artifact_sha256=args.sha256, signed_at=args.signed_at, ttl_seconds=args.ttl_seconds)
                print(json.dumps(envelope, sort_keys=True))
            else:
                envelope = _load_envelope(args.envelope)
                verify_attestation(envelope, key_bytes=key, expected_actor=args.actor, expected_task_id=args.task_id, expected_attempt=args.attempt, expected_role=args.role, expected_version=args.version, expected_sha256=args.sha256, now_iso=args.now)
        return 0
    except KeyfileError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except AuthError as exc:
        print(str(exc), file=sys.stderr)
        return 1 if args.command == "verify" else 2


if __name__ == "__main__":
    sys.exit(main())
