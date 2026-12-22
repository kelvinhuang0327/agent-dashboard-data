"""Attestation reporting tests for the read-only handoff index."""
from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from tools import handoff_actor_auth as auth
from tools import handoff_index as hi
from tools import handoff_workflow as workflow

NOW = "2026-12-21T12:00:00Z"
TASK_ID = "t-auth"
ARTIFACT = b"attested output\n"
LEGACY_TASK_KEYS = {
    "task_id",
    "attempt",
    "artifact_version",
    "current_owner",
    "raw_state",
    "effective_state",
    "last_known_state",
    "stale_at",
    "audit_ok",
    "packet_problems",
    "brief_isolation_problems",
    "signal_high_findings_count",
    "needs_human_attention",
}


def _snapshot_tree(root: Path) -> dict[str, tuple[str, int, str]]:
    """Capture paths, types, modes, symlink targets, and file hashes."""
    snapshot: dict[str, tuple[str, int, str]] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        filenames.sort()
        for name in sorted(dirnames + filenames):
            full = Path(dirpath) / name
            rel = str(full.relative_to(root))
            mode = full.lstat().st_mode
            if full.is_symlink():
                snapshot[rel] = ("symlink", mode, os.readlink(full))
            elif full.is_dir():
                snapshot[rel] = ("dir", mode, "")
            else:
                snapshot[rel] = ("file", mode, hashlib.sha256(full.read_bytes()).hexdigest())
    return snapshot


class HandoffIndexAttestationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = self.base / "workspace"
        self.attestations = self.base / "attestations"
        self.keys = self.base / "keys"
        self.root.mkdir()
        self.attestations.mkdir()
        self.keys.mkdir()
        self.key = bytes(range(32))
        self.key_path = self.keys / "dot.key"
        self.key_path.write_text(self.key.hex() + "\n", encoding="ascii")
        self.key_path.chmod(0o600)

        workflow.start_task(
            str(self.root),
            TASK_ID,
            owner="human",
            brief="Draft a clean summary for review.",
            stop_after="review v1",
            updated_at="2026-12-20T09:00:00+08:00",
        )
        workflow.submit_artifact(
            str(self.root),
            TASK_ID,
            owner="dot",
            role="prompt",
            version="v1",
            content=b"Prepare the output.\n",
            updated_at="2026-12-20T09:05:00+08:00",
        )
        self.artifact = workflow.submit_artifact(
            str(self.root),
            TASK_ID,
            owner="dot",
            role="output",
            version="v1",
            content=ARTIFACT,
            updated_at="2026-12-20T09:10:00+08:00",
        )["artifact"]

    def tearDown(self):
        self.temp.cleanup()

    def _write_attestation(self, *, sha256=None, signed_at=NOW, ttl_seconds=3600):
        envelope = auth.sign_attestation(
            key_bytes=self.key,
            actor="dot",
            task_id=TASK_ID,
            attempt=1,
            role="output",
            version="v1",
            artifact_sha256=sha256 or self.artifact["sha256"],
            signed_at=signed_at,
            ttl_seconds=ttl_seconds,
        )
        path = self.attestations / f"{TASK_ID}.attestation.json"
        path.write_text(json.dumps(envelope), encoding="utf-8")
        return path

    def _scan(self, *, auth_now=None):
        return hi.scan_workspace(
            str(self.root),
            now_iso=NOW,
            attestations_dir=str(self.attestations),
            keys_dir=str(self.keys),
            auth_now=auth_now,
        )

    def _assert_read_only(self, scan):
        before = _snapshot_tree(self.base)
        scan()
        self.assertEqual(_snapshot_tree(self.base), before)

    def test_default_mode_preserves_legacy_fields_and_markdown(self):
        report = hi.scan_workspace(str(self.root), now_iso=NOW)
        self.assertEqual(
            set(report),
            {
                "now",
                "read_only",
                "task_count",
                "state_counts",
                "audit_failures",
                "needs_human_attention_count",
                "tasks",
            },
        )
        self.assertEqual(set(report["tasks"][0]), LEGACY_TASK_KEYS)
        markdown = hi.render_markdown(report)
        self.assertIn("| task_id | effective_state | owner | version | attempt | audit | high_signals | attention | issues |", markdown)
        self.assertNotIn("attestation", markdown)
        self._assert_read_only(lambda: hi.scan_workspace(str(self.root), now_iso=NOW))

    def test_single_directory_cli_arguments_return_parameter_error(self):
        for supplied in (
            ["--attestations-dir", str(self.attestations)],
            ["--keys-dir", str(self.keys)],
        ):
            stdout = io.StringIO()
            stderr = io.StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = hi.main(["scan", str(self.root), "--now", NOW, *supplied])
            self.assertEqual(code, 2)
            self.assertEqual(stdout.getvalue(), "")
            self.assertIn("must be provided together", stderr.getvalue())

    def test_valid_attestation_is_reported_verified_and_read_only(self):
        self._write_attestation()
        baseline_attention = hi.scan_workspace(str(self.root), now_iso=NOW)["tasks"][0][
            "needs_human_attention"
        ]
        before = _snapshot_tree(self.base)
        report = self._scan()  # auth-now defaults to --now
        self.assertEqual(_snapshot_tree(self.base), before)
        task = report["tasks"][0]
        self.assertEqual(task["attestation_status"], "VERIFIED")
        self.assertEqual(task["attestation_problems"], [])
        self.assertTrue(task["audit_ok"])
        self.assertEqual(task["needs_human_attention"], baseline_attention)
        self.assertIn("| attestation |", hi.render_markdown(report))

    def test_missing_attestation_needs_human_attention_and_is_read_only(self):
        before = _snapshot_tree(self.base)
        task = self._scan()["tasks"][0]
        self.assertEqual(_snapshot_tree(self.base), before)
        self.assertEqual(task["attestation_status"], "MISSING")
        self.assertEqual(task["attestation_problems"], [])
        self.assertTrue(task["audit_ok"])
        self.assertTrue(task["needs_human_attention"])

    def test_hash_mismatch_is_invalid_audit_failure_and_read_only(self):
        wrong_sha = "0" * 64 if self.artifact["sha256"] != "0" * 64 else "1" * 64
        self._write_attestation(sha256=wrong_sha)
        before = _snapshot_tree(self.base)
        task = self._scan()["tasks"][0]
        self.assertEqual(_snapshot_tree(self.base), before)
        self.assertEqual(task["attestation_status"], "INVALID")
        self.assertTrue(task["attestation_problems"])
        self.assertFalse(task["audit_ok"])
        self.assertTrue(task["needs_human_attention"])

    def test_expired_attestation_is_invalid_and_read_only(self):
        self._write_attestation(signed_at="2026-12-21T10:00:00Z", ttl_seconds=60)
        before = _snapshot_tree(self.base)
        task = self._scan()["tasks"][0]
        self.assertEqual(_snapshot_tree(self.base), before)
        self.assertEqual(task["attestation_status"], "INVALID")
        self.assertIn("validity", task["attestation_problems"][0])
        self.assertFalse(task["audit_ok"])
        self.assertTrue(task["needs_human_attention"])

    def test_symlink_attestation_is_rejected_and_read_only(self):
        target = self.base / "valid-envelope.json"
        self._write_attestation()
        source = self.attestations / f"{TASK_ID}.attestation.json"
        target.write_bytes(source.read_bytes())
        source.unlink()
        source.symlink_to(target)
        before = _snapshot_tree(self.base)
        task = self._scan()["tasks"][0]
        self.assertEqual(_snapshot_tree(self.base), before)
        self.assertEqual(task["attestation_status"], "INVALID")
        self.assertIn("symlink not allowed", task["attestation_problems"][0])
        self.assertFalse(task["audit_ok"])
        self.assertTrue(task["needs_human_attention"])


if __name__ == "__main__":
    unittest.main()
