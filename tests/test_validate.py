"""Offline synthetic contract regressions. No credentials, live claims or approvals."""
from copy import deepcopy
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest

from tools.validate import DATA, ROOT, load_data, validate

STAMP = "2026-12-17T13:05:31+08:00"
END = "2026-12-17T06:05:31Z"
URL = "https://github.com/example/research"


def decision(key):
    return dict(id=key, question="Run the test?", repo="research", priority="high",
                options=[dict(id="test", label="Run"), dict(id="wait", label="Defer")],
                recommendation="test", status="pending", owner_action_required=True,
                result=None, decided_at=None, decided_by=None, authorization_scope=None,
                recorded_by="recorder", model="unknown", confidence="reported",
                next_step="Review", evidence=["synthetic"], decision_file=f"decisions/{key}.md",
                depends_on=[], blocks=[], supersedes=[], superseded_by=[],
                review_after=None, claimed_by=None, claim_expires_at=None,
                must_recheck_live=True, target_repos=["example/research"],
                option_actions={"test": "simulate", "wait": "defer"}, approval=None)


def fixture():
    first, second = decision("first"), decision("second")
    first.update(status="decided", decided_by="owner", result="test", decided_at=STAMP,
                 authorization_scope="synthetic only", owner_action_required=False,
                 blocks=["second"])
    second.update(depends_on=["first"], requires=[dict(decision_id="first", result="test",
                                                      receipt_kind="simulation")])
    pending = [{k: second[k] for k in ("id", "question", "recommendation", "priority",
                                      "owner_action_required", "status")}]
    metric = dict(id="progress", label="Synthetic", definition="test checkpoints",
                  source="fixture", as_of="2026-12-17", confidence="reported",
                  done=15, total=28, percent=53.6)
    return dict(schema_version=2, schema_revision="2.2", updated_at=STAMP, stale_at=END,
                source="test", owner="example", merge_gate="live checks required",
                reconciliation="synthetic", must_recheck_live=["PR list"],
                progress={"metrics": [metric]}, blocked=[], decisions=[first, second],
                repos=[dict(name="research", url=URL,
                            open_prs=[dict(number=1, draft=True, title="test", url=URL + "/pull/1")])],
                decisions_summary=dict(total=2, decided=1, pending=1, pending_acceptance=0,
                                       blocked=0, superseded=0, owner_action_required=1),
                pending_decisions=pending)


