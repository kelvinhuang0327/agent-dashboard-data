import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools import handoff_review_bridge, report_contract_linter, untrusted_signals  # noqa: E402


TEMPLATE_DIR = ROOT / "docs" / "handoff-templates"
TEMPLATES = {
    "brief.md": TEMPLATE_DIR / "brief.md",
    "review-sheet.md": TEMPLATE_DIR / "review-sheet.md",
    "completion-report.md": TEMPLATE_DIR / "completion-report.md",
}


class HandoffTemplateTests(unittest.TestCase):
    def test_templates_exist_are_utf8_without_bom_and_fit_size_limit(self):
        self.assertEqual(len(TEMPLATES), 3)
        for name, path in TEMPLATES.items():
            with self.subTest(template=name):
                self.assertTrue(path.is_file(), "template file is missing")
                content = path.read_bytes()
                self.assertFalse(content.startswith(b"\xef\xbb\xbf"), "UTF-8 BOM found")
                self.assertLessEqual(len(content), 1200, "template exceeds 1200 bytes")
                content.decode("utf-8")

    def test_brief_is_isolated_from_untrusted_signals(self):
        text = TEMPLATES["brief.md"].read_text(encoding="utf-8")
        self.assertEqual(untrusted_signals.verify_brief_isolation(text), [])

    def test_review_sheet_parses_with_required_fields(self):
        text = TEMPLATES["review-sheet.md"].read_text(encoding="utf-8")
        review = handoff_review_bridge.parse_review(text)
        required = {
            "task_id",
            "attempt",
            "artifact_version",
            "artifact_sha256",
            "producer",
            "reviewer",
            "source_provider",
            "observed_at",
            "verified",
            "not_run",
            "decision",
        }
        self.assertTrue(required.issubset(review))
        self.assertEqual(review["decision"], "PASS_TO_HUMAN")

    def test_completion_report_has_no_linter_findings(self):
        text = TEMPLATES["completion-report.md"].read_text(encoding="utf-8")
        result = report_contract_linter.lint_report(text)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["findings"], [])


if __name__ == "__main__":
    unittest.main()
