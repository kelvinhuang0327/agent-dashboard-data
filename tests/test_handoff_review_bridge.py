import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tools import handoff_review_bridge as rb  # noqa: E402

SHA = "a" * 64


def sheet(**over):
    f = {
        "TARGET": f"task_id=vid-1 attempt=1 version=v1 sha256={SHA}",
        "PRODUCER": "dot", "REVIEWER": "duet", "OBSERVED_AT": "2026-12-19T20:00:00+08:00",
        "VERIFIED": "- subtitle timing\n- facts checked", "NOT RUN": "- phone playback",
        "DECISION": "PASS_TO_HUMAN",
    }
    f.update(over)
    return "\n".join(f"{k}: {v}" for k, v in f.items() if v is not None) + "\n"


PUB = "2026-12-19T20:05:00+08:00"


class BridgeTests(unittest.TestCase):
    def ev(self, **over):
        return rb.to_task_event(rb.parse_review(sheet(**over)), repo="agent-dashboard-data", published_at=PUB)

    def test_pass_maps_to_reported_never_accepted(self):
        e = self.ev()
        self.assertEqual(e["state"], "REPORTED")
        self.assertIsNone(e["verification"])
        self.assertEqual((e["source_provider"], e["actor"]), ("claude", "duet"))
        self.assertEqual(e["not_run"], ["phone playback"])

    def test_rework_is_still_reported_with_next(self):
        e = self.ev(DECISION="REWORK", NEXT="- fix subtitle at 0:12")
        self.assertEqual(e["state"], "REPORTED")
        self.assertIn("fix subtitle", e["next_step"])
        with self.assertRaises(rb.ReviewError):
            rb.parse_review(sheet(DECISION="REWORK"))

    def test_all_providers(self):
        for who, prov in (("dot", "dot"), ("muse", "muse"), ("codex", "codex"), ("gemini", "gemini"), ("duet", "claude"), ("claude", "claude")):
            e = self.ev(REVIEWER=who, PRODUCER="someone-else")
            self.assertEqual(e["source_provider"], prov)

    def test_binding_mismatch(self):
        r = rb.parse_review(sheet())
        ok = dict(expected_task_id="vid-1", expected_attempt=1, expected_version="v1", expected_sha256=SHA)
        self.assertTrue(rb.verify_review_binding(r, **ok))
        for k, v in (("expected_version", "v2"), ("expected_sha256", "b" * 64), ("expected_attempt", 2), ("expected_task_id", "x")):
            with self.assertRaises(rb.ReviewError):
                rb.verify_review_binding(r, **{**ok, k: v})

    def test_self_and_ci_review_rejected(self):
        ok = dict(expected_task_id="vid-1", expected_attempt=1, expected_version="v1", expected_sha256=SHA)
        for reviewer in ("dot", "ci", "github-actions", "self"):
            r = rb.parse_review(sheet(REVIEWER=reviewer, SOURCE_PROVIDER="codex"))
            with self.assertRaises(rb.ReviewError):
                rb.verify_review_binding(r, **ok)
            with self.assertRaises(rb.ReviewError):
                rb.to_task_event(r, repo="r", published_at=PUB)

    def test_missing_not_run_rejected_and_none_ok(self):
        with self.assertRaises(rb.ReviewError):
            rb.parse_review(sheet(**{"NOT RUN": None}))
        self.assertEqual(self.ev(**{"NOT RUN": "none"})["not_run"], [])

    def test_model_null_without_model_ref(self):
        r = rb.parse_review(sheet())
        self.assertIsNone(rb.to_task_event(r, repo="r", published_at=PUB, model="gpt-x")["model"])
        e = rb.to_task_event(r, repo="r", published_at=PUB, model="gpt-x", model_ref="registry-1")
        self.assertEqual((e["model"], e["model_ref"]), ("gpt-x", "registry-1"))

    def test_time_rules(self):
        with self.assertRaises(rb.ReviewError):
            rb.to_task_event(rb.parse_review(sheet(OBSERVED_AT="2026-12-19T21:00:00+08:00")), repo="r", published_at=PUB)
        with self.assertRaises(rb.ReviewError):
            rb.to_task_event(rb.parse_review(sheet(OBSERVED_AT="2026-12-19T20:00:00")), repo="r", published_at=PUB)

    def test_private_content_rejected(self):
        for bad in ("- see /Users/example/x", "- token: abc123", "- ghp_abcdefghijkl1234"):
            with self.assertRaises(rb.ReviewError):
                self.ev(VERIFIED=bad)

    def test_bad_target_and_provider(self):
        with self.assertRaises(rb.ReviewError):
            rb.parse_review(sheet(TARGET="task_id=vid-1 attempt=1 version=v1 sha256=zz"))
        with self.assertRaises(rb.ReviewError):
            rb.parse_review(sheet(SOURCE_PROVIDER="grok"))
        with self.assertRaises(rb.ReviewError):
            rb.parse_review(sheet(DECISION="ACCEPTED"))

    def test_idempotent_event_id(self):
        self.assertEqual(self.ev()["event_id"], self.ev()["event_id"])
        self.assertNotEqual(self.ev()["event_id"], self.ev(DECISION="REWORK", NEXT="- fix")["event_id"])

    def test_bom_and_line_endings_have_identical_digest_and_event(self):
        canonical = sheet()
        variants = (
            canonical,
            canonical.replace("\n", "\r\n"),
            canonical.replace("\n", "\r"),
            "\ufeff" + canonical.replace("\n", "\r\n"),
        )
        reviews = [rb.parse_review(text) for text in variants]
        self.assertTrue(all(review["digest"] == reviews[0]["digest"] for review in reviews))
        events = [rb.to_task_event(review, repo="agent-dashboard-data", published_at=PUB) for review in reviews]
        self.assertTrue(all(event["event_id"] == events[0]["event_id"] for event in events))
        self.assertTrue(all(event["source_ref"] == events[0]["source_ref"] for event in events))
        self.assertEqual(reviews[0]["task_id"], "vid-1")

    def test_cli(self):
        tool = os.path.join(ROOT, "tools", "handoff_review_bridge.py")
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "r.md")
            with open(p, "w") as fh:
                fh.write(sheet())
            run = lambda *a: subprocess.run([sys.executable, "-B", tool, *a], capture_output=True, text=True)  # noqa: E731
            self.assertEqual(run("verify", p, "--task-id", "vid-1", "--attempt", "1", "--version", "v1", "--sha256", SHA).returncode, 0)
            self.assertEqual(run("verify", p, "--task-id", "vid-1", "--attempt", "1", "--version", "v2", "--sha256", SHA).returncode, 2)
            out = run("to-event", p, "--repo", "agent-dashboard-data", "--published-at", PUB)
            self.assertEqual(out.returncode, 0)
            self.assertIn('"state": "REPORTED"', out.stdout)

    def test_canonical_actor_normalizes_whitespace_case_and_aliases(self):
        self.assertEqual(rb.canonical_actor("  DUET  "), "claude")
        self.assertEqual(rb.canonical_actor("Claude"), "claude")
        self.assertEqual(rb.canonical_actor(" dot "), "dot")
        with self.assertRaises(rb.ReviewError):
            rb.canonical_actor(None)

    def test_alias_self_review_rejected(self):
        ok = dict(expected_task_id="vid-1", expected_attempt=1, expected_version="v1", expected_sha256=SHA)
        for producer, reviewer in (
            ("claude", "duet"),
            ("duet", "claude"),
            (" Claude ", " Duet "),
        ):
            r = rb.parse_review(sheet(PRODUCER=producer, REVIEWER=reviewer, SOURCE_PROVIDER="claude"))
            with self.assertRaises(rb.ReviewError):
                rb.verify_review_binding(r, **ok)
            with self.assertRaises(rb.ReviewError):
                rb.to_task_event(r, repo="r", published_at=PUB)

    def test_target_rejects_duplicate_unknown_junk_and_empty_tokens(self):
        bad_targets = (
            f"task_id=other task_id=vid-1 attempt=1 version=v1 sha256={SHA}",
            f"task_id=vid-1 attempt=1 version=v1 version=v2 sha256={SHA}",
            f"task_id=vid-1 attempt=1 version=v1 sha256={SHA} extra=1",
            f"task_id=vid-1 attempt=1 version=v1 sha256={SHA} junk",
            f"task_id=vid-1 attempt=1 version= sha256={SHA}",
            f"task_id=vid-1 attempt=１ version=v1 sha256={SHA}",
        )
        for target in bad_targets:
            with self.assertRaises(rb.ReviewError, msg=target):
                rb.parse_review(sheet(TARGET=target))

    def test_boolean_and_non_int_attempts_rejected(self):
        r = rb.parse_review(sheet())
        ok = dict(expected_task_id="vid-1", expected_attempt=1, expected_version="v1", expected_sha256=SHA)
        for bad in (True, False, "1", 1.0, 0, -1):
            with self.assertRaises(rb.ReviewError, msg=repr(bad)):
                rb.verify_review_binding(r, **{**ok, "expected_attempt": bad})
            bad_review = dict(r, attempt=bad)
            with self.assertRaises(rb.ReviewError, msg=repr(bad)):
                rb.verify_review_binding(bad_review, **ok)
            with self.assertRaises(rb.ReviewError, msg=repr(bad)):
                rb.to_task_event(bad_review, repo="r", published_at=PUB)

    def test_forbidden_reviewer_variants_rejected(self):
        r = rb.parse_review(sheet())
        ok = dict(expected_task_id="vid-1", expected_attempt=1, expected_version="v1", expected_sha256=SHA)
        for raw_reviewer in ("ci", " CI ", "self", "github-actions", "unknown"):
            bad = dict(r, reviewer=raw_reviewer)
            with self.assertRaises(rb.ReviewError, msg=repr(raw_reviewer)):
                rb.verify_review_binding(bad, **ok)
            with self.assertRaises(rb.ReviewError, msg=repr(raw_reviewer)):
                rb.to_task_event(bad, repo="r", published_at=PUB)

    def test_regex_fullmatch_rejects_trailing_newline(self):
        self.assertIsNone(rb.ID_RE.fullmatch("vid-1\n"))
        self.assertIsNone(rb.VER_RE.fullmatch("v1\n"))
        self.assertIsNone(rb.SHA_RE.fullmatch(SHA + "\n"))
        r = rb.parse_review(sheet())
        with self.assertRaises(rb.ReviewError):
            rb.to_task_event(r, repo="agent-dashboard-data\n", published_at=PUB)


if __name__ == "__main__":
    unittest.main()
