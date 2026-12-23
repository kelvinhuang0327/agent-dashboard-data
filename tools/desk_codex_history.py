"""Read bounded Codex lifecycle records for a manually refreshed local summary."""
import argparse
import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .desk_snapshot import digest, write_once
from .desk_rounds import clean
from .validate import _stamp, _unique

LIMIT = 16 * 1024 * 1024
ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
EVENTS = {"task_started": "started", "task_complete": "completed", "turn_aborted": "interrupted"}


def observe(file, sessions, limit=LIMIT):
    """Read only explicit turn lifecycle markers, never messages or tool outputs."""
    if file.is_symlink() or not file.is_file() or not file.resolve().is_relative_to(sessions.resolve()):
        raise ValueError("untrusted conversation source")
    before = file.stat()
    with file.open("rb") as stream:
        start = max(0, before.st_size - limit)
        stream.seek(start)
        if start:
            stream.readline()  # Do not parse a partial JSONL record.
        raw = stream.read(before.st_size - stream.tell())
        if raw and not raw.endswith(b"\n"):
            raise ValueError("incomplete lifecycle source")
        lines = raw.splitlines()
    after = file.stat()
    if (before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns):
        raise ValueError("source changed during observation")
    event = None
    for line in lines:
        if not any(token in line for token in (b'"task_started"', b'"task_complete"', b'"turn_aborted"')):
            continue
        try:
            row = json.loads(line)
            data = row.get("payload") or {}
            kind = data.get("type")
            at = row.get("timestamp")
            if row.get("type") == "event_msg" and kind in EVENTS and isinstance(at, str):
                _stamp(at)
                event = {"state": EVENTS[kind], "event_at": at}
        except (ValueError, TypeError, AttributeError):
            continue
    return event


def capture(config, codex_home, now):
    _stamp(now)
    if config.get("format") != 1 or not isinstance(config.get("threads"), list):
        raise ValueError("invalid conversation list")
    db = codex_home / "state_5.sqlite"
    sessions = codex_home / "sessions"
    if db.is_symlink() or not db.is_file() or not sessions.is_dir():
        raise ValueError("Codex source unavailable")
    rows, seen = [], set()
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
        conn.execute("PRAGMA query_only=ON")
        for item in config["threads"]:
            key, label = item["id"], clean(item["label"], 80)
            if not isinstance(key, str) or not ID.fullmatch(key) or key in seen or not label:
                raise ValueError("invalid conversation identity")
            seen.add(key)
            row: dict[str, Any] = {"key": hashlib.sha256(key.encode()).hexdigest(), "label": label}
            try:
                found = conn.execute("SELECT rollout_path FROM threads WHERE id=? AND archived=0", (key,)).fetchall()
                if len(found) != 1:
                    raise ValueError("conversation unavailable")
                event = observe(Path(found[0][0]), sessions)
                row.update(event or {"state": "unknown", "event_at": None})
            except (OSError, ValueError, sqlite3.Error):
                row.update(state="unknown", event_at=None)
            rows.append(row)
    body = {"format": 1, "checked_at": now, "rows": rows}
    return {"body": body, "sha256": digest(body)}


def validated(file):
    if file.is_symlink() or not file.is_file() or file.stat().st_uid != os.getuid() or file.stat().st_mode & 0o077:
        raise ValueError("untrusted conversation summary")
    value = json.loads(file.read_text(), object_pairs_hook=_unique)
    body = value["body"]
    if value["sha256"] != digest(body) or body["format"] != 1:
        raise ValueError("invalid conversation summary")
    _stamp(body["checked_at"])
    for row in body["rows"]:
        if (not re.fullmatch(r"[0-9a-f]{64}", row["key"]) or not clean(row["label"], 80)
                or row["state"] not in ("started", "completed", "interrupted", "unknown")):
            raise ValueError("invalid row")
        if row["event_at"] is not None:
            _stamp(row["event_at"])
    return body


def refresh(folder, codex_home=None):
    if folder.is_symlink() or not folder.is_dir() or folder.stat().st_uid != os.getuid() or folder.stat().st_mode & 0o077:
        raise ValueError("private directory required")
    file = folder / "codex-conversations.json"
    if file.is_symlink() or not file.is_file() or file.stat().st_uid != os.getuid() or file.stat().st_mode & 0o077:
        raise ValueError("private configuration required")
    config = json.loads(file.read_text(), object_pairs_hook=_unique)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    value = capture(config, codex_home or Path.home() / ".codex", now)
    target = folder / "codex-conversation-status.json"
    write_once(target, json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    target.chmod(0o600)
    return value["body"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, required=True)
    args = parser.parse_args()
    value = refresh(args.folder)
    print("已核對 %d 個 Codex 對話，實際時間 %s" % (len(value["rows"]), value["checked_at"]))


if __name__ == "__main__":
    main()
