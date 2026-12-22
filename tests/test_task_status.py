"""The public boundary, replay ordering and adapter interoperability, offline."""
import copy
import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

from adapters.codex import from_report
from adapters.gemini import normalize_gemini_event
from tools.task_events import PROVIDERS, ROOT, validate_event
from tools.task_pilot import NOW, OBSERVED, REPO, pilot
from tools.task_status import canonical, encode, load_data, render, snapshot, sync, unpack


def codex(status="PASS", **fields):
    options = dict(task_id="task-1", attempt=1, repo=REPO, source_ref="report:001",
                   observed_at=OBSERVED, published_at=NOW, summary="測試完成")
    return from_report("STATUS: " + status, **{**options, **fields})


def sources():
    return {key: {"offline": False, "ttl_seconds": 3600} for key in PROVIDERS}


def reviewed():
    event = pilot()["tasks"]["synthetic-readonly"][0]
    return event, [{"repo": REPO, **event["verification"]}]


class CodexTests(unittest.TestCase):
    def test_text_report_is_not_copied_or_treated_as_acceptance(self):
        event = codex("PASS\nCHANGED: /private/tmp/example\nVERIFIED: ghp_badtoken\n"
                      "a whole private transcript\nNOT RUN: internal",
                      not_run=["未執行外部測試"], model="guess")
        self.assertIsNone(event["model"])
        self.assertIsNone(event["verification"])
        self.assertEqual(event["state"], "REPORTED")
        self.assertEqual(event["not_run"], ["未執行外部測試"])
        for key in ("private", "ghp_", "transcript", "internal"):
            self.assertNotIn(key, encode(event))
        self.assertIsNone(codex(model="model-v1", model_ref="verified:12")["model"])

    def test_status_is_explicit_and_unique(self):
        for state in ("CLAIMED", "ASSIGNED", "NOT RUN", "UNKNOWN"):
            self.assertEqual(codex(state)["state"], "UNKNOWN")
        for state in ("STARTED", "RUNNING", "IN_PROGRESS"):
            self.assertEqual(codex(state)["state"], "IN_PROGRESS")
        for invalid in ("ACCEPTED", "PASS\nSTATUS: RUNNING", "PASS\nNOT RUN: live", "NOT RUNNING", "CI PASS"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                codex(invalid)

    def test_markdown_report_and_multiline_omissions(self):
        args: dict[str, Any] = dict(task_id="review-1", attempt=1, repo=REPO, source_ref="note:12",
                                    observed_at=OBSERVED, published_at=NOW, summary="離線檢查")
        report = "**STATUS:** PASS\n- **NOT RUN**：\n  - internal"
        with self.assertRaises(ValueError):
            from_report(report, **args)
        self.assertEqual(from_report(report, **args, not_run=["外部檢查"])["state"], "REPORTED")

    def test_blocker_requires_reason_and_unlock(self):
        for missing in ({}, {"blocker": "no data"}, {"next_step": "import data"}):
            with self.assertRaises(ValueError):
                codex("BLOCKED", **missing)
        self.assertEqual(codex("BLOCKED", blocker="no data", next_step="import data")["state"], "BLOCKED")


class ContractTests(unittest.TestCase):
    def test_real_claude_export_and_codex_share_one_view(self):
        batch = load_data(ROOT / "adapters/claude_pilot/events.json")
        original = unpack(batch)[0]
        event = canonical(original)
        self.assertEqual(event["source_ref"], "claude-report:" + original["adapter"]["source_digest"])
        self.assertEqual(event["event_id"], original["event_id"])
        self.assertEqual(event["state"], "REPORTED")
        self.assertIsNone(event["verification"])
        self.assertEqual(canonical(event), event)
        rows = snapshot(sources(), [event, codex()], [])
        self.assertEqual(len(rows["tasks"]), 2)
        page = render(rows)
        for item in (event, codex()):
            for key in ("event_id", "task_id", "source_ref", "observed_at"):
                self.assertIn(item[key], page)
        self.assertNotIn("source_pin", encode(rows))

    def test_claude_canonical_keeps_distinct_model_evidence_pin(self):
        batch = load_data(ROOT / "adapters/claude_pilot/events.json")
        original = copy.deepcopy(unpack(batch)[0])
        original["state"] = "pending_acceptance"
        original["model"] = "claude-opus-verified"
        model_ref = "sha256:" + "a" * 64
        original["model_ref"] = model_ref

        event = canonical(original)

        self.assertEqual(event["model_ref"], model_ref)
        self.assertTrue(event["source_ref"].startswith("claude-report:sha256:"))

    def test_three_synthetic_pilots_and_no_placeholder_events(self):
        result = pilot()
        events = [history[0] for history in result["tasks"].values()]
        self.assertEqual(len(events), 3)
        self.assertEqual({e["source_provider"] for e in events}, {"codex", "claude", "gemini"})
        self.assertEqual({e["state"] for e in events}, {"IN_PROGRESS", "BLOCKED", "ACCEPTED"})
        self.assertEqual(set(result["sources"]), {"codex", "claude", "gemini", "dot", "muse"})
        for event in events:
            self.assertTrue(event["synthetic"])
            with self.assertRaises(ValueError):
                snapshot(sources(), [event], [])
        self.assertIn("SYNTHETIC", render(result, demo_time=NOW))

    def test_gemini_stale_missing_and_inadequate_acceptance(self):
        raw: dict[str, Any] = dict(task_id="old", repo=REPO, attempt=1, source_ref="manual:test",
                                   state="in_progress", observed_at="2026-12-17T08:00:00+08:00")
        event = canonical(normalize_gemini_event(raw, now=NOW))
        validate_event(event)
        self.assertEqual((event["state"], event["last_known_state"]), ("UNKNOWN", "IN_PROGRESS"))
        raw["observed_at"] = None
        with self.assertRaises(ValueError):
            validate_event(canonical(normalize_gemini_event(raw, now=NOW)))
        raw.update(observed_at=OBSERVED, state="accepted", verification={
            "result": "accepted", "verifier": "owner", "attempt": 1,
            "evidence": ["https://github.com/kelvinhuang0327/agent-dashboard-data/pull/1"]})
        with self.assertRaises(ValueError):
            validate_event(canonical(normalize_gemini_event(raw, now=NOW)))

    def test_retry_handoff_and_reordered_duplicate_import(self):
        first = codex("RUNNING")
        resent = codex("RUNNING", published_at="2026-12-18T08:00:00Z")
        self.assertEqual(resent["event_id"], first["event_id"])
        late = codex("PASS", observed_at="2026-12-18T07:00:00Z", published_at="2026-12-18T08:00:00Z")
        retry = codex("RUNNING", attempt=2)
        transfer = canonical(normalize_gemini_event({
            "repo": REPO, "task_id": "task-1", "source_ref": "manual:handover", "attempt": 2,
            "state": "reported", "observed_at": "2026-12-17T02:03:00Z", "summary": "已交付",
        }, now=NOW))
        events = [late, retry, transfer, first, resent, first]
        result = snapshot(sources(), events, [])
        self.assertEqual(encode(result), encode(snapshot(sources(), reversed(events), [])))
        self.assertEqual(result["tasks"], {"task-1": [transfer, retry, late, first]})

    def test_expiry_during_gemini_reexport_does_not_change_the_first_report(self):
        raw = dict(task_id="test", source_ref="test:1", state="running", repo=REPO,
                   observed_at=OBSERVED, summary="Running")
        live = canonical(normalize_gemini_event(raw, now=NOW))
        old = canonical(normalize_gemini_event(raw, now="2026-12-17T12:00:00+08:00"))
        for events in ([old, live], [live, old], [old, live, old]):
            self.assertEqual(snapshot(sources(), events, []), snapshot(sources(), [live], []))
        with self.assertRaises(ValueError):
            snapshot(sources(), [live, {**old, "summary": "different"}], [])

    def test_conflicts_are_rejected(self):
        event = codex()
        for change in ({"summary": "conflict"}, {"event_id": "collision"},
                       {"event_id": "other", "repo": "different"}):
            with self.assertRaises(ValueError):
                snapshot(sources(), [event, {**event, **change}], [])

    def test_independent_acceptance_is_scoped_to_one_attempt(self):
        event, reviews = reviewed()
        validate_event(event, reviews, synthetic=True)
        self.assertEqual(event["not_run"], ["外部同步"])
        retry = codex("RUNNING", task_id=event["task_id"], attempt=2, synthetic=True)
        result = snapshot(sources(), [retry, event], reviews, synthetic=True)
        self.assertIsNone(result["tasks"][retry["task_id"]][0]["verification"])
        with self.assertRaises(ValueError):
            validate_event(event, [], synthetic=True)
        with self.assertRaises(ValueError):
            validate_event({**event, "verification": None}, reviews, synthetic=True)
        for change in ({"attempt": 2}, {"scope": "other"}, {"revision": "d"*40}, {"task_id": "other"},
                       {"repo": "other"}, {"actor": event["verification"]["verifier"]}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_event({**event, **change}, reviews, synthetic=True)

    def test_worker_ci_and_pr_cannot_certify_a_delivery(self):
        event, _ = reviewed()
        base = "https://github.com/kelvinhuang0327/agent-dashboard-data/"
        for change in ({"verifier": "self"}, {"verifier": "ci"}, {"verifier": "codex"},
                       {"result": "FAIL"}, {"evidence": []}, {"evidence": [base+"actions/runs/1"]},
                       {"evidence": [base+"pull/1"]}, {"evidence": [base+"commit/"+"a"*40]}):
            review = {**event["verification"], **change}
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_event({**event, "verification": review}, [{"repo": REPO, **review}], synthetic=True)

    def test_pinned_report_is_not_recycled(self):
        first, reviews = reviewed()
        second = copy.deepcopy(first)
        second["attempt"] = second["verification"]["attempt"] = 2
        second["event_id"] = "attempt-two"
        reviews.append({"repo": REPO, **second["verification"]})
        with self.assertRaises(ValueError):
            snapshot(sources(), [first, second], reviews, synthetic=True)

    def test_required_timestamps_identity_fields_and_numbers(self):
        for invalid in ({"observed_at": None}, {"observed_at": "2026-12-17T09:00:00"},
                        {"observed_at": "2026-02-30T09:00:00Z"}, {"published_at": "2020-01-01T00:00:00Z"},
                        {"attempt": True}, {"attempt": 0}, {"model": "unknown"}, {"actor": "@account"},
                        {"summary": "   "}, {"source_provider": "someone"}, {"extra": "bad"},
                        {"source_ref": "manual:gemini-import"}, {"task_id": "unknown-task"}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_event({**codex(), **invalid})
        event, reviews = reviewed()
        for change in ({"source_pin": "main"}, {"unit": ""}, {"denominator": 0},
                       {"before": float("nan")}, {"after": "99"}, {"scope": " "}, {"source_pin": "a"*39}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                metric = {**event["metrics"][0], **change}
                validate_event({**event, "metrics": [metric]}, reviews, synthetic=True)

    def test_reject_private_values_even_in_nested_fields(self):
        for unsafe in ("/Users/example/id", "~/notes", "C:\\Users\\someone", "file:///trace",
                       "demo@example.org", "ghp_abcdefghijkl", "https://10.0.0.1", "@private",
                       "Bearer secret", "token=demo", "內文\nlog", "status: raw", "</script>",
                       "ｈｔｔｐｓ：／／example.test", "x\u202ey", "x"*281):
            for key in ("summary", "not_run", "next_step"):
                with self.subTest(key=key, unsafe=unsafe), self.assertRaises(ValueError):
                    validate_event({**codex(), key: [unsafe] if key == "not_run" else unsafe})
        prefix = "https://github.com/kelvinhuang0327/"
        for unsafe in (prefix+"private/pull/1", prefix+REPO+"/pull/1?token=abc",
                       prefix+REPO+"/blob/"+"a"*40+"/../secret", "http://localhost:1234/"):
            with self.assertRaises(ValueError):
                validate_event({**codex(), "evidence": [unsafe]})

    def test_policy_and_public_register_are_closed(self):
        for bad in ({"ttl_seconds": 0}, {"ttl_seconds": True}, {"offline": 0}, {"leak": "address"}):
            policy = sources()
            policy["muse"].update(bad)
            with self.assertRaises(ValueError):
                snapshot(policy, [], [])
        with self.assertRaises(ValueError):
            snapshot(sources(), [], [{"unmatched": "record"}])


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "views").mkdir()
        (self.root / "data").mkdir()
        self.source = self.root / "data/task-status.json"
        self.source.write_text(encode(snapshot(sources(), [], [])), encoding="utf-8")
        (self.root / "data/task-verifications.json").write_text("[]")
        self.view = self.root / "views/task-status.html"

    def sync(self, *args, **kwargs):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return sync(self.root, *args, **kwargs)

    def test_regeneration_is_byte_exact_and_check_never_writes(self):
        self.assertEqual(self.sync(check=True), 1)
        self.assertFalse(self.view.exists())
        self.assertEqual(self.sync([codex()]), 0)
        original = self.view.read_bytes()
        self.assertIn(hashlib.sha256(self.source.read_bytes()).hexdigest().encode(), original)
        self.assertEqual(self.sync([codex(published_at="2027-01-01T00:00:00Z")]), 0)
        self.assertEqual(original, self.view.read_bytes())
        self.assertEqual(self.sync(check=True), 0)
        self.view.write_bytes(b"drift")
        self.assertEqual(self.sync(check=True), 1)
        self.assertEqual(self.view.read_bytes(), b"drift")

    def test_invalid_batch_does_not_write_partial_data(self):
        first = self.source.read_bytes()
        with self.assertRaises(ValueError):
            self.sync([codex(), {"summary": "invalid"}])
        self.assertEqual(self.source.read_bytes(), first)
        self.assertFalse(self.view.exists())

    def test_duplicate_json_keys_and_nonfinite_numbers_are_invalid(self):
        for body in ('{"a":0,"a":1}', '{"rate":1e999}', '{"rate":NaN}'):
            self.source.write_text(body)
            with self.assertRaises(ValueError):
                self.sync(check=True)

    def test_offline_keeps_history_without_synthesizing_more_tasks(self):
        self.sync([codex("RUNNING")])
        data = json.loads(self.source.read_bytes())
        data["sources"]["codex"]["offline"] = True
        self.source.write_text(encode(data))
        self.sync()
        self.assertEqual(load_data(self.source), data)
        self.assertIn("離線", (self.root / "views/task-status.md").read_text(encoding="utf-8"))
