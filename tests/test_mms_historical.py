import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from tools.desk_task_sources import rows


class HistoricalBlockedTests(unittest.TestCase):
    def make_source(self, root: Path, *, observed="2026-12-04 Asia/Taipei; local preflight", state="BLOCKED"):
        task_id = "MMS_SAMPLE_R1"
        packet = root / "packet.md"
        result = root / "result.json"
        packet.write_text(f"TASK_ID: {task_id}\n", encoding="utf-8")
        packet_sha = hashlib.sha256(packet.read_bytes()).hexdigest()
        result.write_text(json.dumps({
            "task_id": task_id,
            "task_lifecycle_state": state,
            "packet_sha256": packet_sha,
            "preflight": {"observed_at": observed},
            "process_signal": {"issue": {
                "evidence": "Pinned inventory count differs by one entry.",
                "smallest_fix": "Supply a matching pinned inventory before continuation.",
            }},
        }), encoding="utf-8")
        entry = {
            "repo": "MoneyMarketStrategies", "task_id": task_id,
            "source_format": "fable-historical-blocked-v1",
            "packet": "packet.md", "packet_sha256": packet_sha,
            "result": "result.json",
            "result_sha256": hashlib.sha256(result.read_bytes()).hexdigest(),
        }
        private = root / "private"
        private.mkdir(mode=0o700)
        index = private / "extra-task-sources.json"
        index.write_text(json.dumps({"format": 1, "tasks": [entry]}), encoding="utf-8")
        index.chmod(0o600)
        return private

    def test_day_precision_is_last_known_blocked_without_exact_time_or_ttl(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as temporary:
            root = Path(temporary)
            private = self.make_source(root)
            item = rows(private, root, {"MoneyMarketStrategies"})[0]
        self.assertEqual(item["state"], "last")
        self.assertEqual(item["last_state"], "blocked")
        self.assertEqual(item["observed_date"], "2026-12-04")
        self.assertEqual(item["date_precision"], "day")
        self.assertIsNone(item["observed"])
        self.assertIsNone(item["until"])
        self.assertIn("不能表示目前仍阻塞", item["note"])
        self.assertIn("inventory", item["blocker"])
        self.assertTrue(item["next"])

    def test_rejects_non_day_timezone_or_non_blocked_evidence(self):
        for observed, state in (("2026-12-04", "BLOCKED"),
                                ("2026-12-04 UTC", "BLOCKED"),
                                ("2026-12-04 Asia/Taipei", "COMPLETED")):
            with self.subTest(observed=observed, state=state):
                with tempfile.TemporaryDirectory(dir=Path.cwd()) as temporary:
                    root = Path(temporary)
                    private = self.make_source(root, observed=observed, state=state)
                    with self.assertRaises(ValueError):
                        rows(private, root, {"MoneyMarketStrategies"})

    def test_changed_source_pin_is_rejected(self):
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as temporary:
            root = Path(temporary)
            private = self.make_source(root)
            (root / "result.json").write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "fingerprint changed"):
                rows(private, root, {"MoneyMarketStrategies"})


if __name__ == "__main__":
    unittest.main()
