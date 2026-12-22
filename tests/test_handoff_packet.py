import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tools import handoff_packet as hp  # noqa: E402


class PacketTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.root = self._t.name
        hp.init(self.root, "vid-1", "human", "make a video", "only draft v1")
        self.pdir = os.path.join(self.root, "tasks", "vid-1")

    def tearDown(self):
        self._t.cleanup()

    def test_full_flow(self):
        hp.record_artifact(self.root, "vid-1", "duet", "prompt", "v1", b"p")
        hp.record_artifact(self.root, "vid-1", "dot", "output", "v1", b"o1")
        hp.record_artifact(self.root, "vid-1", "duet", "review", "v1", b"r1")
        hp.record_artifact(self.root, "vid-1", "dot", "output", "v2", b"o2")
        hp.record_artifact(self.root, "vid-1", "human", "approval", "v2", b"ok")
        self.assertEqual(hp.verify(self.root, "vid-1"), [])

    def test_init_twice_rejected(self):
        with self.assertRaises(FileExistsError):
            hp.init(self.root, "vid-1", "human", "x", "y")

    def test_empty_stop_after_rejected(self):
        with self.assertRaises(hp.PacketError):
            hp.init(self.root, "vid-2", "human", "x", "  ")

    def test_same_version_rejected(self):
        hp.record_artifact(self.root, "vid-1", "dot", "output", "v1", b"a")
        with self.assertRaises(hp.PacketError):
            hp.record_artifact(self.root, "vid-1", "muse", "output", "v1", b"b")

    def test_concurrent_writers_only_one_wins(self):
        tool = os.path.join(ROOT, "tools", "handoff_packet.py")
        for iteration in range(5):
            task_id = f"race-{iteration}"
            hp.init(self.root, task_id, "human", "brief", "wait")
            processes = [
                subprocess.Popen(
                    [sys.executable, "-B", tool, "record-artifact", self.root, task_id,
                     "--owner", f"agent-{owner}", "--role", "output", "--version", "v1",
                     "--input", "-"],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                )
                for owner in range(4)
            ]
            for process in processes:
                process.stdin.write(b"artifact")
                process.stdin.close()
                process.stdin = None
            results = [process.communicate(timeout=30) for process in processes]
            self.assertEqual(sorted(process.returncode for process in processes), [0, 2, 2, 2], results)
            self.assertTrue(all(b"already written" in results[i][1]
                                for i, process in enumerate(processes) if process.returncode), results)
            self.assertEqual(hp.verify(self.root, task_id), [])

    def test_symlink_lock_rejected(self):
        target = os.path.join(self.root, "lock-target")
        with open(target, "wb") as fh:
            fh.write(b"unchanged")
        os.symlink(target, os.path.join(self.pdir, hp.LOCK_FILE))
        with self.assertRaisesRegex(hp.PacketError, "symlink"):
            hp.record_artifact(self.root, "vid-1", "dot", "output", "v1", b"data")
        self.assertTrue(any("symlink" in problem for problem in hp.verify(self.root, "vid-1")))
        with open(target, "rb") as fh:
            self.assertEqual(fh.read(), b"unchanged")

    def test_conflict_file_detected(self):
        with open(os.path.join(self.pdir, "00-brief (1).md"), "w") as fh:
            fh.write("x")
        self.assertTrue(any("conflict" in p for p in hp.verify(self.root, "vid-1")))

    def test_tamper_detected(self):
        e = hp.record_artifact(self.root, "vid-1", "dot", "output", "v1", b"a")
        with open(os.path.join(self.pdir, e["file"]), "wb") as fh:
            fh.write(b"changed")
        self.assertTrue(any("sha256 mismatch" in p for p in hp.verify(self.root, "vid-1")))

    def test_orphan_and_missing(self):
        e = hp.record_artifact(self.root, "vid-1", "dot", "output", "v1", b"a")
        with open(os.path.join(self.pdir, "99-extra.md"), "w") as fh:
            fh.write("x")
        os.remove(os.path.join(self.pdir, e["file"]))
        probs = hp.verify(self.root, "vid-1")
        self.assertTrue(any("unregistered" in p for p in probs))
        self.assertTrue(any("missing file" in p for p in probs))

    def test_path_traversal_and_bad_ids(self):
        for bad in ("../x", "a/b", "/abs", "UPPER", ""):
            with self.assertRaises(hp.PacketError):
                hp.packet_dir(self.root, bad)
        with self.assertRaises(hp.PacketError):
            hp.record_artifact(self.root, "vid-1", "../evil", "output", "v1", b"a")
        with self.assertRaises(hp.PacketError):
            hp.record_artifact(self.root, "vid-1", "dot", "output", "1", b"a")
        with self.assertRaises(hp.PacketError):
            hp.record_artifact(self.root, "vid-1", "dot", "brief", "v2", b"a")

    def test_symlink_detected(self):
        os.symlink("/etc/hosts", os.path.join(self.pdir, "evil.md"))
        self.assertTrue(any("symlink" in p for p in hp.verify(self.root, "vid-1")))

    def test_newline_ids_and_version_rejected(self):
        for bad in ("vid-1\n", "a\n", "vid-2\r\n"):
            with self.assertRaises(hp.PacketError):
                hp.packet_dir(self.root, bad)
            with self.assertRaises(hp.PacketError):
                hp.init(self.root, bad, "human", "x", "wait")
        with self.assertRaises(hp.PacketError):
            hp.init(self.root, "vid-newline-owner", "human\n", "x", "wait")
        self.assertFalse(os.path.exists(os.path.join(self.root, "tasks", "vid-newline-owner")))
        with self.assertRaises(hp.PacketError):
            hp.record_artifact(self.root, "vid-1", "dot\n", "output", "v1", b"a")
        with self.assertRaises(hp.PacketError):
            hp.record_artifact(self.root, "vid-1", "dot", "output", "v1\n", b"a")
        with self.assertRaises(hp.PacketError):
            hp.record_artifact(self.root, "vid-1", "dot", "output", "v1", b"a", ext=".md\n")
        self.assertFalse(hp.ID_RE.fullmatch("vid-1\n"))
        self.assertFalse(hp.VERSION_RE.fullmatch("v1\n"))

    def test_invisible_stop_after_rejected(self):
        for idx, bad in enumerate((
            "",
            "   \t\n",
            "\u00a0",
            "\u200b",
            "\u200c\u200d\ufeff",
            "\u2060\u00ad\u202e",
            "\x00\x1b",
            " \u200b\u00a0\x07 ",
        )):
            tid = f"vid-invis-{idx}"
            with self.assertRaises(hp.PacketError, msg=repr(bad)):
                hp.init(self.root, tid, "human", "brief", bad)
            self.assertFalse(os.path.exists(os.path.join(self.root, "tasks", tid)))

    def test_symlink_root_with_trailing_slash_and_ancestor_rejected(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        target = os.path.join(outside.name, "target")
        os.mkdir(target)
        link = os.path.join(self.root, "root-link")
        os.symlink(target, link, target_is_directory=True)
        for bad_root in (link, link + "/", os.path.join(link, "sub"), os.path.join(link, "sub") + "/"):
            with self.assertRaises(hp.PacketError, msg=bad_root):
                hp.packet_dir(bad_root, "vid-x")
            with self.assertRaises(hp.PacketError, msg=bad_root):
                hp.init(bad_root, "vid-x", "human", "brief", "wait")
            probs = hp.verify(bad_root, "vid-x")
            self.assertTrue(probs and any("symlink" in p for p in probs), probs)
        self.assertEqual(os.listdir(target), [])

    def test_symlink_tasks_and_task_dir_rejected_everywhere(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        hp.init(outside.name, "target", "dot", "brief", "wait")

        # Symlinked tasks/ directory
        link_root = os.path.join(self.root, "alt-root")
        os.mkdir(link_root)
        os.symlink(os.path.join(outside.name, "tasks"), os.path.join(link_root, "tasks"), target_is_directory=True)
        with self.assertRaises(hp.PacketError):
            hp.init(link_root, "new-task", "dot", "brief", "wait")
        with self.assertRaises(hp.PacketError):
            hp.record_artifact(link_root, "target", "dot", "output", "v1", b"redirected")
        probs = hp.verify(link_root, "target")
        self.assertTrue(probs and any("symlink" in p for p in probs), probs)
        self.assertFalse(os.path.exists(os.path.join(outside.name, "tasks", "new-task")))

        # Symlinked tasks/<task_id> directory
        os.symlink(
            os.path.join(outside.name, "tasks", "target"),
            os.path.join(self.root, "tasks", "linked-task"),
            target_is_directory=True,
        )
        with self.assertRaises(hp.PacketError):
            hp.record_artifact(self.root, "linked-task", "dot", "output", "v1", b"redirected")
        probs = hp.verify(self.root, "linked-task")
        self.assertTrue(probs and any("symlink" in p for p in probs), probs)
        self.assertEqual(hp.verify(outside.name, "target"), [])

    def test_symlink_manifest_and_input_rejected_with_nofollow(self):
        outside = os.path.join(self.root, "secret.txt")
        with open(outside, "wb") as fh:
            fh.write(b"secret")
        in_link = os.path.join(self.root, "in-link.md")
        os.symlink(outside, in_link)
        tool = os.path.join(ROOT, "tools", "handoff_packet.py")
        res = subprocess.run(
            [
                sys.executable, "-B", tool, "record-artifact", self.root, "vid-1",
                "--owner", "dot", "--role", "output", "--version", "v1", "--input", in_link,
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 2)
        self.assertIn("symlink", res.stderr.lower())

        # Replace manifest.json with symlink
        mp = os.path.join(self.pdir, hp.MANIFEST)
        os.remove(mp)
        os.symlink(outside, mp)
        with self.assertRaises(hp.PacketError):
            hp.record_artifact(self.root, "vid-1", "dot", "output", "v1", b"data")
        probs = hp.verify(self.root, "vid-1")
        self.assertTrue(probs and any("symlink" in p for p in probs), probs)

        # Direct nofollow helpers refuse symlinks
        with self.assertRaises(hp.PacketError):
            hp._read_bytes_nofollow(in_link, "test")
        with self.assertRaises(hp.PacketError):
            hp._write_new(in_link, b"overwrite")

    def test_verify_cli_symlink_root_returns_exit_1(self):
        link = os.path.join(self.root, "cli-link")
        os.symlink(self.root, link, target_is_directory=True)
        tool = os.path.join(ROOT, "tools", "handoff_packet.py")
        res = subprocess.run([sys.executable, "-B", tool, "verify", link + "/", "vid-1"], capture_output=True, text=True)
        self.assertEqual(res.returncode, 1)
        self.assertIn("FAIL:", res.stderr)
        self.assertIn("symlink", res.stderr)

    def test_cli_exit_codes(self):
        tool = os.path.join(ROOT, "tools", "handoff_packet.py")
        ok = subprocess.run([sys.executable, "-B", tool, "verify", self.root, "vid-1"], capture_output=True)
        self.assertEqual(ok.returncode, 0)
        with open(os.path.join(self.pdir, "x (1).md"), "w") as fh:
            fh.write("x")
        bad = subprocess.run([sys.executable, "-B", tool, "verify", self.root, "vid-1"], capture_output=True)
        self.assertEqual(bad.returncode, 1)
        err = subprocess.run([sys.executable, "-B", tool, "verify", self.root, "BAD/ID"], capture_output=True)
        self.assertEqual(err.returncode, 2)


if __name__ == "__main__":
    unittest.main()
