#!/usr/bin/env python3
"""One-writer, append-only task packet layout (tasks/<task_id>/).

Every artifact is a new file written with O_EXCL; nothing is ever overwritten.
manifest.json records owner/role/version/sha256 and `verify` re-checks it.
"""
from __future__ import annotations

import argparse
import contextlib
import errno
import fcntl
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unicodedata
from datetime import datetime, timezone

ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
VERSION_RE = re.compile(r"^v[1-9][0-9]{0,3}$")
ROLES = ("brief", "prompt", "output", "review", "approval")
CONFLICT_RE = re.compile(r"\(\d+\)|conflicted copy|\.conflict|\bconflict\b", re.I)
MANIFEST = "manifest.json"
LOCK_FILE = ".packet.lock"
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_MACOS_SYSTEM_SYMLINKS = {
    "/var": "private/var",
    "/tmp": "private/tmp",
    "/etc": "private/etc",
}


class PacketError(ValueError):
    pass


def _check_id(value: str, label: str) -> str:
    if not isinstance(value, str) or not ID_RE.fullmatch(value) or ".." in value:
        raise PacketError(f"invalid {label}: {value!r}")
    return value


def _check_stop_after(stop_after: str) -> str:
    if not isinstance(stop_after, str):
        raise PacketError("stop_after must be non-empty")
    normalized = unicodedata.normalize("NFKC", stop_after)
    visible = "".join(
        ch for ch in normalized
        if not ch.isspace() and unicodedata.category(ch) not in ("Cf", "Cc")
    )
    if not visible:
        raise PacketError("stop_after must be non-empty")
    return stop_after.strip()


def _strip_trailing_sep(path: str) -> str:
    raw = os.fspath(path)
    if not isinstance(raw, str) or not raw:
        raise PacketError(f"invalid path: {path!r}")
    seps = os.sep + (os.altsep or "")
    stripped = raw.rstrip(seps)
    return stripped if stripped else raw[0]


def _is_allowed_system_symlink(path: str, is_final: bool) -> bool:
    if is_final or sys.platform != "darwin":
        return False
    target = _MACOS_SYSTEM_SYMLINKS.get(path)
    if target is None:
        return False
    try:
        return os.readlink(path) == target
    except OSError:
        return False


def _check_no_symlink_components(path: str, label: str = "packet path") -> str:
    stripped = _strip_trailing_sep(path)
    is_abs = stripped.startswith(os.sep) or (bool(os.altsep) and stripped.startswith(os.altsep))
    sep_re = re.escape(os.sep) + (re.escape(os.altsep) if os.altsep else "")
    parts = [part for part in re.split(f"[{sep_re}]+", stripped) if part]
    cur = os.sep if is_abs else ""
    for idx, part in enumerate(parts):
        cur = os.path.join(cur, part) if cur else part
        is_final = idx == len(parts) - 1
        if os.path.islink(cur) and not _is_allowed_system_symlink(cur, is_final):
            raise PacketError(f"symlink not allowed in {label}: {cur}")
    return stripped


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def packet_dir(root: str, task_id: str) -> str:
    _check_id(task_id, "task_id")
    clean_root = _check_no_symlink_components(root, "packet root")
    tasks = os.path.join(clean_root, "tasks")
    if os.path.islink(tasks):
        raise PacketError(f"symlink not allowed in packet root: {tasks}")
    pdir = os.path.join(tasks, task_id)
    if os.path.islink(pdir):
        raise PacketError(f"symlink not allowed in packet dir: {pdir}")
    return pdir


def _read_bytes_nofollow(path: str, label: str = "file") -> bytes:
    if os.path.islink(path):
        raise PacketError(f"symlink not allowed: {label}")
    flags = os.O_RDONLY | _O_NOFOLLOW
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise PacketError(f"symlink not allowed: {label}") from None
        raise
    with os.fdopen(fd, "rb") as fh:
        return fh.read()


