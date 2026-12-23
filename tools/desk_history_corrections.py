"""Apply validated, owner-private corrections to historical dashboard rows."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

ALLOWED_STATES = {"reported", "blocked"}
MAX_BYTES = 1_000_000


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _load(path: Path) -> dict[tuple[str, str], dict[str, Any]]:
    if path.is_symlink() or not path.is_file():
        raise ValueError("corrections file is not a regular file")
    info = path.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_size > MAX_BYTES:
        raise ValueError("corrections file permissions or size are unsafe")
    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)
    if not isinstance(data, dict) or data.get("format") != 1 or not isinstance(data.get("corrections"), list):
        raise ValueError("invalid corrections envelope")

    corrections: dict[tuple[str, str], dict[str, Any]] = {}
    for item in data["corrections"]:
        if not isinstance(item, dict):
            raise ValueError("invalid correction record")
        repo, code = item.get("repo"), item.get("code")
        if not isinstance(repo, str) or not repo or not isinstance(code, str) or not code:
            raise ValueError("invalid correction identity")
        key = (repo, code)
        if key in corrections:
            raise ValueError("duplicate correction identity")
        if item.get("new_state") not in ALLOWED_STATES:
            raise ValueError("unsupported corrected state")
        for field in ("old_state", "evidence", "checked_at", "reason"):
            if not isinstance(item.get(field), str) or not item[field].strip():
                raise ValueError("incomplete correction record")
        if not isinstance(item["old_state"], str):
            raise ValueError("invalid original state")
        if "next" in item and not isinstance(item["next"], str):
            raise ValueError("invalid next step")
        corrections[key] = item
    return corrections


def apply(feed: dict[str, Any], path: Path) -> dict[str, Any]:
    """Apply matching historical corrections, preserving live observations."""
    if not path.exists() and not path.is_symlink():
        return feed

    try:
        corrections = _load(path)
    except (OSError, ValueError, TypeError, UnicodeError, json.JSONDecodeError) as exc:
        result = dict(feed)
        result["warnings"] = [*feed.get("warnings", []), f"歷史更正檔略過：{exc}"]
        return result

    warnings = list(feed.get("warnings", []))
    rows = []
    for original in feed.get("rows", []):
        if not isinstance(original, dict):
            rows.append(original)
            continue
        correction = corrections.get((original.get("repo"), original.get("code")))
        if correction is None:
            rows.append(original)
            continue
        if original.get("state") != "last":
            warnings.append(f"歷史更正略過 {original.get('code', '?')}：已有較新的狀態觀測。")
            rows.append(original)
            continue
        if original.get("last_state") != correction["old_state"]:
            warnings.append(f"歷史更正略過 {original.get('code', '?')}：原狀態不符。")
            rows.append(original)
            continue
        reason = correction["reason"].strip()
        note = (f"歷史原狀態：{correction['old_state']}。更正原因：{reason} "
                f"證據：{correction['evidence']} 核對時間：{correction['checked_at']}。")
        changed = dict(original, state=correction["new_state"], note=note)
        if "next" in correction:
            changed["next"] = correction["next"]
        rows.append(changed)
    return dict(feed, rows=rows, warnings=warnings)
