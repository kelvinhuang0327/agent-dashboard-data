"""All fixtures are synthetic and local. No operation dispatch is under test."""

import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from tools.claims import ClaimError, Coordinator


class ClaimsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "simulation.db"
        self.now = 1000
        self.coordinator = self.reopen()

    def reopen(self):
        return Coordinator(self.path, clock=lambda: self.now)

    def race(self, action):
        start = threading.Barrier(2, timeout=10)

        def request(i):
            coordinator = self.reopen()
            start.wait()
            try:
                return action(coordinator, i)
            except ClaimError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            return [r for r in pool.map(request, (0, 1)) if r is not None]

    def test_two_agents_only_one_wins(self):
        winners = self.race(lambda c, i: c.claim("job", f"agent-{i}", 10))
        self.assertEqual(len(winners), 1)
        status = self.coordinator.status("job")
        self.assertEqual(status["holder"], winners[0]["holder"])
        self.assertEqual(status["generation"], 1)
        self.assertNotIn("lease_id", status)
        with self.assertRaisesRegex(ClaimError, "busy"):
            self.coordinator.claim("job", "other", 10, 1)

    def test_renewal_fences_previous_copy_and_release_allows_reclaim(self):
        c = self.coordinator
        lease = c.claim("job", "agent", 10)
        self.now += 3
        renewed = self.reopen().renew(lease, 10)
        self.assertEqual(renewed["expires_at"], 1013)
        self.assertNotEqual(lease["lease_id"], renewed["lease_id"])
        with self.assertRaises(ClaimError):
            c.release(dict(lease, expires_at=1013))
        with self.assertRaises(ClaimError):
            c.renew(renewed, 2)
        c.release(renewed)
        self.assertEqual(self.reopen().status("job")["state"], "released")
        with self.assertRaises(ClaimError):
            c.complete(renewed, "k", True)
        with self.assertRaises(ClaimError):
            c.claim("job", "agent", 10)
        new = c.claim("job", "agent", 10, expected_generation=1)
        self.assertEqual(new["generation"], 2)
        with self.assertRaises(ClaimError):
            c.complete(renewed, "k", True)

    def test_expiry_boundary_restart_and_old_holder_fenced(self):
        c = self.coordinator
        lease = c.claim("job", "agent-A", 10)
        self.now += 10
        self.assertEqual(self.reopen().status("job")["state"], "expired")
        with self.assertRaises(ClaimError):
            c.renew(lease, 10)
        with self.assertRaises(ClaimError):
            c.complete(lease, "k", {})
        new = self.reopen().claim("job", "agent-B", 10, expected_generation=1)
        with self.assertRaises(ClaimError):
            c.release(lease)
        with self.assertRaises(ClaimError):
            c.complete(lease, "k", {})
        with self.assertRaises(ClaimError):
            c.complete(dict(new, lease_id=lease["lease_id"]), "k", {})
        self.assertIsNone(c.receipt("job", "k"))
        self.assertEqual(c.complete(new, "k", {})["generation"], 2)

    def test_identical_retries_are_reads_even_after_expiry(self):
        c = self.coordinator
        lease = c.claim("job", "agent", 10)
        first = c.complete(lease, "k", {"b": 1, "a": 2})
        self.now += 20
        self.assertEqual(self.reopen().complete(lease, "k", {"a": 2, "b": 1}), first)
        self.assertEqual(c.receipt("job", "k"), first)
        self.assertIsNone(c.receipt("job", "other-key"))
        self.assertNotIn("lease_id", first)
        self.assertNotIn("result", first)
        self.assertEqual(c.status("job")["state"], "completed")
        with self.assertRaises(ClaimError):
            c.complete(lease, "k", {"different": True})
        with self.assertRaises(ClaimError):
            c.complete(lease, "other-key", {"b": 1, "a": 2})
        with self.assertRaises(ClaimError):
            c.claim("job", "other", 10, 1)

    def test_receipt_digest_is_sorted_utf8_without_payload(self):
        c = self.coordinator
        lease = c.claim("job", "agent", 10)
        result = {"z": "模擬", "a": True}
        expected = hashlib.sha256('{"a":true,"z":"模擬"}'.encode("utf-8")).hexdigest()
        receipt = c.complete(lease, "k", result)
        self.assertEqual(receipt["result_sha256"], expected)
        self.assertNotIn("模擬".encode("utf-8"), self.path.read_bytes())

    def test_two_retries_one_receipt(self):
        lease = self.coordinator.claim("job", "agent", 10)
        answers = self.race(lambda c, i: c.complete(lease, "retry", {"ok": True}))
        self.assertEqual(len(answers), 2)
        self.assertEqual(answers[0], answers[1])
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(key) FROM jobs").fetchone()[0], 1)

    def test_same_key_across_distinct_tasks_only_one_effect(self):
        leases = [self.coordinator.claim(str(i), "agent", 10) for i in range(2)]
        results = self.race(lambda c, i: c.complete(leases[i], "once", {"n": i}))
        self.assertEqual(len(results), 1)
        states = [self.coordinator.status(str(i))["state"] for i in range(2)]
        self.assertCountEqual(states, ["active", "completed"])

    def test_crash_on_both_sides_of_commit(self):
        lease = self.coordinator.claim("job", "agent", 10)
        # The worker exits abruptly either while the SQLite transaction is open
        # or after commit but before the caller gets an acknowledgement.
        worker = """
import json, os, sys
from contextlib import contextmanager
from tools.claims import Coordinator
c = Coordinator(sys.argv[1], clock=lambda: 1001)
lease = json.load(sys.stdin)
original = c._db
@contextmanager
def interrupt_commit():
    with original() as db:
        yield db
        os._exit(71)
if sys.argv[2] == 'before':
    c._db = interrupt_commit
c.complete(lease, 'k', {'n': 1})
os._exit(72)
"""
        for phase, expected in (("before", 71), ("after", 72)):
            result = subprocess.run(
                [sys.executable, "-B", "-c", worker, str(self.path), phase],
                cwd=Path(__file__).resolve().parents[1], input=json.dumps(lease),
                capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, expected, result.stderr)
            self.now = 1001
            receipt = self.reopen().receipt("job", "k")
            if phase == "before":
                self.assertIsNone(receipt)
                self.assertEqual(self.coordinator.status("job")["state"], "active")
            else:
                self.assertEqual(receipt["completed_at"], 1001)
                self.now = 1005
                self.assertEqual(self.reopen().complete(lease, "k", {"n": 1}), receipt)

    def test_clock_rollback_even_after_rejected_operation(self):
        c = self.coordinator
        lease = c.claim("job", "agent", 1)
        self.now = 1001
        with self.assertRaisesRegex(ClaimError, "not_live"):
            c.complete(lease, "k", True)
        self.now = 1000
        with self.assertRaisesRegex(ClaimError, "unsafe_clock"):
            self.reopen().complete(lease, "k", True)
        self.now = 1002
        self.assertIsNone(c.receipt("job", "k"))

    def test_reject_bad_inputs_without_changing_task(self):
        c = self.coordinator
        for ttl in (0, -1, 3601, 1.2, True, float("nan"), float("inf")):
            with self.assertRaises(ClaimError):
                c.claim("job", "agent", ttl)
        for bad in ("", None, "  ", "a\n", "a" * 129):
            with self.assertRaises(ClaimError):
                c.claim("job", bad, 1)
        with self.assertRaises(ClaimError):
            c.claim("job", "agent", 1, False)
        self.assertEqual(c.status("job")["generation"], 0)
        lease = c.claim("job", "agent", 1)
        for forged in (None, {}, dict(lease, holder="other"), dict(lease, generation=True)):
            with self.assertRaises(ClaimError):
                c.complete(forged, "k", True)
        for bad in (float("nan"), {0: "a"}, (1, 2)):
            with self.assertRaises(ClaimError):
                c.complete(lease, "k", bad)
        self.assertEqual(c.status("job")["state"], "active")

    def test_pinned_restart_never_initializes_another_store(self):
        pin = self.coordinator.identity
        c = Coordinator(self.path, clock=lambda: self.now, expected_identity=pin)
        self.assertEqual(c.identity, pin)
        self.path.rename(self.path.with_name("existing.db"))
        with self.assertRaisesRegex(ClaimError, "missing_database"):
            Coordinator(self.path, expected_identity=pin)
        self.assertFalse(self.path.exists())
        self.reopen()
        with self.assertRaisesRegex(ClaimError, "coordinator_changed"):
            Coordinator(self.path, expected_identity=pin)

    def test_guard_against_other_or_replaced_db(self):
        other = self.path.with_name("other.db")
        with closing(sqlite3.connect(other)) as db:
            db.execute("CREATE TABLE unrelated(value TEXT)")
        before = other.read_bytes()
        with self.assertRaisesRegex(ClaimError, "foreign_database"):
            Coordinator(other)
        self.assertEqual(other.read_bytes(), before)
        moved = self.path.with_name("moved.db")
        self.path.rename(moved)
        with self.assertRaises(sqlite3.Error):
            self.coordinator.status("job")
        self.assertFalse(self.path.exists())
        self.reopen()
        with self.assertRaisesRegex(ClaimError, "coordinator_changed"):
            self.coordinator.claim("job", "agent", 10)
