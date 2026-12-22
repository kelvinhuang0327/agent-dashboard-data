import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tools import handoff_state as hs  # noqa: E402


def doc(**over):
    f = {
        "task_id": "vid-1", "attempt": "1", "state": "IN_PROGRESS", "current_owner": "dot",
        "artifact_version": "v1", "updated_at": "2026-12-19T20:00:00+08:00",
        "ttl_minutes": "60", "stop_after": "draft v1 only",
    }
    f.update(over)
    return "---\n" + "\n".join(f"{k}: {v}" for k, v in f.items() if v is not None) + "\n---\nbody\n"


def H(**over):
    return hs.parse_header(doc(**over))


class StateTests(unittest.TestCase):
    def test_parse_ok_and_stable_event_id(self):
        a, b = H(), H()
        self.assertEqual(a["event_id"], b["event_id"])
        self.assertTrue(a["event_id"].startswith("hf-"))
        self.assertNotEqual(a["event_id"], H(state="REPORTED")["event_id"])

    def test_frontmatter_normalizes_bom_and_all_line_endings(self):
        canonical = doc()
        variants = (
            canonical,
            canonical.replace("\n", "\r\n"),
            canonical.replace("\n", "\r"),
            "\ufeff" + canonical.replace("\n", "\r\n"),
        )
        headers = [hs.parse_header(text) for text in variants]
        self.assertTrue(all(header == headers[0] for header in headers))
        self.assertTrue(all(header["event_id"] == headers[0]["event_id"] for header in headers))

    def test_rejects_bad_headers(self):
        for over in (
            {"updated_at": "2026-12-19T20:00:00"},       # no timezone
            {"stop_after": "  "},
            {"state": "DONE"},
            {"attempt": "0"},
            {"ttl_minutes": "0"},
            {"task_id": "Bad/ID"},
            {"artifact_version": "1"},
            {"state": "BLOCKED"},                        # no blocker/next_step
            {"current_owner": None},
        ):
            with self.assertRaises(ValueError, msg=str(over)):
                H(**over)
        with self.assertRaises(ValueError):
            hs.parse_header("no header")
        with self.assertRaises(ValueError):
            hs.parse_header(doc() .replace("attempt: 1", "attempt: 1\nattempt: 2"))

    def test_blocked_with_reason_ok(self):
        h = H(state="BLOCKED", blocker="waiting asset", next_step="human supplies asset")
        self.assertEqual(h["state"], "BLOCKED")

    def test_transition_matrix(self):
        legal = {(a, b) for a, bs in hs.TRANSITIONS.items() for b in bs}
        for a in hs.STATES:
            for b in hs.STATES:
                if a == b:
                    continue
                extra = {"blocker": "x", "next_step": "y"} if b == "BLOCKED" else {}
                prev = H(state=a, **({"blocker": "x", "next_step": "y"} if a == "BLOCKED" else {}))
                nxt = H(state=b, **extra)
                if (a, b) in legal:
                    if b == "PUBLISHED":
                        self.assertTrue(hs.validate_transition(prev, nxt, actor_kind="human"))
                    else:
                        self.assertTrue(hs.validate_transition(prev, nxt))
                else:
                    with self.assertRaises(ValueError, msg=f"{a}->{b}"):
                        hs.validate_transition(prev, nxt, actor_kind="human")

    def test_agent_cannot_publish(self):
        prev, nxt = H(state="READY_FOR_HUMAN"), H(state="PUBLISHED")
        with self.assertRaises(ValueError):
            hs.validate_transition(prev, nxt, actor_kind="agent")
        self.assertTrue(hs.validate_transition(prev, nxt, actor_kind="human"))

    def test_attempt_cannot_go_backwards(self):
        with self.assertRaises(ValueError):
            hs.validate_transition(H(attempt="2"), H(attempt="1", state="REPORTED"))

    def test_regex_fullmatch_rejects_trailing_newline(self):
        self.assertIsNone(hs.ID_RE.fullmatch("vid-1\n"))
        self.assertIsNone(hs.VER_RE.fullmatch("v1\n"))
        self.assertIsNone(hs.EVENT_RE.fullmatch("evt-1\n"))
        self.assertIsNotNone(hs.ID_RE.fullmatch("vid-1"))
        self.assertIsNotNone(hs.VER_RE.fullmatch("v1"))
        self.assertIsNotNone(hs.EVENT_RE.fullmatch("evt-1"))

    def test_invisible_stop_after_rejected(self):
        for bad in (
            "",
            "   \t",
            "\u00a0",
            "\u200b",
            "\u200c\u200d\ufeff",
            "\u2060\u00ad\u202e",
            "\x00\x1b",
            " \u200b\u00a0\x07 ",
        ):
            with self.assertRaises(ValueError, msg=repr(bad)):
                H(stop_after=bad)

    def test_bool_and_non_int_attempt_or_ttl_rejected(self):
        for bad in ("True", "False", "１", "1.0", "-1"):
            with self.assertRaises(ValueError, msg=f"attempt={bad!r}"):
                H(attempt=bad)
            with self.assertRaises(ValueError, msg=f"ttl_minutes={bad!r}"):
                H(ttl_minutes=bad)

        prev = H(state="DRAFT")
        for bad in (True, False, 1.0, "1", None):
            with self.assertRaises(ValueError, msg=f"nxt attempt={bad!r}"):
                hs.validate_transition(prev, dict(prev, state="IN_PROGRESS", attempt=bad))
            with self.assertRaises(ValueError, msg=f"prev attempt={bad!r}"):
                hs.validate_transition(dict(prev, attempt=bad), dict(prev, state="IN_PROGRESS"))
            with self.assertRaises(ValueError, msg=f"nxt ttl={bad!r}"):
                hs.validate_transition(prev, dict(prev, state="IN_PROGRESS", ttl_minutes=bad))
            with self.assertRaises(ValueError, msg=f"prev ttl={bad!r}"):
                hs.validate_transition(dict(prev, ttl_minutes=bad), dict(prev, state="IN_PROGRESS"))
            with self.assertRaises(ValueError, msg=f"effective ttl={bad!r}"):
                hs.effective_state(dict(prev, ttl_minutes=bad), "2026-12-19T20:30:00+08:00")
            with self.assertRaises(ValueError, msg=f"effective attempt={bad!r}"):
                hs.effective_state(dict(prev, attempt=bad), "2026-12-19T20:30:00+08:00")

    def test_stale_after_ttl(self):
        h = H()
        self.assertEqual(hs.effective_state(h, "2026-12-19T20:59:59+08:00")["effective_state"], "IN_PROGRESS")
        s = hs.effective_state(h, "2026-12-19T21:00:00+08:00")
        self.assertEqual((s["effective_state"], s["last_known_state"]), ("STALE", "IN_PROGRESS"))
        # a later render never extends the window
        s2 = hs.effective_state(h, "2026-12-20T09:00:00+08:00")
        self.assertEqual(s2["stale_at"], s["stale_at"])

    def test_published_never_stale(self):
        self.assertEqual(hs.effective_state(H(state="PUBLISHED"), "2030-01-01T00:00:00+00:00")["effective_state"], "PUBLISHED")

    def test_dedupe(self):
        a = H()
        self.assertEqual(len(hs.dedupe_events([a, dict(a)])), 1)
        b = dict(a); b["current_owner"] = "muse"
        with self.assertRaises(ValueError):
            hs.dedupe_events([a, b])

    def test_cli(self):
        tool = os.path.join(ROOT, "tools", "handoff_state.py")
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.md")
            with open(p, "w") as fh:
                fh.write(doc())
            r = subprocess.run([sys.executable, "-B", tool, "status", p, "--now", "2026-12-19T22:00:00+08:00"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0)
            self.assertIn("STALE", r.stdout)
            bad = os.path.join(d, "b.md")
            with open(bad, "w") as fh:
                fh.write(doc(stop_after=""))
            r = subprocess.run([sys.executable, "-B", tool, "parse", bad], capture_output=True, text=True)
            self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
