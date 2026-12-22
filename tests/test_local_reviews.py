"""Independent local proof must not become public, reusable, or a new start signal."""
import hashlib
import tempfile
import unittest
from pathlib import Path

from adapters.claude_adapter import to_event
from adapters.codex import from_report
from tools.local_reviews import local_view
from tools.task_events import validate_event
from tools.task_status import PROVIDERS, canonical, encode, render, snapshot

TIME = "2026-12-17T06:49:00Z"
NOW = "2026-12-17T06:52:00Z"
PIN = "b" * 40
REPO = "agent-dashboard-data"


class LocalReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.root = self.folder / "checkout"
        (self.root / "data").mkdir(parents=True)
        self.index = self.folder / "index.json"
        self.worker = from_report("STATUS: PASS", repo=REPO, task_id="review-1", attempt=1,
                                  observed_at=TIME, published_at=TIME, source_ref="worker:1",
                                  revision=PIN, summary="Ready", actor="codex")
        self.report = dict(subject_event_id=self.worker["event_id"], task_id="review-1",
                           attempt=1, worker="codex", verifier="reviewer", result="PASS",
                           repo=REPO, revision=PIN, scope="import", summary="rechecked", not_run=["remote"],
                           report="Private evidence at /private/example", observed_at=NOW, published_at=NOW)
        self.save([self.worker])

    def save(self, events):
        policies = {key: {"offline": False, "ttl_seconds": 3600} for key in PROVIDERS}
        self.src = self.root / "data/task-status.json"
        self.src.write_text(encode(snapshot(policies, events, [])), encoding="utf-8")
        (self.root / "data/task-verifications.json").write_text("[]")

    def register(self, **changes):
        body = encode({**self.report, **changes}).encode()
        digest = hashlib.sha256(body).hexdigest()
        self.index.write_text(encode(["sha256:" + digest]))
        file = self.folder / (digest + ".json")
        file.write_bytes(body)
        return file

    def test_private_pass_does_not_change_public_snapshot(self):
        self.register()
        before = self.src.read_bytes()
        result = local_view(self.root, self.index)
        self.assertEqual(before, self.src.read_bytes())
        self.assertEqual(result, local_view(self.root, self.index))
        self.assertNotIn("/private/example", render(result))
        self.assertTrue(result["local_only"])
        review, original = result["tasks"]["review-1"]
        self.assertEqual((review["state"], original["state"]), ("ACCEPTED", "REPORTED"))
        self.assertEqual(review["not_run"], ["remote"])
        self.assertEqual(review["source_ref"], original["event_id"])
        with self.assertRaises(ValueError):
            validate_event(review, [{"repo": REPO, **review["verification"]}])

    def test_bad_digest_or_empty_report_rejected(self):
        self.register().write_text("{}")
        with self.assertRaisesRegex(ValueError, "digest"):
            local_view(self.root, self.index)
        self.register(report=" ")
        with self.assertRaises(ValueError):
            local_view(self.root, self.index)

    def test_mismatch_self_review_and_leaks_rejected(self):
        for changes in ({"worker": "other"}, {"task_id": "different"}, {"attempt": 2},
                        {"verifier": "codex"}, {"verifier": "ci"}, {"scope": ""},
                        {"observed_at": "2026-01-01T00:00:00Z"}, {"revision": "c" * 40},
                        {"repo": "other"}, {"summary": "see /private/file"}):
            self.register(**changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                local_view(self.root, self.index)

    def test_fail_and_retry_cannot_be_accepted(self):
        self.register(result="FAIL")
        failed = local_view(self.root, self.index)["tasks"]["review-1"][0]
        self.assertEqual(failed["verification"]["result"], "FAIL")
        self.assertNotEqual(failed["state"], "ACCEPTED")
        self.register()
        retry = {**self.worker, "event_id": "retry", "attempt": 2, "state": "IN_PROGRESS"}
        self.save([self.worker, retry])
        history = local_view(self.root, self.index)["tasks"]["review-1"]
        self.assertEqual(history[0], retry)
        self.assertEqual(history[1]["state"], "ACCEPTED")


class ExportTests(unittest.TestCase):
    def test_registered_independent_verifier_and_worker_remain_distinct(self):
        url = "https://github.com/kelvinhuang0327/agent-dashboard-data/blob/" + "c"*40 + "/review.md"
        raw = to_event(f"""---
format: claude-task-report/v1
kind: verification
actor: judge
worker: claude-code
task_id: case-1
attempt: 2
repo: kelvinhuang0327/{REPO}
observed_at: {TIME}
source_ref: github:kelvinhuang0327/{REPO}@{PIN}
synthetic: true
---
RESULT: PASS
SCOPE: case-1#2 parser
EVIDENCE: {url}
""", NOW)
        event = canonical(raw)
        expected = dict(repo=REPO, task_id="case-1", attempt=2, revision=PIN, scope="parser",
                        result="PASS", verifier="judge", evidence=[url])
        with self.assertRaises(ValueError):
            validate_event(event, synthetic=True)
        validate_event(event, [expected], synthetic=True)
        self.assertEqual(event["actor"], "claude-code")
        self.assertEqual(event["verification"]["verifier"], "judge")
        self.assertEqual(canonical(event), event)

    def test_verified_model_reference_and_numeric_metrics(self):
        raw = to_event(f"""---
format: claude-task-report/v1
actor: claude-code
model: model-v1
model_verified_by: export
model_ref: sha256:{'a' * 64}
task_id: case-2
attempt: 1
repo: kelvinhuang0327/{REPO}
observed_at: {TIME}
synthetic: true
---
STATUS: PASS
METRIC: cases | 2 | 3.5 | points | sample | github:kelvinhuang0327/{REPO}@{PIN}
""", NOW)
        event = canonical(raw)
        validate_event(event, synthetic=True)
        self.assertEqual(event["model_ref"], "sha256:" + "a" * 64)
        self.assertTrue(event["source_ref"].startswith("claude-report:sha256:"))
        self.assertEqual(event["metrics"][0]["before"], 2)
        self.assertEqual(event["metrics"][0]["after"], 3.5)
        raw["metrics"][0]["before"] = "0/0"
        with self.assertRaises(ValueError):
            canonical(raw)
