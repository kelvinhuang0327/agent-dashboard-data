"""Synthetic tests for the read-only DASH14 field delta."""
import hashlib
import json
import sys
import unittest
from pathlib import Path

_root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_root / "tools"))
_isolated_tools = _root / "overlay" / "tools"
if _isolated_tools.is_dir():
    sys.path.insert(0, str(_isolated_tools))
from desk_field_delta import compare_fields  # noqa: E402


REVISION = "a" * 40
MODEL_REF = "sha256:" + "1" * 64
SOURCE_REF = "synthetic-report-1"
OBSERVED = "2026-12-21T10:00:00+08:00"


def event_for(code="task-one", attempt=1):
    return {
        "repo": "synthetic-repo",
        "task_id": code,
        "attempt": attempt,
        "revision": REVISION,
        "scope": "synthetic field review",
        "source_ref": SOURCE_REF,
        "observed_at": OBSERVED,
        "selected": True,
        "source_provider": "codex",
        "actor": "ReporterA",
        "executor": "WorkerB",
        "model": "Model-X",
        "model_ref": MODEL_REF,
    }


def verification_for(code="task-one", attempt=1):
    return {
        "repo": "synthetic-repo",
        "task_id": code,
        "attempt": attempt,
        "revision": REVISION,
        "scope": "synthetic field review",
        "verifier": "ReviewerC",
        "result": "PASS",
        "evidence": ["sha256:" + "2" * 64],
    }


def registry_for(event, *, proof_attempt=None):
    proof = {
        "repo": event["repo"],
        "task_id": event["task_id"],
        "attempt": event["attempt"] if proof_attempt is None else proof_attempt,
        "revision": event["revision"],
        "scope": "synthetic field review",
        "source_ref": event["source_ref"],
        "observed_at": event["observed_at"],
        "model": event["model"],
        "model_ref": event["model_ref"],
        "verifier": "ModelReviewerC",
        "result": "PASS",
        "evidence": ["sha256:" + "3" * 64],
    }
    raw = json.dumps([proof], ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    digest = hashlib.sha256(raw).hexdigest()
    registry = {"source_ref": "synthetic-registry", "sha256": digest, "entries": [proof]}
    return registry, {"synthetic-registry": digest}


class DeskFieldDeltaTests(unittest.TestCase):
    def test_counts_six_fields_excludes_unknown_and_date_only(self):
        event = event_for()
        registry, pins = registry_for(event)
        rows = [
            {
                "repo": "synthetic-repo",
                "code": "task-one",
                "attempt": 1,
                "revision": REVISION,
                "provider": "未知",
                "executor": "unknown",
                "actor": "N/A",
                "model": "unknown",
                "verifier": "none",
                "observed": "2026-12-20",
            },
            {
                "repo": "synthetic-repo",
                "code": "task-two",
                "attempt": 1,
                "revision": REVISION,
                "provider": "copilot-daemon",
                "executor": "Worker2",
                "actor": "Reporter2",
                "model": "Model-Y",
                "verifier": "Reviewer2",
                "observed": "2026-12-20T10:00:00Z",
            },
            {
                "repo": "synthetic-repo",
                "code": "task-three",
                "attempt": 1,
                "revision": REVISION,
                "provider": "codex",
                "executor": "Worker3",
                "actor": "unknown",
                "model": "未知",
                "verifier": "N/A",
                "observed": "2026-12-21T11:00:00",
            },
        ]
        result = compare_fields(
            rows,
            [event],
            model_registry=registry,
            trusted_source_pins=pins,
            reviewed_verifications=[verification_for()],
        )
        fields = result["fields"]
        self.assertEqual(result["row_count"], 3)
        self.assertEqual(
            {field: fields[field]["baseline_present"] for field in (
                "provider", "executor", "actor", "model", "verifier", "observed_at"
            )},
            {"provider": 2, "executor": 2, "actor": 1, "model": 1, "verifier": 1, "observed_at": 1},
        )
        self.assertEqual(
            {field: fields[field]["after_present"] for field in (
                "provider", "executor", "actor", "model", "verifier", "observed_at"
            )},
            {"provider": 3, "executor": 3, "actor": 2, "model": 2, "verifier": 2, "observed_at": 2},
        )
        self.assertEqual(result["intersection"]["four_fields"], ["provider", "actor", "model", "observed_at"])
        self.assertEqual(result["intersection"]["baseline_present"], 1)
        self.assertEqual(result["intersection"]["after_additions"], 2)
        first = result["items"][0]
        self.assertEqual(first["event_state"], "unique_selected")
        self.assertEqual({entry["field"] for entry in first["addable"]}, {
            "provider", "executor", "actor", "model", "verifier", "observed_at"
        })
        self.assertEqual(
            next(entry["value"] for entry in first["addable"] if entry["field"] == "executor"),
            "WorkerB",
        )
        self.assertEqual(
            next(entry["value"] for entry in first["addable"] if entry["field"] == "actor"),
            "ReporterA",
        )

    def test_different_attempt_model_proof_is_rejected(self):
        event = event_for(attempt=2)
        registry, pins = registry_for(event, proof_attempt=1)
        result = compare_fields(
            [{
                "repo": "synthetic-repo",
                "code": "task-one",
                "attempt": 2,
                "revision": REVISION,
                "provider": "unknown",
                "executor": "unknown",
                "actor": "unknown",
                "model": "unknown",
                "verifier": "unknown",
                "observed": "2026-12-20",
            }],
            [event],
            model_registry=registry,
            trusted_source_pins=pins,
            reviewed_verifications=[verification_for(attempt=2)],
        )
        item = result["items"][0]
        self.assertEqual(item["event_state"], "unique_selected")
        self.assertNotIn("model", {entry["field"] for entry in item["addable"]})
        self.assertIn("model", {entry["field"] for entry in item["missing"]})
        self.assertEqual(result["fields"]["model"]["candidate_eligible"], 0)

    def test_duplicate_repo_code_fails_closed(self):
        row = {"repo": "synthetic-repo", "code": "duplicate"}
        with self.assertRaisesRegex(ValueError, "duplicate repo/code"):
            compare_fields([row, row], [])

    def test_verification_proof_requires_exact_repo_and_scope(self):
        event = event_for()
        row = {
            "repo": "synthetic-repo",
            "code": "task-one",
            "attempt": 1,
            "revision": REVISION,
            "verifier": "unknown",
        }
        for field in ("repo", "scope"):
            proof = verification_for()
            proof[field] = "different-synthetic-value"
            result = compare_fields([row], [event], reviewed_verifications=[proof])
            self.assertNotIn("verifier", {
                entry["field"] for entry in result["items"][0]["addable"]
            })
            self.assertIn("verifier", {
                entry["field"] for entry in result["items"][0]["missing"]
            })

    def test_unselected_event_cannot_fill_fields_and_roles_do_not_borrow(self):
        event = event_for()
        event["selected"] = False
        result = compare_fields(
            [{
                "repo": "synthetic-repo",
                "code": "task-one",
                "attempt": 1,
                "revision": REVISION,
                "provider": "unknown",
                "executor": "unknown",
                "actor": "unknown",
                "model": "unknown",
                "verifier": "unknown",
                "observed": "unknown",
            }],
            [event],
            reviewed_verifications=[verification_for()],
        )
        item = result["items"][0]
        self.assertEqual(item["event_state"], "missing_exact_selected")
        self.assertEqual(item["addable"], [])
        self.assertEqual(len(item["missing"]), 6)


if __name__ == "__main__":
    unittest.main()
