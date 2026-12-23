"""Offline synthetic tests for adapters.gemini. No live platform claims or approvals."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from adapters.gemini import (
    DEFAULT_TTL_SECONDS,
    load_and_normalize,
    normalize_gemini_event,
    parse_fable_v2_report,
)

NOW = "2026-12-17T14:00:00+08:00"
FRESH = "2026-12-17T13:45:00+08:00"
STALE = "2026-12-17T12:00:00+08:00"
ROOT = Path(__file__).resolve().parents[1]


class GeminiAdapterTests(unittest.TestCase):
    def test_three_synthetic_pilot_states(self):
        in_progress = normalize_gemini_event(
            {
                "task_id": "msa-844-845-merge",
                "attempt": 1,
                "repo": "kelvinhuang0327/MathStatisticalAnalysis",
                "observed_at": FRESH,
                "source_ref": "synthetic:pilot-in-progress",
                "state": "in_progress",
                "summary": "Synthetic pilot: checking PR #844/#845 overlap.",
                "is_synthetic": True,
            },
            now=NOW,
            published_at=NOW,
        )
        blocked = normalize_gemini_event(
            {
                "task_id": "sps123-next",
                "attempt": 1,
                "repo": "kelvinhuang0327/Stock-Prediction-System",
                "observed_at": FRESH,
                "source_ref": "synthetic:pilot-blocked",
                "state": "blocked",
                "summary": "Synthetic pilot: waiting on recreate check.",
                "blocker": "Waiting for live PR #123 recreate verification",
                "next_step": "Recheck PR #123 state before manual action",
                "is_synthetic": True,
            },
            now=NOW,
            published_at=NOW,
        )
        accepted = normalize_gemini_event(
            {
                "task_id": "gemini-adapter-pilot",
                "attempt": 1,
                "repo": "kelvinhuang0327/agent-dashboard-data",
                "observed_at": FRESH,
                "source_ref": "synthetic:pilot-accepted",
                "state": "accepted",
                "summary": "Synthetic pilot: formal verification recorded.",
                "evidence": ["https://github.com/kelvinhuang0327/agent-dashboard-data/pull/1"],
                "verification": {
                    "verifier": "codex-integrator",
                    "result": "accepted",
                    "evidence": ["https://github.com/kelvinhuang0327/agent-dashboard-data/pull/1"],
                    "attempt": 1,
                },
                "is_synthetic": True,
            },
            now=NOW,
            published_at=NOW,
        )

        self.assertEqual(in_progress["state"], "in_progress")
        self.assertFalse(in_progress["stale"])
        self.assertEqual(blocked["state"], "blocked")
        self.assertIn("recreate", blocked["blocker"])
        self.assertEqual(accepted["state"], "accepted")
        self.assertEqual(accepted["verification"]["verifier"], "codex-integrator")
        self.assertTrue(all(ev["is_synthetic"] for ev in (in_progress, blocked, accepted)))

    def test_idempotent_event_id_on_reimport(self):
        raw = {
            "task_id": "task-dedup-1",
            "attempt": 2,
            "repo": "kelvinhuang0327/agent-dashboard-data",
            "observed_at": FRESH,
            "source_ref": "manual:entry-1",
            "state": "pending_acceptance",
            "summary": "Adapter unit tests passed locally.",
        }
        first = normalize_gemini_event(raw, now=NOW, published_at=NOW)
        second = normalize_gemini_event(raw, now=NOW, published_at=NOW)
        self.assertEqual(first, second)
        self.assertTrue(first["event_id"].startswith("gemini-"))

    def test_stale_or_missing_observation_never_shows_in_progress(self):
        stale_ev = normalize_gemini_event(
            {
                "task_id": "task-stale-1",
                "observed_at": STALE,
                "state": "in_progress",
                "source_ref": "manual:stale",
            },
            now=NOW,
            published_at=NOW,
            ttl_seconds=DEFAULT_TTL_SECONDS,
        )
        self.assertEqual(stale_ev["state"], "unknown")
        self.assertEqual(stale_ev["last_known_state"], "in_progress")
        self.assertEqual(stale_ev["observed_at"], STALE)
        self.assertTrue(stale_ev["stale"])

        # Re-importing later does not refresh observed_at or un-expire it.
        reimported = normalize_gemini_event(
            {
                "task_id": "task-stale-1",
                "observed_at": STALE,
                "state": "in_progress",
                "source_ref": "manual:stale",
            },
            now="2026-12-17T15:00:00+08:00",
            published_at="2026-12-17T15:00:00+08:00",
        )
        self.assertEqual(reimported["state"], "unknown")
        self.assertEqual(reimported["observed_at"], STALE)

        missing_obs = normalize_gemini_event(
            {
                "task_id": "task-missing-obs",
                "state": "in_progress",
                "source_ref": "manual:offline",
            },
            now=NOW,
            published_at=NOW,
        )
        self.assertEqual(missing_obs["state"], "unknown")
        self.assertIsNone(missing_obs["observed_at"])
        self.assertTrue(missing_obs["stale"])

    def test_unverified_or_stale_attempt_cannot_upgrade_to_accepted(self):
        no_evidence = normalize_gemini_event(
            {
                "task_id": "task-no-ver",
                "attempt": 1,
                "observed_at": FRESH,
                "state": "accepted",
                "verification": {"verifier": "gemini", "result": "accepted", "evidence": [], "attempt": 1},
            },
            now=NOW,
            published_at=NOW,
        )
        self.assertEqual(no_evidence["state"], "pending_acceptance")

        wrong_attempt = normalize_gemini_event(
            {
                "task_id": "task-old-attempt",
                "attempt": 2,
                "observed_at": FRESH,
                "state": "accepted",
                "verification": {
                    "verifier": "codex",
                    "result": "accepted",
                    "evidence": ["https://github.com/example/repo/pull/2"],
                    "attempt": 1,
                },
            },
            now=NOW,
            published_at=NOW,
        )
        self.assertEqual(wrong_attempt["state"], "pending_acceptance")
        self.assertEqual(wrong_attempt["verification"]["result"], "unverified")

    def test_worker_cannot_self_accept_and_actor_executor_are_independent(self):
        event = normalize_gemini_event(
            {
                "task_id": "task-self-accept",
                "attempt": 1,
                "repo": "kelvinhuang0327/agent-dashboard-data",
                "actor": "gemini-coordinator",
                "executor": "gemini-worker",
                "observed_at": FRESH,
                "state": "accepted",
                "verification": {
                    "verifier": "gemini-worker",
                    "result": "accepted",
                    "evidence": ["https://github.com/example/repo/commit/abc123"],
                    "attempt": 1,
                },
            },
            now=NOW,
            published_at=NOW,
        )
        self.assertEqual(event["source_provider"], "gemini")
        self.assertEqual(event["actor"], "gemini-coordinator")
        self.assertEqual(event["executor"], "gemini-worker")
        self.assertEqual(event["state"], "pending_acceptance")
        self.assertEqual(event["verification"]["result"], "unverified")

    def test_missing_actor_and_executor_stay_null(self):
        event = normalize_gemini_event(
            {"task_id": "task-no-identities", "state": "unknown"},
            now=NOW,
            published_at=NOW,
        )
        self.assertEqual(event["source_provider"], "gemini")
        self.assertIsNone(event["actor"])
        self.assertIsNone(event["executor"])

    def test_timezone_missing_observation_is_not_preserved(self):
        event = normalize_gemini_event(
            {
                "task_id": "task-naive-time",
                "observed_at": "2026-12-17T13:45:00",
                "state": "in_progress",
            },
            now=NOW,
            published_at=NOW,
        )
        self.assertIsNone(event["observed_at"])
        self.assertEqual(event["state"], "unknown")
        self.assertTrue(event["stale"])

    def test_model_requires_exact_event_bound_evidence_and_ref(self):
        unverified = normalize_gemini_event(
            {
                "task_id": "task-model-1",
                "observed_at": FRESH,
                "state": "pending_acceptance",
                "model": "gemini-2.5-pro",
                "model_verified": True,
            },
            now=NOW,
            published_at=NOW,
        )
        self.assertIsNone(unverified["model"])

        verified = normalize_gemini_event(
            {
                "task_id": "task-model-2",
                "attempt": 2,
                "repo": "kelvinhuang0327/agent-dashboard-data",
                "source_ref": "manual:model-proof-2",
                "actor": "gemini-coordinator",
                "executor": "gemini-worker",
                "observed_at": FRESH,
                "state": "pending_acceptance",
                "model": "gemini-2.5-pro",
                "model_evidence": {
                    "model": "gemini-2.5-pro",
                    "model_ref": "sha256:" + "a" * 64,
                    "source_ref": "manual:model-proof-2",
                    "repo": "kelvinhuang0327/agent-dashboard-data",
                    "task_id": "task-model-2",
                    "attempt": 2,
                    "revision": "b" * 40,
                    "observed_at": FRESH,
                    "verifier": "independent-reviewer",
                    "result": "PASS",
                    "evidence": ["sha256:" + "c" * 64],
                },
            },
            now=NOW,
            published_at=NOW,
        )
        self.assertEqual(verified["model"], "gemini-2.5-pro")
        self.assertEqual(verified["model_ref"], "sha256:" + "a" * 64)
        self.assertEqual(verified["revision"], "b" * 40)
        self.assertEqual(verified["model_evidence"]["verifier"], "independent-reviewer")

        mismatched = normalize_gemini_event(
            {
                "task_id": "task-model-2",
                "attempt": 2,
                "repo": "kelvinhuang0327/agent-dashboard-data",
                "source_ref": "manual:model-proof-2",
                "observed_at": FRESH,
                "state": "pending_acceptance",
                "model": "gemini-2.5-pro",
                "model_evidence": {
                    **verified["model_evidence"],
                    "task_id": "different-task",
                },
            },
            now=NOW,
            published_at=NOW,
        )
        self.assertIsNone(mismatched["model"])
        self.assertNotIn("model_ref", mismatched)

    def test_sanitization_strips_local_paths_private_urls_and_secrets(self):
        ev = normalize_gemini_event(
            {
                "task_id": "task-sanitize",
                "observed_at": FRESH,
                "state": "blocked",
                "summary": "Failed reading /Users/example/private/secret.txt and http://localhost:8080/api",
                "blocker": "Token ghp_SYNTHETIC0000000000 rejected",
                "evidence": [
                    "file:///Users/example/.gemini/antigravity/brain/abc/log.jsonl",
                    "https://github.com/example/agent-dashboard-fixture/commit/720670e",
                ],
            },
            now=NOW,
            published_at=NOW,
        )
        serialized = json.dumps(ev, ensure_ascii=False)
        self.assertNotIn("/Users/example", serialized)
        self.assertNotIn("localhost:8080", serialized)
        self.assertNotIn("ghp_", serialized)
        self.assertIn("https://github.com/example/agent-dashboard-fixture/commit/720670e", serialized)

    def test_parse_fable_v2_report_and_cli_manual_entry(self):
        report = """
        STATUS: PASS
        SOURCE + PIN: gemini manual export, kelvinhuang0327/agent-dashboard-data@720670e
        CHANGED: adapters/gemini.py, tests/test_gemini_adapter.py
        VERIFIED: 7/7 synthetic unit tests passed
        NOT RUN: live Gemini API (not requested)
        NEXT: Hand off to Codex integrator; not pushed
        """
        raw = parse_fable_v2_report(
            report,
            task_id="gemini-adapter-v1",
            repo="kelvinhuang0327/agent-dashboard-data",
            observed_at=FRESH,
            is_synthetic=True,
        )
        ev = normalize_gemini_event(raw, now=NOW, published_at=NOW)
        self.assertEqual(ev["state"], "pending_acceptance")
        self.assertEqual(ev["source_provider"], "gemini")
        self.assertEqual(ev["not_run"], ["live Gemini API (not requested)"])

        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "event.json"
            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "adapters.gemini",
                    "--manual",
                    "--task-id",
                    "manual-check",
                    "--repo",
                    "kelvinhuang0327/agent-dashboard-data",
                    "--state",
                    "blocked",
                    "--blocker",
                    "Awaiting schema/task-event.schema.json from Codex",
                    "--observed-at",
                    FRESH,
                    "--now",
                    NOW,
                    "--published-at",
                    NOW,
                    "--synthetic",
                    "--output",
                    str(out_path),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(proc.returncode, 0)
            loaded = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0]["state"], "blocked")
            self.assertTrue(loaded[0]["is_synthetic"])

    def test_load_and_normalize_auto_detects_fable_v2_and_json(self):
        events = load_and_normalize(
            raw_text="STATUS: NOT RUN\nNOT RUN: source offline",
            task_id="offline-task",
            repo="kelvinhuang0327/agent-dashboard-data",
            observed_at=None,
            now=NOW,
            published_at=NOW,
        )
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["state"], "unknown")


if __name__ == "__main__":
    unittest.main()
