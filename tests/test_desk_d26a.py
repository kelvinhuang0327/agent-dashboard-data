from __future__ import annotations

from pathlib import Path

from tools import desk_auto_reports
from tools.desk_snapshot import digest
from tools.desk_task_projection import project


def _shared_hash(intake: dict) -> str:
    shared = {"task_feed": project({"rows": [], "repos": [], "intake": intake})}
    return digest(shared)


def test_refresh_times_are_private_and_do_not_change_shared_snapshot_hash(tmp_path: Path):
    for slot in desk_auto_reports.SLOTS:
        (tmp_path / f"{slot}-exports").mkdir(mode=0o700)

    first = desk_auto_reports.refresh_exports(tmp_path, {"ExampleRepo"}, "owner")
    first_hash = _shared_hash(first)
    first_private = desk_auto_reports.private_source_intake(tmp_path, {"intake": first, "import_details": []})
    assert set(first_private) == set(desk_auto_reports.SLOTS)
    assert all(source["last_success_at"] for source in first_private.values())
    assert all("last_success_at" not in values for values in first.values())

    second = desk_auto_reports.refresh_exports(tmp_path, {"ExampleRepo"}, "owner")
    second_hash = _shared_hash(second)
    assert first_hash == second_hash

    missing = tmp_path / "missing"
    missing.mkdir(mode=0o700)
    details = []
    missing_result = desk_auto_reports.refresh_exports(missing, {"ExampleRepo"}, "owner", diagnostics=details)
    missing_private = desk_auto_reports.private_source_intake(missing, {"intake": missing_result, "import_details": details})
    assert all(source["last_success_at"] is None for source in missing_private.values())
    assert all(source["reasons"] == ["匯出目錄不存在"] for source in missing_private.values())


def test_source_intake_keeps_fixed_import_reasons_and_rejection_count(tmp_path: Path):
    for slot in desk_auto_reports.SLOTS:
        (tmp_path / f"{slot}-exports").mkdir(mode=0o700)
    counts = desk_auto_reports.refresh_exports(tmp_path, {"ExampleRepo"}, "owner")
    counts["codex"]["skipped"] = 2
    feed = {
        "intake": counts,
        "import_details": [
            ("codex", 1, "回報欄位或來源身分不符"),
            ("codex", 2, "檔案或 JSON 無法核對"),
            ("claude1", 1, "created"),
        ],
    }
    source = desk_auto_reports.private_source_intake(tmp_path, feed)["codex"]
    assert source["skipped"] == 2
    assert source["reasons"] == ["回報欄位或來源身分不符", "檔案或 JSON 無法核對"]
