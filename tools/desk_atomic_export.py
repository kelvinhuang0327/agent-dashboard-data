"""Validated, no-overwrite export for one locally selected report slot."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SLOTS = ("codex", "claude1", "claude2", "gemini")
_PROVIDER = {"codex": "codex", "claude1": "claude", "claude2": "claude", "gemini": "gemini"}
_IDENTITY_FIELDS = ("repo", "task_id", "attempt", "revision", "scope", "observed_at", "source_ref")
CONVERTER_TIMEOUT_SECONDS = 60


def _canonical_json(value: Any) -> bytes:
    try:
        encoded = json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
        json.loads(encoded)
        return encoded
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError("export must contain only JSON values") from exc


def _private_export_dir(slot: str, value: str | os.PathLike[str]) -> Path:
    directory = Path(value)
    if not directory.is_absolute() or directory.name != f"{slot}-exports":
        raise ValueError("an explicit absolute slot export directory is required")
    try:
        info = directory.lstat()
    except OSError as exc:
        raise ValueError("private export directory is unavailable") from exc
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise ValueError("private export directory must be a real directory")
    if not info.st_mode & stat.S_IWUSR or info.st_mode & 0o077:
        raise ValueError("private export directory must be owner-writable and owner-only")
    getuid = getattr(os, "getuid", None)
    if getuid is not None and info.st_uid != getuid():
        raise ValueError("private export directory must belong to the current user")
    return directory


def _candidate_root(value: str | os.PathLike[str] | None) -> Path:
    root = Path(value) if value is not None else Path(__file__).resolve().parents[1]
    root = root.resolve(strict=True)
    if not (root / "tools" / "desk_auto_reports.py").is_file():
        raise ValueError("candidate desk_auto_reports.py is unavailable")
    return root


def _converted_event(
    root: Path, slot: str, raw: dict[str, Any], owner: str | None
) -> dict[str, Any]:
    published = datetime.now(UTC).isoformat(timespec="seconds")
    request = _canonical_json({"slot": slot, "raw": raw, "owner": owner, "published": published})
    program = r"""import json,sys
from tools.desk_auto_reports import convert
from tools.desk_inbox_bridge import _safe_event
from tools.task_events import validate_event
request=json.load(sys.stdin)
event=convert(request["slot"],request["raw"],request["published"],request["owner"])
validate_event(_safe_event(event))
sys.stdout.write(json.dumps(event,ensure_ascii=False,sort_keys=True,allow_nan=False))
"""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(root)
    try:
        result = subprocess.run(
            [sys.executable, "-B", "-c", program],
            cwd=root,
            env=env,
            input=request.decode("utf-8"),
            text=True,
            capture_output=True,
            check=False,
            timeout=CONVERTER_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("candidate converter timed out") from exc
    if result.returncode:
        raise ValueError("candidate converter rejected the export")
    try:
        event = json.loads(result.stdout)
    except (json.JSONDecodeError, TypeError) as exc:
        raise ValueError("candidate converter returned an invalid event") from exc
    if not isinstance(event, dict):
        raise ValueError("candidate converter returned an invalid event")
    return event


def _identity(event: dict[str, Any]) -> bytes:
    values = [event.get(name) for name in _IDENTITY_FIELDS]
    if any(value is None or value == "" for value in values):
        raise ValueError("task identity, scope, revision and observation are required")
    if any(
        isinstance(value, str) and value.strip().lower() in {"unknown", "none"} for value in values
    ):
        raise ValueError("task identity, scope, revision and observation must be explicit")
    return _canonical_json(values)


def write_export(
    slot: str,
    raw: dict[str, Any],
    *,
    owner: str | None,
    export_dir: str | os.PathLike[str],
    candidate_root: str | os.PathLike[str] | None = None,
) -> tuple[str, Path]:
    """Create one validated JSON export; identical retries return ``duplicate``.

    When this module is installed under candidate ``tools/``, the candidate root
    is discovered from the module path. Tests and isolated callers may pass an
    explicit candidate_root; no machine path is embedded in the module.
    """
    if slot not in SLOTS:
        raise ValueError("wrong export slot")
    if not isinstance(raw, dict) or raw.get("synthetic") or raw.get("is_synthetic"):
        raise ValueError("synthetic or malformed exports are refused")
    if raw.get("source_provider") != _PROVIDER[slot]:
        raise ValueError("wrong export source")
    directory = _private_export_dir(slot, export_dir)
    event = _converted_event(_candidate_root(candidate_root), slot, raw, owner)
    identity = _identity(event)
    payload = _canonical_json(raw)
    name_hash = hashlib.sha256(slot.encode("utf-8") + b"\0" + identity).hexdigest()
    destination = directory / (name_hash + ".json")

    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", prefix=".desk-export-", suffix=".tmp", dir=directory, delete=False
        ) as temporary:
            temporary_name = temporary.name
            os.chmod(temporary_name, 0o600)
            temporary.write(payload)
            temporary.flush()
            os.fsync(temporary.fileno())
        try:
            os.link(temporary_name, destination)
        except FileExistsError:
            try:
                info = destination.lstat()
                if not stat.S_ISREG(info.st_mode) or destination.read_bytes() != payload:
                    raise ValueError("existing export conflicts with this task identity")
            except OSError as exc:
                raise ValueError("existing export cannot be verified") from exc
            return "duplicate", destination
        except OSError as exc:
            raise ValueError("filesystem does not support atomic no-overwrite export") from exc
        return "created", destination
    finally:
        if temporary_name is not None:
            with suppress(FileNotFoundError):
                os.unlink(temporary_name)
