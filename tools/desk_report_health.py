"""Read-only health summary for the four configured local report slots."""
from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

from .desk_auto_reports import SLOTS, convert
from .desk_rounds import ERRORS, read
from .validate import _unique


def export_health(folder, repos, owner, *, enabled, now=None, max_age_seconds=86400):
    """Inspect slot configuration and exports without importing or writing events.

    Results contain fixed labels and counts only. File names and validation
    exception details are intentionally omitted.
    """
    current = now or datetime.now(UTC)
    if isinstance(current, str):
        current = datetime.fromisoformat(current.replace("Z", "+00:00"))
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("now must include a timezone")
    if type(max_age_seconds) is not int or max_age_seconds < 0:
        raise ValueError("max_age_seconds must be a nonnegative integer")

    result = {}
    for slot in SLOTS:
        base = {"status": "unconfigured" if enabled is not True else "missing_directory",
                "files": 0, "valid": 0, "stale": 0,
                "malformed": 0, "source_mismatch": 0}
        if enabled is not True:
            result[slot] = base
            continue
        directory = Path(folder) / (slot + "-exports")
        if not directory.exists() and not directory.is_symlink():
            result[slot] = base
            continue
        try:
            st = directory.stat()
            if (directory.is_symlink() or not directory.is_dir()
                    or directory.resolve() != directory.absolute()
                    or st.st_uid != os.getuid()
                    or st.st_mode & 0o077):
                base["status"] = "malformed"
                base["malformed"] = 1
                result[slot] = base
                continue
            paths = sorted(directory.glob("*.json"))
        except ERRORS:
            base["status"] = "malformed"
            base["malformed"] = 1
            result[slot] = base
            continue
        base["files"] = len(paths)
        if not paths:
            base["status"] = "empty"
            result[slot] = base
            continue
        fresh = 0
        published = current.isoformat(timespec="seconds")
        for path in paths:
            try:
                raw = json.loads(read(path)[0], object_pairs_hook=_unique)
                expected = "claude" if slot.startswith("claude") else slot
                if not isinstance(raw, dict) or raw.get("source_provider", expected) != expected:
                    base["source_mismatch"] += 1
                    continue
                if raw.get("repo") not in repos:
                    base["source_mismatch"] += 1
                    continue
                event = convert(slot, raw, published, owner)
                observed = datetime.fromisoformat(
                    event["observed_at"].replace("Z", "+00:00"))
                age = (current.astimezone(UTC) - observed.astimezone(UTC)).total_seconds()
                if age > max_age_seconds:
                    base["stale"] += 1
                else:
                    fresh += 1
            except ERRORS:
                base["malformed"] += 1
        base["valid"] = fresh + base["stale"]
        if fresh:
            base["status"] = "success"
        elif base["stale"]:
            base["status"] = "stale"
        elif base["source_mismatch"] and not base["malformed"]:
            base["status"] = "source_mismatch"
        else:
            base["status"] = "malformed"
        result[slot] = base
    return result