def _write_new(path: str, data: bytes) -> None:
    if os.path.islink(path):
        raise PacketError(f"symlink not allowed: {os.path.basename(path)}")
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | _O_NOFOLLOW
    try:
        fd = os.open(path, flags, 0o644)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise PacketError(f"symlink not allowed: {os.path.basename(path)}") from None
        raise
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)


def _load_manifest(pdir: str) -> dict:
    mp = os.path.join(pdir, MANIFEST)
    if os.path.islink(mp):
        raise PacketError("manifest missing or symlink")
    try:
        raw = _read_bytes_nofollow(mp, "manifest")
    except (FileNotFoundError, IsADirectoryError):
        raise PacketError("manifest missing or symlink") from None
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        raise PacketError("malformed manifest")
    return data


def _save_manifest(pdir: str, data: dict) -> None:
    _check_no_symlink_components(pdir, "packet dir")
    mp = os.path.join(pdir, MANIFEST)
    if os.path.islink(mp):
        raise PacketError("symlink not allowed: manifest")
    fd, tmp = tempfile.mkstemp(dir=pdir, prefix=".manifest-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2, sort_keys=True)
            fh.write("\n")
        os.replace(tmp, mp)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _add(pdir: str, manifest: dict, *, owner, role, version, content: bytes, ext: str) -> dict:
    _check_id(owner, "owner")
    if role not in ROLES:
        raise PacketError(f"invalid role: {role!r}")
    if not isinstance(version, str) or not VERSION_RE.fullmatch(version):
        raise PacketError(f"invalid version: {version!r}")
    if not isinstance(ext, str) or not re.fullmatch(r"\.[a-z0-9]{1,8}", ext):
        raise PacketError(f"invalid extension: {ext!r}")
    for e in manifest["entries"]:
        if e["role"] == role and e["version"] == version:
            raise PacketError(f"({role},{version}) already written by {e['owner']}; use a new version")
    seq = len(manifest["entries"]) + 1
    name = f"{seq:02d}-{role}-{version}-{owner}{ext}"
    _write_new(os.path.join(pdir, name), content)
    entry = {
        "file": name, "seq": seq, "role": role, "version": version, "owner": owner,
        "sha256": hashlib.sha256(content).hexdigest(), "created_at": _now(),
    }
    manifest["entries"].append(entry)
    _save_manifest(pdir, manifest)
    return entry


def init(root: str, task_id: str, owner: str, brief: str, stop_after: str) -> dict:
    clean_stop_after = _check_stop_after(stop_after)
    _check_id(owner, "owner")
    pdir = packet_dir(root, task_id)
    os.makedirs(os.path.dirname(pdir), exist_ok=True)
    os.mkdir(pdir)  # exclusive: fails if it already exists
    text = (f"---\ntask_id: {task_id}\nstop_after: {clean_stop_after}\n---\n{brief.strip()}\n")
    manifest = {"task_id": task_id, "entries": []}
    # brief is the read-only baseline: seq 00 by name
    content = text.encode("utf-8")
    _write_new(os.path.join(pdir, f"00-brief-v1-{owner}.md"), content)
    manifest["entries"].append({
        "file": f"00-brief-v1-{owner}.md", "seq": 0, "role": "brief", "version": "v1", "owner": owner,
        "sha256": hashlib.sha256(content).hexdigest(), "created_at": _now(),
    })
    _save_manifest(pdir, manifest)
    return manifest


def record_artifact(root, task_id, owner, role, version, content: bytes, ext=".md") -> dict:
    if role == "brief":
        raise PacketError("brief is written once by init")
    packet_dir(root, task_id)  # Validate the root and task before opening the lock.
    root_fd = os.open(_strip_trailing_sep(root), os.O_RDONLY | _O_NOFOLLOW | getattr(os, "O_DIRECTORY", 0))
    try:
        # All fixed writers lock the stable root even if a task directory is replaced.
        fcntl.flock(root_fd, fcntl.LOCK_EX)
        return _record_artifact_locked(root, task_id, owner, role, version, content, ext)
    finally:
        os.close(root_fd)


def _record_artifact_locked(root, task_id, owner, role, version, content, ext):
    pdir = packet_dir(root, task_id)
    lock_path = os.path.join(pdir, LOCK_FILE)
    # Retain the task lock for writers using the preceding lock protocol.
    dir_fd = os.open(pdir, os.O_RDONLY | _O_NOFOLLOW | getattr(os, "O_DIRECTORY", 0))
    try:
        fcntl.flock(dir_fd, fcntl.LOCK_EX)
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        except OSError as exc:
            if exc.errno == errno.ELOOP or os.path.islink(lock_path):
                raise PacketError(f"symlink not allowed: {LOCK_FILE}") from None
            raise
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise PacketError(f"invalid lock file: {LOCK_FILE}")
            fcntl.flock(fd, fcntl.LOCK_EX)
            manifest = _load_manifest(pdir)
            return _add(pdir, manifest, owner=owner, role=role, version=version, content=content, ext=ext)
        finally:
            os.close(fd)
    finally:
        os.close(dir_fd)


def migrate_offline(root, command, *, legacy_stopped, paths_protected):
    """Run a deployment while holding all known locks; prerequisites are external."""
    if legacy_stopped is not True or paths_protected is not True:
        raise PacketError("migration requires stopped legacy processes and protected paths")
    if not command:
        raise PacketError("migration requires a deployment command")
    clean_root = _check_no_symlink_components(root, "packet root")
    tasks_dir = os.path.join(clean_root, "tasks")
    _check_no_symlink_components(tasks_dir, "tasks directory")
    directory_flags = os.O_RDONLY | _O_NOFOLLOW | getattr(os, "O_DIRECTORY", 0)
    snapshots = []
    with contextlib.ExitStack() as stack:
        def take_lock(path, flags, mode=0o600):
            fd = os.open(path, flags, mode)
            stack.callback(os.close, fd)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise PacketError(f"migration blocked by active writer: {path}") from None
            return fd

        def remember(path, fd):
            info = os.fstat(fd)
            snapshots.append((path, info.st_dev, info.st_ino))

        root_fd = take_lock(clean_root, directory_flags)
        remember(clean_root, root_fd)
        tasks_fd = os.open(tasks_dir, directory_flags)
        stack.callback(os.close, tasks_fd)
        remember(tasks_dir, tasks_fd)
        task_ids = sorted(os.listdir(tasks_dir))
        for task_id in task_ids:
            pdir = packet_dir(clean_root, task_id)
            dir_fd = take_lock(pdir, directory_flags)
            remember(pdir, dir_fd)
            lock_path = os.path.join(pdir, LOCK_FILE)
            lock_fd = take_lock(lock_path, os.O_CREAT | os.O_RDWR | _O_NOFOLLOW | os.O_NONBLOCK)
            if not stat.S_ISREG(os.fstat(lock_fd).st_mode):
                raise PacketError(f"invalid lock file: {lock_path}")
            remember(lock_path, lock_fd)

        def validate():
            _check_no_symlink_components(clean_root, "packet root")
            for path, device, inode in snapshots:
                info = os.stat(path, follow_symlinks=False)
                if (info.st_dev, info.st_ino) != (device, inode):
                    raise PacketError(f"migration path changed: {path}")
            if sorted(os.listdir(tasks_dir)) != task_ids:
                raise PacketError("migration task list changed")
            for task_id in task_ids:
                problems = verify(clean_root, task_id)
                if problems:
                    raise PacketError(f"migration verification failed for {task_id}: {problems}")

        validate()
        result = subprocess.run(command, check=False)
        validate()
        if result.returncode:
            raise PacketError(f"migration command failed with exit status {result.returncode}")


def verify(root: str, task_id: str) -> list:
    """Return a list of problems (empty list means PASS)."""
    _check_id(task_id, "task_id")
    problems = []
    try:
        pdir = packet_dir(root, task_id)
    except PacketError as exc:
        return [str(exc)]
    if not os.path.isdir(pdir):
        return [f"packet not found: {task_id}"]
    try:
        manifest = _load_manifest(pdir)
    except (PacketError, ValueError, OSError) as exc:
        return [str(exc)]
    listed = {}
    seen_rv = {}
    for e in manifest["entries"]:
        listed[e["file"]] = e
        key = (e["role"], e["version"])
        if key in seen_rv:
            problems.append(f"multiple writers for {key}: {seen_rv[key]} and {e['owner']}")
        seen_rv[key] = e["owner"]
    actual = set()
    for name in sorted(os.listdir(pdir)):
        path = os.path.join(pdir, name)
        if os.path.islink(path):
            problems.append(f"symlink not allowed: {name}")
            continue
        if name == MANIFEST:
            continue
        if name == LOCK_FILE and stat.S_ISREG(os.lstat(path).st_mode):
            continue
        if name.startswith(".manifest-"):
            problems.append(f"leftover temp file: {name}")
            continue
        if CONFLICT_RE.search(name):
            problems.append(f"sync conflict file: {name}")
            continue
        actual.add(name)
        if name not in listed:
            problems.append(f"unregistered file: {name}")
    for name, e in listed.items():
        path = os.path.join(pdir, name)
        if name not in actual:
            problems.append(f"missing file: {name}")
            continue
        try:
            digest = hashlib.sha256(_read_bytes_nofollow(path, name)).hexdigest()
        except PacketError as exc:
            problems.append(str(exc))
            continue
        if digest != e["sha256"]:
            problems.append(f"sha256 mismatch: {name}")
    return problems


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("init")
    a.add_argument("root"); a.add_argument("task_id")
    a.add_argument("--owner", required=True); a.add_argument("--brief", required=True)
    a.add_argument("--stop-after", required=True)
    b = sub.add_parser("record-artifact")
    b.add_argument("root"); b.add_argument("task_id")
    b.add_argument("--owner", required=True)
    b.add_argument("--role", required=True, choices=[r for r in ROLES if r != "brief"])
    b.add_argument("--version", required=True)
    b.add_argument("--input", required=True, help="file path or - for stdin")
    c = sub.add_parser("verify")
    c.add_argument("root"); c.add_argument("task_id")
    d = sub.add_parser("migrate-offline", help="run deployment with packet locks held")
    d.add_argument("root")
    d.add_argument("--legacy-stopped", action="store_true", required=True,
                   help="attest all legacy processes and launch sources are stopped")
    d.add_argument("--paths-protected", action="store_true", required=True,
                   help="attest lock paths cannot be replaced during migration")
    d.add_argument("command", nargs=argparse.REMAINDER, help="deployment command after --")
    args = p.parse_args(argv)
    try:
        if args.cmd == "init":
            init(args.root, args.task_id, args.owner, args.brief, args.stop_after)
            print("initialized", args.task_id)
        elif args.cmd == "record-artifact":
            if args.input == "-":
                data, ext = sys.stdin.buffer.read(), ".md"
            else:
                data = _read_bytes_nofollow(args.input, "input")
                ext = (os.path.splitext(args.input)[1] or ".md").lower()
            entry = record_artifact(args.root, args.task_id, args.owner, args.role, args.version, data, ext)
            print(entry["file"], entry["sha256"])
        elif args.cmd == "migrate-offline":
            command = args.command[1:] if args.command[:1] == ["--"] else args.command
            migrate_offline(args.root, command, legacy_stopped=args.legacy_stopped,
                            paths_protected=args.paths_protected)
            print("migration completed; keep legacy writers disabled")
        else:
            problems = verify(args.root, args.task_id)
            for line in problems:
                print("FAIL:", line, file=sys.stderr)
            if problems:
                return 1
            print("PASS")
    except (PacketError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
