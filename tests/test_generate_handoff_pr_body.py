"""Tests for the read-only release body generator."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock


REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "generate_handoff_pr_body.py"
SPEC = importlib.util.spec_from_file_location("generate_handoff_pr_body", SCRIPT)
assert SPEC and SPEC.loader
generator = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(generator)


class GenerateHandoffPRBodyTests(unittest.TestCase):
    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPT), *args], cwd=str(REPO),
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )

    def test_skip_checks_is_explicit(self) -> None:
        result = self.run_cli("--base", "3ed1bd9", "--head", "HEAD", "--skip-checks")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("NOT RUN", result.stdout)

    def test_markdown_and_json_have_expected_structure(self) -> None:
        md = self.run_cli("--base", "3ed1bd9", "--head", "HEAD", "--skip-checks")
        self.assertEqual(md.returncode, 0, md.stderr)
        self.assertIn("### Changed files", md.stdout)
        self.assertIn("Changed files", md.stdout)
        js = self.run_cli("--base", "3ed1bd9", "--head", "HEAD", "--skip-checks", "--json")
        self.assertEqual(js.returncode, 0, js.stderr)
        data = json.loads(js.stdout)
        self.assertEqual(set(data), {"base_sha", "head_sha", "merge_tree_clean", "files", "checks"})
        self.assertIsInstance(data["files"], dict)
        self.assertEqual(data["checks"]["overall_status"], "NOT RUN")

    def test_injected_local_path_is_blocked(self) -> None:
        report = {
            "base_sha": "/Users/tester/private", "head_sha": "abc",
            "merge_tree_clean": True, "files": {},
            "checks": {"python_version": "3.9", "overall_status": "NOT RUN", "tests_run": "NOT RUN", "demo_smoke": "NOT RUN"},
        }
        stdout = io.StringIO()
        with mock.patch.object(generator, "build_report", return_value=report):
            with contextlib.redirect_stdout(stdout):
                code = generator.main(["--skip-checks"])
        self.assertEqual(code, 1)
        self.assertEqual(stdout.getvalue(), "")

    def test_current_worktree_output_has_no_local_path_leak(self) -> None:
        result = self.run_cli("--base", "3ed1bd9", "--head", "HEAD", "--skip-checks")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(generator.safe_output(result.stdout))


if __name__ == "__main__":
    unittest.main()
