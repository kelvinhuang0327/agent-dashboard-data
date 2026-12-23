from __future__ import annotations

from pathlib import Path

from tools.build_desk import build_id
from tools.desk_refresh_meta import refresh_metadata


def test_program_build_snapshot_source_and_poll_are_independent() -> None:
    result = refresh_metadata(
        {
            "state": "ok",
            "observed_at": "2026-12-21T08:55:00+00:00",
            "completed_at": "2026-12-21T08:56:00+00:00",
        },
        polled_at="2026-12-21T09:00:00+00:00",
        snapshot_updated_at="2026-12-21T08:59:00+00:00",
        build_id="local-0123456789abcdef",
    )
    assert result["program_build_id"] == "local-0123456789abcdef"
    assert result["snapshot_updated_at"] == "2026-12-21T08:59:00+00:00"
    assert result["source_observed_at"] == "2026-12-21T08:55:00+00:00"
    assert result["last_success"] == "2026-12-21T08:56:00+00:00"
    assert result["polled_at"] == "2026-12-21T09:00:00+00:00"


def test_failed_refresh_keeps_success_separate_from_last_source_observation() -> None:
    result = refresh_metadata(
        {
            "state": "offline",
            "observed_at": "2026-12-21T08:40:00Z",
            "completed_at": "2026-12-21T08:41:00Z",
            "error": "/private/host/path",
        },
        polled_at="2026-12-21T09:00:00Z",
        snapshot_updated_at="2026-12-21T08:42:00Z",
        build_id="bad-build-id",
    )
    assert result["last_success"] == "2026-12-21T08:41:00Z"
    assert result["source_observed_at"] == "2026-12-21T08:40:00Z"
    assert result["retained_previous"] is True
    assert result["program_build_id"] is None
    assert "/private/host/path" not in str(result)


def test_build_fingerprint_is_stable_and_tracks_source_changes(tmp_path: Path) -> None:
    tools = tmp_path / "tools"
    tools.mkdir()
    source = tools / "desk.js"
    source.write_text("one", encoding="utf-8")
    first = build_id(tmp_path)
    assert first.startswith("local-")
    assert len(first) == len("local-") + 16
    assert build_id(tmp_path) == first
    source.write_text("two", encoding="utf-8")
    assert build_id(tmp_path) != first
    assert str(tmp_path) not in build_id(tmp_path)
