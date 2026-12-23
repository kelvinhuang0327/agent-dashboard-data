from unittest import TestCase

from tools.desk_snapshot import digest, html
from tools.desk_task_projection import project


class ProjectionTests(TestCase):
    def test_verified_members_and_previous_codes_do_not_duplicate_rows_or_expose_private_data(self):
        source = {"repos": ["Alpha", "Beta", "unused", "/private/key"], "rows": [
            {"repo": "跨專案", "code": "plan-x", "group": "plan", "kind": "plan", "state": "unknown",
             "members": ["Alpha", "Beta", "Beta", "/private/key", "other"]},
            {"repo": "Alpha", "code": "part2", "state": "reported",
             "previous": [{"code": "part1", "title": "private note"}, {"code": "/private/key"}]},
        ]}
        result = project(source)
        self.assertEqual(len(result["rows"]), 2)
        self.assertEqual(result["repos"], ["Alpha", "Beta", "unused", "跨專案"])
        self.assertEqual(result["rows"][0]["members"], ["Alpha", "Beta"])
        self.assertEqual(result["rows"][1]["previous_codes"], ["part1"])
        self.assertNotIn("private", str(result))
        source["rows"].append(source["rows"][1])
        with self.assertRaises(ValueError):
            project(source)

    def test_private_strings_are_removed_and_times_are_not_refreshed(self):
        source = {"rows": [{"repo": "Alpha", "code": "job-one", "title": "Task",
                            "state": "running", "provider": "codex", "actor": "codex",
                            "model": None, "observed": "2026-12-17T10:00:00+08:00",
                            "until": "2026-12-17T11:00:00+08:00",
                            "blocker": "/Users/example/secret", "refs": [{"file": "/private/test"}]}],
                  "warnings": [], "repos": ["Alpha"], "cards": []}
        result = project(source)
        self.assertEqual(result["rows"][0]["until"], source["rows"][0]["until"])
        self.assertEqual(result["rows"][0]["model"], "未知")
        self.assertNotIn("/Users/", str(result))
        self.assertNotIn("/private/", str(result))
        self.assertEqual(source["rows"][0]["refs"][0]["file"], "/private/test")

    def test_same_rows_are_part_of_pinned_read_only_html(self):
        feed = project({"rows": [{"repo": "Alpha", "code": "work-one", "title": "Work",
                                  "state": "blocked"}], "warnings": [], "repos": [], "cards": []})
        payload = {"task_feed": feed, "read_only": True}
        body = html({"snapshot": payload, "sha256": digest(payload)})
        self.assertIn("work-one", body)
        self.assertNotIn("desk-private.js", body)

    def test_pr_adapter_is_added_only_to_private_html(self):
        self.assertNotIn("DeskPrivatePR.install", html({"snapshot": {}, "sha256": ""}))
        self.assertIn("DeskPrivatePR.install", html())

    def test_individual_report_is_distinct_from_continuing_task_ledger(self):
        result = project({"rows": [{"repo": "Alpha", "code": "one", "state": "reported",
                                    "kind": "task", "origin_kind": "individual_report"}],
                          "warnings": [], "repos": ["Alpha"], "cards": []})
        self.assertEqual(result["coverage"]["Alpha"]["source"], "individual_report")

    def test_repo_coverage_includes_shared_plan_members_without_calling_them_ledgers(self):
        result = project({"rows": [{"repo": "跨專案", "code": "plan-one", "kind": "plan", "group": "plan",
                                    "members": ["Alpha", "Beta"], "state": "unknown"}],
                          "warnings": [], "repos": ["Alpha", "Beta"], "cards": []})
        self.assertEqual(result["coverage"]["Alpha"]["counts"]["plan"], 1)
        self.assertEqual(result["coverage"]["Alpha"]["direct_counts"]["plan"], 0)
        self.assertEqual(result["coverage"]["Alpha"]["source"], "plan_only")
