"""Offline fixtures. No real workspace, platform, account or machine state."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from adapters.codex import from_report
from tools.desk_handoffs import CONFIG, collect, private_pr_rows, private_sources
from tools.desk_snapshot import digest, html, package
from tools.task_events import PROVIDERS


def put(file, data):
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(data if isinstance(data, str) else json.dumps(data))
    return file


def report(attempt, state="PASS", *, blocker=None, next_step=None):
    return from_report("STATUS: " + state, task_id="a1-work", attempt=attempt,
                       repo="Alpha", source_ref="report:alpha-" + str(attempt),
                       observed_at="2026-12-17T10:00:00+08:00", published_at="2026-12-17T10:01:00+08:00",
                       summary="單項測試完成", blocker=blocker, next_step=next_step,
                       revision="a" * 40)


class RepoFeeds(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.scratch = self.base / "Alpha/.task-data/_scratch"
        self.folder = self.scratch / "next-round-20261216"
        self.cfg = {"workspace": str(self.base), "repos": ["Alpha", "Beta"]}
        self.events = {"sources": {p: {"offline": False, "ttl_seconds": 600} for p in PROVIDERS}, "tasks": {}}
        self.header = "| 代號 | 任務 | 狀態 | 原因 | 下一步 |\n|---|---|---|---|---|\n"

    def test_report_error_log_shows_count_and_latest_time_only(self):
        log = self.base / "report-errors.log"
        log.write_text(
            "2026-12-26T10:11:12+00:00 slot=codex field=SUMMARY: first-private-detail\n"
            "2026-12-26T11:02:03+00:00 slot=gemini field=REPO: second-private-detail\n",
            encoding="utf-8",
        )
        log.chmod(0o600)
        feed = collect({"workspace": str(self.base), "repos": []}, self.events, private_dir=self.base)
        warning = next(value for value in feed["warnings"] if value.startswith("自動回報失敗"))
        self.assertIn("2 筆", warning)
        self.assertIn("2026-12-26T11:02:03+00:00", warning)
        self.assertNotIn("slot=", warning)
        self.assertNotIn("private-detail", warning)

    def test_auto_report_exports_outside_repo_list_are_counted(self):
        exports = self.base / "codex-exports"
        exports.mkdir(mode=0o700)
        for number in (1, 2):
            (exports / f"report-{number}.json").write_text(
                json.dumps({"repo": "HiddenRepo"}), encoding="utf-8"
            )
        feed = collect({"workspace": str(self.base), "repos": ["Alpha"], "inbox": True,
                        "auto_reports": True}, self.events, private_dir=self.base)
        self.assertIn("2 筆回報未顯示：HiddenRepo 不在 repo 清單", feed["warnings"])

    def rows(self):
        return collect(self.cfg, self.events)["rows"]

    def prompt(self, code, name):
        file = put(self.folder / name, f"msa_start {code} --goal fix-this --check-only\n")
        readme = self.folder / "README.md"
        with readme.open("a") as stream:
            stream.write(f"表列 [{code}]({name})\n")
        return hashlib.sha256(file.read_bytes()).hexdigest()

    def claim(self, code, parent=None, hour=10, goal="fix-this"):
        put(self.scratch / "run-guard-20261217" / code / "owner.json",
            dict(code=code, created_at=f"2026-12-17T{hour}:00:00+08:00",
                 continued_from=parent, goal_normalized=goal))

    def test_preflight_and_claim_are_not_execution(self):
        self.prompt("a1-work", "one.txt")
        self.assertEqual(self.rows()[0]["state"], "unknown")
        self.claim("a1-work")
        self.assertEqual(self.rows()[0]["state"], "registered")
        f = self.scratch / "a1-work-20261217/result.json"
        put(f, dict(status="IN_PROGRESS"))
        self.assertEqual(self.rows()[0]["state"], "last")
        put(f, dict(status="BLOCKED", blocker="等待測試機", next_step="取得測試機"))
        row = self.rows()[0]
        self.assertEqual((row["state"], row["blocker"], row["next"]), ("blocked", "等待測試機", "取得測試機"))
        put(f, dict(status="PASS"))
        self.assertEqual(self.rows()[0]["state"], "reported")

    def test_decision_report_requires_task_identity_and_explicit_status(self):
        self.prompt("w4q-cohort-provenance", "w4q.txt")
        self.claim("w4q-cohort-provenance")
        file = self.scratch / "w4q-cohort-provenance-20261218/decision.md"
        put(file, "# Other task\nGenerated: 2026-12-18T22:01:21+08:00\nSTATUS: COMPLETED_WITH_LIMITATIONS.\n")
        self.assertEqual(self.rows()[0]["state"], "registered")
        put(file, "# W4Q metadata-only decision\nGenerated: 2026-12-18T22:01:21+08:00\nNo status reported.\n")
        self.assertEqual(self.rows()[0]["state"], "registered")
        put(file, "# W4Q metadata-only decision\nGenerated: 2026-12-18T22:01:21+08:00\n"
                  "STATUS: COMPLETED_WITH_LIMITATIONS.\nNOT RUN: formal import\n")
        row = self.rows()[0]
        self.assertEqual(row["state"], "reported")
        self.assertIsNone(row["observed"])
        self.assertEqual(row["not_run"], ["formal import"])

    def test_report_metadata_follows_the_selected_observation(self):
        self.prompt("a1-work", "one.txt")
        f = self.scratch / "a1-work-20261217/result.json"
        version = "a" * 40
        put(f, dict(task_code="a1-work", attempt=1, revision=version, status="PASS",
                    observed_at="2026-12-17T10:00:00+08:00", source_provider="codex",
                    actor="worker-1", model="model-v1", model_verified=True,
                    model_ref="sha256:" + "b" * 64))
        row = self.rows()[0]
        self.assertEqual((row["provider"], row["actor"], row["model"]), ("codex", "worker-1", None))
        put(self.scratch / "a1-work-20261217/progress.json", dict(
            task_code="a1-work", attempt=1, revision=version, status="BLOCKED",
            observed_at="2026-12-17T11:00:00+08:00",
            blocker="等待資料", next_step="取得資料", source_provider="claude", model="model-v2"))
        row = self.rows()[0]
        self.assertEqual((row["state"], row["provider"]), ("blocked", "claude"))
        self.assertIsNone(row.get("actor"))
        self.assertIsNone(row.get("model"))
        put(f, dict(task_code="different", status="PASS", source_provider="codex"))
        self.assertEqual(self.rows()[0]["state"], "conflict")

    def test_ledger_table_reads_explicit_fields_and_rejects_unsafe_metadata(self):
        version = "a" * 40
        put(self.folder / "README.md", "| task_id | title | status | attempt | revision | observed_at | provider | actor | model | model_ref | model_verified |\n"
            "|---|---|---|---|---|---|---|---|---|---|---|\n"
            f"| a1-work | Test | PASS | 1 | {version} | 2026-12-17T10:00:00+08:00 | codex | worker-1 | model-v1 | sha256:{'b' * 64} | true |\n"
            f"| a2-work | Test | PASS | 1 | {version} | 2026-12-17T10:00:00+08:00 | unknown | user@example.com | model-v1 | | true |\n")
        rows = self.rows()
        self.assertEqual((rows[0]["provider"], rows[0]["actor"], rows[0]["model"]),
                         ("codex", "worker-1", None))
        self.assertTrue(all(rows[1].get(k) is None for k in ("provider", "actor", "model")))

    def _pr_feed(self, row):
        self._pr_config()
        file = self.base / "pr-rows.json"
        put(file, {"format": 1, "source": "GitHub PR", "repos": [], "rows": [row]})
        file.chmod(0o600)
        return file

    def _pr_config(self):
        config = self.base / "repo-sources.json"
        put(config, {"workspace": str(self.base), "repos": ["Alpha", "Beta"]})
        config.chmod(0o600)

    @staticmethod
    def _pr_row(repo="Alpha", code="pr-9", state="reported"):
        return {"repo": repo, "code": code, "title": "Synthetic pull request", "state": state,
                "kind": "pr", "origin_kind": "github_pr", "source": "GitHub PR",
                "head_commit": "a" * 40, "updated_at": "2026-12-22T10:11:12Z",
                "observed": "2026-12-22T10:11:12Z", "merged_at": None,
                "provider": None, "platform": None,
                "executor": None, "model": None, "acceptance_eligible": False}

    def test_pr_rows_are_read_offline_and_missing_file_keeps_old_feed(self):
        self._pr_config()
        self.assertFalse(private_sources(self.base, self.events)["rows"])
        self._pr_feed(self._pr_row())
        result = private_sources(self.base, self.events)
        self.assertEqual([(row["repo"], row["code"], row["kind"]) for row in result["rows"]],
                         [("Alpha", "pr-9", "pr")])

    def test_old_pr_format_still_loads_and_merged_rows_are_not_reported_or_accepted(self):
        merged = self._pr_row(state="reported")
        merged["merged_at"] = "2026-12-26T09:00:00Z"
        self._pr_feed(merged)

        row = private_sources(self.base, self.events)["rows"][0]

        self.assertEqual((row["pr_state"], row["state"], row["acceptance_eligible"]),
                         ("merged", "unknown", False))
        self.assertFalse(row["owner_action_required"])

    def test_new_pr_live_fields_and_repository_read_time_are_kept_private(self):
        self._pr_config()
        row = self._pr_row(state="reported")
        row.update(pr_state="open", checks="none", mergeable="yes", owner_action_required=True)
        file = self.base / "pr-rows.json"
        put(file, {"format": 1, "source": "GitHub PR",
                   "repos": [{"repo": "Alpha", "status": "ok", "count": 1,
                              "read_at": "2026-12-26T09:00:00Z"}], "rows": [row]})
        file.chmod(0o600)

        result = private_sources(self.base, self.events)
        loaded = result["rows"][0]

        self.assertEqual((loaded["checks"], loaded["mergeable"], loaded["repo_read_at"]),
                         ("none", "yes", "2026-12-26T09:00:00Z"))
        self.assertTrue(loaded["owner_action_required"])

    def test_private_pr_rows_reads_six_thousand_rows_above_the_general_limit(self):
        self._pr_config()
        rows = []
        for number in range(1, 6001):
            row = self._pr_row(code=f"pr-{number}")
            row["title"] = "Synthetic pull request " + ("x" * 450) + str(number)
            rows.append(row)
        file = put(self.base / "pr-rows.json", {
            "format": 1, "source": "GitHub PR", "repos": [], "rows": rows,
        })
        file.chmod(0o600)

        self.assertGreater(file.stat().st_size, 2_000_000)
        loaded = private_pr_rows(self.base, {"Alpha"})

        self.assertEqual(len(loaded), 6000)
        self.assertEqual(loaded[0]["code"], "pr-1")
        self.assertEqual(loaded[-1]["code"], "pr-6000")

    def test_private_pr_rows_rejects_files_above_twenty_megabytes(self):
        self._pr_config()
        file = self.base / "pr-rows.json"
        file.write_bytes(b'{"format":1,"source":"GitHub PR","repos":[],"rows":[]}'
                         + b" " * 20_000_001)
        file.chmod(0o600)

        with self.assertRaises(ValueError):
            private_pr_rows(self.base, {"Alpha"})

    def test_private_pr_rows_rejects_a_symbolic_link(self):
        self._pr_config()
        target = put(self.base / "target-pr-rows.json", {
            "format": 1, "source": "GitHub PR", "repos": [], "rows": [],
        })
        target.chmod(0o600)
        (self.base / "pr-rows.json").symlink_to(target)

        with self.assertRaises(ValueError):
            private_pr_rows(self.base, {"Alpha"})

    def test_malformed_or_over_permissive_pr_file_is_skipped_with_warning(self):
        file = self._pr_feed(self._pr_row())
        file.write_text("not json")
        malformed = private_sources(self.base, self.events)
        self._pr_feed(self._pr_row()).chmod(0o644)
        permissive = private_sources(self.base, self.events)
        self.assertFalse(malformed["rows"])
        self.assertTrue(malformed["warnings"])
        self.assertFalse(permissive["rows"])
        self.assertTrue(permissive["warnings"])

    def test_existing_task_with_same_repo_and_code_is_preserved(self):
        existing = {"repo": "Alpha", "code": "pr-9", "title": "Existing task", "state": "blocked",
                    "kind": "task", "refs": [], "metadata_gaps": []}
        self._pr_config()
        self._pr_feed(self._pr_row(state="unknown"))
        def round_for(repo, *_args):
            return ([existing], [], {"file": "round/README.md"}) if repo == "Alpha" else None
        with patch("tools.desk_handoffs.round_list", side_effect=round_for):
            result = private_sources(self.base, self.events)
        self.assertEqual(result["rows"], [existing])

    def test_pr_projection_is_omitted_from_shareable_rows(self):
        from tools.desk_task_projection import project

        shared = project({"rows": [self._pr_row()], "repos": ["Alpha"], "warnings": []})
        self.assertEqual(shared["rows"], [])

    def test_markdown_labels_are_explicit_and_unambiguous(self):
        self.prompt("a1-work", "one.txt")
        file = self.scratch / "a1-work-20261217/summary.md"
        version = "a" * 40
        put(file, f"STATUS: PASS\nattempt: 1\nrevision: {version}\nsource_provider: gemini\nactor: reviewer-1\n"
                  f"model: model-v1\nmodel_ref: sha256:{'b' * 64}\nmodel_verified: true\n"
                  "observed_at: 2026-12-17T10:00:00+08:00\n")
        row = self.rows()[0]
        self.assertEqual((row["provider"], row["actor"], row["model"], row["observed"]),
                         ("gemini", "reviewer-1", None, "2026-12-17T10:00:00+08:00"))
        with file.open("a") as stream:
            stream.write("actor: reviewer-2\n")
        self.assertIsNone(self.rows()[0].get("actor"))

    def test_progress_update_time_and_implemented_status_are_not_acceptance(self):
        self.prompt("a1-work", "one.txt")
        self.claim("a1-work")
        folder = self.scratch / "a1-work-20261217"
        put(folder / "progress.json", dict(task_code="a1-work", status="BLOCKED", blocker="缺資料",
            next_step="取得資料", updated_at_utc="2026-12-17T04:15:00+00:00",
            stale_at="2026-12-17T12:00:00+00:00"))
        row = self.rows()[0]
        self.assertEqual((row["state"], row["observed"]), ("blocked", None))
        put(folder / "progress.json", dict(task_code="a1-work", attempt=1, revision="a" * 40,
            status="IN_PROGRESS",
            observed_at="2026-12-17T04:15:00+00:00", stale_at="2026-12-17T12:00:00+00:00",
            source_provider="codex"))
        row = self.rows()[0]
        self.assertEqual((row["state"], row["until"]), ("running", "2026-12-17T04:25:00+00:00"))
        put(folder / "verification.json", dict(task_code="a1-work", status="IMPLEMENTED_PUSHED_PR_OPEN_CI_PENDING",
            attempt=1, revision="a" * 40, observed_at_utc="2026-12-17T05:00:00+00:00"))
        row = self.rows()[0]
        self.assertEqual((row["state"], row["observed"]), ("reported", "2026-12-17T05:00:00+00:00"))

    def test_running_report_expiry_is_capped_by_source_ttl(self):
        put(self.folder / "README.md", "| task_id | title | status | attempt | revision | observed_at | stale_at | provider |\n"
            "|---|---|---|---|---|---|---|---|\n"
            f"| a1-work | Work | IN_PROGRESS | 1 | {'a' * 40} | 2026-12-17T10:00:00+08:00 | "
            "2026-12-17T12:00:00+08:00 | codex |\n")
        row = self.rows()[0]
        self.assertEqual(row["state"], "running")
        self.assertEqual(row["until"], "2026-12-17T10:10:00+08:00")

    def test_blocked_report_without_unlock_condition_is_incomplete(self):
        put(self.folder / "README.md", "| task_id | title | status | observed_at | blocker | next_step |\n"
            "|---|---|---|---|---|---|\n"
            "| a1-work | Work | BLOCKED | 2026-12-17T10:00:00+08:00 | 缺資料 | |\n")
        row = self.rows()[0]
        self.assertEqual(row["state"], "incomplete")
        self.assertIn("解除條件", row["note"])

    def test_same_observation_conflict_between_local_ledger_and_handoff(self):
        timestamp = "2026-12-17T10:00:00+08:00"
        put(self.folder / "README.md", "| task_id | title | status | observed_at |\n"
            "|---|---|---|---|\n| a1-work | Work | PASS | " + timestamp + " |\n")
        put(self.base / "Alpha/handoff.json", report(1, "BLOCKED", blocker="缺原表", next_step="補原表"))
        row = self.rows()[0]
        self.assertEqual(row["state"], "conflict")
        self.assertIn("同時刻", row["note"])
        self.assertTrue(any(g["field"] == "來源版本或狀態衝突" for g in row["metadata_gaps"]))

    def test_same_observation_blocker_cannot_replace_local_acceptance(self):
        timestamp = "2026-12-17T10:00:00+08:00"
        put(self.folder / "README.md", "| task_id | title | status | observed_at |\n"
            "|---|---|---|---|\n| a1-work | Work | PASS | " + timestamp + " |\n")
        put(self.base / "Alpha/handoff.json", report(1, "BLOCKED", blocker="缺原表", next_step="補原表"))

        def verified(folder, base, repos, tasks, warnings):
            tasks["Alpha", "a1-work"].update(state="accepted", attempt=1)

        with patch("tools.desk_handoffs.recheck", side_effect=verified):
            row = collect(self.cfg, self.events, private_dir=self.base)["rows"][0]
        self.assertEqual(row["state"], "conflict")
        self.assertEqual(row["note"], "兩份來源無法建立先後順序或同時刻狀態不一致，需核對。")

    def test_untimed_conflict_is_not_cleared_by_later_arrival(self):
        put(self.folder / "README.md", self.header + "| a1-work | Work | 已完成 | | |\n")
        put(self.base / "Alpha/handoff.json", report(1))

        def unresolved(folder, base, repos, tasks, warnings):
            tasks["Alpha", "a1-work"].update(state="conflict", observed=None,
                                             note="先前來源衝突")

        with patch("tools.desk_handoffs.recheck", side_effect=unresolved):
            row = collect(self.cfg, self.events, private_dir=self.base)["rows"][0]
        self.assertEqual(row["state"], "conflict")
        self.assertEqual(row["note"], "先前來源衝突")

    def test_same_observation_conflict_between_imported_events_is_visible(self):
        original = report(1, "PASS")
        incoming = report(1, "BLOCKED", blocker="缺原表", next_step="補原表")
        self.events["tasks"] = {"a1-work": [original]}
        put(self.base / "Alpha/handoff.json", incoming)
        row = self.rows()[0]
        self.assertEqual(row["state"], "conflict")
        self.assertIn("同一 attempt", row["note"])

    def test_imported_conflict_is_scoped_to_the_same_repo_and_latest_attempt(self):
        conflict = report(1, "BLOCKED", blocker="缺檔", next_step="取得檔案")
        self.events["tasks"] = {"a1-work": [report(2), report(1)]}
        f = put(self.base / "Alpha/handoff.json", conflict)
        row = self.rows()[0]
        self.assertEqual((row["state"], row["attempt"]), ("reported", 2))
        put(f, [report(1), conflict])
        self.events["tasks"] = {}
        self.assertEqual(self.rows()[0]["state"], "conflict")
        put(f, [])
        self.events["tasks"] = {"a1-work": [report(1)]}
        put(self.base / "Beta/handoff.json", dict(conflict, repo="Beta"))
        row = self.rows()[0]
        self.assertEqual((row["repo"], row["state"]), ("Alpha", "reported"))

    def test_prompt_versions_and_wrong_pin(self):
        self.prompt("a1-work", "old.txt")
        pin = self.prompt("a1-work", "new.txt")
        f = self.scratch / "a1-work-20261217/verification.json"
        put(f, dict(task_code="a1-work", prompt_sha256="a"*64, status="PASS"))
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["versions"], rows[0]["state"]), (2, "unknown"))
        put(f, dict(task_code="a1-work", prompt_sha256=pin, status="ACCEPTED"))
        self.assertEqual(self.rows()[0]["state"], "reported")
        put(f, dict(task_code="different", prompt_sha256=pin, status="PASS"))
        self.assertEqual(self.rows()[0]["state"], "conflict")

    def test_retry_chain_newest_only_and_other_goal_remains_separate(self):
        self.prompt("a1-work", "one.txt")
        self.prompt("a2-work", "two.txt")
        self.prompt("a3-work", "three.txt")
        self.claim("a1-work")
        self.claim("a2-work", "a1-work", 11)
        self.claim("a3-work", "a2-work", 12, "different")
        put(self.scratch / "a1-work-20261217/summary.md", "STATUS: PASS")
        rows = self.rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["state"], "registered")
        self.assertEqual(rows[0]["previous"][0]["state"], "reported")
        self.assertEqual(rows[0]["root"], "a1-work")

    def test_current_round_same_code_in_two_repos_and_correction(self):
        put(self.folder / "README.md", self.header + "| ancient | 舊 | 已完成 | | |\n")
        put(self.scratch / "next-round-2026-12-17/README.md", self.header +
            "| x1 | 新 | 未開工 | | |\n| x1 | 修正 | 撤回 | | |\n")
        put(self.base / "Beta/.task-data/_scratch/next-round-20261217/README.md",
            self.header + "| x1 | 乙 | 未開工 | | |\n")
        self.assertEqual([(r["repo"], r["code"], r["state"]) for r in self.rows()],
                         [("Alpha", "x1", "conflict"), ("Beta", "x1", "pending")])
        put(self.scratch / "next-round-20261218/README.md", "總數 58/88 和 15/28")
        self.assertEqual([r["repo"] for r in self.rows()], ["Beta"])

    def test_unreadable_sources_do_not_hide_other_repos(self):
        put(self.folder / "README.md", self.header + "| x1 | 來源 | 已驗收 | | |\n")
        put(self.base / "Beta/handoff.json", "{bad")
        result = collect(self.cfg, self.events)
        self.assertEqual(result["rows"][0]["state"], "reported")
        self.assertTrue(result["warnings"])

    def test_timestamp_beats_arrival_order_and_conflict_is_visible(self):
        version = "a" * 40
        header = "| ID | Status | attempt | revision | observed_at |\n|--|--|--|--|--|\n"
        first = f"| T | PASS | 1 | {version} | 2026-12-17T11:30:00+08:00 |\n"
        last = f"| T | RUNNING | 1 | {version} | 2026-12-17T02:15:00Z |\n"
        f = put(self.folder / "README.md", header + first + last)
        self.assertEqual(self.rows()[0]["state"], "reported")
        put(f, header + first + last.replace("02:15", "03:30"))
        self.assertEqual(self.rows()[0]["state"], "conflict")
        put(f, header + first)
        put(self.scratch / "T-20261217/result.json", dict(status="FAILED", observed_at="2026-12-17T02:00:00Z"))
        put(self.scratch / "T-20261217/progress.json", dict(status="BLOCKED", blocker="缺表",
            observed_at="2026-12-17T04:00:00Z", next_step="取得原表"))
        self.assertEqual(self.rows()[0]["state"], "blocked")

    def test_newer_attempt_is_not_overwritten_by_later_old_observation(self):
        version = "a" * 40
        header = "| task_id | status | attempt | revision | observed_at |\n|---|---|---|---|---|\n"
        newer = f"| a1-work | PASS | 2 | {version} | 2026-12-17T10:00:00+08:00 |\n"
        old = f"| a1-work | RUNNING | 1 | {version} | 2026-12-17T11:00:00+08:00 |\n"
        file = put(self.folder / "README.md", header + newer + old)
        self.assertEqual((self.rows()[0]["attempt"], self.rows()[0]["state"]), (2, "reported"))
        put(file, header + old + newer)
        self.assertEqual((self.rows()[0]["attempt"], self.rows()[0]["state"]), (2, "reported"))

    def test_real_markdown_shapes_and_example_exclusion(self):
        self.prompt("x1-read", "read.txt")
        with (self.folder / "README.md").open("a") as stream:
            stream.write("~~~md\n" + self.header + "| test | 範例 | 已驗收 | | |\n~~~\n")
        result = self.scratch / "x1-read-20261217"
        put(result / "acceptance-status.md", "~~~\nSTATUS: PASS\n~~~\nStatus: **BLOCKED on free space**.\n"
            "NEXT: 取得容量\nNOT RUN: CI\n")
        row = self.rows()[0]
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual((row["state"], row["next"], row["not_run"]), ("blocked", "取得容量", ["CI"]))
        self.assertEqual(row["refs"][-1]["line"], 4)
        put(result / "summary.md", "## STATUS\n\nCOMPLETED_WITH_LIMITS\n")
        self.assertEqual(self.rows()[0]["state"], "reported")

    def test_named_scope_only_no_inference_from_total_or_pr(self):
        for i in range(1, 5):
            self.prompt(f"t{i}-goal", f"t{i}.txt")
        with (self.folder / "README.md").open("a") as stream:
            stream.write("本輪：完成 2 份，T1（自測）、T2（補上報表）。T3 PR 已合併。\n"
                         "另一輪：完成 4 份，T4（未確認）。\n")
        self.assertEqual([r["state"] for r in self.rows()], ["reported", "reported", "unknown", "unknown"])

    def test_seven_numbering_plan_and_current_report_are_separate(self):
        self.cfg["seven"] = True
        f = self.base / "2026-12-17-seven-repo-handoff/Kelvin-seven-repo-handoff-20261217.md"
        raw = ("## 交接\n### FakeAlpha｜2/4\n- **本輪實作：** 已交測試結果。\n"
               "## 下一輪\n1. FakeAlpha 驗證新版本\n## 附註\n9. 不納入\n")
        put(f, raw)
        with patch.dict("tools.desk_handoffs.GROUPS", {"FakeAlpha": "FakeAlpha"}):
            before = self.rows()
        self.assertEqual([r["state"] for r in before], ["reported", "unknown"])
        self.assertEqual([r["kind"] for r in before], ["summary", "plan"])
        put(f, raw.replace("1. FakeAlpha", "4. FakeAlpha"))
        with patch.dict("tools.desk_handoffs.GROUPS", {"FakeAlpha": "FakeAlpha"}):
            after = self.rows()
        self.assertEqual(after[1]["code"], before[1]["code"])

    def test_new_task_report_can_replace_a_registration_but_not_predate_it(self):
        self.prompt("a1-work", "one.txt")
        put(self.base / "Alpha/handoff.json", report(1))
        self.assertEqual(self.rows()[0]["state"], "reported")
        self.claim("a1-work", hour=11)
        self.assertEqual(self.rows()[0]["state"], "registered")
        self.claim("a1-work", hour=10)
        self.assertEqual(self.rows()[0]["state"], "reported")

    def test_local_files_cannot_revert_to_a_lower_attempt_with_a_later_clock(self):
        self.prompt("a1-work", "one.txt")
        folder = self.scratch / "a1-work-20261217"
        old = dict(status="FAILED", attempt=1, revision="a"*40, observed_at="2026-12-17T11:00:00Z")
        new = dict(status="PASS", attempt=2, revision="b"*40, observed_at="2026-12-17T10:00:00Z")
        for left, right in ((old, new), (new, old)):
            put(folder / "result.json", left)
            put(folder / "progress.json", right)
            row = self.rows()[0]
            self.assertEqual((row["state"], row["attempt"], row["version"]), ("reported", 2, "b"*40))

    def test_reviewed_alias_requires_exact_delivery_and_cannot_authorize_acceptance(self):
        prompt = self.prompt("a1-work", "one.txt")
        folder = self.scratch / "a1-work-20261217"
        owner = put(self.scratch / "run-guard-20261217/a1-work/owner.json",
                    dict(code="a1-work", output_root_normalized=folder.name, created_at="2026-12-17T10:00:00Z"))
        file = folder / "verification.json"
        receipt = dict(task_code="A1", commit="a"*40, guard_exit=0, status="CI_PENDING",
                       acceptance={"focused_pytest_final": {"exit": 0, "passed": 2, "failed": 0}})
        put(file, receipt)
        def refresh():
            return collect(self.cfg, self.events, private_dir=self.base)["rows"][0]

        def bind():
            entry = dict(prompt=prompt, registration=hashlib.sha256(owner.read_bytes()).hexdigest(),
                         report=hashlib.sha256(file.read_bytes()).hexdigest(), file=folder.name+"/"+file.name,
                         revision="a"*40)
            put(self.base / "reviewed-task-bindings.json",
                {"format": 1, "repos": {"Alpha": {"a1-work": entry}}}).chmod(0o600)

        self.assertEqual(refresh()["state"], "conflict")
        bind()
        row = refresh()
        self.assertEqual((row["state"], row["version"], row.get("observed")), ("reported", "a"*40, None))
        self.assertNotIn("acceptance", row)
        put(file, dict(receipt, acceptance={}))
        self.assertEqual(refresh()["state"], "conflict")
        bind()
        self.assertEqual(refresh()["state"], "conflict")

    def test_dated_delivery_requires_reproducible_pinned_files(self):
        prompt = self.prompt("a1-work", "one.txt")
        folder = self.scratch / "a1-work-20261217"
        owner = put(self.scratch / "run-guard-20261217/a1-work/owner.json",
                    dict(code="a1-work", output_root_normalized=folder.name, created_at="2026-12-17T10:00:00Z"))
        index = put(folder / "cases.json", ["sample"])
        file = put(folder / "result.json", dict(task_id="A1_WORK_20261217", pinned_commit="b"*40,
                   task_lifecycle_state="COMPLETED", overall_status="COMPLETED_WITH_FINDINGS", cases=["sample"],
                   files={"cases": {"path": "cases.json", "sha256": hashlib.sha256(index.read_bytes()).hexdigest()}}))
        entry = dict(prompt=prompt, registration=hashlib.sha256(owner.read_bytes()).hexdigest(),
                     report=hashlib.sha256(file.read_bytes()).hexdigest(), file=folder.name+"/"+file.name,
                     revision="b"*40)
        put(self.base / "reviewed-task-bindings.json",
            {"format": 1, "repos": {"Alpha": {"a1-work": entry}}}).chmod(0o600)
        self.assertEqual(collect(self.cfg, self.events, private_dir=self.base)["rows"][0]["state"], "reported")
        put(index, ["different"])
        self.assertEqual(collect(self.cfg, self.events, private_dir=self.base)["rows"][0]["state"], "conflict")

    def test_event_replay_attempt_expiry_and_repo_binding(self):
        p = self.base / "Alpha/handoff.json"
        latest = report(2, "RUNNING")
        put(p, [latest, latest, report(1)])
        first = self.rows()
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0]["attempt"], 2)
        self.assertEqual(first[0]["until"], "2026-12-17T10:10:00+08:00")
        self.assertEqual(digest(first), digest(self.rows()))
        put(p, [])
        put(self.base / "Beta/handoff.json", latest)
        self.assertEqual(self.rows(), [])

    def test_verified_view_does_not_cover_new_work(self):
        reviewed = dict(report(2), state="ACCEPTED", verification={"result": "PASS"},
                        observed_at="2026-12-17T09:00:00+08:00", event_id="prior-review")
        self.events["tasks"] = {"a1-work": [reviewed]}
        f = put(self.base / "Alpha/handoff.json", report(1))
        self.assertEqual(self.rows()[0]["state"], "accepted")
        put(f, report(2))
        self.assertEqual(self.rows()[0]["state"], "reported")
        put(f, report(3, "RUNNING"))
        self.assertEqual(self.rows()[0]["state"], "running")

    def test_rejected_file_is_never_cited_as_trusted_origin(self):
        original = report(1)
        self.events["tasks"] = {"a1-work": [original]}
        put(self.base / "Alpha/handoff.json", dict(original, summary="衝突的內容"))
        result = collect(self.cfg, self.events)
        self.assertTrue(result["warnings"])
        self.assertEqual(result["rows"][0]["refs"][0]["file"], "本機回報清單")

    def test_private_configuration_and_symlink_boundary(self):
        file = put(self.base / CONFIG, self.cfg)
        file.chmod(0o644)
        self.assertTrue((private_sources(self.base, self.events) or {})["warnings"])
        file.chmod(0o600)
        outside = put(self.base / "outside", "msa_start unrelated --goal never")
        put(self.folder / "README.md", "[item](outside.txt)\n" + self.header +
            "| private-1 | https://example.invalid/secret | 已完成 | | |\n")
        (self.folder / "outside.txt").symlink_to(outside)
        packet = private_sources(self.base, self.events)
        if not packet:
            self.fail("missing local data")
        self.assertTrue(packet["warnings"])
        self.assertNotIn("unrelated", json.dumps(packet))
        self.assertNotIn("secret", json.dumps(packet))
        shared = html(package())
        for marker in ("private-1", str(self.base), "repo-sources.json", "panel.repoFilters=bar=>"):
            self.assertNotIn(marker, shared)
