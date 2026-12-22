import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from desk_fields import extract  # noqa: E402


class DeskFieldsTests(unittest.TestCase):
    def setUp(self):
        self.row = {
            "repo": "MathStatisticalAnalysis",
            "code": "cg2-holders-report-only",
            "attempt": 1,
            "version": "9" * 40,
        }

    def envelope(self, payload, **extra):
        return {
            **self.row,
            "event_id": "evt-1",
            "selected": True,
            "source_sha256": "a" * 64,
            "payload": payload,
            **extra,
        }

    def test_json_extracts_only_explicit_fields_and_keeps_roles_separate(self):
        result = extract({
            "rows": [self.row],
            "evidence": [self.envelope({
                "task_code": self.row["code"],
                "state": "REPORTED",
                "source_provider": "claude",
                "actor": "Claude2",
                "executor": "Worker7",
                "coordinator": "Manager1",
                "verifier": "Reviewer2",
                "observed_at": "2026-12-18T15:41:46Z",
            })],
            "now": "2026-12-18T16:00:00+00:00",
        })
        item = result["items"][0]
        self.assertEqual(item["provider"], "claude")
        self.assertEqual(item["actor"], "Claude2")
        self.assertEqual(item["executor"], "Worker7")
        self.assertEqual(item["coordinator"], "Manager1")
        self.assertEqual(item["verifier"], "Reviewer2")
        self.assertEqual(item["observed_at"], "2026-12-18T15:41:46+00:00")
        self.assertIsNone(item["model"])
        self.assertIn("model", {gap["field"] for gap in item["gaps"]})

    def test_independent_markdown_labels_are_supported(self):
        report = "\n".join([
            "STATUS: REPORTED",
            "SOURCE_PROVIDER: codex",
            "ACTOR: Codex",
            "EXECUTOR: Worker1",
            "OBSERVED_AT: 2026-12-19T09:00:00+08:00",
        ])
        item = extract({"rows": [self.row], "evidence": [self.envelope(report)]})["items"][0]
        self.assertEqual(item["state"], "REPORTED")
        self.assertEqual(item["provider"], "codex")
        self.assertEqual(item["executor"], "Worker1")

    def test_duplicate_markdown_field_is_not_resolved_by_arrival_order(self):
        report = "\n".join([
            "STATUS: REPORTED",
            "SOURCE_PROVIDER: codex",
            "ACTOR: Worker1",
            "ACTOR: Worker2",
        ])
        item = extract({"rows": [self.row], "evidence": [self.envelope(report)]})["items"][0]
        self.assertEqual(item["state"], "REPORTED")
        self.assertIsNone(item["actor"])
        self.assertIn("actor", {gap["field"] for gap in item["gaps"]})

    def test_markdown_table_row_is_supported(self):
        report = "\n".join([
            "| task_id | state | provider | observed_at |",
            "|---|---|---|---|",
            "| cg2-holders-report-only | BLOCKED | gemini | 2026-12-19T08:00:00Z |",
        ])
        item = extract({"rows": [self.row], "evidence": [self.envelope(report)]})["items"][0]
        self.assertEqual(item["state"], "BLOCKED")
        self.assertEqual(item["provider"], "gemini")

    def test_requires_selected_exact_identity_and_never_inherits_prior(self):
        mismatched = self.envelope({"state": "REPORTED", "observed_at": "2026-12-18T15:00:00Z"}, attempt=2)
        not_selected = {**self.envelope({"state": "REPORTED"}), "selected": False}
        result = extract({
            "rows": [self.row],
            "prior": [{**self.row, "provider": "claude", "actor": "OldAgent", "offline": False}],
            "evidence": [mismatched, not_selected],
        })
        item = result["items"][0]
        self.assertIsNone(item["provider"])
        self.assertIsNone(item["actor"])
        self.assertEqual(item["state"], "UNKNOWN")

    def test_model_needs_explicit_verified_model_and_safe_model_ref(self):
        incomplete = self.envelope({
            "state": "REPORTED", "model": "Model-X",
            "model_ref": "sha256:" + "b" * 64,
        })
        verified = self.envelope({
            "state": "REPORTED", "model": "Model-X", "model_verified": True,
            "model_ref": "sha256:" + "b" * 64,
        }, event_id="evt-2")
        row = extract({"rows": [self.row], "evidence": [incomplete]})["items"][0]
        self.assertIsNone(row["model"])
        row = extract({"rows": [self.row], "evidence": [verified]})["items"][0]
        self.assertEqual(row["model"], "Model-X")

    def test_ambiguous_timezone_and_missing_model_ref_stay_unknown(self):
        item = extract({"rows": [self.row], "evidence": [self.envelope({
            "state": "REPORTED", "model": "Model-X", "model_verified": True,
            "observed_at": "2026-12-18T15:41:46",
        })]})["items"][0]
        self.assertIsNone(item["observed_at"])
        self.assertIsNone(item["model"])
        self.assertIn("observed_at", {gap["field"] for gap in item["gaps"]})

    def test_stale_observation_keeps_only_last_known_state_and_time(self):
        item = extract({"rows": [self.row], "evidence": [self.envelope({
            "state": "IN_PROGRESS", "source_provider": "claude", "actor": "Agent1",
            "executor": "Worker1", "observed_at": "2026-12-18T15:00:00Z",
        }, ttl_seconds=60)], "now": "2026-12-18T16:00:00Z"})["items"][0]
        self.assertTrue(item["stale"])
        self.assertEqual(item["state"], "UNKNOWN")
        self.assertEqual(item["last_known_state"], "IN_PROGRESS")
        self.assertIsNone(item["provider"])
        self.assertIsNone(item["actor"])
        self.assertIsNone(item["executor"])
        self.assertEqual(item["observed_at"], "2026-12-18T15:00:00+00:00")

    def test_offline_clears_fields_from_the_selected_observation(self):
        item = extract({"rows": [self.row], "evidence": [self.envelope({
            "state": "BLOCKED", "source_provider": "gemini", "actor": "Gemini",
            "observed_at": "2026-12-18T15:00:00Z",
        }, offline=True)]})["items"][0]
        self.assertTrue(item["stale"])
        self.assertEqual(item["last_known_state"], "BLOCKED")
        self.assertIsNone(item["provider"])

    def test_duplicate_selected_observations_are_not_guessed(self):
        first = self.envelope({"state": "REPORTED"}, event_id="evt-1")
        second = self.envelope({"state": "BLOCKED"}, event_id="evt-2")
        result = extract({"rows": [self.row], "evidence": [first, second]})
        self.assertEqual(result["items"][0]["state"], "UNKNOWN")
        self.assertTrue(result["warnings"])

    def test_unsafe_source_and_account_values_are_not_returned(self):
        item = extract({"rows": [self.row], "evidence": [self.envelope({
            "state": "REPORTED", "source_provider": "claude", "actor": "person@example.com",
            "executor": "/Users/private/name", "observed_at": "2026-12-18T15:00:00Z",
        }, source_ref="/Users/private/report.json")]})["items"][0]
        serialized = str(item)
        self.assertNotIn("person@example.com", serialized)
        self.assertNotIn("/Users/private", serialized)
        self.assertIsNone(item["actor"])
        self.assertIsNone(item["executor"])
        self.assertEqual(item["source"]["ref"], "sha256:" + "a" * 64)
        self.assertIn("遮罩", next(g["reason"] for g in item["gaps"] if g["field"] == "actor"))

    def test_realistic_uppercase_task_code_and_missing_model_stay_exact(self):
        row = {
            "repo": "agent-dashboard-data",
            "task_id": "DASH5-CODEX-INTEGRATION",
            "attempt": 1,
            "version": "2e02769d131046d77c025d8429eb43577375b090",
        }
        event = {
            **row,
            "selected": True,
            "event_id": "event-1",
            "state": "REPORTED",
            "source_provider": "codex",
            "actor": "codex",
            "model": None,
            "model_ref": None,
            "observed_at": "2026-12-17T14:07:33+08:00",
            "source_sha256": "c" * 64,
        }
        item = extract({"rows": [row], "evidence": [event]})["items"][0]
        self.assertEqual(item["code"], row["task_id"])
        self.assertEqual(item["state"], "REPORTED")
        self.assertIsNone(item["model"])
        self.assertIn("model", {gap["field"] for gap in item["gaps"]})

    def test_worker_self_report_does_not_promote_to_accepted(self):
        item = extract({"rows": [self.row], "evidence": [self.envelope({
            "state": "ACCEPTED", "source_provider": "claude", "actor": "Claude2",
            "observed_at": "2026-12-18T15:00:00Z",
        })]})["items"][0]
        self.assertEqual(item["state"], "REPORTED")
        self.assertIn("verification", {gap["field"] for gap in item["gaps"]})


if __name__ == "__main__":
    unittest.main()
