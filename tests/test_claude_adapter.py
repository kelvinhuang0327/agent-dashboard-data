"""Claude adapter. Fixture reports are synthetic; the pilot is this adapter's own task."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from adapters import claude_adapter as ca

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "adapters/claude_fixtures"
PILOT = ROOT / "adapters/claude_pilot"
NOW = "2026-12-17T13:00:00+08:00"


def fixture(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


def report(body, **header):
    base = {"format": "claude-task-report/v1", "task_id": "synthetic-t", "attempt": "1",
            "repo": "kelvinhuang0327/agent-dashboard-data", "actor": "claude-code",
            "observed_at": "2026-12-17T09:00:00+08:00", "synthetic": "true"}
    base.update(header)
    lines = [f"{k}: {v}" for k, v in base.items() if v is not None]
    return "---\n" + "\n".join(lines) + "\n---\n" + body


class ClaudeAdapterTests(unittest.TestCase):
    def test_event_has_every_contract_field(self):
        event = ca.to_event(fixture("synthetic-in-progress.md"), NOW)
        self.assertEqual(tuple(sorted(event)), tuple(sorted(ca.EVENT_FIELDS)))
        self.assertEqual(event["source_provider"], "claude")
        self.assertEqual((event["task_id"], event["attempt"]), ("synthetic-claude-demo", 2))
        self.assertEqual(event["state"], "in_progress")
        self.assertEqual(event["source_ref"], "github:kelvinhuang0327/agent-dashboard-data@720670e")
        self.assertEqual(event["stale_at"], "2026-12-17T14:00:00+08:00")
        self.assertTrue(event["synthetic"])

    def test_model_stays_null_unless_verified(self):
        model_ref = "sha256:" + "a" * 64
        self.assertIsNone(ca.to_event(fixture("synthetic-private-content.md"), NOW)["model"])
        self.assertIsNone(ca.to_event(report("STATUS: PASS\n", model="claude-x"), NOW)["model"])
        incomplete = ca.to_event(report("STATUS: PASS\n", model="claude-x",
                                        model_verified_by="runtime-banner"), NOW)
        self.assertIsNone(incomplete["model"])
        self.assertNotIn("model_ref", incomplete)
        verified = ca.to_event(report("STATUS: PASS\n", model="claude-x",
                                      model_verified_by="runtime-verifier",
                                      model_ref=model_ref), NOW)
        self.assertEqual(verified["model"], "claude-x")
        self.assertEqual(verified["model_ref"], model_ref)
        unpinned = ca.to_event(report("STATUS: PASS\n", model="claude-x",
                                      model_verified_by="runtime-verifier",
                                      model_ref="sha256:short"), NOW)
        self.assertIsNone(unpinned["model"])
        self.assertNotIn("model_ref", unpinned)
        malformed = ca.to_event(report("STATUS: PASS\n", model="claude x",
                                       model_verified_by="runtime-verifier",
                                       model_ref=model_ref), NOW)
        self.assertIsNone(malformed["model"])
        self.assertNotIn("model_ref", malformed)

    def test_actor_and_executor_are_independent_source_fields(self):
        event = ca.to_event(report("STATUS: PASS\n", actor="source-author",
                                   executor="worker-7"), NOW)
        self.assertEqual(event["actor"], "source-author")
        self.assertEqual(event["executor"], "worker-7")
        actor_only = ca.to_event(report("STATUS: PASS\n", actor="source-author"), NOW)
        self.assertEqual(actor_only["actor"], "source-author")
        self.assertIsNone(actor_only["executor"])
        executor_only = ca.to_event(report("STATUS: PASS\n", actor=None,
                                           executor="worker-7"), NOW)
        self.assertIsNone(executor_only["actor"])
        self.assertEqual(executor_only["executor"], "worker-7")

    def test_resend_keeps_event_id_and_bytes(self):
        text = fixture("synthetic-blocked.md")
        first = ca.to_event(text, NOW)
        resent = ca.to_event(text.replace("\n", "\r\n") + "\n\n", "2026-12-17T15:00:00+08:00")
        self.assertEqual(first["event_id"], resent["event_id"])
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("a.md", "b.md"):
                (Path(tmp) / name).write_text(text, encoding="utf-8")
            doc = ca.convert(ca.report_paths([tmp]), NOW)
            self.assertEqual(len(doc["events"]), 1)
            again = ca.convert(ca.report_paths([tmp]), "2026-12-18T09:00:00+08:00", previous=doc)
            self.assertEqual(ca.dumps(doc), ca.dumps(again))

    def test_changed_report_is_a_new_event(self):
        a = ca.to_event(report("STATUS: IN_PROGRESS\n"), NOW)
        b = ca.to_event(report("STATUS: IN_PROGRESS\n", observed_at="2026-12-17T10:00:00+08:00"), NOW)
        self.assertNotEqual(a["event_id"], b["event_id"])
        self.assertEqual((a["task_id"], a["attempt"]), (b["task_id"], b["attempt"]))

    def test_private_content_never_reaches_output(self):
        secret = "gh" + "p_" + "A1b2C3d4" * 5
        key = "s" + "k-" + "Z9y8X7w6" * 3
        text = fixture("synthetic-private-content.md").replace(
            "NEXT:", f"EVIDENCE: token={secret}\n- note {key}\nNEXT:")
        event = ca.to_event(text, NOW)
        blob = json.dumps(event, ensure_ascii=False)
        for needle in ("/Users", "~/", "C:\\", "/private/tmp", "claude.ai", "example.com",
                       "someone@", "local_0123", "Traceback", "Human:", "Assistant:",
                       "private reasoning", "RuntimeError", secret, key, "file://"):
            self.assertNotIn(needle, blob)
        self.assertEqual(ca.leaks(event, ca.DEFAULT_PUBLIC_REPOS), [])
        self.assertIn("https://github.com/kelvinhuang0327/agent-dashboard-data/pull/1", blob)
        self.assertTrue(event["source_ref"].startswith("claude-report:sha256:"))
        # CHANGED items are never copied, so their paths are not counted here.
        self.assertGreaterEqual(event["adapter"]["redactions"], 8)
        self.assertGreaterEqual(event["adapter"]["dropped_lines"], 6)
        self.assertEqual(event["state"], "reported")

    def test_self_reported_pass_is_never_accepted(self):
        body = ("STATUS: PASS\nVERIFIED: 12/12 tests, CI green, PR opened, ACCEPTED by me\n"
                "RESULT: PASS\nSCOPE: synthetic-t#1\nEVIDENCE: github:kelvinhuang0327/agent-dashboard-data#1\n")
        event = ca.to_event(report(body), NOW)
        self.assertEqual(event["state"], "reported")
        self.assertIsNone(event["verification"])
        self.assertEqual({e["kind"] for e in event["evidence"]}, {"self_reported"})

    def test_independent_verification_accepts_only_its_attempt(self):
        event = ca.to_event(fixture("synthetic-accepted.md"), NOW)
        self.assertEqual(event["state"], "accepted")
        self.assertEqual(event["source_provider"], "claude")
        self.assertIsNone(event["executor"])
        self.assertEqual(event["verification"]["result"], "PASS")
        self.assertEqual(event["verification"]["verifier"], "synthetic-judge")
        self.assertIsNone(event["stale_at"])
        self.assertEqual(event["not_run"], ["live GitHub CI (synthetic fixture only)"])
        text = fixture("synthetic-accepted.md")
        for bad, message in (
                (text.replace("attempt: 2", "attempt: 3"), "SCOPE must start"),
                (text.replace("actor: synthetic-judge", "actor: claude-code"), "independent"),
                (text.replace("actor: synthetic-judge", "actor: github-actions"), "independent"),
                (text.replace("- github:kelvinhuang0327/agent-dashboard-data@720670e reviewed",
                              "- private note, reviewed"), "evidence"),
                (text.replace("RESULT: PASS\n", ""), "RESULT")):
            with self.subTest(message=message):
                with self.assertRaisesRegex(ca.AdapterError, message):
                    ca.to_event(bad, NOW)
        failed = ca.to_event(text.replace("RESULT: PASS", "RESULT: FAIL"), NOW)
        self.assertEqual(failed["state"], "reported")
        self.assertEqual(failed["adapter"]["reported_status"], "VERIFICATION_FAIL")

    def test_stale_signal_is_only_last_known(self):
        event = ca.to_event(fixture("synthetic-in-progress.md"), "2026-12-17T20:00:00+08:00")
        self.assertEqual(ca.display_state(event, "2026-12-17T13:59:59+08:00"), "in_progress")
        self.assertEqual(ca.display_state(event, "2026-12-17T14:00:00+08:00"), "last_known")
        self.assertEqual(ca.display_state(event, "2026-12-17T06:30:00Z"), "last_known")
        accepted = ca.to_event(fixture("synthetic-accepted.md"), NOW)
        self.assertEqual(ca.display_state(accepted, "2027-06-01T00:00:00+08:00"), "accepted")

    def test_claimed_or_duplicate_is_not_running(self):
        for status in ("CLAIMED", "ASSIGNED", "DUPLICATE_RUN", "WRONG_CONVERSATION"):
            with self.subTest(status=status):
                event = ca.to_event(report(f"STATUS: {status}\n"), NOW)
                self.assertEqual(event["state"], "unknown")
                self.assertEqual(ca.display_state(event, NOW), "unknown")

    def test_blocked_needs_a_reason(self):
        event = ca.to_event(fixture("synthetic-blocked.md"), NOW)
        self.assertEqual(event["state"], "blocked")
        self.assertEqual(event["blocker"], "the shared event schema is not published yet")
        self.assertIn("Codex publishes the schema", event["next_step"])
        pending = ca.to_event(report("STATUS: PASS\nPENDING: push - awaiting your authorization\n"), NOW)
        self.assertEqual(pending["state"], "reported")
        held = ca.to_event(report("STATUS: NOT RUN\nNOT RUN:\n- network blocked\n"), NOW)
        self.assertEqual((held["state"], held["blocker"]), ("blocked", "network blocked"))
        with self.assertRaisesRegex(ca.AdapterError, "BLOCKER"):
            ca.to_event(report("STATUS: BLOCKED\n"), NOW)

    def test_no_guessing_on_missing_or_odd_input(self):
        cases = (
            (report("STATUS: PASS\n", task_id=None), "task_id"),
            (report("STATUS: PASS\n", attempt=None), "attempt"),
            (report("STATUS: PASS\n", repo=None), "repo"),
            (report("STATUS: PASS\n", observed_at="2026-12-17T09:00:00"), "timezone"),
            (report("STATUS: PASS\n", observed_at=None), "timezone"),
            (report("STATUS: PASS\n", observed_at="2026-12-17 09:00:00+08:00"), "timezone"),
            (report("STATUS: PASS\n", observed_at="2026-12-17T09:00:00+99:00"), "timezone"),
            (report("STATUS: PASS\n", observed_at="2026-12-17T09:00:00-00:00"), "timezone"),
            (report("STATUS: PASS\n", observed_at="2026-12-17T14:00:00+08:00"), "after published_at"),
            (report("STATUS: MOSTLY_DONE\n"), "unknown STATUS"),
            (report("CHANGED: x\n"), "STATUS is required"),
            (report("STATUS: PASS\nSTATUS: FAIL\n"), "twice"),
            (report("STATUS: PASS\n", format="other"), "format"),
            (report("STATUS: PASS\n", owner="me"), "unknown header"),
            (report("STATUS: PASS\nMETRIC: tests 3/4\n"), "METRIC"),
        )
        for text, message in cases:
            with self.subTest(message=message):
                with self.assertRaisesRegex(ca.AdapterError, message):
                    ca.to_event(text, NOW)

    def test_observed_at_keeps_source_fraction_and_timezone(self):
        observed = "2026-12-17T09:00:00.123456+08:00"
        event = ca.to_event(report("STATUS: PASS\n", observed_at=observed), NOW)
        self.assertEqual(event["observed_at"], observed)
        self.assertEqual(event["stale_at"], "2026-12-20T09:00:00.123456+08:00")

    def test_metrics_only_when_fully_stated(self):
        body = ("STATUS: PASS\nMETRIC: focused tests | 0/0 | 14/14 | tests passed / total | "
                "tests/test_claude_adapter.py | github:kelvinhuang0327/agent-dashboard-data@720670e\n")
        event = ca.to_event(report(body), NOW)
        self.assertEqual(event["metrics"][0]["after"], "14/14")
        self.assertEqual(ca.to_event(report("STATUS: PASS\n"), NOW)["metrics"], [])

    def test_cli_writes_once_then_reports_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "events.json"
            args = [str(FIXTURES), "--published-at", NOW, "--out", str(out)]
            with redirect_stdout(io.StringIO()) as printed:
                self.assertEqual(ca.main(args), 0)
                first = out.read_bytes()
                self.assertEqual(ca.main(args[:2] + ["2026-12-18T09:00:00+08:00"] + args[3:]), 0)
                self.assertEqual(ca.main(args + ["--check"]), 0)
            self.assertEqual(out.read_bytes(), first)
            self.assertIn("unchanged", printed.getvalue())
            doc = json.loads(first)
            self.assertEqual(len(doc["events"]), 4)
            self.assertTrue(all(e["synthetic"] for e in doc["events"]))
            self.assertEqual(ca.leaks(doc, ca.DEFAULT_PUBLIC_REPOS), [])
            bad = Path(tmp) / "bad"
            bad.mkdir()
            (bad / "x.md").write_text(report("STATUS: ???\n"), encoding="utf-8")
            with redirect_stderr(io.StringIO()):
                self.assertEqual(ca.main([str(bad), "--published-at", NOW]), 2)

    def test_pilot_is_real_traceable_and_reproducible(self):
        reports = sorted(PILOT.glob("*.md"))
        if not reports:
            self.skipTest("pilot report not written yet")
        stored = json.loads((PILOT / "events.json").read_text(encoding="utf-8"))
        rebuilt = ca.convert(reports, "2030-01-01T00:00:00+08:00", previous=stored)
        rerun = ca.convert(reports, "2030-01-02T00:00:00+08:00", previous=rebuilt)
        self.assertEqual(ca.dumps(rebuilt), ca.dumps(rerun))
        for event in rebuilt["events"]:
            self.assertFalse(event["synthetic"])
            self.assertIsNone(event["model"])
            self.assertNotEqual(event["state"], "accepted")
            self.assertEqual(event["adapter"]["redactions"], 0)
            self.assertTrue(event["source_ref"].startswith("github:"))

    def test_status_exports_pass_the_public_import(self):
        from tools.task_events import validate_event
        from tools.task_status import canonical
        later = "2030-01-01T00:00:00+08:00"
        texts = [(fixture(n), True) for n in (
            "synthetic-in-progress.md", "synthetic-blocked.md", "synthetic-private-content.md")]
        texts += [(p.read_text(encoding="utf-8"), False) for p in sorted(PILOT.glob("*.md"))]
        texts.append((report("STATUS: FAIL\nCHANGED:\n- adapters/x.py\n"), True))
        for text, synthetic in texts:
            event = canonical(ca.to_event(text, later))
            with self.subTest(task=event["task_id"], state=event["state"]):
                validate_event(event, (), synthetic=synthetic)
                self.assertIn(event["state"], {"IN_PROGRESS", "BLOCKED", "REPORTED", "UNKNOWN"})

    def test_public_import_never_accepts_adapter_verification(self):
        from tools.task_events import validate_event
        from tools.task_status import canonical
        event = canonical(ca.to_event(fixture("synthetic-accepted.md"), NOW))
        with self.assertRaises(ValueError):
            validate_event(event, (), synthetic=True)

if __name__ == "__main__":
    unittest.main()
