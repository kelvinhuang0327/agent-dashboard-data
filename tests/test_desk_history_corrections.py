import json
import pytest

from tools.desk_history_corrections import apply


def row(code="sample-task", state="last", last_state="conflict", **fields):
    return {"repo": "fixture-repo", "code": code, "state": state,
            "last_state": last_state, "note": "historical", **fields}


def correction(**fields):
    return {"repo": "fixture-repo", "code": "sample-task", "old_state": "conflict",
            "new_state": "reported", "evidence": "https://example.invalid/pr/1",
            "checked_at": "2026-12-23T12:00:00+08:00", "reason": "A merged report resolves the old conflict.",
            **fields}


def write_file(tmp_path, records, *, mode=0o600, raw=None):
    path = tmp_path / "history-corrections.json"
    if raw is None:
        raw = json.dumps({"format": 1, "corrections": records})
    path.write_text(raw, encoding="utf-8")
    path.chmod(mode)
    return path


def test_applies_valid_correction_with_auditable_note(tmp_path):
    path = write_file(tmp_path, [correction()])
    feed = {"rows": [row()], "warnings": []}

    result = apply(feed, path)

    assert result["rows"][0]["state"] == "reported"
    assert "原狀態：conflict" in result["rows"][0]["note"]
    assert "A merged report resolves" in result["rows"][0]["note"]
    assert "example.invalid/pr/1" in result["rows"][0]["note"]
    assert result["warnings"] == []
    assert feed["rows"][0]["state"] == "last"


def test_skips_when_original_state_does_not_match_and_warns(tmp_path):
    path = write_file(tmp_path, [correction()])

    result = apply({"rows": [row(last_state="blocked")]}, path)

    assert result["rows"][0]["state"] == "last"
    assert any("原狀態不符" in warning for warning in result["warnings"])


def test_preserves_newer_live_report_and_warns(tmp_path):
    path = write_file(tmp_path, [correction()])
    current = row(state="reported", last_state="conflict", note="current report")

    result = apply({"rows": [current]}, path)

    assert result["rows"][0] == current
    assert any("較新的狀態觀測" in warning for warning in result["warnings"])


def test_rejects_duplicate_identity_in_correction_file(tmp_path):
    path = write_file(tmp_path, [correction(), correction()])

    result = apply({"rows": [row()]}, path)

    assert result["rows"][0]["state"] == "last"
    assert any("duplicate correction identity" in warning for warning in result["warnings"])


def test_rejects_overly_permissive_file(tmp_path):
    path = write_file(tmp_path, [correction()], mode=0o644)

    result = apply({"rows": [row()]}, path)

    assert result["rows"][0]["state"] == "last"
    assert any("permissions" in warning for warning in result["warnings"])


def test_rejects_malformed_json_and_warns(tmp_path):
    path = write_file(tmp_path, [], raw='{"format": 1,')

    result = apply({"rows": [row()]}, path)

    assert result["rows"][0]["state"] == "last"
    assert any("歷史更正檔略過" in warning for warning in result["warnings"])


def test_rejects_attempt_to_mark_as_accepted(tmp_path):
    path = write_file(tmp_path, [correction(new_state="accepted")])

    result = apply({"rows": [row()]}, path)

    assert result["rows"][0]["state"] == "last"
    assert any("unsupported corrected state" in warning for warning in result["warnings"])


def test_missing_file_preserves_feed_bytes_and_identity(tmp_path):
    feed = {"rows": [row()], "warnings": [], "meta": {"stable": True}}
    before = json.dumps(feed, ensure_ascii=False, separators=(",", ":")).encode()

    result = apply(feed, tmp_path / "missing.json")

    after = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()
    assert result is feed
    assert after == before
