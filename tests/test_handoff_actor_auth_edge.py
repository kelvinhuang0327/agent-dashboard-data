import json
import os
from pathlib import Path
import tempfile
import unittest

from tools import handoff_actor_auth as auth


class AuthEdgeTests(unittest.TestCase):
    def setUp(self):
        self.key = bytes(range(32))
        self.context = {
            "actor": "duet",
            "task_id": "task-1",
            "attempt": 1,
            "role": "review",
            "version": "v1",
            "artifact_sha256": "a" * 64,
        }

    def sign(self, **overrides):
        values = dict(self.context, **overrides)
        signed_at = values.pop("signed_at", "2026-12-20T00:00:00Z")
        return auth.sign_attestation(
            key_bytes=self.key,
            signed_at=signed_at,
            **values,
        )

    def test_actor_normalization_and_canonical_mapping(self):
        for actor, canonical in (("duet", "claude"), ("claude", "claude"), ("codex", "codex")):
            with self.subTest(actor=actor):
                envelope = self.sign(actor=actor)
                self.assertEqual(envelope["actor"], actor)
                self.assertEqual(envelope["canonical_actor"], canonical)
                self.assertTrue(
                    auth.verify_attestation(
                        envelope,
                        key_bytes=self.key,
                        expected_actor=actor,
                        expected_task_id="task-1",
                        expected_attempt=1,
                        expected_role="review",
                        expected_version="v1",
                        expected_sha256="a" * 64,
                        now_iso="2026-12-20T00:30:00Z",
                    )
                )
        for actor in (" Duet ", "Duet", "CLAUDE", " duet", "duet "):
            with self.subTest(actor=actor), self.assertRaises(auth.AuthError):
                self.sign(actor=actor)

    def test_context_path_and_control_characters_and_ttl_limit(self):
        for field in ("task_id", "role", "version"):
            for value in ("bad\x00value", "bad\nvalue", "bad\x85value", "bad/value", "bad\\value", "bad..value"):
                with self.subTest(field=field, value=value), self.assertRaises(auth.AuthError):
                    self.sign(**{field: value})
        for ttl in (0, -1, True, 2592001):
            with self.subTest(ttl=ttl), self.assertRaises(auth.AuthError):
                self.sign(ttl_seconds=ttl)
        self.assertEqual(self.sign(ttl_seconds=2592000)["expires_at"], "2027-01-19T00:00:00Z")

    def test_timestamp_timezone_and_boundaries(self):
        for value in ("2026-12-20T00:00:00",):
            with self.subTest(value=value), self.assertRaises(auth.AuthError):
                auth._instant(value)
        self.assertEqual(auth._instant("2026-12-20T00:00:00Z"), auth._instant("2026-12-20T08:00:00+08:00"))
        envelope = self.sign(signed_at="2026-12-20T08:00:00+08:00")
        args = dict(
            key_bytes=self.key,
            expected_actor="duet",
            expected_task_id="task-1",
            expected_attempt=1,
            expected_role="review",
            expected_version="v1",
            expected_sha256="a" * 64,
        )
        self.assertTrue(auth.verify_attestation(envelope, now_iso="2026-12-20T08:00:00+08:00", **args))
        with self.assertRaises(auth.AuthError):
            auth.verify_attestation(envelope, now_iso="2026-12-20T07:59:59+08:00", **args)
        with self.assertRaises(auth.AuthError):
            auth.verify_attestation(envelope, now_iso=envelope["expires_at"], **args)

    def test_envelope_reader_rejects_links_types_size_bom_and_duplicate_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            regular = root / "envelope.json"
            regular.write_text(json.dumps(self.sign()), encoding="utf-8")
            self.assertEqual(auth._load_envelope(regular)["actor"], "duet")

            link = root / "link.json"
            link.symlink_to(regular)
            with self.subTest(kind="symlink"), self.assertRaises(auth.AuthError):
                auth._load_envelope(link)

            with self.subTest(kind="directory"), self.assertRaises(auth.AuthError):
                auth._load_envelope(root)

            fifo = root / "pipe"
            os.mkfifo(fifo)
            with self.subTest(kind="fifo"), self.assertRaises(auth.AuthError):
                auth._load_envelope(fifo)

            regular.write_bytes(b"\xef\xbb\xbf{}")
            with self.subTest(kind="bom"), self.assertRaisesRegex(auth.AuthError, "BOM"):
                auth._load_envelope(regular)

            regular.write_text('{"actor":"duet","actor":"claude"}', encoding="utf-8")
            with self.subTest(kind="duplicate"), self.assertRaises(auth.AuthError):
                auth._load_envelope(regular)

            regular.write_bytes(b" " * (64 * 1024 + 1))
            with self.subTest(kind="oversized"), self.assertRaisesRegex(auth.AuthError, "too large"):
                auth._load_envelope(regular)

    def test_keyfile_rejects_bad_formats_types_permissions_and_symlink_parents(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            key_path = root / "key"
            auth.init_keyfile(key_path)
            self.assertEqual(len(auth.load_key(key_path)), 32)
            self.assertEqual(key_path.stat().st_mode & 0o077, 0)

            for content in (b"a" * 62 + b"\n", b"a" * 63 + b"\n", b"g" * 64 + b"\n", b"a" * 4098):
                key_path.write_bytes(content)
                key_path.chmod(0o600)
                with self.subTest(content_length=len(content)), self.assertRaises(auth.KeyfileError):
                    auth.load_key(key_path)

            key_path.unlink()
            key_path.mkdir()
            with self.subTest(kind="directory"), self.assertRaises(auth.KeyfileError):
                auth.load_key(key_path)
            key_path.rmdir()

            target = root / "target"
            target.write_text("a" * 64, encoding="ascii")
            target.chmod(0o600)
            link = root / "link"
            link.symlink_to(target)
            with self.subTest(kind="symlink"), self.assertRaises(auth.KeyfileError):
                auth.load_key(link)
            with self.subTest(kind="init-symlink"), self.assertRaises(auth.KeyfileError):
                auth.init_keyfile(link)

            real_parent = root / "real-parent"
            real_parent.mkdir()
            parent_link = root / "parent-link"
            parent_link.symlink_to(real_parent, target_is_directory=True)
            with self.subTest(kind="symlink-parent-load"), self.assertRaises(auth.KeyfileError):
                auth.load_key(parent_link / "target")
            with self.subTest(kind="symlink-parent-init"), self.assertRaises(auth.KeyfileError):
                auth.init_keyfile(parent_link / "new-key")
            with self.subTest(kind="nested-symlink-parent"), self.assertRaises(auth.KeyfileError):
                auth.load_key(parent_link / "nested" / "target")

            target.chmod(0o644)
            with self.subTest(kind="permissions"), self.assertRaises(auth.KeyfileError):
                auth.load_key(target)


if __name__ == "__main__":
    unittest.main()
