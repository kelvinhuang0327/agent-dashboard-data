from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

from tools import desk_auto_reports
from tools.desk_handoffs import collect
from tools.desk_snapshot import digest, package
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


def _report_board(tmp_path: Path, repo: str, *, report_count: int = 1) -> tuple[Path, Path]:
    board = tmp_path / "board"
    board.mkdir()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (board / "repo-sources.json").write_text(
        json.dumps({"workspace": str(workspace), "repos": ["ExampleRepo"]}), encoding="utf-8"
    )
    exports = board / "codex-exports"
    exports.mkdir(mode=0o700)
    for index in range(report_count):
        raw = {
            "repo": repo,
            "task_id": f"sample-task-{index}",
            "attempt": 1,
            "revision": "a" * 40,
            "scope": "sample-scope",
            "source_ref": f"sample-ref-{index}",
            "observed_at": "2026-12-30T10:00:00Z",
            "summary": "Synthetic report for import mapping.",
            "status_text": "STATUS: PASS",
            "source_provider": "codex",
        }
        (exports / f"sample-{index}.json").write_text(json.dumps(raw), encoding="utf-8")
    return board, workspace


def _git_origin(monkeypatch, remote: str, calls: list[dict]) -> None:
    def run(command, **kwargs):
        calls.append({"command": command, **kwargs})
        return SimpleNamespace(returncode=0, stdout=remote, stderr="")

    monkeypatch.setattr(desk_auto_reports.subprocess, "run", run)


def test_repo_folder_origin_maps_to_allowlisted_repo_once_and_reloads_without_duplicate_rows(
    tmp_path: Path, monkeypatch
):
    board, workspace = _report_board(tmp_path, "LocalCheckout", report_count=2)
    (workspace / "LocalCheckout").mkdir()
    calls: list[dict] = []
    _git_origin(monkeypatch, "https://github.com/owner/ExampleRepo.git", calls)

    first = desk_auto_reports.refresh_exports(board, {"ExampleRepo"}, "owner")
    assert first["codex"] == {"loaded": 2, "skipped": 0}
    assert len(calls) == 1 and calls[0]["timeout"] == 2.0
    inbox = board / "task-reports.jsonl"
    rows = [json.loads(line) for line in inbox.read_text(encoding="utf-8").splitlines()]
    assert {row["repo"] for row in rows} == {"ExampleRepo"}

    second = desk_auto_reports.refresh_exports(board, {"ExampleRepo"}, "owner")
    assert second["codex"] == {"loaded": 2, "skipped": 0}
    assert len(calls) == 2
    assert len(inbox.read_text(encoding="utf-8").splitlines()) == 2


def test_repo_folder_symlink_is_not_queried_or_mapped(tmp_path: Path, monkeypatch):
    board, workspace = _report_board(tmp_path, "LinkedCheckout")
    (workspace / "real-checkout").mkdir()
    (workspace / "LinkedCheckout").symlink_to(workspace / "real-checkout", target_is_directory=True)
    calls: list[dict] = []

    def run(command, **kwargs):
        calls.append({"command": command, **kwargs})
        return SimpleNamespace(returncode=0, stdout="https://github.com/owner/ExampleRepo.git", stderr="")

    monkeypatch.setattr(desk_auto_reports.subprocess, "run", run)
    result = desk_auto_reports.refresh_exports(board, {"ExampleRepo"}, "owner")
    assert result["codex"] == {"loaded": 0, "skipped": 1}
    assert calls == []


def test_repo_folder_origin_for_another_owner_is_not_mapped(tmp_path: Path, monkeypatch):
    board, workspace = _report_board(tmp_path, "LocalCheckout")
    (workspace / "LocalCheckout").mkdir()
    calls: list[dict] = []
    _git_origin(monkeypatch, "https://github.com/other-owner/ExampleRepo.git", calls)
    result = desk_auto_reports.refresh_exports(board, {"ExampleRepo"}, "owner")
    assert result["codex"] == {"loaded": 0, "skipped": 1}
    assert len(calls) == 1


def test_repo_folder_origin_repo_outside_allowlist_is_not_mapped(tmp_path: Path, monkeypatch):
    board, workspace = _report_board(tmp_path, "LocalCheckout")
    (workspace / "LocalCheckout").mkdir()
    calls: list[dict] = []
    _git_origin(monkeypatch, "https://github.com/owner/OtherRepo.git", calls)
    result = desk_auto_reports.refresh_exports(board, {"ExampleRepo"}, "owner")
    assert result["codex"] == {"loaded": 0, "skipped": 1}
    assert len(calls) == 1


def test_repo_name_with_path_separator_is_not_queried(tmp_path: Path, monkeypatch):
    board, _workspace = _report_board(tmp_path, "../ExampleRepo")
    calls: list[dict] = []

    def run(command, **kwargs):
        calls.append({"command": command, **kwargs})
        return SimpleNamespace(returncode=0, stdout="https://github.com/owner/ExampleRepo.git", stderr="")

    monkeypatch.setattr(desk_auto_reports.subprocess, "run", run)
    result = desk_auto_reports.refresh_exports(board, {"ExampleRepo"}, "owner")
    assert result["codex"] == {"loaded": 0, "skipped": 1}
    assert calls == []


def test_repo_folder_git_timeout_is_ignored(tmp_path: Path, monkeypatch):
    board, workspace = _report_board(tmp_path, "LocalCheckout")
    (workspace / "LocalCheckout").mkdir()
    calls: list[dict] = []

    def timeout(command, **kwargs):
        calls.append({"command": command, **kwargs})
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(desk_auto_reports.subprocess, "run", timeout)
    result = desk_auto_reports.refresh_exports(board, {"ExampleRepo"}, "owner")
    assert result["codex"] == {"loaded": 0, "skipped": 1}
    assert len(calls) == 1 and calls[0]["timeout"] == 2.0


def test_only_reports_that_stay_hidden_are_counted_in_the_warning(tmp_path: Path, monkeypatch):
    board, workspace = _report_board(tmp_path, "LocalCheckout", report_count=2)
    (workspace / "LocalCheckout").mkdir()
    exports = board / "codex-exports"
    hidden = json.loads((exports / "sample-0.json").read_text(encoding="utf-8"))
    hidden.update(repo="HiddenRepo", task_id="hidden-task")
    (exports / "hidden.json").write_text(json.dumps(hidden), encoding="utf-8")
    _git_origin(monkeypatch, "https://github.com/owner/ExampleRepo.git", [])
    events = dict(package()["snapshot"]["reports"], tasks={})
    feed = collect({"workspace": str(workspace), "repos": ["ExampleRepo"], "inbox": True,
                    "auto_reports": True, "report_owner": "owner"}, events, private_dir=board)
    assert {row["code"] for row in feed["rows"]} >= {"sample-task-0", "sample-task-1"}
    assert [w for w in feed["warnings"] if "未顯示" in w] == ["1 筆回報未顯示：HiddenRepo 不在 repo 清單"]
