import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

MODULE = Path(__file__).parents[1] / "tools" / "desk_report_inbox.py"
SPEC = importlib.util.spec_from_file_location("desk_report_inbox", MODULE)
assert SPEC and SPEC.loader
inbox = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(inbox)


class ReportInboxTests(unittest.TestCase):
    def report(self, **updates):
        value = {
            "repo": "ExampleRepo", "task_id": "TASK-17", "attempt": 2,
            "revision": "a" * 40, "scope": "implementation-v2",
            "source_provider": "claude", "actor": "manager-claude1",
            "executor": "worker-claude", "model": "ModelGuess-9",
            "model_ref": "claimed-ref", "observed_at": "2026-12-20T09:30:00+08:00",
            "source_ref": "report:fixed-017", "state": "RUNNING",
            "summary": "Implemented the parser and its focused checks.",
            "blocker": None, "next_step": None, "verification": None,
            "evidence": ["sha256:" + "b" * 64], "not_run": ["independent acceptance"],
        }
        value.update(updates)
        return value

    def test_normalize_keeps_explicit_fields_and_never_accepts_claimed_model(self):
        event = inbox.normalize_report(self.report(), "2026-12-20T09:40:00+08:00")
        self.assertEqual(event["source_provider"], "claude")
        self.assertEqual(event["actor"], "manager-claude1")
        self.assertEqual(event["executor"], "worker-claude")
        self.assertEqual(event["model"], None)
        self.assertEqual(event["model_ref"], None)
        self.assertEqual(event["observed_at"], "2026-12-20T09:30:00+08:00")
        self.assertEqual(event["state"], "IN_PROGRESS")

    def test_self_acceptance_is_demoted_and_not_verified(self):
        report = self.report(state="ACCEPTED", verification={"result": "PASS"})
        event = inbox.normalize_report(report, "2026-12-20T09:40:00+08:00")
        self.assertEqual(event["state"], "REPORTED")
        self.assertIsNone(event["verification"])

    def test_required_identity_timezone_and_blocker_are_enforced(self):
        for report, published in (
            (self.report(attempt=0), "2026-12-20T09:40:00Z"),
            (self.report(observed_at="2026-12-20T09:30:00"), "2026-12-20T09:40:00Z"),
            (self.report(state="BLOCKED", blocker="waiting"), "2026-12-20T09:40:00Z"),
            (
                self.report(source_provider="muse", observed_at="2026-12-20T10:00:00Z"),
                "2026-12-20T09:40:00Z",
            ),
        ):
            with self.subTest(report=report), self.assertRaises(ValueError):
                inbox.normalize_report(report, published)

    def test_private_text_is_rejected(self):
        with self.assertRaises(ValueError):
            inbox.normalize_report(
                self.report(summary="Found it at /Users/person/secret"), "2026-12-20T09:40:00Z"
            )

    def test_append_is_idempotent_and_read_revalidates(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root).resolve() / "inbox.jsonl"
            event = inbox.normalize_report(self.report(), "2026-12-20T09:40:00+08:00")
            self.assertEqual(inbox.append_once(path, event), "created")
            self.assertEqual(inbox.append_once(path, event), "duplicate")
            self.assertEqual(inbox.read_inbox(path), [event])
            raw = json.loads(path.read_text())
            raw["executor"] = "tampered"
            path.write_text(json.dumps(raw) + "\n")
            with self.assertRaisesRegex(ValueError, "failed validation"):
                inbox.read_inbox(path)

    def test_event_id_changes_when_attempt_or_observation_changes(self):
        base = inbox.normalize_report(self.report(), "2026-12-20T09:40:00Z")
        retry = inbox.normalize_report(self.report(attempt=3), "2026-12-20T09:40:00Z")
        later = inbox.normalize_report(
            self.report(observed_at="2026-12-20T09:31:00+08:00"), "2026-12-20T09:40:00Z"
        )
        self.assertNotEqual(base["event_id"], retry["event_id"])
        self.assertNotEqual(base["event_id"], later["event_id"])


if __name__ == "__main__":
    unittest.main()
