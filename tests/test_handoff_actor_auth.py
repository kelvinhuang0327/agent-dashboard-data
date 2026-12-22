import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools import handoff_actor_auth as auth


class AttestationTests(unittest.TestCase):
    def setUp(self):
        self.key = bytes(range(32))
        self.context = dict(actor="duet", task_id="task-1", attempt=1, role="review", version="v1", artifact_sha256="a" * 64)
        self.envelope = auth.sign_attestation(key_bytes=self.key, signed_at="2026-12-20T00:00:00Z", **self.context)
        self.expected = dict(expected_actor="duet", expected_task_id="task-1", expected_attempt=1, expected_role="review", expected_version="v1", expected_sha256="a" * 64, now_iso="2026-12-20T00:30:00Z")

    def verify(self, envelope=None, **overrides):
        return auth.verify_attestation(self.envelope if envelope is None else envelope, key_bytes=self.key, **dict(self.expected, **overrides))

    def test_round_trip_and_secret_absent(self):
        self.assertTrue(self.verify())
        self.assertEqual(self.envelope["canonical_actor"], "claude")
        self.assertNotIn(self.key.hex(), json.dumps(self.envelope))

    def test_tampering_all_fields(self):
        for field, value in (("actor", "dot"), ("canonical_actor", "dot"), ("task_id", "other"), ("attempt", 2), ("role", "output"), ("version", "v2"), ("artifact_sha256", "b" * 64), ("signed_at", "2026-12-20T00:01:00Z"), ("expires_at", "2030-01-01T00:00:00Z"), ("signature", "0" * 64), ("schema_version", 2), ("alg", "other")):
            with self.subTest(field=field), self.assertRaises(auth.AuthError):
                self.verify(dict(self.envelope, **{field: value}))

    def test_expected_context_replay_and_expiration(self):
        for override in (dict(expected_actor="dot"), dict(expected_task_id="other"), dict(expected_attempt=2), dict(expected_role="output"), dict(expected_version="v2"), dict(expected_sha256="b" * 64), dict(now_iso="2026-12-20T01:00:00Z"), dict(now_iso="2026-12-19T23:59:59Z")):
            with self.subTest(override=override), self.assertRaises(auth.AuthError):
                self.verify(**override)
        self.assertTrue(self.verify(now_iso="2026-12-20T00:00:00Z"))

    def test_invalid_input_and_key(self):
        for change in (dict(attempt=True), dict(actor="unknown"), dict(artifact_sha256="a"), dict(signed_at="2026-12-20T00:00:00"), dict(ttl_seconds=0)):
            params = dict(self.context, key_bytes=self.key, signed_at="2026-12-20T00:00:00Z")
            params.update(change)
            with self.subTest(change=change), self.assertRaises(auth.AuthError):
                auth.sign_attestation(**params)
        with self.assertRaises(auth.AuthError):
            auth.verify_attestation(self.envelope, key_bytes=b"short", **self.expected)
        with self.assertRaises(auth.AuthError):
            self.verify(dict(self.envelope, extra=1))

    def test_keyfile_permissions_and_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            key = Path(directory) / "key"
            link = Path(directory) / "link"
            auth.init_keyfile(key)
            self.assertEqual(key.stat().st_mode & 0o777, 0o600)
            self.assertEqual(len(auth.load_key(key)), 32)
            with self.assertRaises(auth.KeyfileError):
                auth.init_keyfile(key)
            link.symlink_to(key)
            with self.assertRaises(auth.KeyfileError):
                auth.load_key(link)
            with self.assertRaises(auth.KeyfileError):
                auth.init_keyfile(link)
            key.chmod(0o644)
            with self.assertRaises(auth.KeyfileError):
                auth.load_key(key)
            key.chmod(0o600)
            key.write_text("x" * 64)
            with self.assertRaises(auth.KeyfileError):
                auth.load_key(key)

    def test_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            key = str(Path(directory) / "key")
            envelope = Path(directory) / "envelope.json"
            script = str(Path(auth.__file__).resolve())
            def run(*args):
                return subprocess.run([sys.executable, "-B", script, *args], capture_output=True, text=True)
            self.assertEqual(run("init-key", "--key", key).returncode, 0)
            self.assertEqual(run("init-key", "--key", key).returncode, 2)
            context = ["--key", key, "--actor", "duet", "--task-id", "task-1", "--attempt", "1", "--role", "review", "--version", "v1", "--sha256", "a" * 64]
            signed = run("sign", *context, "--signed-at", "2026-12-20T00:00:00Z")
            self.assertEqual(signed.returncode, 0, signed.stderr)
            envelope.write_text(signed.stdout)
            self.assertNotIn(Path(key).read_text().strip(), signed.stdout)
            verify = ["verify", *context, "--envelope", str(envelope), "--now", "2026-12-20T00:30:00Z"]
            self.assertEqual(run(*verify).returncode, 0)
            changed = json.loads(signed.stdout)
            changed["task_id"] = "other"
            envelope.write_text(json.dumps(changed))
            self.assertEqual(run(*verify).returncode, 1)
            envelope.write_text(signed.stdout)
            self.assertEqual(run(*verify[:-1], "2026-12-20T01:00:00Z").returncode, 1)
            self.assertEqual(run(*verify[:-1], "bad-time").returncode, 2)
            link = Path(directory) / "link"
            link.symlink_to(key)
            linked = list(verify)
            linked[linked.index("--key") + 1] = str(link)
            self.assertEqual(run(*linked).returncode, 2)
            os.chmod(key, 0o644)
            self.assertEqual(run(*verify).returncode, 2)
            self.assertEqual(run("verify").returncode, 2)


if __name__ == "__main__":
    unittest.main()
