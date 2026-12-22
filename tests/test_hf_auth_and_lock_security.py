"""Adversarial regression checks for HF22A packet locking and directories."""
import select
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tools import handoff_packet as hp  # noqa: E402

TOOL = ROOT / "tools" / "handoff_packet.py"
PAUSED_WRITER = r'''
import sys
from tools import handoff_packet as hp
original = hp._add
def paused(*args, **kwargs):
    print("LOCKED_AND_LOADED", flush=True)
    sys.stdin.buffer.read(1)
    return original(*args, **kwargs)
hp._add = paused
hp.record_artifact(sys.argv[1], "task", "first", "output", "v1", b"first")
'''
ANNOUNCED_WRITER = r'''
import sys
from tools import handoff_packet as hp
original = hp.fcntl.flock
def announced(fd, operation):
    print("ATTEMPTING_LOCK", flush=True)
    return original(fd, operation)
hp.fcntl.flock = announced
try:
    hp.record_artifact(sys.argv[1], "task", "second", "output", "v1", b"second")
except hp.PacketError as exc:
    print(str(exc), file=sys.stderr)
    sys.exit(2)
'''
# HF22A's original lock protocol, reproduced using the unchanged packet helpers.
LEGACY_WRITER = r'''
import fcntl, os, sys
from tools import handoff_packet as hp
pdir = hp.packet_dir(sys.argv[1], "task")
fd = os.open(os.path.join(pdir, hp.LOCK_FILE),
             os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
try:
    print("ATTEMPTING_LOCK", flush=True)
    fcntl.flock(fd, fcntl.LOCK_EX)
    manifest = hp._load_manifest(pdir)
    hp._add(pdir, manifest, owner="second", role="output", version="v1",
            content=b"second", ext=".md")
finally:
    os.close(fd)
'''
LEGACY_PAUSED_WRITER = LEGACY_WRITER.replace(
    'pdir = hp.packet_dir',
    '''original_add = hp._add
def paused(*args, **kwargs):
    print("LOCKED_AND_LOADED", flush=True)
    sys.stdin.buffer.read(1)
    return original_add(*args, **kwargs)
hp._add = paused
pdir = hp.packet_dir''',
).replace('owner="second"', 'owner="first"').replace('    print("ATTEMPTING_LOCK", flush=True)\n', '')


class PacketLockSecurityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        hp.init(str(self.root), "task", "human", "brief", "wait")
        self.pdir = self.root / "tasks" / "task"
        self.lock = self.pdir / hp.LOCK_FILE

    def record(self, owner="dot", version="v1"):
        return hp.record_artifact(str(self.root), "task", owner, "output", version, b"data")

    def command(self, owner="dot", version="v1"):
        return [sys.executable, "-B", str(TOOL), "record-artifact", str(self.root),
                "task", "--owner", owner, "--role", "output", "--version", version,
                "--input", "-"]

    def test_preplanted_symlink_rejected_without_touching_target(self):
        target = self.root / "target"
        target.write_bytes(b"unchanged")
        self.lock.symlink_to(target)
        with self.assertRaisesRegex(hp.PacketError, "symlink"):
            self.record()
        self.assertEqual(target.read_bytes(), b"unchanged")
        self.assertEqual(len(list(self.pdir.glob("*-output-*"))), 0)

    def test_dangling_symlink_lock_rejected(self):
        self.lock.symlink_to(self.root / "absent")
        with self.assertRaisesRegex(hp.PacketError, "symlink"):
            self.record()
        self.assertFalse((self.root / "absent").exists())

    def test_verify_accepts_regular_lock(self):
        self.lock.touch(mode=0o600)
        self.assertEqual(hp.verify(str(self.root), "task"), [])

    def test_verify_rejects_symlink_lock(self):
        self.lock.symlink_to(self.pdir / hp.MANIFEST)
        self.assertTrue(any("symlink" in p for p in hp.verify(str(self.root), "task")))

    def test_verify_rejects_conflict_copy_of_lock(self):
        (self.pdir / ".packet.lock (1)").touch()
        self.assertTrue(any("conflict" in p for p in hp.verify(str(self.root), "task")))

    def test_verify_rejects_unregistered_lock_lookalike(self):
        (self.pdir / ".packet.lock.backup").touch()
        self.assertTrue(any("unregistered" in p for p in hp.verify(str(self.root), "task")))

    def test_directory_lock_is_rejected(self):
        self.lock.mkdir()
        with self.assertRaises(OSError):
            self.record()
        self.assertTrue(hp.verify(str(self.root), "task"))

    def test_fifo_lock_is_rejected_without_blocking(self):
        os.mkfifo(self.lock)
        result = subprocess.run(self.command(), input=b"data", capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn(b"invalid lock file", result.stderr)
        self.assertTrue(hp.verify(str(self.root), "task"))

    def test_eight_processes_compete_for_one_role_and_version(self):
        processes = [subprocess.Popen(self.command(f"writer-{i}"), stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                     for i in range(8)]
        try:
            for process in processes:
                process.stdin.write(b"data")
                process.stdin.close()
                process.stdin = None
            results = [p.communicate(timeout=30) for p in processes]
            self.assertEqual(sorted(p.returncode for p in processes), [0] + [2] * 7, results)
            for p, (_, stderr) in zip(processes, results):
                if p.returncode:
                    self.assertIn(b"already written", stderr)
            self.assertEqual(hp.verify(str(self.root), "task"), [])
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                    process.communicate()

    def test_read_only_lock_fails_closed(self):
        self.lock.touch(mode=0o600)
        self.lock.chmod(0o400)
        if os.access(self.lock, os.W_OK):
            self.skipTest("current user can write a mode-0400 lock")
        with self.assertRaises(PermissionError):
            self.record()
        self.assertEqual(hp.verify(str(self.root), "task"), [])

    def test_read_only_directory_fails_closed_when_lock_missing(self):
        self.pdir.chmod(0o500)
        self.addCleanup(self.pdir.chmod, 0o700)
        if os.access(self.pdir, os.W_OK):
            self.skipTest("current user can write a mode-0500 directory")
        with self.assertRaises(PermissionError):
            self.record()
        self.assertEqual(hp.verify(str(self.root), "task"), [])

    def test_read_only_directory_fails_closed_with_existing_lock(self):
        self.lock.touch(mode=0o600)
        self.pdir.chmod(0o500)
        self.addCleanup(self.pdir.chmod, 0o700)
        if os.access(self.pdir, os.W_OK):
            self.skipTest("current user can write a mode-0500 directory")
        with self.assertRaises(PermissionError):
            self.record()
        self.assertEqual(hp.verify(str(self.root), "task"), [])

    def test_lock_is_released_after_rejected_duplicate(self):
        self.record()
        with self.assertRaises(hp.PacketError):
            self.record("other")
        self.record("other", "v2")
        self.assertEqual(hp.verify(str(self.root), "task"), [])

    def test_lock_mode_restricts_new_file(self):
        self.record()
        self.assertEqual(self.lock.stat().st_mode & 0o077, 0)
        self.assertEqual(hp.verify(str(self.root), "task"), [])

    def test_symlinked_tasks_directory_rejected(self):
        other = self.root / "other"
        other.mkdir()
        (other / "tasks").symlink_to(self.root / "tasks", target_is_directory=True)
        with self.assertRaisesRegex(hp.PacketError, "symlink"):
            hp.record_artifact(str(other), "task", "dot", "output", "v1", b"data")
        self.assertTrue(any("symlink" in p for p in hp.verify(str(other), "task")))

    def test_replacing_held_lock_must_not_allow_two_writers(self):
        # Hold the first writer inside _add, after loading the manifest.
        helper = r'''
import sys
from tools import handoff_packet as hp
original = hp._add
def paused(*args, **kwargs):
    print("LOCKED_AND_LOADED", flush=True)
    sys.stdin.buffer.read(1)
    return original(*args, **kwargs)
hp._add = paused
hp.record_artifact(sys.argv[1], "task", "first", "output", "v1", b"first")
'''
        second_helper = r'''
import sys
from tools import handoff_packet as hp
original = hp.fcntl.flock
def announced(fd, operation):
    print("ATTEMPTING_LOCK", flush=True)
    return original(fd, operation)
hp.fcntl.flock = announced
try:
    hp.record_artifact(sys.argv[1], "task", "second", "output", "v1", b"second")
except hp.PacketError as exc:
    print(str(exc), file=sys.stderr)
    sys.exit(2)
'''
        first = subprocess.Popen([sys.executable, "-B", "-u", "-c", helper, str(self.root)],
                                 cwd=str(ROOT), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE)
        second = None
        try:
            ready, _, _ = select.select([first.stdout], [], [], 10)
            self.assertTrue(ready, "first writer did not acquire the lock in time")
            self.assertEqual(first.stdout.readline().strip(), b"LOCKED_AND_LOADED")
            self.lock.unlink()
            second = subprocess.Popen(
                [sys.executable, "-B", "-u", "-c", second_helper, str(self.root)],
                cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            ready, _, _ = select.select([second.stdout], [], [], 10)
            self.assertTrue(ready, "second writer did not attempt the lock in time")
            self.assertEqual(second.stdout.readline().strip(), b"ATTEMPTING_LOCK")
            with self.assertRaises(subprocess.TimeoutExpired):
                second.wait(timeout=0.5)
            _, first_err = first.communicate(input=b"x", timeout=10)
            _, second_err = second.communicate(timeout=10)
            self.assertEqual(first.returncode, 0, first_err)
            self.assertEqual(second.returncode, 2, second_err)
            self.assertIn(b"already written", second_err)
            self.assertEqual(hp.verify(str(self.root), "task"), [])
        finally:
            if first.poll() is None:
                first.kill()
                first.communicate()
            if second is not None and second.poll() is None:
                second.kill()
                second.communicate()

    def paused_writer(self, helper=PAUSED_WRITER):
        process = subprocess.Popen(
            [sys.executable, "-B", "-u", "-c", helper, str(self.root)],
            cwd=str(ROOT), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        self.addCleanup(self.stop_process, process)
        ready, _, _ = select.select([process.stdout], [], [], 10)
        self.assertTrue(ready, "first writer did not acquire the lock in time")
        self.assertEqual(process.stdout.readline().strip(), b"LOCKED_AND_LOADED")
        return process

    @staticmethod
    def stop_process(process):
        if process.poll() is None:
            process.kill()
        process.communicate()

    def test_replacing_packet_directory_must_not_allow_two_writers(self):
        first = self.paused_writer()
        replacement = self.root / "replacement"
        shutil.copytree(self.pdir, replacement)
        self.pdir.rename(self.root / "displaced")
        replacement.rename(self.pdir)
        second = subprocess.Popen(
            [sys.executable, "-B", "-u", "-c", ANNOUNCED_WRITER, str(self.root)],
            cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        self.addCleanup(self.stop_process, second)
        ready, _, _ = select.select([second.stdout], [], [], 10)
        self.assertTrue(ready, "second writer did not attempt the lock in time")
        self.assertEqual(second.stdout.readline().strip(), b"ATTEMPTING_LOCK")
        with self.assertRaises(subprocess.TimeoutExpired):
            second.wait(timeout=0.5)
        _, first_err = first.communicate(input=b"x", timeout=10)
        _, second_err = second.communicate(timeout=10)
        self.assertEqual(first.returncode, 0, first_err)
        self.assertEqual(second.returncode, 2, second_err)
        self.assertIn(b"already written", second_err)
        self.assertEqual(hp.verify(str(self.root), "task"), [])

    @unittest.expectedFailure
    def test_legacy_writer_must_not_bypass_replaced_lock(self):
        first = self.paused_writer()
        self.lock.unlink()
        second = subprocess.run(
            [sys.executable, "-B", "-u", "-c", LEGACY_WRITER, str(self.root)],
            cwd=str(ROOT), capture_output=True, timeout=10,
        )
        _, first_err = first.communicate(input=b"x", timeout=10)
        self.assertNotEqual((first.returncode, second.returncode), (0, 0),
                            (first_err, second.stderr, hp.verify(str(self.root), "task")))
        self.assertEqual(hp.verify(str(self.root), "task"), [])

    @unittest.expectedFailure
    def test_fixed_writer_must_not_bypass_replaced_legacy_lock(self):
        first = self.paused_writer(LEGACY_PAUSED_WRITER)
        self.lock.unlink()
        second = subprocess.run(self.command("second"), input=b"second", capture_output=True, timeout=10)
        _, first_err = first.communicate(input=b"x", timeout=10)
        self.assertNotEqual((first.returncode, second.returncode), (0, 0),
                            (first_err, second.stderr, hp.verify(str(self.root), "task")))
        self.assertEqual(hp.verify(str(self.root), "task"), [])

    def test_legacy_writer_waits_if_lock_is_unchanged(self):
        first = self.paused_writer()
        second = subprocess.Popen(
            [sys.executable, "-B", "-u", "-c", LEGACY_WRITER, str(self.root)],
            cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        self.addCleanup(self.stop_process, second)
        ready, _, _ = select.select([second.stdout], [], [], 10)
        self.assertTrue(ready, "legacy writer did not attempt the lock in time")
        self.assertEqual(second.stdout.readline().strip(), b"ATTEMPTING_LOCK")
        with self.assertRaises(subprocess.TimeoutExpired):
            second.wait(timeout=0.5)
        _, first_err = first.communicate(input=b"x", timeout=10)
        _, second_err = second.communicate(timeout=10)
        self.assertEqual(first.returncode, 0, first_err)
        self.assertNotEqual(second.returncode, 0, second_err)
        self.assertIn(b"already written", second_err)
        self.assertEqual(hp.verify(str(self.root), "task"), [])

    def test_offline_migration_requires_explicit_prerequisites(self):
        marker = self.root / "ran"
        command = [sys.executable, "-B", "-c", "import pathlib,sys; pathlib.Path(sys.argv[1]).touch()", str(marker)]
        for legacy_stopped, paths_protected in ((False, True), (True, False), (False, False)):
            with self.assertRaisesRegex(hp.PacketError, "requires stopped legacy"):
                hp.migrate_offline(str(self.root), command, legacy_stopped=legacy_stopped,
                                   paths_protected=paths_protected)
            self.assertFalse(marker.exists())

    def test_offline_migration_rejects_active_legacy_writer(self):
        first = self.paused_writer(LEGACY_PAUSED_WRITER)
        marker = self.root / "ran"
        command = [sys.executable, "-B", "-c", "import pathlib,sys; pathlib.Path(sys.argv[1]).touch()", str(marker)]
        with self.assertRaisesRegex(hp.PacketError, "active writer"):
            hp.migrate_offline(str(self.root), command, legacy_stopped=True, paths_protected=True)
        self.assertFalse(marker.exists())
        _, stderr = first.communicate(input=b"x", timeout=10)
        self.assertEqual(first.returncode, 0, stderr)
        self.assertEqual(hp.verify(str(self.root), "task"), [])

    def test_offline_migration_rejects_corrupt_packet_before_command(self):
        (self.pdir / "unexpected").touch()
        marker = self.root / "ran"
        command = [sys.executable, "-B", "-c", "import pathlib,sys; pathlib.Path(sys.argv[1]).touch()", str(marker)]
        with self.assertRaisesRegex(hp.PacketError, "verification failed"):
            hp.migrate_offline(str(self.root), command, legacy_stopped=True, paths_protected=True)
        self.assertFalse(marker.exists())

    def test_offline_migration_detects_lock_path_replacement(self):
        self.lock.touch()
        command = [sys.executable, "-B", "-c", "import os,sys; os.unlink(sys.argv[1])", str(self.lock)]
        with self.assertRaises((OSError, hp.PacketError)):
            hp.migrate_offline(str(self.root), command, legacy_stopped=True, paths_protected=True)

    def test_offline_migration_holds_locks_while_deployment_runs(self):
        deployment = "import sys; print('DEPLOYING', flush=True); sys.stdin.buffer.read(1)"
        migration = subprocess.Popen(
            [sys.executable, "-B", str(TOOL), "migrate-offline", "--legacy-stopped",
             "--paths-protected", str(self.root), "--", sys.executable, "-B", "-c", deployment],
            cwd=str(ROOT), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        self.addCleanup(self.stop_process, migration)
        ready, _, _ = select.select([migration.stdout], [], [], 10)
        self.assertTrue(ready, "deployment did not start")
        self.assertEqual(migration.stdout.readline().strip(), b"DEPLOYING")
        writers = [
            subprocess.Popen([sys.executable, "-B", "-u", "-c", script, str(self.root)],
                             cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            for script in (ANNOUNCED_WRITER, LEGACY_WRITER)
        ]
        for process in writers:
            self.addCleanup(self.stop_process, process)
            ready, _, _ = select.select([process.stdout], [], [], 10)
            self.assertTrue(ready, "writer did not attempt the lock")
            self.assertEqual(process.stdout.readline().strip(), b"ATTEMPTING_LOCK")
            with self.assertRaises(subprocess.TimeoutExpired):
                process.wait(timeout=0.3)
        # Do not allow test writers to proceed after the migration guard releases.
        for process in writers:
            process.kill()
            process.communicate()
        _, stderr = migration.communicate(input=b"x", timeout=10)
        self.assertEqual(migration.returncode, 0, stderr)
        self.assertEqual(hp.verify(str(self.root), "task"), [])


if __name__ == "__main__":
    unittest.main()
