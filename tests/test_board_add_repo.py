"""Atomic tests for the private dashboard repository list helper."""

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

    @staticmethod
    def _write(path, document):
        path.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        path.chmod(0o600)

    def test_add_preserves_other_fields_modes_and_duplicate_is_noop(self):
        with patch.object(board_add_repo, "_verified_repo", return_value="ExampleRepo"):
            self.assertTrue(board_add_repo.add_repo(self.board, "ExampleRepo"))
            self.assertEqual(json.loads(self.repo_sources.read_text())["workspace"], "workspace-fixture")
            self.assertEqual(json.loads(self.pr_sources.read_text())["preserved"], True)
            for path in (self.repo_sources, self.pr_sources):
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            before = [(path.read_bytes(), path.stat().st_ino, path.stat().st_mtime_ns)
                      for path in (self.repo_sources, self.pr_sources)]
            self.assertFalse(board_add_repo.add_repo(self.board, "ExampleRepo"))
            after = [(path.read_bytes(), path.stat().st_ino, path.stat().st_mtime_ns)
                     for path in (self.repo_sources, self.pr_sources)]
            self.assertEqual(after, before)

    def test_unconfirmed_repository_is_rejected_without_changes(self):
        before = [path.read_bytes() for path in (self.repo_sources, self.pr_sources)]
        with patch.object(board_add_repo, "_gh_binary", return_value="gh"), patch.object(
            board_add_repo.subprocess, "run", side_effect=subprocess.CalledProcessError(1, ["gh"])
        ):
            with self.assertRaisesRegex(ValueError, "could not confirm"):
                board_add_repo.add_repo(self.board, "MissingRepo")
        self.assertEqual([path.read_bytes() for path in (self.repo_sources, self.pr_sources)], before)

    def test_second_file_replacement_failure_restores_both_sources(self):
        paths = (self.repo_sources, self.pr_sources)
        before = [path.read_bytes() for path in paths]
        real_replace = board_add_repo.os.replace

        def fail_pr_replace(source, target):
            if Path(target) == self.pr_sources:
                raise OSError("simulated second replacement failure")
            return real_replace(source, target)

        with patch.object(board_add_repo, "_verified_repo", return_value="ExampleRepo"), patch.object(
            board_add_repo.os, "replace", side_effect=fail_pr_replace
        ):
            with self.assertRaisesRegex(OSError, "second replacement"):
                board_add_repo.add_repo(self.board, "ExampleRepo")
        self.assertEqual([path.read_bytes() for path in paths], before)
        self.assertTrue(all(path.stat().st_mode & 0o777 == 0o600 for path in paths))
        self.assertEqual(list(self.board.glob(".board-add-repo-*.tmp")), [])
