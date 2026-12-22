"""Small, private-only description of the last source refresh."""
from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
import re
from typing import Any


def _timestamp(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return value.strip()


def refresh_metadata(sync: Any, *, polled_at: str | None = None,
                     snapshot_updated_at: str | None = None,
                     build_id: str | None = None) -> dict[str, Any]:
    """Return safe refresh facts without exposing source paths or exception text."""
    source = sync if isinstance(sync, Mapping) else {}
    state = source.get("state") if isinstance(source.get("state"), str) else "unknown"
    last_success = _timestamp(source.get("completed_at"))
    source_observed = _timestamp(source.get("observed_at"))
    snapshot_updated = _timestamp(snapshot_updated_at)
    actual_poll = _timestamp(polled_at) or datetime.now(UTC).isoformat(timespec="seconds")
    program_build = (build_id.strip() if isinstance(build_id, str)
                     and re.fullmatch(r"local-[0-9a-f]{16}", build_id.strip()) else None)
    failures = {
        "offline": "source_unavailable",
        "invalid": "source_invalid",
        "late": "source_stale",
        "busy": "refresh_in_progress",
    }
    failure_class = failures[state] if state in failures else None
    retained = bool(last_success and state in failures)
    if state == "ok":
        message = "來源核對成功。"
    elif retained:
        message = "來源核對未成功，沿用最後成功資料；原任務時效不延長。"
    elif state == "reading":
        message = "來源核對進行中；目前資料版本不變。"
    elif last_success:
        message = "顯示最後成功版本；來源狀態未知。"
    else:
        message = "尚無可核對的來源成功時間。"
    return {
        "program_build_id": program_build,
        "snapshot_updated_at": snapshot_updated,
        "source_observed_at": source_observed,
        "last_success": last_success,
        "failure_class": failure_class,
        "retained_previous": retained,
        "message": message,
        "polled_at": actual_poll,
    }
