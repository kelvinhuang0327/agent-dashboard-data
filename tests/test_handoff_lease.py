"""Tests for tools.handoff_lease multi-agent handoff bridge and CLI."""

import json
import os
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
from tools.handoff_lease import (
    acquire_handoff_claim,
    build_claim_key,
    complete_handoff_claim,
    inspect_handoff_claim,
    release_handoff_claim,
    renew_handoff_claim,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


class HandoffLeaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.db = self.dir / "handoff.db"
        self.id_file = self.dir / "handoff.identity"
        self.now = 1000.0

    def clock(self):
        return self.now

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-B", "-m", "tools.handoff_lease", *args],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=15,
        )

    def test_build_claim_key_and_identifier_validation(self):
        self.assertEqual(build_claim_key("HF6-CLAIM-LEASE-BRIDGE", "v1"), "HF6-CLAIM-LEASE-BRIDGE:v1")
        self.assertEqual(build_claim_key("doc.sync_2", "v12"), "doc.sync_2:v12")
        for bad_task in ("", "task:v1", "task with space", "-lead", "a/b", "a\n", "a" * 97):
            with self.assertRaises(ValueError):
                build_claim_key(bad_task, "v1")
        for bad_ver in ("", "v0", "v01", "1", "V1", "v1.0", "v1a", "v1\n"):
            with self.assertRaises(ValueError):
                build_claim_key("task-1", bad_ver)
        for bad_agent in ("", "dot muse", "dot:1", "-dot", "a/b", "a" * 65):
            with self.assertRaises(ValueError):
                acquire_handoff_claim(self.db, self.id_file, "task-1", "v1", bad_agent, clock=self.clock)

    def test_two_agents_race_only_one_wins(self):
        start = threading.Barrier(2, timeout=10)

        def attempt(agent):
            start.wait()
            try:
                return acquire_handoff_claim(
                    self.db, self.id_file, "TASK-1", "v1", agent, ttl=30, clock=self.clock
                )
            except ClaimError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            winners = [r for r in pool.map(attempt, ("dot", "muse")) if r is not None]

        self.assertEqual(len(winners), 1)
        winner = winners[0]
        self.assertEqual(winner["task"], "TASK-1:v1")
        self.assertEqual(winner["generation"], 1)
        self.assertIn(winner["holder"], ("dot", "muse"))
        self.assertTrue(self.id_file.exists())
        self.assertEqual(self.id_file.read_text(encoding="ascii").strip(), winner["coordinator_identity"])

        status = inspect_handoff_claim(self.db, self.id_file, "TASK-1", "v1", clock=self.clock)
        self.assertEqual(status["state"], "active")
        self.assertEqual(status["holder"], winner["holder"])
        self.assertEqual(status["generation"], 1)
        self.assertNotIn("lease_id", status)

        loser = "muse" if winner["holder"] == "dot" else "dot"
        with self.assertRaisesRegex(ClaimError, "generation_conflict"):
            acquire_handoff_claim(
                self.db, self.id_file, "TASK-1", "v1", loser, ttl=30, expected_generation=0, clock=self.clock
            )
        with self.assertRaisesRegex(ClaimError, "busy"):
            acquire_handoff_claim(
                self.db, self.id_file, "TASK-1", "v1", loser, ttl=30, expected_generation=1, clock=self.clock
            )

    def test_renew_rotates_token_and_fences_old_token(self):
        first = acquire_handoff_claim(
            self.db, self.id_file, "TASK-2", "v1", "dot", ttl=10, clock=self.clock
        )
        self.now += 4
        renewed = renew_handoff_claim(
            self.db, self.id_file, "TASK-2", "v1", first, ttl=10, clock=self.clock
        )
        self.assertEqual(renewed["generation"], 1)
        self.assertEqual(renewed["expires_at"], 1014.0)
        self.assertNotEqual(first["lease_id"], renewed["lease_id"])

        with self.assertRaisesRegex(ClaimError, "fenced"):
            renew_handoff_claim(self.db, self.id_file, "TASK-2", "v1", first, ttl=20, clock=self.clock)
        with self.assertRaisesRegex(ClaimError, "fenced"):
            release_handoff_claim(self.db, self.id_file, "TASK-2", "v1", first, clock=self.clock)
        with self.assertRaisesRegex(ClaimError, "fenced"):
            complete_handoff_claim(
                self.db, self.id_file, "TASK-2", "v1", dict(first, expires_at=1014.0), "k1", {"ok": True},
                clock=self.clock,
            )
        with self.assertRaisesRegex(ClaimError, "fenced"):
            renew_handoff_claim(self.db, self.id_file, "TASK-2", "v2", renewed, ttl=20, clock=self.clock)

    def test_release_allows_takeover_with_new_generation(self):
        dot_lease = acquire_handoff_claim(
            self.db, self.id_file, "TASK-3", "v1", "dot", ttl=30, clock=self.clock
        )
        released = release_handoff_claim(
            self.db, self.id_file, "TASK-3", "v1", dot_lease, clock=self.clock
        )
        self.assertEqual(released["state"], "released")
        self.assertEqual(released["generation"], 1)

        with self.assertRaisesRegex(ClaimError, "generation_conflict"):
            acquire_handoff_claim(
                self.db, self.id_file, "TASK-3", "v1", "muse", ttl=30, expected_generation=0, clock=self.clock
            )
        muse_lease = acquire_handoff_claim(
            self.db, self.id_file, "TASK-3", "v1", "muse", ttl=30, expected_generation=1, clock=self.clock
        )
        self.assertEqual(muse_lease["holder"], "muse")
        self.assertEqual(muse_lease["generation"], 2)

        with self.assertRaisesRegex(ClaimError, "fenced"):
            complete_handoff_claim(
                self.db, self.id_file, "TASK-3", "v1", dot_lease, "k-old", {"ok": False}, clock=self.clock
            )

    def test_ttl_expiry_allows_next_agent_with_generation_plus_one(self):
        dot_lease = acquire_handoff_claim(
            self.db, self.id_file, "TASK-4", "v1", "dot", ttl=1, clock=self.clock
        )
        self.now += 1
        status = inspect_handoff_claim(self.db, self.id_file, "TASK-4", "v1", clock=self.clock)
        self.assertEqual(status["state"], "expired")

        with self.assertRaisesRegex(ClaimError, "not_live"):
            renew_handoff_claim(self.db, self.id_file, "TASK-4", "v1", dot_lease, ttl=10, clock=self.clock)
        with self.assertRaisesRegex(ClaimError, "not_live"):
            complete_handoff_claim(
                self.db, self.id_file, "TASK-4", "v1", dot_lease, "k-exp", {"ok": True}, clock=self.clock
            )

        muse_lease = acquire_handoff_claim(
            self.db, self.id_file, "TASK-4", "v1", "muse", ttl=10, expected_generation=1, clock=self.clock
        )
        self.assertEqual(muse_lease["holder"], "muse")
        self.assertEqual(muse_lease["generation"], 2)

        with self.assertRaisesRegex(ClaimError, "fenced"):
            release_handoff_claim(self.db, self.id_file, "TASK-4", "v1", dot_lease, clock=self.clock)

    def test_complete_idempotent_retry_and_payload_conflict(self):
        lease = acquire_handoff_claim(
            self.db, self.id_file, "TASK-5", "v1", "dot", ttl=10, clock=self.clock
        )
        first = complete_handoff_claim(
            self.db, self.id_file, "TASK-5", "v1", lease, "receipt-1", {"b": 2, "a": 1}, clock=self.clock
        )
        self.assertNotIn("lease_id", first)
        self.assertNotIn("result", first)

        # Replay with identical semantic payload (reordered keys) succeeds even after TTL expiry.
        self.now += 60
        replay = complete_handoff_claim(
            self.db, self.id_file, "TASK-5", "v1", lease, "receipt-1", {"a": 1, "b": 2}, clock=self.clock
        )
        self.assertEqual(replay, first)

        # Same key with different payload must be rejected.
        with self.assertRaisesRegex(ClaimError, "receipt_conflict"):
            complete_handoff_claim(
                self.db, self.id_file, "TASK-5", "v1", lease, "receipt-1", {"a": 1, "b": 3}, clock=self.clock
            )
        # Different key with same payload must be rejected.
        with self.assertRaisesRegex(ClaimError, "receipt_conflict"):
            complete_handoff_claim(
                self.db, self.id_file, "TASK-5", "v1", lease, "receipt-2", {"a": 1, "b": 2}, clock=self.clock
            )

        # Same idempotency key across a different artifact version must be rejected.
        v2_lease = acquire_handoff_claim(
            self.db, self.id_file, "TASK-5", "v2", "muse", ttl=10, clock=self.clock
        )
        with self.assertRaisesRegex(ClaimError, "key_used"):
            complete_handoff_claim(
                self.db, self.id_file, "TASK-5", "v2", v2_lease, "receipt-1", {"a": 1, "b": 2}, clock=self.clock
            )

        status = inspect_handoff_claim(
            self.db, self.id_file, "TASK-5", "v1", idempotency_key="receipt-1", clock=self.clock
        )
        self.assertEqual(status["state"], "completed")
        self.assertEqual(status["receipt"]["result_sha256"], first["result_sha256"])

    def test_identity_file_tamper_mismatch_missing_and_symlink_fail_closed(self):
        lease = acquire_handoff_claim(
            self.db, self.id_file, "TASK-6", "v1", "dot", ttl=30, clock=self.clock
        )
        orig_pin = self.id_file.read_text(encoding="ascii")

        # 1. Tampered invalid content.
        self.id_file.write_text("not-a-valid-hex-identity\n", encoding="ascii")
        with self.assertRaisesRegex(ClaimError, "invalid_identity_file"):
            inspect_handoff_claim(self.db, self.id_file, "TASK-6", "v1", clock=self.clock)

        # 2. Tampered valid hex that does not match DB identity.
        self.id_file.write_text("0" * 32 + "\n", encoding="ascii")
        with self.assertRaisesRegex(ClaimError, "coordinator_changed"):
            inspect_handoff_claim(self.db, self.id_file, "TASK-6", "v1", clock=self.clock)
        with self.assertRaisesRegex(ClaimError, "coordinator_changed"):
            renew_handoff_claim(self.db, self.id_file, "TASK-6", "v1", lease, ttl=60, clock=self.clock)

        # 3. Missing identity file with existing non-empty DB fails closed even on acquire.
        self.id_file.unlink()
        with self.assertRaisesRegex(ClaimError, "missing_identity_file"):
            acquire_handoff_claim(self.db, self.id_file, "TASK-6", "v2", "muse", ttl=30, clock=self.clock)

        # 4. Restore pin, replace DB with a fresh DB -> coordinator_changed.
        self.id_file.write_text(orig_pin, encoding="ascii")
        backup = self.dir / "backup.db"
        self.db.rename(backup)
        Coordinator(self.db, clock=self.clock)
        with self.assertRaisesRegex(ClaimError, "coordinator_changed"):
            inspect_handoff_claim(self.db, self.id_file, "TASK-6", "v1", clock=self.clock)

        # 5. Missing DB with existing pin -> missing_database (does not recreate DB).
        self.db.unlink()
        with self.assertRaisesRegex(ClaimError, "missing_database"):
            acquire_handoff_claim(self.db, self.id_file, "TASK-6", "v2", "dot", ttl=30, clock=self.clock)
        self.assertFalse(self.db.exists())

        # 6. Restore DB, replace identity file with symlink -> unsafe_identity_path.
        backup.rename(self.db)
        real_id = self.dir / "real.identity"
        real_id.write_text(orig_pin, encoding="ascii")
        self.id_file.unlink()
        os.symlink(real_id, self.id_file)
        with self.assertRaisesRegex(ClaimError, "unsafe_identity_path"):
            inspect_handoff_claim(self.db, self.id_file, "TASK-6", "v1", clock=self.clock)

        # 7. Symlink DB -> unsafe_path.
        self.id_file.unlink()
        real_id.rename(self.id_file)
        db_link = self.dir / "link.db"
        os.symlink(self.db, db_link)
        with self.assertRaisesRegex(ClaimError, "unsafe_path"):
            acquire_handoff_claim(db_link, self.id_file, "TASK-6", "v2", "dot", ttl=30, clock=self.clock)

        # 8. Unrelated foreign DB with matching pin path absent -> fails closed.
        foreign_db = self.dir / "foreign.db"
        with closing(sqlite3.connect(foreign_db)) as conn:
            conn.execute("CREATE TABLE other(x TEXT)")
        with self.assertRaisesRegex(ClaimError, "missing_identity_file"):
            acquire_handoff_claim(
                foreign_db, self.dir / "foreign.identity", "TASK-6", "v1", "dot", ttl=30, clock=self.clock
            )

    def test_cli_end_to_end_and_exit_codes(self):
        common = [
            "--db", str(self.db),
            "--identity-file", str(self.id_file),
            "--task-id", "CLI-TASK",
            "--artifact-version", "v1",
        ]

        # acquire (exit 0)
        res = self.run_cli("acquire", *common, "--agent-id", "dot", "--ttl", "30")
        self.assertEqual(res.returncode, 0, res.stderr)
        lease = json.loads(res.stdout)
        self.assertEqual(lease["task"], "CLI-TASK:v1")
        self.assertEqual(lease["holder"], "dot")
        self.assertEqual(lease["generation"], 1)

        # competing acquire by muse fails with exit 1
        conflict = self.run_cli(
            "acquire", *common, "--agent-id", "muse", "--ttl", "30", "--expected-generation", "1"
        )
        self.assertEqual(conflict.returncode, 1)
        self.assertEqual(json.loads(conflict.stderr)["error"], "busy")

        # status (exit 0, does not disclose lease_id)
        st = self.run_cli("status", *common)
        self.assertEqual(st.returncode, 0, st.stderr)
        status = json.loads(st.stdout)
        self.assertEqual(status["state"], "active")
        self.assertNotIn("lease_id", status)

        # renew (exit 0, rotates lease_id)
        ren = self.run_cli("renew", *common, "--lease-json", json.dumps(lease), "--ttl", "60")
        self.assertEqual(ren.returncode, 0, ren.stderr)
        renewed = json.loads(ren.stdout)
        self.assertNotEqual(renewed["lease_id"], lease["lease_id"])

        # old token complete fails with exit 1 (fenced)
        stale = self.run_cli(
            "complete", *common,
            "--lease-json", json.dumps(lease),
            "--idempotency-key", "cli-k1",
            "--result-json", '{"done": true}',
        )
        self.assertEqual(stale.returncode, 1)
        self.assertEqual(json.loads(stale.stderr)["error"], "fenced")

        # complete with renewed token succeeds (exit 0)
        comp = self.run_cli(
            "complete", *common,
            "--lease-json", json.dumps(renewed),
            "--idempotency-key", "cli-k1",
            "--result-json", '{"b": 2, "a": 1}',
        )
        self.assertEqual(comp.returncode, 0, comp.stderr)
        receipt = json.loads(comp.stdout)
        self.assertNotIn("lease_id", receipt)

        # idempotent retry succeeds (exit 0, exact same receipt)
        retry = self.run_cli(
            "complete", *common,
            "--lease-json", json.dumps(renewed),
            "--idempotency-key", "cli-k1",
            "--result-json", '{"a": 1, "b": 2}',
        )
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertEqual(json.loads(retry.stdout), receipt)

        # same key with different payload fails with exit 1
        diff = self.run_cli(
            "complete", *common,
            "--lease-json", json.dumps(renewed),
            "--idempotency-key", "cli-k1",
            "--result-json", '{"a": 999}',
        )
        self.assertEqual(diff.returncode, 1)
        self.assertEqual(json.loads(diff.stderr)["error"], "receipt_conflict")

        # status with --idempotency-key includes receipt
        st_done = self.run_cli("status", *common, "--idempotency-key", "cli-k1")
        self.assertEqual(st_done.returncode, 0, st_done.stderr)
        done_status = json.loads(st_done.stdout)
        self.assertEqual(done_status["state"], "completed")
        self.assertEqual(done_status["receipt"]["result_sha256"], receipt["result_sha256"])

        # tampered identity file fails with exit 1
        self.id_file.write_text("f" * 32 + "\n", encoding="ascii")
        bad_id = self.run_cli("status", *common)
        self.assertEqual(bad_id.returncode, 1)
        self.assertEqual(json.loads(bad_id.stderr)["error"], "coordinator_changed")

        # parameter / IO errors return exit 2
        bad_ver = self.run_cli(
            "status", "--db", str(self.db), "--identity-file", str(self.id_file),
            "--task-id", "CLI-TASK", "--artifact-version", "bad",
        )
        self.assertEqual(bad_ver.returncode, 2)

        bad_json = self.run_cli("release", *common, "--lease-json", "{not-json")
        self.assertEqual(bad_json.returncode, 2)

        missing_file = self.run_cli("release", *common, "--lease-file", str(self.dir / "nope.json"))
        self.assertEqual(missing_file.returncode, 2)

        missing_arg = self.run_cli("status", "--db", str(self.db))
        self.assertEqual(missing_arg.returncode, 2)


if __name__ == "__main__":
    unittest.main()
