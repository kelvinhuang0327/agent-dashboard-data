import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_handoff_kit_release.py"


class HandoffKitReleaseGateTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.repo = Path(self.temp_dir.name)
        (self.repo / "schema").mkdir()
        (self.repo / "tools").mkdir()
        (self.repo / "scripts").mkdir()
        (self.repo / "tests").mkdir()
        (self.repo / "schema" / "handoff-header.schema.json").write_text(
            '{"type": "object"}\n', encoding="utf-8"
        )
        for relpath in (
            "tools/handoff_example.py",
            "tools/untrusted_signals.py",
            "tools/report_contract_linter.py",
            "scripts/check_handoff_kit_release.py",
        ):
            (self.repo / relpath).write_text("import json\n", encoding="utf-8")
        (self.repo / "scripts" / "demo_handoff_kit.py").write_text(
            'print("7/7 PASS")\n', encoding="utf-8"
        )
        (self.repo / "tests" / "test_handoff_example.py").write_text(
            "import unittest\n"
            "class ExampleTest(unittest.TestCase):\n"
            "    def test_passes(self):\n"
            "        print('captured test output')\n"
            "        self.assertTrue(True)\n",
            encoding="utf-8",
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def run_gate(self, *args):
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--repo", str(self.repo), *args],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )

    def test_normal_repository_passes(self):
        result = self.run_gate("--json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["overall_status"], "PASS")
        self.assertEqual([check["status"] for check in payload["checks"]], ["PASS"] * 4)
        unit_check = next(check for check in payload["checks"] if check["name"] == "unit_tests")
        self.assertEqual(unit_check["tests_run"], 1)

    def test_stdlib_check_rejects_fake_third_party_import(self):
        (self.repo / "tools" / "handoff_example.py").write_text(
            "import totally_fake_pkg\n", encoding="utf-8"
        )
        (self.repo / "scripts" / "check_handoff_kit_release.py").write_text(
            "import release_gate_fake_dependency\n", encoding="utf-8"
        )
        result = self.run_gate("--skip-demo", "--json")
        self.assertEqual(result.returncode, 1)
        payload = json.loads(result.stdout)
        check = next(check for check in payload["checks"] if check["name"] == "stdlib_only")
        self.assertEqual(check["status"], "FAIL")
        self.assertIn("totally_fake_pkg", check["details"])
        self.assertIn("release_gate_fake_dependency", check["details"])

    def test_invalid_schema_fails(self):
        (self.repo / "schema" / "handoff-header.schema.json").write_text(
            '{"type": "object", "type": "array"}\n', encoding="utf-8"
        )
        result = self.run_gate("--skip-demo", "--json")
        self.assertEqual(result.returncode, 1)
        payload = json.loads(result.stdout)
        check = next(check for check in payload["checks"] if check["name"] == "schema_valid")
        self.assertEqual(check["status"], "FAIL")
        self.assertIn("duplicate", check["details"])

    def test_skip_demo_is_not_run(self):
        result = self.run_gate("--skip-demo", "--json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        payload = json.loads(result.stdout)
        check = next(check for check in payload["checks"] if check["name"] == "demo_smoke")
        self.assertEqual(check["status"], "NOT_RUN")

    def test_json_output_has_release_gate_shape(self):
        result = self.run_gate("--json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        payload = json.loads(result.stdout)
        self.assertIsInstance(payload["python_version"], str)
        self.assertEqual(payload["overall_status"], "PASS")
        self.assertEqual(
            [check["name"] for check in payload["checks"]],
            ["schema_valid", "stdlib_only", "unit_tests", "demo_smoke"],
        )


if __name__ == "__main__":
    unittest.main()
