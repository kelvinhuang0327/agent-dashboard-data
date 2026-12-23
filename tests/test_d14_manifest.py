from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

MODULE = Path(__file__).resolve().parents[1] / "tools/d14_manifest.py"
SPEC = importlib.util.spec_from_file_location("d14_manifest", MODULE)
assert SPEC and SPEC.loader
d14_manifest = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(d14_manifest)


def test_manifest_separates_payload_groups_and_ignores_own_outputs(tmp_path: Path) -> None:
    root = tmp_path / "artifacts"
    (root / "data").mkdir(parents=True)
    (root / "site").mkdir()
    (root / "docs").mkdir()
    (root / "data/tasks.json").write_text(
        json.dumps({"tasks": [{"id": "a"}, {"id": "b"}]}), encoding="utf-8"
    )
    (root / "site/index.html").write_text("<main>local</main>\n", encoding="utf-8")
    (root / "docs/report.md").write_text("report v1\n", encoding="utf-8")
    (root / "bundle.zip").write_bytes(b"synthetic package")
    (root / "artifact-manifest.json").write_text("old self output", encoding="utf-8")
    (root / "SHA256SUMS").write_text("old self list", encoding="utf-8")
    cache = root / "data/__pycache__"
    cache.mkdir()
    (cache / "ignored.pyc").write_bytes(b"cache")

    first = d14_manifest.build(root)
    (root / "artifact-manifest.json").write_text("new self output", encoding="utf-8")
    (root / "SHA256SUMS").write_text("new self list", encoding="utf-8")
    same = d14_manifest.build(root)

    assert first["artifacts"]["files_digest"] == same["artifacts"]["files_digest"]
    assert first["groups"]["data_rows"]["known_rows"] == 2
    assert first["groups"]["complete_packages"]["file_count"] == 1
    assert first["groups"]["html"]["file_count"] == 1
    assert first["groups"]["explanatory_docs"]["file_count"] == 1
    assert first["artifacts"]["file_count"] == 4


def test_same_wip_path_content_change_updates_content_fingerprint(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.invalid"], check=True)
    tracked = repo / "source.py"
    tracked.write_text("base\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "source.py"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "fixture"], check=True)
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()

    tracked.write_text("candidate one\n", encoding="utf-8")
    first = d14_manifest.build(artifacts, git_root=repo)["wip"]
    tracked.write_text("candidate two\n", encoding="utf-8")
    second = d14_manifest.build(artifacts, git_root=repo)["wip"]

    assert first["files"][0]["path"] == second["files"][0]["path"] == "source.py"
    assert first["porcelain_sha256"] == second["porcelain_sha256"]
    assert first["files_digest"] != second["files_digest"]


def test_report_change_does_not_change_task_data_group(tmp_path: Path) -> None:
    root = tmp_path / "artifacts"
    (root / "data").mkdir(parents=True)
    (root / "data/tasks.json").write_text('{"tasks":[{"id":1}]}\n', encoding="utf-8")
    report = root / "report.md"
    report.write_text("draft\n", encoding="utf-8")
    before = d14_manifest.build(root)
    report.write_text("finalized wording\n", encoding="utf-8")
    after = d14_manifest.build(root)

    assert before["groups"]["data_rows"]["files_digest"] == after["groups"]["data_rows"]["files_digest"]
    assert before["artifacts"]["files_digest"] != after["artifacts"]["files_digest"]


def test_symlinks_are_rejected_instead_of_followed(tmp_path: Path) -> None:
    root = tmp_path / "artifacts"
    root.mkdir()
    target = tmp_path / "target.txt"
    target.write_text("secret-like fixture", encoding="utf-8")
    (root / "link.txt").symlink_to(target)

    with pytest.raises(ValueError, match="symlink"):
        d14_manifest.build(root)


def test_old_report_checksum_mismatch_and_103_file_final_list(tmp_path: Path) -> None:
    root = tmp_path / "artifacts"
    root.mkdir()
    for index in range(102):
        (root / f"item-{index:03}.txt").write_text(f"item {index}\n", encoding="utf-8")
    report = root / "report.md"
    report.write_text("final\n", encoding="utf-8")
    old = tmp_path / "old.SHA256SUMS"
    old.write_text("0" * 64 + "  report.md\n", encoding="utf-8")
    final = tmp_path / "final.SHA256SUMS"
    lines = [f"{d14_manifest.sha256(path.read_bytes())}  {path.name}" for path in sorted(root.iterdir())]
    final.write_text("\n".join(lines) + "\n", encoding="utf-8")

    old_result = d14_manifest.verify_sums(root, old)
    final_result = d14_manifest.verify_sums(root, final)

    assert old_result["total"] == 1
    assert old_result["failed"] == ["report.md"]
    assert final_result["total"] == 103
    assert len(final_result["passed"]) == 103


def test_writer_excludes_manifest_and_sums_from_its_own_payload(tmp_path: Path) -> None:
    root = tmp_path / "artifacts"
    root.mkdir()
    (root / "report.md").write_text("final report\n", encoding="utf-8")

    first = d14_manifest.write_manifest(
        root,
        edition="synthetic-edition",
        observed_at="2026-12-21T07:00:00Z",
    )
    second = d14_manifest.build(root)
    verified = d14_manifest.verify_sums(root, root / "SHA256SUMS")

    assert first["artifacts"]["file_count"] == 1
    assert second["artifacts"]["files_digest"] == first["artifacts"]["files_digest"]
    assert first["edition"] == "synthetic-edition"
    assert verified["passed"] == ["report.md"]
