"""End-to-end provider contract checks for the portable Handoff Kit."""
from __future__ import annotations

import unittest

from tools import handoff_event_validator as event_validator
from tools import handoff_review_bridge as review_bridge
from tools import handoff_state
from tools import report_contract_linter


PROVIDERS = ("codex", "claude", "gemini", "dot", "muse")
OBSERVED_AT = "2026-12-20T10:00:00Z"
PUBLISHED_AT = "2026-12-20T10:05:00Z"
REPO = "agent-dashboard-data"
SHA256 = "a" * 64


def make_report(provider: str, *, attempt: int = 1) -> str:
    return "\n".join(
        (
            "---",
            "task_id: hf44-provider-matrix",
            "attempt: " + str(attempt),
            "repo: agent-dashboard-data",
            "source_provider: " + provider,
            "actor: " + provider,
            "observed_at: " + OBSERVED_AT,
            "source_ref: https://github.com/example/agent-dashboard-data/pull/44",
            "model: null",
            "---",
            "STATUS: PASS",
            "SOURCE+PIN: agent-dashboard-data main 27443d46",
            "CHANGED: tests/test_hf_five_provider_matrix.py",
            "VERIFIED: contract fixture reviewed",
            "NOT RUN: none",
            "NEXT: ready for independent review",
            "",
        )
    )


def make_review(provider: str, *, attempt: int = 1) -> str:
    return "\n".join(
        (
            "TARGET: task_id=hf44-provider-matrix attempt="
            + str(attempt)
            + " version=v1 sha256="
            + SHA256,
            "PRODUCER: worker",
            "REVIEWER: independent-reviewer",
            "SOURCE_PROVIDER: " + provider,
            "OBSERVED_AT: " + OBSERVED_AT,
            "VERIFIED: fixture fields checked",
            "NOT RUN: none",
            "DECISION: PASS_TO_HUMAN",
            "",
        )
    )


def make_event(provider: str, *, attempt: int = 1) -> dict:
    review = review_bridge.parse_review(make_review(provider, attempt=attempt))
    return review_bridge.to_task_event(
        review,
        repo=REPO,
        published_at=PUBLISHED_AT,
    )


class FiveProviderSmokeMatrixTests(unittest.TestCase):
    def test_every_provider_report_and_peer_review_event_validate(self) -> None:
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                report = report_contract_linter.lint_report(make_report(provider))
                self.assertEqual(report["status"], "PASS", report)
                self.assertEqual(report["provider"], provider)

                review = review_bridge.parse_review(make_review(provider))
                review_bridge.verify_review_binding(
                    review,
                    expected_task_id="hf44-provider-matrix",
                    expected_attempt=1,
                    expected_version="v1",
                    expected_sha256=SHA256,
                )
                event = review_bridge.to_task_event(
                    review,
                    repo=REPO,
                    published_at=PUBLISHED_AT,
                )
                validated = event_validator.validate_task_event(event)
                self.assertEqual(validated["source_provider"], provider)
                self.assertEqual(validated["state"], "REPORTED")
                self.assertIsNone(validated["verification"])

    def test_unverified_model_is_null_and_valid(self) -> None:
        review = review_bridge.parse_review(make_review("codex"))
        event = review_bridge.to_task_event(
            review,
            repo=REPO,
            published_at=PUBLISHED_AT,
        )
        self.assertIsNone(event["model"])
        self.assertIsNone(event_validator.validate_task_event(event)["model"])

    def test_expired_in_progress_header_projects_stale(self) -> None:
        header = handoff_state.parse_header(
            "\n".join(
                (
                    "---",
                    "task_id: hf44-provider-matrix",
                    "attempt: 1",
                    "state: IN_PROGRESS",
                    "current_owner: codex",
                    "artifact_version: v1",
                    "updated_at: 2026-12-20T10:00:00Z",
                    "ttl_minutes: 10",
                    "stop_after: finish provider contract checks",
                    "---",
                    "",
                )
            )
        )
        projection = handoff_state.effective_state(header, "2026-12-20T10:10:00Z")
        self.assertEqual(projection["effective_state"], "STALE")
        self.assertEqual(projection["last_known_state"], "IN_PROGRESS")

    def test_new_attempt_keeps_one_task_identity_without_old_verification(self) -> None:
        first_attempt = make_event("codex", attempt=1)
        second_attempt = make_event("claude", attempt=2)
        result = event_validator.check_batch(
            [first_attempt, second_attempt],
            now_iso=PUBLISHED_AT,
        )
        projected = result["events"]
        task_ids = {item["task_id"] for item in projected}
        self.assertEqual(task_ids, {"hf44-provider-matrix"})
        latest = max(projected, key=lambda item: item["attempt"])
        self.assertEqual(latest["attempt"], 2)
        self.assertEqual(latest["state"], "REPORTED")
        self.assertIsNone(latest["event"]["verification"])

    def test_peer_review_cannot_claim_acceptance_without_external_pass(self) -> None:
        event = make_event("muse")
        self.assertEqual(event["state"], "REPORTED")
        self.assertIsNone(event["verification"])

        claimed_acceptance = dict(event)
        claimed_acceptance["state"] = "ACCEPTED"
        with self.assertRaisesRegex(ValueError, "verification.result == 'PASS'"):
            event_validator.validate_task_event(claimed_acceptance)


if __name__ == "__main__":
    unittest.main()
