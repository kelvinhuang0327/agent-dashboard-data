"""Atomic tests for the private dashboard repository list helper."""

import hashlib
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tools import board_add_repo


class BoardAddRepoTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.board = Path(temp.name).resolve()
        self.repo_sources = self.board / "repo-sources.json"
        self.pr_sources = self.board / "pr-sources.json"
        self._write(self.repo_sources, {"workspace": "workspace-fixture", "repos": ["Alpha"]})
        self._write(self.pr_sources, {"format": 1, "repos": ["Alpha"], "preserved": True})
        self.preview_sources = self.board / "preview-sources.json"
        self.other_source = self.board / "other-source.json"
        self._write(self.other_source, {"fixture": True})

    @staticmethod
    def _write(path, document):
        path.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        path.chmod(0o600)

    def _add_preview_sources(self, *, include_pr=True):
        sources = {self.repo_sources.name: hashlib.sha256(self.repo_sources.read_bytes()).hexdigest(),
                   self.other_source.name: hashlib.sha256(self.other_source.read_bytes()).hexdigest()}
        if include_pr:
            sources[self.pr_sources.name] = hashlib.sha256(self.pr_sources.read_bytes()).hexdigest()
        self._write(self.preview_sources, {"format": 1, "sources": sources,
                                           "protected": [{"repo": "Alpha", "code": "fixture"}]})

    def test_add_updates_pinned_hashes_preserves_other_fields_and_duplicate_is_noop(self):
        self._add_preview_sources()
        with patch.object(board_add_repo, "_verified_repo", return_value="ExampleRepo"):
            self.assertTrue(board_add_repo.add_repo(self.board, "ExampleRepo"))
            self.assertEqual(json.loads(self.repo_sources.read_text())["workspace"], "workspace-fixture")
            self.assertEqual(json.loads(self.pr_sources.read_text())["preserved"], True)
            manifest = json.loads(self.preview_sources.read_text())
            self.assertEqual(manifest["sources"][self.repo_sources.name],
                             hashlib.sha256(self.repo_sources.read_bytes()).hexdigest())
            self.assertEqual(manifest["sources"][self.pr_sources.name],
                             hashlib.sha256(self.pr_sources.read_bytes()).hexdigest())
            self.assertEqual(manifest["sources"][self.other_source.name],
                             hashlib.sha256(self.other_source.read_bytes()).hexdigest())
            self.assertEqual(manifest["protected"], [{"repo": "Alpha", "code": "fixture"}])
            paths = (self.repo_sources, self.pr_sources, self.preview_sources)
            for path in paths:
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            before = [(path.read_bytes(), path.stat().st_ino, path.stat().st_mtime_ns) for path in paths]
            self.assertFalse(board_add_repo.add_repo(self.board, "ExampleRepo"))
            after = [(path.read_bytes(), path.stat().st_ino, path.stat().st_mtime_ns) for path in paths]
            self.assertEqual(after, before)

    def test_stale_preview_hash_rejects_without_changing_any_file(self):
        for stale_name in (self.repo_sources.name, self.pr_sources.name):
            with self.subTest(stale_name=stale_name):
                self._add_preview_sources()
                manifest = json.loads(self.preview_sources.read_text())
                manifest["sources"][stale_name] = "0" * 64
                self._write(self.preview_sources, manifest)
                paths = (self.repo_sources, self.pr_sources, self.preview_sources)
                before = [path.read_bytes() for path in paths]
                with patch.object(board_add_repo, "_verified_repo", return_value="ExampleRepo"):
                    with self.assertRaisesRegex(ValueError, "hash does not match"):
                        board_add_repo.add_repo(self.board, "ExampleRepo")
                self.assertEqual([path.read_bytes() for path in paths], before)

    def test_unconfirmed_repository_is_rejected_without_changes(self):
        before = [path.read_bytes() for path in (self.repo_sources, self.pr_sources)]
        with patch.object(board_add_repo, "_gh_binary", return_value="gh"), patch.object(
            board_add_repo.subprocess, "run", side_effect=subprocess.CalledProcessError(1, ["gh"])
        ):
            with self.assertRaisesRegex(ValueError, "could not confirm"):
                board_add_repo.add_repo(self.board, "MissingRepo")
        self.assertEqual([path.read_bytes() for path in (self.repo_sources, self.pr_sources)], before)

    def test_each_replacement_failure_restores_all_three_files(self):
        for failure_number in (1, 2, 3):
            with self.subTest(failure_number=failure_number):
                self._write(self.repo_sources, {"workspace": "workspace-fixture", "repos": ["Alpha"]})
                self._write(self.pr_sources, {"format": 1, "repos": ["Alpha"], "preserved": True})
                self._add_preview_sources()
                paths = (self.repo_sources, self.pr_sources, self.preview_sources)
                before = [path.read_bytes() for path in paths]
                real_replace = board_add_repo.os.replace
                replace_count = 0

                def fail_on_selected_replace(source, target):
                    nonlocal replace_count
                    replace_count += 1
                    if replace_count == failure_number:
                        raise OSError(f"simulated replacement {failure_number} failure")
                    return real_replace(source, target)

                with patch.object(board_add_repo, "_verified_repo", return_value="ExampleRepo"), patch.object(
                    board_add_repo.os, "replace", side_effect=fail_on_selected_replace
                ):
                    with self.assertRaisesRegex(OSError, f"replacement {failure_number}"):
                        board_add_repo.add_repo(self.board, "ExampleRepo")
                self.assertEqual([path.read_bytes() for path in paths], before)
                self.assertTrue(all(path.stat().st_mode & 0o777 == 0o600 for path in paths))
                self.assertEqual(list(self.board.glob(".board-add-repo-*.tmp")), [])

    def test_missing_preview_manifest_keeps_unprotected_behavior(self):
        with patch.object(board_add_repo, "_verified_repo", return_value="ExampleRepo"):
            self.assertTrue(board_add_repo.add_repo(self.board, "ExampleRepo"))
        self.assertIn("ExampleRepo", json.loads(self.repo_sources.read_text())["repos"])
        self.assertIn("ExampleRepo", json.loads(self.pr_sources.read_text())["repos"])

    def test_missing_preview_manifest_rejects_when_guard_is_required(self):
        self._write(self.repo_sources, {"workspace": "workspace-fixture", "repos": ["Alpha"],
                                        "preview_guard_required": True})
        before = [self.repo_sources.read_bytes(), self.pr_sources.read_bytes()]
        with patch.object(board_add_repo, "_verified_repo", return_value="ExampleRepo"):
            with self.assertRaisesRegex(ValueError, "preview-sources.json is required"):
                board_add_repo.add_repo(self.board, "ExampleRepo")
        self.assertEqual([self.repo_sources.read_bytes(), self.pr_sources.read_bytes()], before)
