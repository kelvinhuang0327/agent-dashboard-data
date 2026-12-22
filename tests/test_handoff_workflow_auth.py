import hashlib
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from tools import handoff_actor_auth as auth  # noqa: E402
from tools import handoff_workflow as workflow  # noqa: E402

T0 = "2026-12-20T10:00:00Z"
T1 = "2026-12-20T10:05:00Z"
KEY = bytes(range(32))
WRONG_KEY = bytes(reversed(range(32)))
ARTIFACT = b"signed output\n"


def _snapshot(root):
    result = {}
    for current, dirs, files in os.walk(root):
        dirs.sort()
        files.sort()
        rel_dir = os.path.relpath(current, root)
        result[rel_dir] = ("dir", os.stat(current).st_mode & 0o777)
        for name in files:
            path = os.path.join(current, name)
            with open(path, "rb") as stream:
                info = os.stat(path)
                result[os.path.relpath(path, root)] = (
                    "file", info.st_mode & 0o777, info.st_size, info.st_mtime_ns, stream.read()
                )
    return result


class HandoffWorkflowAuthTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = self.temp.name
        self.key_path = os.path.join(self.root, "actor.key")
        self.attestation_path = os.path.join(self.root, "attestation.json")
        self.input_path = os.path.join(self.root, "output.md")
        with open(self.input_path, "wb") as stream:
            stream.write(ARTIFACT)
        with open(self.key_path, "w", encoding="ascii") as stream:
            stream.write(KEY.hex() + "\n")
        os.chmod(self.key_path, 0o600)
        workflow.start_task(
            self.root, "auth-task", owner="human", brief="Make a draft.",
            stop_after="submit output", updated_at=T0,
        )
        workflow.submit_artifact(
            self.root, "auth-task", owner="duet", role="prompt", version="v1",
            content=b"prompt\n", updated_at=T1,
        )

    def tearDown(self):
        self.temp.cleanup()

    def _attestation(self, *, actor="dot", task_id="auth-task", attempt=1,
                     role="output", version="v1", content=ARTIFACT,
                     key=KEY, signed_at=T0, ttl_seconds=3600):
        envelope = auth.sign_attestation(
            key_bytes=key, actor=actor, task_id=task_id, attempt=attempt,
            role=role, version=version,
            artifact_sha256=hashlib.sha256(content).hexdigest(),
            signed_at=signed_at, ttl_seconds=ttl_seconds,
        )
        with open(self.attestation_path, "w", encoding="utf-8") as stream:
            json.dump(envelope, stream)
        return self.attestation_path

    def _cli_artifact(self, *auth_args):
        return workflow.main([
            "submit-artifact", self.root, "auth-task", "--owner", "dot",
            "--role", "output", "--version", "v1", "--input", self.input_path,
            *auth_args,
        ])

    def _assert_no_changes(self, action):
        before = _snapshot(self.root)
        self.assertNotEqual(action(), 0)
        self.assertEqual(_snapshot(self.root), before)

    def test_omitting_auth_flags_preserves_legacy_behavior(self):
        self.assertEqual(self._cli_artifact(), 0)
        self.assertTrue(os.path.isfile(os.path.join(self.root, "tasks", "auth-task", "03-output-v1-dot.md")))

    def test_valid_attestation_passes_for_artifact_and_review(self):
        self._attestation()
        args = ["--attestation", self.attestation_path, "--key", self.key_path, "--auth-now", T1]
        self.assertEqual(self._cli_artifact(*args), 0)

        review_text = (
            "TARGET: task_id=auth-task attempt=1 version=v1 sha256="
            + hashlib.sha256(ARTIFACT).hexdigest()
            + "\nPRODUCER: dot\nREVIEWER: duet\nOBSERVED_AT: " + T1
            + "\nVERIFIED: - output format\nNOT RUN: - playback\nDECISION: PASS_TO_HUMAN\n"
        )
        review_path = os.path.join(self.root, "review.md")
        with open(review_path, "w", encoding="utf-8") as stream:
            stream.write(review_text)
        envelope = auth.sign_attestation(
            key_bytes=KEY, actor="duet", task_id="auth-task", attempt=1,
            role="review", version="v1",
            artifact_sha256=hashlib.sha256(review_text.encode()).hexdigest(),
            signed_at=T0,
        )
        with open(self.attestation_path, "w", encoding="utf-8") as stream:
            json.dump(envelope, stream)
        self.assertEqual(workflow.main([
            "submit-review", self.root, "auth-task", "--target-version", "v1",
            "--input", review_path, "--repo", "demo", "--published-at", T1,
            "--attestation", self.attestation_path, "--key", self.key_path,
            "--auth-now", T1,
        ]), 0)

    def test_each_single_flag_is_rejected_without_disk_changes(self):
        self._attestation()
        self._assert_no_changes(lambda: self._cli_artifact("--attestation", self.attestation_path))
        self._assert_no_changes(lambda: self._cli_artifact("--key", self.key_path))

    def test_wrong_key_is_rejected_without_disk_changes(self):
        self._attestation()
        wrong_path = os.path.join(self.root, "wrong.key")
        with open(wrong_path, "w", encoding="ascii") as stream:
            stream.write(WRONG_KEY.hex() + "\n")
        os.chmod(wrong_path, 0o600)
        self._assert_no_changes(lambda: self._cli_artifact(
            "--attestation", self.attestation_path, "--key", wrong_path,
            "--auth-now", T1,
        ))

    def test_cross_task_cross_version_and_changed_content_rejected_cleanly(self):
        cases = (
            {"task_id": "other-task"},
            {"version": "v2"},
            {"content": b"different bytes\n"},
        )
        for kwargs in cases:
            with self.subTest(context=kwargs):
                attestation = self._attestation(**kwargs)
                self._assert_no_changes(lambda: self._cli_artifact(
                    "--attestation", attestation, "--key", self.key_path,
                    "--auth-now", T1,
                ))

    def test_expired_attestation_is_rejected_without_disk_changes(self):
        self._attestation(signed_at="2026-12-20T08:00:00Z", ttl_seconds=60)
        self._assert_no_changes(lambda: self._cli_artifact(
            "--attestation", self.attestation_path, "--key", self.key_path,
            "--auth-now", T1,
        ))


if __name__ == "__main__":
    unittest.main()