class Validation(unittest.TestCase):
    def setUp(self):
        self.data = fixture()
        self.first, self.second = self.data["decisions"]
        self.metric = self.data["progress"]["metrics"][0]

    def rejects(self, fragment, *, derived=False):
        errors = validate(self.data, check_derived=derived)
        self.assertTrue(any(fragment in e for e in errors), errors)

    def test_snapshot_is_valid_and_unchanged(self):
        data = load_data(DATA)
        copied = deepcopy(data)
        self.assertEqual(validate(data), [])
        self.assertEqual(data, copied)

    def test_retired_sync_fields_are_rejected_at_the_root(self):
        for key in ("decisions_updated_at", "decision_counts", "decided_decisions",
                    "superseded_keys"):
            with self.subTest(key=key):
                self.data[key] = None
                self.rejects(f"$.{key}: retired root field")
                del self.data[key]

    def test_synthetic_control(self):
        self.assertEqual(validate(self.data), [])

    # The eight counterexamples accepted by the old structural schema.
    def test_duplicate_decision_id(self):
        self.data["decisions"].append(deepcopy(self.first))
        self.rejects("decisions.id")

    def test_unknown_recommendation(self):
        self.second["recommendation"] = "delete"
        self.rejects("recommendation")

    def test_missing_decided_result(self):
        self.first["result"] = None
        self.rejects("result")

    def test_missing_decider(self):
        self.first["decided_by"] = None
        self.rejects("decided_by")

    def test_dangling_dependency(self):
        self.second["depends_on"] = ["missing"]
        self.rejects("depends_on")

    def test_missing_claim_expiry(self):
        self.second["claimed_by"] = "worker"
        self.rejects("claim_expires_at")

    def test_wrong_percent(self):
        self.metric["percent"] = 53.5
        self.rejects("percent")

    def test_stale_before_snapshot(self):
        self.data["stale_at"] = "2026-12-17T05:05:30Z"
        self.rejects("stale_at")

    def test_version_migration_compatibility(self):
        self.data["schema_revision"] = "2.1"
        for d in self.data["decisions"]:
            for key in ("target_repos", "option_actions", "approval"):
                del d[key]
        self.assertEqual(validate(self.data), [])
        self.data["schema_revision"] = "2.2"
        self.rejects("approval")
        self.data["schema_revision"] = "3.0"
        self.rejects("schema_revision")

    def test_superseded_is_not_active(self):
        self.first.update(status="superseded", superseded_by=["second"])
        self.second["supersedes"] = ["first"]
        self.rejects("superseded prerequisite")

    def test_dependency_cycle(self):
        self.first["depends_on"] = ["second"]
        self.second["blocks"] = ["first"]
        self.rejects("depends_on: cycle")

    def test_supersession_cycle(self):
        self.first.update(supersedes=["second"], superseded_by=["second"])
        self.second.update(supersedes=["first"], superseded_by=["first"])
        self.rejects("supersedes: cycle")

    def test_missing_reciprocal(self):
        self.first["blocks"] = []
        self.rejects("reciprocal")

    def test_blocked_unknown_reference(self):
        self.data["blocked"] = [dict(item="test", next="review", decision_ids=["ghost"])]
        self.rejects("blocked.decision_ids")

    def test_blocked_and_decision_counts_are_different_measures(self):
        self.data["blocked"] = [dict(item="test", next="review", decision_ids=["second"])]
        self.assertEqual(validate(self.data), [])

    def test_condition_requires_existing_option(self):
        self.second["requires"][0]["result"] = "other"
        self.rejects("requires")

    def test_conflicting_prerequisites(self):
        self.second["requires"].append(dict(decision_id="first", result="wait", receipt_kind="other"))
        self.rejects("conflicting results")

    def test_duplicate_option(self):
        self.first["options"].append(dict(id="test", label="another label"))
        self.rejects("options.id")

    def test_unknown_option_action(self):
        self.first["option_actions"]["extraneous"] = "delete"
        self.rejects("option_actions")

    def test_pending_cannot_assert_a_result(self):
        self.second["result"] = "test"
        self.rejects("result")

    def test_terminal_not_owner_queue(self):
        self.first["owner_action_required"] = True
        self.rejects("owner_action_required")

    def test_required_attribution_and_scope(self):
        for key in ("recorded_by", "model", "authorization_scope"):
            with self.subTest(key=key):
                old = self.first[key]
                self.first[key] = " "
                self.rejects(key)
                self.first[key] = old

    def test_expired_lease_historical_not_permission(self):
        self.second["claim_expires_at"] = "2026-12-12T10:00:00Z"
        self.rejects("claimed_by")
        self.second["claimed_by"] = "previous"
        self.assertEqual(validate(self.data), [])

    def test_missing_denominator_not_promoted(self):
        self.metric.update(done=None, total=None, confidence="reported", percent=83)
        self.assertEqual(validate(self.data), [])
        self.metric["confidence"] = "confirmed"
        self.rejects("total")

    def test_metric_types_dates_and_boundaries(self):
        for key, value in [("total", 0), ("done", True), ("done", 29), ("percent", float("nan")),
                           ("percent", 101), ("as_of", "2026-12-18"), ("as_of", "2026-02-30")]:
            with self.subTest(key=key, value=value):
                old = self.metric[key]
                self.metric[key] = value
                self.rejects(key)
                self.metric[key] = old

    def test_invalid_timestamp_or_ttl(self):
        for date in [STAMP, "2026-12-17T06:05:32Z", "2026-12-17T06:05:31",
                     "2026-12-17T06:05:31+01:60", "2026-02-30T06:05:31Z"]:
            with self.subTest(date=date):
                self.data["stale_at"] = date
                self.rejects("stale_at")

    def test_path_must_match_id(self):
        for path in ("../first.md", "decisions/second.md", "decisions/first.md\n", "decisions/../a.md"):
            with self.subTest(path=path):
                self.first["decision_file"] = path
                self.rejects("decision_file")

    def test_out_of_scope_target(self):
        for target in (["other/research"], ["example/ghost"], ["../research"],
                       ["research", "example/research"]):
            with self.subTest(target=target):
                self.first["target_repos"] = target
                self.rejects("target_repos")

    def test_repository_url_and_pr_number(self):
        self.data["repos"][0]["url"] += "/"
        self.rejects("research.url")
        self.data["repos"][0]["open_prs"][0]["number"] = 2
        self.rejects("open_prs.url")

    def test_approval_metadata_must_match(self):
        self.first["approval"] = dict(authority="owner", status="approved", decision_id="first",
                                      result="test", action="simulate", scope_sha256="0" * 64,
                                      approved_at=STAMP, expires_at=END)
        self.assertEqual(validate(self.data), [])
        for key, value in [("authority", "worker"), ("status", "inferred"), ("decision_id", "second"),
                           ("result", "wait"), ("action", "other"), ("scope_sha256", "fake"),
                           ("expires_at", STAMP)]:
            with self.subTest(key=key):
                a = self.first["approval"]
                old = a[key]
                a[key] = value
                self.rejects("approval")
                a[key] = old

    def test_projection_rebuild_does_not_trust_old_counts(self):
        self.data["pending_decisions"].clear()
        self.data["decisions_summary"]["total"] = 100
        self.rejects("pending_decisions", derived=True)
        self.rejects("decisions_summary.total", derived=True)
        self.assertEqual(validate(self.data, check_derived=False), [])

    def test_malformed_document_returns_errors(self):
        for doc in [None, {}, [], {"schema_version": True}, dict(self.data, decisions=[{"id": {}}])]:
            self.assertTrue(validate(doc))

    def test_strict_json_and_cli(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "x.json"
            for text in ['{"id":"first","id":"second"}', "NaN", "Infinity", "1e999"]:
                path.write_text(text, encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_data(path)
            for text, code in [("NaN", 2), ("{}", 1), (json.dumps(self.data), 0)]:
                path.write_text(text, encoding="utf-8")
                result = subprocess.run([sys.executable, "-B", str(ROOT / "tools/validate.py"),
                                         "--data", str(path)], cwd=folder, capture_output=True)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertNotIn(b"Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
