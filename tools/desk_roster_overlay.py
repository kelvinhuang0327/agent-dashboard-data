"""Keep an exact local task edition visible when newer sources omit old rows."""
import hashlib
import json
import os
from pathlib import Path

from .desk_rounds import _unique

HISTORY_FILE = "task-history-650.json"
HISTORY_FILE_SHA256 = "7f540ac012342c5c4d5d86dec759c8d8f50f9d11c6139bde3516fc8a962c5585"
HISTORY_ROWS_SHA256 = "6225f4f24f1bbf73742e39dff854655dd01a4f427056daa711144676a3dd123b"


def _read_history(path: Path):
    """Read only the pinned owner-private 650-task reconstruction."""
    if path.is_symlink() or not path.is_file():
        raise ValueError("task history is not a regular file")
    stat = path.stat()
    if stat.st_uid != os.getuid() or stat.st_mode & 0o077 or stat.st_size > 10_000_000:
        raise ValueError("task history must be owner-private and bounded")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != HISTORY_FILE_SHA256:
        raise ValueError("task history file pin mismatch")
    data = json.loads(raw, object_pairs_hook=_unique)
    if (not isinstance(data, dict) or data.get("format") != 1
            or data.get("rows_sha256") != HISTORY_ROWS_SHA256
            or data.get("reconstruction", {}).get("verified_identity_union") is not True
            or not isinstance(data.get("rows"), list)):
        raise ValueError("task history envelope mismatch")
    tasks = [row for row in data["rows"] if isinstance(row, dict) and row.get("kind", "task") == "task"]
    if len(tasks) != 650 or len({(row.get("repo"), row.get("code")) for row in tasks}) != 650:
        raise ValueError("task history identity count mismatch")
    return data["rows"]


def merge(feed, historical_rows):
    """Overlay current observations on the pinned roster; missing rows remain last-known."""
    if not isinstance(feed, dict) or not isinstance(feed.get("rows"), list):
        raise ValueError("invalid current task feed")
    current = {}
    other = []
    for row in feed["rows"]:
        if not isinstance(row, dict):
            raise ValueError("invalid task feed row")
        if row.get("kind", "task") != "task":
            other.append(row)
            continue
        key = row.get("repo"), row.get("code")
        if not all(isinstance(value, str) and value for value in key) or key in current:
            raise ValueError("ambiguous current task identity")
        current[key] = row

    merged, seen = [], set()
    for old in historical_rows:
        if not isinstance(old, dict) or old.get("kind", "task") != "task":
            continue
        key = old.get("repo"), old.get("code")
        if not all(isinstance(value, str) and value for value in key) or key in seen:
            raise ValueError("ambiguous historical task identity")
        seen.add(key)
        latest = current.pop(key, None)
        if latest is not None:
            row = dict(latest)
            if row.get("state") == "last" and not row.get("last_state"):
                row["last_state"] = old.get("state", "unknown")
        else:
            row = dict(old)
            prior = row.get("state", "unknown")
            if prior != "withdrawn":
                row["state"] = "last"
            row["last_state"] = prior
            row["note"] = "650 筆釘定歷史底冊中有此任務；目前來源沒有較新的逐項回報。"
        merged.append(row)

    # New current tasks are retained as their own entries; they never change the pinned roster count.
    merged.extend(current.values())
    merged.extend(other)
    repos = set(feed.get("repos", []))
    repos.update(row["repo"] for row in merged if isinstance(row.get("repo"), str))
    result = dict(feed, rows=merged, repos=sorted(repos), historical_edition=650)
    return result


def apply_if_present(feed, folder: Path):
    path = folder / HISTORY_FILE
    if not path.exists() and not path.is_symlink():
        return feed
    merged = merge(feed, _read_history(path))
    from .desk_history_corrections import apply
    return apply(merged, folder / "history-corrections.json")
