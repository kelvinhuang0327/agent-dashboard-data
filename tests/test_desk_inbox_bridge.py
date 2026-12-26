import tempfile
import unittest
from pathlib import Path

from tools.desk_report_inbox import append_once, normalize_report
from tools.desk_inbox_bridge import inbox_events


class InboxBridgeTests(unittest.TestCase):
    def event(self, **updates):
        report = {
            "repo": "ExampleRepo", "task_id": "TASK-18", "attempt": 1,
            "revision": "a" * 40, "scope": "scope-v1", "source_provider": "gemini",
            "actor": "manager-gemini", "executor": "worker-gemini",
            "model": "guessed-model", "observed_at": "2026-12-20T10:00:00+08:00",
            "source_ref": "report:task-18", "state": "BLOCKED",
            "summary": "Private report text with local details omitted.",
            "blocker": "Private internal note with sensitive specifics.",
            "next_step": "Private report contains the next step.",
        }
        report.update(updates)
        return normalize_report(report, "2026-12-20T10:02:00+08:00")

    def test_missing_inbox_returns_empty(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(inbox_events(Path(root).resolve(), {"ExampleRepo"}), [])

    def test_projects_canonical_event_and_preserves_separate_identity(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root).resolve() / "task-reports.jsonl"
            append_once(path, self.event())
            events = inbox_events(Path(root).resolve(), {"ExampleRepo"})
            self.assertEqual(len(events), 1)
            event = events[0]
            self.assertEqual(event["source_provider"], "gemini")
            self.assertEqual(event["actor"], "manager-gemini")
            self.assertEqual(event["executor"], "worker-gemini")
            self.assertEqual(event["model"], None)
            self.assertEqual(event["state"], "BLOCKED")
            self.assertIn("Gemini 回報 · TASK-18 · 第 1 次", event["summary"])
            self.assertTrue(event["source_ref"].startswith("sha256:"))
            self.assertEqual(event["observed_at"], "2026-12-20T10:00:00+08:00")
            self.assertNotIn("Private internal", str(event))
            self.assertNotIn("Private report contains", str(event))

    def test_report_read_through_dashboard_and_duplicate_publication(self):
        from tools.desk_handoffs import collect
        from tools.desk_snapshot import package
        from tools.desk_task_projection import project

        with tempfile.TemporaryDirectory() as root:
            folder = Path(root).resolve()
            cfg = {"workspace": str(folder), "repos": ["ExampleRepo"], "inbox": True}
            source = folder / "task-reports.jsonl"
            for provider in ["codex", "claude", "gemini"]:
                event = self.event(task_id="work-" + provider, source_provider=provider)
                append_once(source, event)
                resent = dict(event, published_at="2026-12-21T10:02:00+08:00")
                self.assertEqual(append_once(source, resent), "duplicate")
            feed = collect(cfg, {**package()["snapshot"]["reports"], "tasks": {}}, private_dir=folder)
            rows = project(feed)["rows"]
            self.assertEqual(len(rows), 3, feed["warnings"])
            self.assertEqual({r["provider"] for r in rows}, {"codex", "claude", "gemini"})
            for row in rows:
                self.assertEqual(row["state"], "blocked")
                self.assertEqual(row["executor"], "worker-gemini")
                self.assertEqual(row["actor"], "manager-gemini")
                self.assertNotIn("Private internal", str(row))

    def test_allowed_repositories_filter_events(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root).resolve()
            path = folder / "task-reports.jsonl"
            append_once(path, self.event(task_id="hidden-1", repo="HiddenRepo"))
            append_once(path, self.event(task_id="hidden-2", repo="HiddenRepo"))
            append_once(path, self.event(task_id="visible-1", repo="ExampleRepo"))
            warnings = []
            events = inbox_events(folder, {"ExampleRepo"}, warnings=warnings)
            self.assertEqual([event["task_id"] for event in events], ["visible-1"])
            self.assertEqual(warnings, ["2 筆回報未顯示：HiddenRepo 不在 repo 清單"])
            self.assertNotIn("HiddenRepo", str(events))

    def test_skipped_repo_warning_reaches_private_dashboard_only(self):
        from tools.desk_handoffs import collect
        from tools.desk_snapshot import package

        with tempfile.TemporaryDirectory() as root:
            folder = Path(root).resolve()
            path = folder / "task-reports.jsonl"
            append_once(path, self.event(task_id="visible-1", repo="ExampleRepo"))
            append_once(path, self.event(task_id="hidden-1", repo="HiddenRepo"))
            append_once(path, self.event(task_id="hidden-2", repo="HiddenRepo"))
            reports = dict(package()["snapshot"]["reports"], tasks={})
            feed = collect({"workspace": str(folder), "repos": ["ExampleRepo"], "inbox": True},
                           reports, private_dir=folder)
            self.assertEqual({row["repo"] for row in feed["rows"]}, {"ExampleRepo"})
            self.assertIn("2 筆回報未顯示：HiddenRepo 不在 repo 清單", feed["warnings"])
            self.assertNotIn("HiddenRepo", str(package()))

    def test_self_acceptance_never_becomes_accepted(self):
        with tempfile.TemporaryDirectory() as root:
            append_once(Path(root).resolve() / "task-reports.jsonl", self.event(
                state="ACCEPTED", blocker=None, next_step=None,
                verification={"result": "PASS"},
            ))
            events = inbox_events(Path(root).resolve(), {"ExampleRepo"})
            self.assertEqual(events[0]["state"], "REPORTED")
            self.assertIsNone(events[0]["verification"])


if __name__ == "__main__":
    unittest.main()
