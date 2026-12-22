from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1] / "tools" / "desk_roster_versions.py"
SPEC = importlib.util.spec_from_file_location("desk_roster_versions", MODULE)
assert SPEC is not None and SPEC.loader is not None
IMPLEMENTATION = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(IMPLEMENTATION)
compare_editions = IMPLEMENTATION.compare_editions


def row(code: str, state: str, *, repo: str = "MSA", kind: str = "task") -> dict[str, str]:
    return {"repo": repo, "code": code, "state": state, "kind": kind}


class VersionedRosterTests(unittest.TestCase):
    def test_reports_four_historical_additions_without_claiming_current(self) -> None:
        base = [row(f"t{i}", "reported") for i in range(650)]
        extra = [
            row("ar16-accepted-pairs", "registered"),
            row("btm2-phase-reasons", "registered"),
            row("l6-eight-progress", "registered"),
            row("l4-candidate-review-plan", "reported"),
        ]
        result = compare_editions(
            "650", "a" * 64, base, "654", "b" * 64, base + extra
        )
        self.assertEqual(result["baseline"]["task_count"], 650)
        self.assertEqual(result["candidate"]["task_count"], 654)
        self.assertEqual(result["diff"]["added"], 4)
        self.assertEqual(result["diff"]["removed"], 0)
        self.assertEqual(result["diff"]["state_changed"], 0)
        self.assertTrue(all(x["current_validity"] == "unknown"
                            for x in result["diff"]["added_rows"]))
        self.assertTrue(all(x["requires_current_evidence"]
                            for x in result["diff"]["added_rows"]))
        self.assertIsNotNone(result["warning"])

    def test_does_not_count_plans_or_summaries_as_tasks(self) -> None:
        result = compare_editions(
            "a", "a" * 64, [row("x", "reported")],
            "b", "b" * 64, [row("x", "reported"), row("plan", "unknown", kind="plan")]
        )
        self.assertEqual(result["baseline"]["task_count"], 1)
        self.assertEqual(result["candidate"]["task_count"], 1)

    def test_reports_removal_and_state_change_as_edition_diff_only(self) -> None:
        result = compare_editions(
            "a", "a" * 64, [row("x", "reported"), row("y", "registered")],
            "b", "b" * 64, [row("x", "accepted")]
        )
        self.assertEqual(result["diff"]["removed_ids"], [{"repo": "MSA", "code": "y"}])
        self.assertEqual(result["diff"]["changed_ids"], [{"repo": "MSA", "code": "x"}])
        self.assertEqual(result["diff"]["added"], 0)

    def test_rejects_bad_pins_and_duplicate_identity(self) -> None:
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            compare_editions("a", "x", [], "b", "b" * 64, [])
        with self.assertRaisesRegex(ValueError, "duplicated"):
            compare_editions("a", "a" * 64, [row("x", "reported"), row("x", "accepted")],
                             "b", "b" * 64, [])

    def test_freshness_is_explicit(self) -> None:
        historical = compare_editions("a", "a" * 64, [], "b", "b" * 64, [])
        verified = compare_editions("a", "a" * 64, [], "b", "b" * 64, [],
                                    candidate_fresh=True)
        self.assertEqual(historical["candidate"]["freshness"], "historical_or_unverified")
        self.assertIsNotNone(historical["warning"])
        self.assertEqual(verified["candidate"]["freshness"], "source_verified")
        self.assertIsNone(verified["warning"])


if __name__ == "__main__":
    unittest.main()
