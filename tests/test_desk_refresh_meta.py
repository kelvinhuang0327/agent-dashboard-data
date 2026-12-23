from __future__ import annotations

import importlib.util
import os
from pathlib import Path

if module_path := os.environ.get("DASH14_P9_MODULE"):
    MODULE = Path(module_path)
    SPEC = importlib.util.spec_from_file_location("isolated_desk_refresh_meta", MODULE)
    assert SPEC and SPEC.loader
    refresh = importlib.util.module_from_spec(SPEC)
    SPEC.loader.exec_module(refresh)
else:
    from tools import desk_refresh_meta as refresh


def test_success_time_and_private_poll_are_distinct():
    result = refresh.refresh_metadata(
        {
            "state": "ok",
            "observed_at": "2026-12-21T06:00:00Z",
            "completed_at": "2026-12-21T06:00:03Z",
        },
        polled_at="2026-12-21T06:00:10Z",
    )
    assert result == {
        "program_build_id": None,
        "snapshot_updated_at": None,
        "source_observed_at": "2026-12-21T06:00:00Z",
        "last_success": "2026-12-21T06:00:03Z",
        "failure_class": None,
        "retained_previous": False,
        "message": "來源核對成功。",
        "polled_at": "2026-12-21T06:00:10Z",
    }


def test_failed_refresh_keeps_last_success_and_uses_safe_error_class():
    result = refresh.refresh_metadata(
        {
            "state": "offline",
            "completed_at": "2026-12-21T05:50:00Z",
            "error": "/private/path/token=secret",
        },
        polled_at="2026-12-21T06:00:10Z",
    )
    assert result["last_success"] == "2026-12-21T05:50:00Z"
    assert result["source_observed_at"] is None
    assert result["failure_class"] == "source_unavailable"
    assert result["retained_previous"] is True
    assert "原任務時效不延長" in result["message"]
    assert "private" not in str(result)
    assert "secret" not in str(result)


def test_missing_or_invalid_timestamps_remain_unknown():
    result = refresh.refresh_metadata(
        {"state": "invalid", "completed_at": "2026-12-21T06:00:00"},
        polled_at="no timezone",
    )
    assert result["last_success"] is None
    assert result["retained_previous"] is False
    assert result["failure_class"] == "source_invalid"
    assert result["polled_at"].endswith("+00:00")
