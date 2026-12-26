import json
import os
import plistlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import install_board as board_tool
from tools.install_board import APP, BoardError, PREVIOUS_APP, STATE

# A small stand-in repository: the installer runs these files exactly as it runs the real ones.
SESSION = '''
import json, os, sys
from pathlib import Path
def run(register, trial, native):
    home = Path(os.environ["AGENT_DASHBOARD_PREVIEW_HOME"])
    if json.loads(sys.stdin.read())["op"] == "template":
        print("<!doctype html>"); return
    if (home / "history-corrections.json").exists() and "bad" in (home / "history-corrections.json").read_text():
        print(json.dumps({"error": "rejected"})); return
    rows = json.loads((home / "tasks.json").read_text())
    for name in ("codex-exports",):
        rows += [json.loads(p.read_text()) for p in sorted((home / name).glob("*.json"))]
    if (home / "pr-rows.json").exists():
        rows += json.loads((home / "pr-rows.json").read_text())["rows"]
    (home / "shared").mkdir(exist_ok=True)
    (home / "shared" / "snapshot.json").write_text("{}")
    print(json.dumps({"private": {"handoffs": {"rows": rows, "warnings": []}}}))
'''
BUILD = '''
import plistlib, sys
from pathlib import Path
app, home = Path(sys.argv[1]), sys.argv[3]
root = Path(__file__).resolve().parents[1]
if (root / "fail-build").exists():
    print("Desk.swift:1:1: error: compiler error", file=sys.stderr); sys.exit("Traceback: last line")
(app / "Contents/MacOS").mkdir(parents=True)
(app / "Contents/Info.plist").write_bytes(plistlib.dumps(
    {"CFBundleExecutable": "Desk", "DeskRoot": str(root), "DeskPreviewHome": home}))
program = app / "Contents/MacOS/Desk"
silent = (root / "fail-launch").exists()
program.write_text("#!/bin/sh\\n" + ("" if silent else f"mkdir -p '{home}/shared'; echo '{{}}' > '{home}/shared/snapshot.json'\\n")
                   + "exec sleep 60\\n")
program.chmod(0o755)
'''
PRS = '''
import json, os, sys
from pathlib import Path
os.umask(0o077)
home, root = Path(sys.argv[2]), Path(__file__).resolve().parents[1]
if (root / "fail-prs").exists():
    (home / "pr-rows.json").write_text('{"rows": []}'); print("failed=one"); sys.exit(1)
(home / "pr-rows.json").write_text((root / "prs.json").read_text())
'''
ROW = {"repo": "demo", "code": "T-1", "state": "reported"}


def git(folder, *args):
    return subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@example.com",
                           *args], check=True, capture_output=True, text=True).stdout.strip()


def tree(folder):
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*"))
            if p.is_file() and p.name != board_tool.LOCK}


class InstallBoardTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.origin, self.repo = self.root / "origin", self.root / "repo"
        (self.origin / "tools").mkdir(parents=True)
        for name, text in (("__init__", ""), ("desk_session", SESSION), ("build_desk", BUILD), ("desk_pr_rows", PRS)):
            (self.origin / "tools" / f"{name}.py").write_text(text)
        (self.origin / "prs.json").write_text(json.dumps({"rows": [dict(ROW, code="pr-1")]}))
        (self.origin / ".gitignore").write_text("__pycache__/\n")
        git(self.origin, "init", "-q", "-b", "main")
        self.commit("first")
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.repo)], check=True, capture_output=True)
        self.releases, self.source = self.root / "releases", self.root / "source"
        self.releases.mkdir()
        self.source.mkdir(mode=0o700)
        self.private("tasks.json", [ROW])
        self.private("pr-sources.json", {"format": 1})
        self.board = self.root / "home" / "board"
        self.board.parent.mkdir()
        signer = patch.object(board_tool, "_sign")
        signer.start()
        self.addCleanup(signer.stop)

    def private(self, name, value, folder=None, mode=0o600):
        file = (folder or self.source) / name
        file.write_text(value if isinstance(value, str) else json.dumps(value))
        file.chmod(mode)
        return file

    def commit(self, message, **files):
        for name, text in files.items():
            (self.origin / name.replace("_", "-")).write_text(text)
        git(self.origin, "add", "-A")
        git(self.origin, "commit", "-q", "--allow-empty", "-m", message)
        return git(self.origin, "rev-parse", "HEAD")

    def install(self, extras=()):
        return board_tool.install(self.board, self.repo, self.releases, self.source, list(extras))

    def update(self):
        return board_tool.update(self.board)

    def app_info(self, name=APP):
        return plistlib.loads((self.board / name / "Contents" / "Info.plist").read_bytes())

    def assert_no_leftovers(self):
        self.assertEqual([p.name for p in self.board.parent.iterdir() if p.name.startswith(".board-work-")], [])

    def test_install_copies_only_private_data_and_runs_from_its_own_checkout(self):
        (self.source / "Old.app").mkdir()
        self.private("DeskSender-abc", "binary")
        self.private("desk.lock", "")
        (self.source / "shared").mkdir()
        exports = self.source / "codex-exports"
        exports.mkdir()
        self.private("old.json", dict(ROW, code="OLD"), exports)
        before = tree(self.source)
        result = self.install()
        self.assertEqual(result["rows"], 2)
        self.assertEqual(self.board.stat().st_mode & 0o777, 0o700)
        for name in ("Old.app", "DeskSender-abc", "shared", "desk.lock"):
            self.assertFalse((self.board / name).exists(), name)
        for name in board_tool.EXPORTS:
            self.assertEqual((self.board / name).stat().st_mode & 0o777, 0o700)
            self.assertEqual(list((self.board / name).iterdir()), [])
        for name in ("tasks.json", "pr-rows.json", STATE):
            self.assertEqual((self.board / name).stat().st_mode & 0o777, 0o600)
        release = self.releases / f"board-{result['commit'][:12]}"
        self.assertEqual(self.app_info()["DeskRoot"], str(release))
        self.assertEqual(self.app_info()["DeskPreviewHome"], str(self.board))
        self.assertEqual(tree(self.source), before)
        self.assert_no_leftovers()

    def test_report_hook_copy_follows_install_and_update(self):
        launcher = self.origin / "tools" / board_tool.LAUNCHER
        launcher.write_text("one")
        self.commit("launcher")
        self.install()
        copy = self.board / board_tool.HOOK
        self.assertEqual((copy.read_text(), copy.stat().st_mode & 0o777), ("one", 0o600))
        launcher.write_text("two")
        self.commit("newer launcher")
        self.update()
        self.assertEqual(copy.read_text(), "two")

    def test_install_refuses_unsafe_input_and_leaves_nothing_behind(self):
        cases = {"existing": lambda: self.board.mkdir(),
                 "broad": lambda: self.private("tasks.json", [ROW], mode=0o644),
                 "broken": lambda: self.private("tasks.json", "{"),
                 "missing": lambda: self.source.rename(self.root / "moved")}
        for name, prepare in cases.items():
            with self.subTest(name):
                prepare()
                with self.assertRaises(BoardError):
                    self.install()
                if name == "existing":
                    self.assertEqual(list(self.board.iterdir()), [])
                    self.board.rmdir()
                self.assertFalse(self.board.exists())
                self.assertEqual(list(self.releases.iterdir()), [])
                self.assert_no_leftovers()

    def test_symlinked_data_is_refused(self):
        (self.source / "tasks.json").rename(self.root / "elsewhere.json")
        (self.source / "tasks.json").symlink_to(self.root / "elsewhere.json")
        with self.assertRaises(BoardError):
            self.install()

    def test_update_switches_version_and_keeps_data_and_the_previous_app(self):
        first = self.install()["commit"]
        self.private("new.json", dict(ROW, code="NEW"), self.board / "codex-exports")
        second = self.commit("second")
        result = self.update()
        self.assertTrue(result["changed"])
        self.assertEqual(result["rows"], 3)
        self.assertEqual(self.app_info()["DeskRoot"], str(self.releases / f"board-{second[:12]}"))
        self.assertEqual(self.app_info(PREVIOUS_APP)["DeskRoot"], str(self.releases / f"board-{first[:12]}"))
        self.assertTrue((self.board / "codex-exports" / "new.json").exists())
        third = self.commit("third")
        self.update()
        self.assertEqual(sorted(p.name for p in self.releases.iterdir()),
                         sorted(f"board-{c[:12]}" for c in (second, third)))
        self.assertEqual(json.loads((self.board / STATE).read_text())["created"], [second, third])

    def test_repeated_update_changes_nothing(self):
        self.install()
        before = tree(self.board)
        for _ in range(2):
            result = self.update()
            self.assertFalse(result["changed"])
        self.assertEqual(tree(self.board), before)

    def test_failed_build_or_launch_keeps_app_data_and_checkouts(self):
        self.install()
        before, releases = tree(self.board), sorted(p.name for p in self.releases.iterdir())
        for marker in ("fail_build", "fail_launch"):
            with self.subTest(marker):
                self.commit(marker, **{marker: "1"})
                with patch.object(board_tool, "check_launch",
                                  lambda app, home, real=board_tool.check_launch: real(app, home, 1.0)):
                    with self.assertRaises(BoardError):
                        self.update()
                self.assertEqual(tree(self.board), before)
                self.assertEqual(sorted(p.name for p in self.releases.iterdir()), releases)
                self.assert_no_leftovers()
                (self.origin / marker.replace("_", "-")).unlink()

    def test_failed_switch_restores_every_file(self):
        self.install()
        self.commit("second")
        self.update()
        before = tree(self.board)
        self.commit("third")
        real = board_tool._write

        def write(target, raw, mode=0o600):
            if target == self.board / STATE:
                raise OSError("disk full")
            real(target, raw, mode)
        with patch.object(board_tool, "_write", write), self.assertRaises(OSError):
            self.update()
        self.assertEqual(tree(self.board), before)

    def test_failed_pull_request_refresh_keeps_the_old_rows(self):
        self.install()
        old = (self.board / "pr-rows.json").read_bytes()
        self.commit("prs", fail_prs="1")
        result = self.update()
        self.assertTrue(result["changed"])
        self.assertIn("one", result["pr_failure"])
        self.assertEqual((self.board / "pr-rows.json").read_bytes(), old)

    def test_changed_checkout_is_never_removed(self):
        first = self.install()["commit"]
        kept = self.releases / f"board-{first[:12]}"
        (kept / "note.txt").write_text("mine")
        self.commit("second")
        self.update()
        self.commit("third")
        self.assertTrue(self.update()["notes"])
        self.assertTrue((kept / "note.txt").exists())

    def test_add_private_checks_backs_up_and_refuses(self):
        self.install([self.private("history-corrections.json", {"v": 1}, self.root)])
        before = tree(self.board)
        for name, value, mode in (("history-corrections.json", "{", 0o600), ("tasks.json", [], 0o600),
                                  ("history-corrections.json", {"v": "bad"}, 0o600),
                                  ("history-corrections.json", {"v": 2}, 0o644)):
            file = self.private(name, value, self.root, mode)
            with self.assertRaises(BoardError):
                board_tool.add_private(self.board, file)
            self.assertEqual(tree(self.board), before)
        result = board_tool.add_private(self.board, self.private("history-corrections.json", {"v": 2}, self.root))
        self.assertEqual(json.loads((self.board / "history-corrections.json").read_text()), {"v": 2})
        self.assertEqual(json.loads(Path(result["backup"]).read_text()), {"v": 1})

    def test_app_that_never_reads_is_stopped_and_reported(self):
        app = self.root / "Silent.app"
        (app / "Contents" / "MacOS").mkdir(parents=True)
        (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable": "Desk"}))
        program = app / "Contents" / "MacOS" / "Desk"
        program.write_text("#!/bin/sh\nexec sleep 60\n")
        program.chmod(0o755)
        home = self.root / "check"
        home.mkdir()
        # Ask the process itself: a busy computer may stop the App before it can write a file.
        started, real = [], subprocess.Popen
        with patch.object(subprocess, "Popen", side_effect=lambda *a, **k: started.append(real(*a, **k)) or started[-1]):
            with self.assertRaisesRegex(BoardError, "沒有讀到資料"):
                board_tool.check_launch(app, home, 1.0)
        self.assertEqual(len(started), 1)
        self.assertIsNotNone(started[0].returncode)

    def test_command_file_and_messages(self):
        self.install()
        command = self.board / board_tool.COMMAND
        self.assertEqual(command.stat().st_mode & 0o777, 0o700)
        self.assertIn(str(self.board / board_tool.TOOL), command.read_text())
        self.commit("bad", fail_build="1")
        result = subprocess.run([sys.executable, "-IB", str(self.board / board_tool.TOOL), "update",
                                 "--board", str(self.board)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Desk.swift:1:1: error: compiler error", result.stderr)


if __name__ == "__main__":
    unittest.main()
