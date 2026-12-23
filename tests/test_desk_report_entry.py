from __future__ import annotations

import importlib
import json
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

DELIVERY = Path(__file__).resolve().parents[1]
CANDIDATE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DELIVERY))
sys.path.insert(1, str(CANDIDATE))
entry = importlib.import_module("tools.desk_report_entry")
tools_pkg = importlib.import_module("tools")
if str(CANDIDATE / "tools") not in list(tools_pkg.__path__):
    tools_pkg.__path__.append(str(CANDIDATE / "tools"))

auto_reports = importlib.import_module("tools.desk_auto_reports")
inbox = importlib.import_module("tools.desk_report_inbox")
handoffs = importlib.import_module("tools.desk_handoffs")
projection = importlib.import_module("tools.desk_task_projection")


class FourSlotReportEntryTests(unittest.TestCase):
    def setUp(self):
        self.observed = (
            datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        )

    def request(self, slot: str) -> dict:
        attempt = {"codex": 4, "claude1": 5, "claude2": 6, "gemini": 7}[slot]
        provider = entry.PROVIDERS[slot]
        fields = {
            "repo": "ExampleRepo",
            "task_id": f"dash14-p5-{slot}",
            "attempt": attempt,
            "revision": "a" * 40,
            "scope": "dash14-p5-synthetic",
            "observed_at": self.observed,
            "source_ref": "sha256:" + (str(attempt) * 64)[:64],
            "status": {
                "codex": "FAILED",
                "claude1": "NOT_RUN",
                "claude2": "BLOCKED",
                "gemini": "REPORTED",
            }[slot],
            "summary": f"Synthetic structured summary for {slot}.",
            "actor": "Claude1"
            if slot == "claude1"
            else "Claude2"
            if slot == "claude2"
            else f"{slot}-manager",
            "executor": f"worker-{slot}",
            "evidence": [],
            "not_run": [],
        }
        if slot == "claude1":
            fields["not_run"] = ["Synthetic check was intentionally not run."]
        if slot == "claude2":
            fields.update(
                blocker="Synthetic dependency is unavailable.",
                next_step="Retry after the fixture is ready.",
            )
        return {
            "slot": slot,
            "source_provider": provider,
            "repo_owner": "owner",
            "export_dir": str(self.private / f"{slot}-exports"),
            "fields": fields,
        }

    def test_four_slot_export_receive_projection_and_deduplicate(self):
        with tempfile.TemporaryDirectory(prefix="dash14-p5-") as root_text:
            self.private = Path(root_text).resolve()
            for slot in entry.SLOTS:
                (self.private / f"{slot}-exports").mkdir(mode=0o700)

            requests = {slot: self.request(slot) for slot in entry.SLOTS}
            for slot, request in requests.items():
                self.assertEqual(
                    entry.submit(request, candidate_root=CANDIDATE),
                    {"result": "created"},
                    slot,
                )
                self.assertEqual(
                    entry.submit(request, candidate_root=CANDIDATE),
                    {"result": "duplicate"},
                    slot,
                )
                self.assertEqual(
                    len(list((self.private / f"{slot}-exports").glob("*.json"))), 1
                )

            counts = auto_reports.refresh_exports(
                self.private, {"ExampleRepo"}, "owner"
            )
            self.assertEqual(
                {slot: counts[slot]["loaded"] for slot in entry.SLOTS},
                {slot: 1 for slot in entry.SLOTS},
            )
            private_rows = inbox.read_inbox(self.private / "task-reports.jsonl")
            self.assertEqual(len(private_rows), 4)
            rows_by_task = {row["task_id"]: row for row in private_rows}
            for slot in entry.SLOTS:
                wanted = requests[slot]["fields"]
                row = rows_by_task[wanted["task_id"]]
                self.assertEqual(row["attempt"], wanted["attempt"])
                self.assertEqual(
                    datetime.fromisoformat(row["observed_at"].replace("Z", "+00:00")),
                    datetime.fromisoformat(self.observed.replace("Z", "+00:00")),
                )
                self.assertEqual(row["source_provider"], entry.PROVIDERS[slot])
                self.assertEqual(row["actor"], wanted["actor"])
                self.assertEqual(row["executor"], wanted["executor"])
                self.assertIsNone(row["model"])
            self.assertEqual(rows_by_task["dash14-p5-codex"]["state"], "FAILED")
            self.assertEqual(rows_by_task["dash14-p5-claude1"]["state"], "NOT_RUN")
            self.assertEqual(
                rows_by_task["dash14-p5-claude1"]["not_run"],
                ["Synthetic check was intentionally not run."],
            )
            self.assertEqual(
                rows_by_task["dash14-p5-claude1"]["source_provider"], "claude"
            )
            self.assertEqual(
                rows_by_task["dash14-p5-codex"]["source_ref"],
                requests["codex"]["fields"]["source_ref"],
            )
            self.assertTrue(
                rows_by_task["dash14-p5-claude1"]["source_ref"].startswith("sha256:")
            )
            self.assertNotEqual(
                rows_by_task["dash14-p5-claude1"]["source_ref"],
                requests["claude1"]["fields"]["source_ref"],
            )
            claude_export = next((self.private / "claude1-exports").glob("*.json"))
            self.assertIn(
                "SOURCE + PIN: " + requests["claude1"]["fields"]["source_ref"],
                json.loads(claude_export.read_text())["report"],
            )
            self.assertEqual(rows_by_task["dash14-p5-claude2"]["actor"], "Claude2")
            self.assertEqual(
                rows_by_task["dash14-p5-gemini"]["source_ref"],
                requests["gemini"]["fields"]["source_ref"],
            )

            # The receiver refresh is idempotent too: a second pass leaves four inbox rows.
            repeated = auto_reports.refresh_exports(
                self.private, {"ExampleRepo"}, "owner"
            )
            self.assertEqual(
                {slot: repeated[slot]["loaded"] for slot in entry.SLOTS},
                {slot: 1 for slot in entry.SLOTS},
            )
            self.assertEqual(
                len(inbox.read_inbox(self.private / "task-reports.jsonl")), 4
            )

            sources = {
                name: {"offline": False, "ttl_seconds": 86400}
                for name in ("codex", "claude", "gemini", "dot", "muse")
            }
            cfg = {
                "workspace": str(self.private),
                "repos": ["ExampleRepo"],
                "inbox": True,
            }
            feed = handoffs.collect(
                cfg, {"sources": sources, "tasks": {}}, private_dir=self.private
            )
            shared = projection.project(feed)
            projected = {row["code"]: row for row in shared["rows"]}
            self.assertEqual(
                set(projected),
                {
                    fields["task_id"]
                    for fields in (r["fields"] for r in requests.values())
                },
            )
            self.assertEqual(projected["dash14-p5-claude1"]["actor"], "Claude1")
            self.assertEqual(projected["dash14-p5-claude2"]["actor"], "Claude2")
            self.assertEqual(projected["dash14-p5-codex"]["last_state"], "failed")
            self.assertEqual(projected["dash14-p5-claude1"]["last_state"], "not_run")
            self.assertNotIn("Synthetic structured summary", str(shared))
            for slot, request in requests.items():
                row = projected[request["fields"]["task_id"]]
                self.assertEqual(row["attempt"], request["fields"]["attempt"])
                self.assertEqual(row["provider"], entry.PROVIDERS[slot])
                self.assertEqual(
                    datetime.fromisoformat(row["observed"].replace("Z", "+00:00")),
                    datetime.fromisoformat(self.observed.replace("Z", "+00:00")),
                )
                self.assertEqual(row["model"], "未知")

    def test_rejects_synthetic_private_missing_timezone_and_slot_conflicts(self):
        with tempfile.TemporaryDirectory(prefix="dash14-p5-reject-") as root_text:
            root = Path(root_text).resolve()
            destination = root / "codex-exports"
            destination.mkdir(mode=0o700)
            request = {
                "slot": "codex",
                "source_provider": "codex",
                "repo_owner": "owner",
                "export_dir": str(destination),
                "fields": {
                    "repo": "ExampleRepo",
                    "task_id": "dash14-p5-reject",
                    "attempt": 1,
                    "revision": "a" * 40,
                    "scope": "dash14-p5-reject",
                    "observed_at": self.observed,
                    "source_ref": "sha256:" + "b" * 64,
                    "status": "REPORTED",
                    "summary": "Synthetic safety fixture.",
                },
            }
            synthetic = dict(request, synthetic=True)
            self.assertEqual(
                entry.submit(synthetic, candidate_root=CANDIDATE)["result"], "rejected"
            )
            private = dict(
                request,
                fields=dict(
                    request["fields"], summary="Private path /Users/person/report.txt"
                ),
            )
            self.assertEqual(
                entry.submit(private, candidate_root=CANDIDATE),
                {"result": "rejected", "reason": "private text refused"},
            )
            no_model = dict(
                request, fields=dict(request["fields"], model="unverified-model")
            )
            self.assertEqual(
                entry.submit(no_model, candidate_root=CANDIDATE)["result"], "rejected"
            )
            descriptive_scope = dict(
                request,
                fields=dict(
                    request["fields"], scope="A short descriptive implementation scope."
                ),
            )
            self.assertEqual(
                entry.submit(descriptive_scope, candidate_root=CANDIDATE)["result"],
                "rejected",
            )
            no_timezone = dict(
                request,
                fields=dict(request["fields"], observed_at="2026-12-21T14:00:00"),
            )
            self.assertEqual(
                entry.submit(no_timezone, candidate_root=CANDIDATE)["result"],
                "rejected",
            )
            wrong_source = dict(request, source_provider="gemini")
            self.assertEqual(
                entry.submit(wrong_source, candidate_root=CANDIDATE),
                {"result": "rejected", "reason": "source does not match slot"},
            )
            wrong_claude_alias = dict(
                request,
                slot="claude1",
                source_provider="claude",
                export_dir=str(root / "claude1-exports"),
                fields=dict(request["fields"], actor="Claude2"),
            )
            (root / "claude1-exports").mkdir(mode=0o700)
            self.assertEqual(
                entry.submit(wrong_claude_alias, candidate_root=CANDIDATE),
                {
                    "result": "rejected",
                    "reason": "Claude slot needs its exact alias in actor or executor",
                },
            )
            reported_fields = dict(
                request["fields"],
                task_id="dash14-p5-claude-reported",
                attempt=8,
                status="REPORTED",
                actor="Claude1",
            )
            reported_claude = dict(
                request,
                slot="claude1",
                source_provider="claude",
                export_dir=str(root / "claude1-exports"),
                fields=reported_fields,
            )
            self.assertEqual(
                entry.submit(reported_claude, candidate_root=CANDIDATE),
                {"result": "created"},
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
