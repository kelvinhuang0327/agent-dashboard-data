import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "tools" / "handoff_conflict_diag.py"


def _snapshot(root):
    result = {}
    for current, directories, files in os.walk(str(root), followlinks=False):
        current_path = Path(current)
        for name in list(directories) + files:
            path = current_path / name
            relative = path.relative_to(root).as_posix()
            if path.is_symlink():
                result[relative] = ("symlink", os.readlink(str(path)))
            elif path.is_file():
                result[relative] = ("file", hashlib.sha256(path.read_bytes()).hexdigest())
            elif path.is_dir():
                result[relative] = ("dir", None)
    return result


class HandoffConflictDiagTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        for directory in ("tasks", "state-logs", "signals"):
            (self.root / directory).mkdir()

    def tearDown(self):
        self.temporary.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPT), str(self.root), *args],
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            check=False,
        )

    def report(self):
        result = self.run_cli("--json")
        self.assertIn(result.returncode, (0, 1), result.stderr)
        return result.returncode, json.loads(result.stdout)

    def test_clean_workspace_with_normal_packet_lock_returns_zero(self):
        (self.root / "tasks" / ".packet.lock").write_text("locked", encoding="utf-8")
        result = self.run_cli()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_byte_identical_numbered_copy_is_classified(self):
        main = self.root / "tasks" / "rollup.json"
        main.write_text("same bytes", encoding="utf-8")
        (self.root / "tasks" / "rollup (1).json").write_bytes(main.read_bytes())
        code, report = self.report()
        self.assertEqual(code, 1)
        self.assertEqual(report["findings"][0]["classification"], "BYTE_IDENTICAL_ARCHIVE_CANDIDATE")

    def test_divergent_conflicted_copy_is_classified(self):
        (self.root / "state-logs" / "run.log").write_text("main", encoding="utf-8")
        (self.root / "state-logs" / "run (conflicted copy 2026-12-21).log").write_text("other", encoding="utf-8")
        code, report = self.report()
        self.assertEqual(code, 1)
        self.assertEqual(report["findings"][0]["classification"], "DIVERGENT_MANUAL_DIFF_REQUIRED")

    def test_packet_lock_numbered_copy_is_reported_as_conflict(self):
        (self.root / "tasks" / ".packet.lock (1)").write_text("copy", encoding="utf-8")
        code, report = self.report()
        self.assertEqual(code, 1)
        self.assertEqual(report["findings"][0]["type"], "CONFLICT_COPY")

    def test_tmp_leftover_is_reported(self):
        (self.root / "signals" / "transfer.tmp").write_text("partial", encoding="utf-8")
        code, report = self.report()
        self.assertEqual(code, 1)
        self.assertEqual(report["findings"][0]["type"], "TEMP_LEFTOVER")

    def test_symlink_is_reported_without_following_it(self):
        outside = self.root / "outside-target"
        outside.mkdir()
        (outside / "hidden.tmp").write_text("do not scan", encoding="utf-8")
        link = self.root / "signals" / "linked"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except (NotImplementedError, OSError) as exc:
            self.skipTest("symlink creation unavailable: {}".format(exc))
        code, report = self.report()
        self.assertEqual(code, 1)
        self.assertEqual(len(report["findings"]), 1)
        self.assertEqual(report["findings"][0]["type"], "SYMLINK")
        self.assertEqual(report["findings"][0]["severity"], "HIGH")

    def test_root_symlink_is_reported_without_scanning_target(self):
        (self.root / "tasks" / "hidden.tmp").write_text("do not scan", encoding="utf-8")
        link = self.root.parent / (self.root.name + "-link")
        try:
            link.symlink_to(self.root, target_is_directory=True)
        except (NotImplementedError, OSError) as exc:
            self.skipTest("symlink creation unavailable: {}".format(exc))
        result = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), str(link), "--json"],
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            check=False,
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(len(report["findings"]), 1)
        self.assertEqual(report["findings"][0]["type"], "SYMLINK")
        link.unlink()

    def test_scan_does_not_change_workspace_files_or_hashes(self):
        (self.root / "tasks" / "source.txt").write_text("source", encoding="utf-8")
        (self.root / "tasks" / "source (2).txt").write_text("copy", encoding="utf-8")
        (self.root / "state-logs" / "leftover.part").write_bytes(b"part")
        before = _snapshot(self.root)
        self.run_cli("--json")
        after = _snapshot(self.root)
        self.assertEqual(after, before)


if __name__ == "__main__":
    unittest.main()
