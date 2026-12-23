import importlib.util
import unittest
from pathlib import Path

MODULE = Path(__file__).parents[1] / "tools" / "desk_observation_order.py"
SPEC = importlib.util.spec_from_file_location("desk_observation_order", MODULE)
assert SPEC and SPEC.loader
desk_observation_order = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(desk_observation_order)


class ObservationOrderTests(unittest.TestCase):
    def test_attempt_order_and_replay_order_are_deterministic(self):
        registered = {"repo": "sample/repo", "code": "task-full-id", "state": "registered",
                      "title": "Example", "executor": "stale-placeholder"}
        accepted = {"repo": "sample/repo", "task_id": "task-full-id", "attempt": 1,
                    "state": "ACCEPTED", "observed_at": "2026-12-10T10:00:00+00:00",
                    "verification": {"result": "PASS"}, "source_ref": "old-proof",
                    "source_sha256": "a" * 64}
        late_old = {"repo": "sample/repo", "task_id": "task-full-id", "attempt": 1,
                    "state": "BLOCKED", "observed_at": "2026-12-09T10:00:00+00:00",
                    "blocker": "old", "next_step": "old next", "source_ref": "late-old"}
        current = {"repo": "sample/repo", "task_id": "task-full-id", "attempt": 2,
                   "state": "REPORTED", "observed_at": "2026-12-11T10:00:00+00:00",
                   "executor": "worker-2", "source_provider": "codex",
                   "source_ref": "attempt-2", "source_sha256": "b" * 64}
        forward = desk_observation_order.choose({
            "rows": [registered], "prior": [accepted], "evidence": [late_old, current],
            "now": "2026-12-11T10:01:00+00:00", "source_ttl_seconds": 3600,
        })
        reverse = desk_observation_order.choose({
            "rows": [registered], "prior": [accepted], "evidence": [current, late_old],
            "now": "2026-12-11T10:01:00+00:00", "source_ttl_seconds": 3600,
        })
        self.assertEqual(forward, reverse)
        item = forward["items"][0]
        self.assertEqual(
            (item["attempt"], item["state"], item["display_state"]),
            (2, "reported", "reported"),
        )
        self.assertEqual(item["executor"], "worker-2")
        self.assertEqual(item["provider"], "codex")
        self.assertNotIn("verification", item)
        self.assertNotEqual(item.get("executor"), "stale-placeholder")

    def test_registration_placeholder_does_not_overwrite_a_real_report(self):
        row = {"repo": "sample/repo", "code": "task-1", "state": "registered",
               "executor": "assigned-only", "model": "unverified"}
        report = {"repo": "sample/repo", "task_id": "task-1", "attempt": 1,
                  "state": "REPORTED", "observed_at": "2026-12-11T10:00:00Z",
                  "executor": "worker-1", "source_ref": "report-1"}
        item = desk_observation_order.choose({"rows": [row], "evidence": [report],
                                              "now": "2026-12-11T10:01:00Z"})["items"][0]
        self.assertEqual(item["state"], "reported")
        self.assertEqual(item["executor"], "worker-1")
        self.assertNotIn("model", item)

    def test_new_registered_attempt_does_not_inherit_old_acceptance(self):
        registered_attempt = {"repo": "sample/repo", "code": "task-1", "attempt": 2,
                              "state": "registered", "title": "Task",
                              "executor": "assigned-only", "verification": {"result": "PASS"},
                              "source_ref": "attempt-2-register"}
        accepted_old = {"repo": "sample/repo", "code": "task-1", "attempt": 1,
                        "state": "accepted", "observed_at": "2026-12-10T10:00:00Z",
                        "executor": "old-worker", "verification": {"result": "PASS"},
                        "source_ref": "attempt-1-proof"}
        item = desk_observation_order.choose({"rows": [registered_attempt],
                                              "prior": [accepted_old]})["items"][0]
        self.assertEqual((item["attempt"], item["state"]), (2, "registered"))
        self.assertNotIn("verification", item)
        self.assertNotIn("executor", item)

    def test_same_time_state_conflict_keeps_both_pins(self):
        at = "2026-12-11T10:00:00+00:00"
        left = {"repo": "sample/repo", "code": "task-1", "attempt": 3,
                "state": "BLOCKED", "observed_at": at, "executor": "worker-old",
                "source_provider": "claude", "source_ref": "source-a"}
        right = {"repo": "sample/repo", "code": "task-1", "attempt": 3,
                 "state": "REPORTED", "observed_at": at, "executor": "worker-new",
                 "source_provider": "gemini", "source_ref": "source-b"}
        a = desk_observation_order.choose({"evidence": [left, right]})["items"][0]
        b = desk_observation_order.choose({"evidence": [right, left]})["items"][0]
        self.assertEqual(a, b)
        self.assertEqual(a["state"], "conflict")
        self.assertEqual(a["executor"], None)
        self.assertEqual(a["provider"], None)
        self.assertEqual({ref["source_ref"] for ref in a["source_refs"]}, {"source-a", "source-b"})

    def test_same_time_same_state_conflicting_fields_are_missing(self):
        at = "2026-12-11T10:00:00+00:00"
        left = {"repo": "sample/repo", "code": "task-1", "attempt": 1,
                "state": "REPORTED", "observed_at": at, "executor": "one", "source_ref": "a"}
        right = {"repo": "sample/repo", "code": "task-1", "attempt": 1,
                 "state": "REPORTED", "observed_at": at, "executor": "two", "source_ref": "b"}
        item = desk_observation_order.choose({"evidence": [left, right]})["items"][0]
        self.assertEqual(item["state"], "conflict")
        self.assertIsNone(item["executor"])
        self.assertIn("executor", item["field_gaps"])
        self.assertEqual(len(item["source_refs"]), 2)

    def test_missing_time_cannot_clear_a_prior_conflict(self):
        prior = {"repo": "sample/repo", "code": "task-1", "attempt": 2,
                 "state": "conflict", "observed_at": None, "source_ref": "prior-conflict"}
        late = {"repo": "sample/repo", "code": "task-1", "attempt": 2,
                "state": "REPORTED", "published_at": "2026-12-12T10:00:00+00:00",
                "updated_at_utc": "2026-12-12T10:00:00+00:00", "source_ref": "late-no-observation"}
        item = desk_observation_order.choose({"prior": [prior], "evidence": [late],
                                              "now": "2026-12-12T10:01:00+00:00"})["items"][0]
        self.assertEqual(item["state"], "conflict")
        self.assertIn("late-no-observation", {ref.get("source_ref") for ref in item["source_refs"]})

    def test_stale_or_untimed_running_is_displayed_as_last_known(self):
        stale = {"repo": "sample/repo", "code": "task-stale", "attempt": 1,
                 "state": "IN_PROGRESS", "observed_at": "2026-12-11T10:00:00+00:00",
                 "source_ref": "stale", "published_at": "2026-12-12T10:00:00+00:00"}
        untimed = {"repo": "sample/repo", "code": "task-untimed", "attempt": 1,
                   "state": "IN_PROGRESS", "updated_at_utc": "2026-12-12T10:00:00+00:00",
                   "source_ref": "no-observation-time"}
        items = desk_observation_order.choose({
            "evidence": [stale, untimed], "now": "2026-12-12T10:00:00+00:00",
            "source_ttl_seconds": 3600,
        })["items"]
        by_code = {item["code"]: item for item in items}
        self.assertEqual(by_code["task-stale"]["display_state"], "last")
        self.assertEqual(by_code["task-untimed"]["display_state"], "last")
        self.assertIsNone(by_code["task-untimed"]["observed_at"])


if __name__ == "__main__":
    unittest.main()
