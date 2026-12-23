"""Focused Codex report adapter contract checks."""
import unittest

from adapters.codex import from_report


OBSERVED = "2026-12-19T08:30:00+08:00"
PUBLISHED = "2026-12-19T08:31:00+08:00"
MODEL_REF = "sha256:" + "a" * 64


def report(**overrides):
    values = {
        "task_id": "dash10-codex-metadata",
        "attempt": 2,
        "repo": "agent-dashboard-data",
        "source_ref": "codex-report:sha256-1234",
        "observed_at": OBSERVED,
        "published_at": PUBLISHED,
        "summary": "Reviewed summary only",
    }
    values.update(overrides)
    return from_report(
        "STATUS: PASS\nprivate conversation text must not be exported",
        **values,
    )


class CodexAdapterTests(unittest.TestCase):
    def test_actor_and_executor_are_independent_optional_fields(self):
        event = report(actor="reporter-a", executor="worker-b")
        self.assertEqual(event["actor"], "reporter-a")
        self.assertEqual(event["executor"], "worker-b")
        self.assertEqual(report()["actor"], None)
        self.assertEqual(report()["executor"], None)
        self.assertEqual(report(actor="unknown", executor="null")["actor"], None)
        self.assertEqual(report(actor="unknown", executor="null")["executor"], None)

    def test_model_requires_content_hash_reference(self):
        self.assertEqual(report(model="model-x", model_ref=MODEL_REF)["model"], "model-x")
        unverified = report(model="model-x", model_ref="verified:12")
        self.assertIsNone(unverified["model"])
        self.assertNotIn("model_ref", unverified)
        self.assertIsNone(report(model="model-x")["model"])

    def test_observation_preserves_source_timezone_and_rejects_invalid_time(self):
        event = report(observed_at="2026-12-18T08:30:00-04:30")
        self.assertEqual(event["observed_at"], "2026-12-18T08:30:00-04:30")
        for invalid in (None, "2026-12-19T08:30:00", "not-a-time"):
            with self.subTest(observed_at=invalid), self.assertRaises((TypeError, ValueError)):
                report(observed_at=invalid)

    def test_reimport_is_deterministic_and_self_report_never_accepts(self):
        first = report()
        later_import = report(published_at="2026-12-19T10:00:00+08:00")
        self.assertEqual(first["event_id"], later_import["event_id"])
        self.assertEqual(first["state"], "REPORTED")
        self.assertIsNone(first["verification"])
        self.assertNotIn("private conversation", str(first))
        with self.assertRaises(ValueError):
            from_report(
                "STATUS: ACCEPTED",
                task_id="dash10-codex-metadata", attempt=2,
                repo="agent-dashboard-data", source_ref="codex-report:sha256-1234",
                observed_at=OBSERVED, published_at=PUBLISHED, summary="No independent review",
            )


if __name__ == "__main__":
    unittest.main()
