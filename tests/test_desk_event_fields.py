import json
import sys
import unittest
from pathlib import Path

from adapters.codex import from_report
from tools.task_events import validate_event

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from desk_event_fields import normalize_event, to_feed_fields  # noqa: E402


SHA_MODEL = "sha256:" + "1" * 64
SHA_REVIEW = "sha256:" + "2" * 64
SHA_REPORT = "sha256:" + "3" * 64
REVISION = "a" * 40
OBSERVED = "2026-12-19T08:30:00+08:00"


def complete_event():
    return {
        "repo": "agent-dashboard-data",
        "task_id": "dash10-r3-fields",
        "attempt": 2,
        "revision": REVISION,
        "source_provider": "Codex",
        "source_ref": "codex-report:sha256-0001",
        "actor": "reporter-a",
        "executor": "worker-b",
        "coordinator": "coordinator-c",
        "model": "model-x",
        "model_ref": SHA_MODEL,
        "model_verified": True,
        "observed_at": OBSERVED,
        "state": "REPORTED",
        "verification": {
            "task_id": "dash10-r3-fields",
            "attempt": 2,
            "revision": REVISION,
            "scope": "R3 field contract",
            "verifier": "reviewer-d",
            "result": "PASS",
            "evidence": [SHA_REVIEW],
        },
    }


def model_proof(event=None):
    event = event or complete_event()
    return {
        "model": "model-x",
        "model_ref": SHA_MODEL,
        "source_ref": event["source_ref"],
        "repo": event["repo"],
        "task_id": event["task_id"],
        "attempt": event["attempt"],
        "revision": event["revision"],
        "observed_at": event["observed_at"],
        "verifier": "model-reviewer",
        "result": "PASS",
        "evidence": [SHA_REPORT],
    }


class DeskEventFieldTests(unittest.TestCase):
    def test_extended_schema_accepts_separate_role_and_safe_model_proof(self):
        event = from_report("STATUS: PASS", task_id="dash10-r3-fields", attempt=2,
                            repo="agent-dashboard-data", observed_at=OBSERVED,
                            published_at="2026-12-19T08:31:00+08:00", source_ref="codex-report:1",
                            summary="Synthetic delivery", revision=REVISION,
                            model="model-x", model_ref=SHA_MODEL, synthetic=True)
        proof = model_proof(event)
        event.update(executor="worker-b", coordinator="coordinator-c", model_evidence=proof)
        validate_event(event, synthetic=True)
        self.assertIsNone(normalize_event(event)["fields"]["model"]["value"])
        self.assertEqual(normalize_event(event, reviewed_model=proof)["fields"]["model"]["value"], "model-x")

    def test_complete_observation_keeps_roles_separate_and_accepts_pinned_model(self):
        event = complete_event()
        result = normalize_event(event, reviewed_model=model_proof(event))
        fields = result["fields"]
        self.assertEqual(fields["provider"]["value"], "codex")
        self.assertEqual(fields["actor"]["value"], "reporter-a")
        self.assertEqual(fields["executor"]["value"], "worker-b")
        self.assertEqual(fields["coordinator"]["value"], "coordinator-c")
        self.assertEqual(fields["verifier"]["value"], "reviewer-d")
        self.assertEqual(fields["model"]["value"], "model-x")
        self.assertEqual(fields["observed_at"]["value"], OBSERVED)

    def test_actor_is_never_used_as_executor_and_boolean_is_not_model_proof(self):
        event = complete_event()
        del event["executor"]
        result = normalize_event(event)
        self.assertEqual(result["fields"]["actor"]["value"], "reporter-a")
        self.assertIsNone(result["fields"]["executor"]["value"])
        self.assertIsNone(result["fields"]["model"]["value"])

    def test_cross_attempt_model_proof_is_rejected(self):
        event = complete_event()
        proof = model_proof(event)
        proof["attempt"] = 1
        result = normalize_event(event, reviewed_model=proof)
        self.assertIsNone(result["fields"]["model"]["value"])
        self.assertEqual(result["fields"]["model"]["status"], "unverified")

    def test_conflicting_aliases_are_not_last_writer_wins(self):
        event = complete_event()
        event["platform"] = "gemini"
        result = normalize_event(event, reviewed_model=model_proof(event))
        self.assertIsNone(result["fields"]["provider"]["value"])
        self.assertEqual(result["fields"]["provider"]["status"], "ambiguous")

    def test_unselected_event_keeps_source_values_but_has_no_adopted_fields(self):
        result = normalize_event(complete_event(), selected=False)
        self.assertEqual(result["fields"]["actor"]["source_value"], "reporter-a")
        self.assertIsNone(result["fields"]["actor"]["value"])
        self.assertIsNone(result["fields"]["observed_at"]["value"])

    def test_real_gemini_missing_revision_retains_source_time_without_adopting_it(self):
        fixture = Path(__file__).resolve().parent / "fixtures/gemini-missing-revision.json"
        event = json.loads(fixture.read_text(encoding="utf-8"))
        result = normalize_event(event)
        fields = result["fields"]
        self.assertEqual(fields["provider"]["source_value"], "gemini")
        self.assertEqual(fields["actor"]["source_value"], "coordinator")
        self.assertEqual(fields["observed_at"]["source_value"], "2026-12-17T13:59:48+08:00")
        self.assertIsNone(fields["provider"]["value"])
        self.assertIsNone(fields["actor"]["value"])
        self.assertIsNone(fields["observed_at"]["value"])
        self.assertIn("revision", result["identity"]["gaps"])
        self.assertEqual(to_feed_fields(result)["observed"], None)


if __name__ == "__main__":
    unittest.main()
