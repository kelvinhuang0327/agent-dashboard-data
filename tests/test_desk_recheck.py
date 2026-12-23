"""Isolated private feeds. The evidence and all associated files are synthetic."""
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest import TestCase

from adapters.codex import from_report
from tools.desk_acceptance import INDEX, REPORT
from tools.desk_handoffs import CONFIG, private_sources
from tools.desk_snapshot import digest
from tools.task_events import PROVIDERS


def put(file, text):
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")
    file.chmod(0o600)
    os.utime(file, ns=(1_766_000_000_000_000_000, 1_766_000_000_000_000_000))
    return hashlib.sha256(file.read_bytes()).hexdigest()


class Reconciliation(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = self.base = Path(tmp.name).resolve()
        self.events = {"sources": {p: {"offline": False, "ttl_seconds": 600} for p in PROVIDERS}, "tasks": {}}
        put(base / CONFIG, json.dumps(dict(workspace=str(base), repos=["Alpha", "Beta"])))
        scratch = base / "Alpha/.task-data/_scratch"
        self.round = scratch / "next-round-20261217"
        put(self.round / "README.md", "[A1](a1.txt)")
        prompt = put(self.round / "a1.txt", "msa_start a1-demo --goal test\n")
        owner = put(scratch / "run-guard-20261217/a1-demo/owner.json",
                    json.dumps(dict(code="a1-demo", created_at="2026-12-17T08:00:00+08:00")))
        proof = put(base / "fact.md", "Reported, awaiting review")
        self.entry: dict[str, Any] = dict(repo="Alpha", code="a1-demo", state="REPORTED", bind=[prompt, owner],
                          proofs=[dict(file="fact.md", pin=proof)], checked_at="2026-12-17T10:30:00+08:00",
                          note="原件已核對", pulls=[dict(repo="Alpha", number=7, result="merged", sha="a"*40)])
        line = "（6）A／B：核對範例。 （7）C：其他。"
        put(base / "plan.md", line + "\n")
        self.plan = dict(number=6, repos=["Alpha", "Beta"], label="A／B",
                         proof=dict(file="plan.md", line=1, pin=hashlib.sha256(line.encode()).hexdigest()))
        self.index = dict(format=1, reviews=[self.entry], plans=[self.plan], list_id="alpha", list_name="跨專案")
        self.source = base / "repo-reconciliation.json"

    def feed(self):
        put(self.source, json.dumps(self.index))
        result = private_sources(self.base, self.events)
        assert result is not None
        return result

    def row(self):
        return next(r for r in self.feed()["rows"] if r["code"] == "a1-demo")

    def judge(self, **changes):
        self.entry["pulls"] = []
        self.entry["checked_at"] = "2020-12-17T10:30:00+08:00"
        owner = self.round.parent / "run-guard-20261217/a1-demo/owner.json"
        self.entry["bind"][1] = put(owner, json.dumps(dict(
            code="a1-demo", created_at="2020-12-17T08:00:00+08:00")))
        row = self.row()
        evidence = dict(ordinal=1, repo="Alpha", code="a1-demo", registered=row["registered"],
                        checked_at="2020-12-17T11:00:00+08:00", reviewer="Independent reviewer",
                        role="independent", verdict="VERIFIED", checks={"比較原始輸出": True},
                        record_sha=digest(self.entry), candidate=digest(self.entry["proofs"]),
                        inputs={"private/path": "1"*64}, summary="核對完成", next="", not_run="未發布")
        evidence.update(changes)
        pin = put(self.base / REPORT, json.dumps({"1": evidence}))
        put(self.base / INDEX, json.dumps(dict(format=1, sha256=pin)))

    def test_pinned_review_is_local_idempotent_and_revocable(self):
        self.judge()
        row = self.row()
        self.assertEqual(row["state"], "accepted")
        self.assertEqual(row, self.row())
        self.assertNotIn("private/path", str(row))
        self.assertIn("未發布", row["not_run"])
        self.entry["note"] = "另一交付"
        self.assertEqual(self.row()["state"], "reported")
        self.entry["note"] = "原件已核對"
        put(self.base / "fact.md", "edited")
        self.assertEqual(self.row()["state"], "registered")

    def test_no_evidence_or_conflicting_outcomes(self):
        for change in (dict(role="worker"), dict(checks={}), dict(inputs={}), dict(code="other"),
                       dict(candidate="0"*64), dict(checks={"檢查": False}), dict(registered=""),
                       dict(checked_at="2099-01-01T00:00:00Z"), dict(checked_at="2020-01-01T00:00:00Z")):
            self.judge(**change)
            self.assertEqual(self.row()["state"], "reported")
        for verdict, state in (("REFUTED", "refuted"), ("BLOCKED_UNVERIFIABLE", "unverified")):
            self.judge(verdict=verdict, checks={"檢查": False}, next="補版本證明")
            self.assertEqual((self.row()["state"], self.row()["next"]), (state, "補版本證明"))

    def test_changed_or_duplicate_report_fails_closed(self):
        self.judge()
        (self.base / REPORT).chmod(0o644)
        self.assertEqual(self.row()["state"], "reported")
        self.judge()
        put(self.base / REPORT, "{}")
        self.assertEqual(self.row()["state"], "reported")
        self.judge()
        self.index["reviews"] = [self.entry, dict(self.entry)]
        self.assertEqual(self.row()["state"], "registered")

    def test_next_attempt_never_inherits_old_result(self):
        self.judge()
        self.assertEqual(self.row()["state"], "accepted")
        event = from_report("STATUS: PASS", task_id="a1-demo", attempt=2, repo="Alpha",
                            source_ref="report:alpha-2", observed_at="2026-12-17T12:00:00+08:00",
                            published_at="2026-12-17T12:01:00+08:00", summary="重新交付")
        put(self.base / "Alpha/handoff.json", json.dumps(event))
        row = self.row()
        self.assertEqual((row["state"], row["attempt"]), ("reported", 2))
        self.assertNotIn("acceptance", row)
        self.assertNotIn(REPORT, [r["file"] for r in row["refs"]])

    def test_pr_receipt_is_for_exact_head_and_repo(self):
        self.judge()
        pin = put(self.base / "pr-7.json", json.dumps(
            dict(repo="Alpha", number=7, head_sha="b"*40, merge_commit_sha="a"*40)))
        self.entry.update(proofs=[dict(file="pr-7.json", pin=pin)],
                          pulls=[dict(repo="Alpha", number=7, sha="a"*40, result="merged")])
        obj = json.loads((self.base / REPORT).read_text())
        obj["1"].update(record_sha=digest(self.entry), delivery_repo="Alpha", pr=7,
                        tree="c"*40, merge="a"*40)
        for candidate, state in (("b"*40, "accepted"), ("a"*40, "reported")):
            obj["1"]["candidate"] = candidate
            pin = put(self.base / REPORT, json.dumps(obj))
            put(self.base / INDEX, json.dumps(dict(format=1, sha256=pin)))
            self.assertEqual(self.row()["state"], state)

    def test_single_plan_multiple_filters(self):
        result = self.feed()
        self.assertFalse(result["warnings"])
        self.assertEqual(len(result["rows"]), 2)
        row = next(r for r in result["rows"] if r.get("members"))
        self.assertEqual(row["members"], ["Alpha", "Beta"])
        self.assertEqual((row["state"], row["title"]), ("unknown", "核對範例。"))
        self.assertEqual(digest(result), digest(self.feed()))
        put(self.base / "plan.md", "（6）A／B：換了範圍。")
        self.assertEqual(len(self.feed()["rows"]), 1)

    def test_incoming_member_report_replaces_plan_once(self):
        event = from_report("STATUS: PASS", task_id="alpha-6", attempt=1, repo="Beta",
                            source_ref="report:beta-1", observed_at="2026-12-17T10:00:00+08:00",
                            published_at="2026-12-17T10:01:00+08:00", summary="完成自測")
        put(self.base / "Beta/handoff.json", json.dumps(event))
        rows = [r for r in self.feed()["rows"] if r["code"] == "alpha-6"]
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["state"], rows[0]["members"]), ("reported", ["Alpha", "Beta"]))

    def test_new_report_is_preferred_and_merge_never_grants_acceptance(self):
        self.assertEqual(self.row()["state"], "reported")
        self.assertIn("已合併", self.row()["changes"][0])
        self.entry["state"] = "ACCEPTED"
        self.assertEqual(self.row()["state"], "registered")
        self.entry["state"] = "REPORTED"
        put(self.round.parent / "a1-demo-20261217/result.json",
            json.dumps(dict(status="BLOCKED", blocker="缺測試資料", next_step="取得輸入")))
        self.assertEqual(self.row()["state"], "blocked")

    def test_changed_scope_or_proof_cannot_keep_the_review(self):
        put(self.base / "fact.md", "different")
        self.assertEqual(self.row()["state"], "registered")
        self.assertTrue(self.feed()["warnings"])
        put(self.base / "fact.md", "Reported, awaiting review")
        put(self.round / "a1.txt", "msa_start a1-demo --goal other")
        self.assertEqual(self.row()["state"], "registered")

    def test_rejects_path_escape_and_insecure_index(self):
        self.entry["proofs"][0]["file"] = "../fact.md"
        self.assertEqual(self.row()["state"], "registered")
        self.source.chmod(0o644)
        result = private_sources(self.base, self.events)
        assert result is not None
        self.assertTrue(result["warnings"])
        self.assertEqual(len(result["rows"]), 1)

    def watch(self, end="", label="a1-demo", tail="ticket cells=7/11"):
        self.entry.update(watchdog="sample")
        put(self.base / "sample/progress-rebuild.log", "ticket cells=7/11\n")
        data = "2026-12-17 08:10:00 +0800 WATCHDOG_START pid=1\n"
        for time, task in [("08:11", "start"), ("08:21", tail), ("08:31", tail)]:
            data += f"2026-12-17 {time}:00 +0800 CHECK lease_rc=0 df_available_gib=7 log_last={task}\n"
            data += f"LEASE CHECK {label} USED_BYTES=10\n"
        put(self.base / "sample/watchdog.log", data + ("2026-12-17 08:32:00 +0800 " + end if end else ""))
        return self.row()

    def test_progress_observed_not_a_lease_or_mtime(self):
        row = self.watch()
        self.assertEqual(row["state"], "running")
        self.assertEqual(row["until"], "2026-12-17T08:41:00+08:00")
        self.assertIn("7 / 11", row["metric"])
        self.assertEqual(self.watch()["until"], row["until"])
        self.assertEqual(self.watch(label="other")["state"], "registered")
        self.assertEqual(self.watch(tail="start")["state"], "registered")

    def test_stop_and_exit_are_not_acceptance(self):
        for status, state in [("STOPPED reason=low", "blocked"), ("DONE exit_code=0", "reported"),
                              ("DONE exit_code=unknown", "conflict"), ("DONE exit_code=2", "failed")]:
            self.assertEqual(self.watch(status)["state"], state)
