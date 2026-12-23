"""Isolated fixtures only. No remote conversation, authentication prompt or account."""
import json
from pathlib import Path
import shutil
import tempfile
from unittest import TestCase

from tools.desk_queue import Desk, Rejected, empty, prompt, transaction
from tools.desk_snapshot import ROOT, check_copy, digest, html, package, sections, shared_evidence
from tools.validate import load_data

THREAD = "synthetic-fixed-thread"
OTHER = "synthetic-other-thread"
SECRET = "private-reply-marker"


def pending(snap):
    return [d for d in snap["snapshot"]["decisions"] if d["status"] == "pending"]


def send(row, provider="claude", channel="manager", **extra):
    return dict(op="queue", provider=provider, channel=channel, decision=row["id"], version=row["version"], **extra)


class DeskCase(TestCase):
    def setUp(self):
        self.packet = package()
        self.data = self.packet["snapshot"]
        self.state = empty()
        self.now = self.data["updated_at"]
        self.desk = Desk(self.state, self.packet, self.now)
        self.a = pending(self.packet)[0]
        self.b = next(r for r in pending(self.packet) if r["repo"] and r["repo"] != self.a["repo"])
        self.choice = self.a["options"][0]["id"]
        self.desk.pair("claude", THREAD)

    def test_cross_repo_one_manager_not_a_provider_per_repo(self):
        left = self.desk.queue(send(self.a))
        right = self.desk.queue(send(self.b))
        self.assertEqual(self.state["routes"], {"claude": THREAD})
        records = self.desk.relay("claude", THREAD, "pull")
        if not isinstance(records, list):
            self.fail("expected an inbox list")
        self.assertEqual([x["request"] for x in records], [left["id"], right["id"]])
        self.assertEqual(records, self.desk.relay("claude", THREAD, "pull"))
        self.assertEqual(left["phase"], "queued")
        with self.assertRaises(Rejected):
            self.desk.pair("claude", OTHER)
        with self.assertRaises(Rejected):
            self.desk.queue(send(self.a, "codex", "mac"))

    def test_each_manager_has_one_destination_and_wrong_routes_fail(self):
        for name in ("codex", "gemini"):
            with self.assertRaises(Rejected):
                self.desk.action(send(self.a, name))
            self.desk.pair(name, OTHER)
        j = self.desk.queue(send(self.a))
        for provider, thread in [("codex", OTHER), ("claude", OTHER), ("muse", THREAD)]:
            with self.assertRaises(Rejected):
                self.desk.relay(provider, thread, "ack", j["id"])
        with self.assertRaises(Rejected):
            self.desk.relay("claude", THREAD, "reply", j["id"], self.choice, SECRET)
        self.assertEqual(j["phase"], "queued")

    def test_ack_default_automatic_replay_and_no_writeback(self):
        before = digest(self.packet)
        j = self.desk.queue(send(self.a))
        args = ("claude", THREAD)
        self.desk.relay(*args, "ack", j["id"])
        self.assertEqual(j["phase"], "received")
        for _ in range(2):
            self.desk.relay(*args, "reply", j["id"], self.choice, SECRET)
        self.assertEqual(len(self.state["jobs"]), 1)
        self.assertEqual((j["phase"], j["result"]), ("automatic", self.choice))
        self.assertEqual(self.desk.relay(*args, "pull"), [])
        self.assertEqual(digest(self.packet), before)
        with self.assertRaises(Rejected):
            self.desk.relay(*args, "reply", j["id"], self.choice, "different")

    def test_paste_cannot_impersonate_a_manager(self):
        j = self.desk.queue(send(self.a))
        with self.assertRaises(Rejected):
            self.desk.action(dict(op="paste", request=j["id"], choice=self.choice, reason=SECRET))
        self.desk.action(dict(op="close", request=j["id"]))
        with self.assertRaises(Rejected):
            self.desk.relay("claude", THREAD, "ack", j["id"])

    def test_manual_mac_prompt_validation_and_once(self):
        j = self.desk.queue(send(self.a, "gemini", "mac", manual=True))
        for text in (j["id"], self.a["version"], self.a["question"], self.choice, "gemini", "簡短理由"):
            self.assertIn(text, prompt(j))
        for choice, reason in [(self.choice, ""), (self.choice, " "), ("not-an-option", SECRET)]:
            with self.assertRaises(Rejected):
                self.desk.answer(j, choice, reason)
        self.desk.action(dict(op="paste", request=j["id"], choice=self.choice, reason=SECRET))
        self.assertEqual(j["phase"], "waiting")
        self.assertNotIn("result", j)
        self.desk.action(dict(op="agree", request=j["id"]))
        self.assertEqual((j["phase"], j["result"]), ("owner", self.choice))
        with self.assertRaises(Rejected):
            self.desk.action(dict(op="agree", request=j["id"]))

    def test_indeterminate_never_adopted(self):
        j = self.desk.queue(send(self.a, channel="mac"))
        self.desk.answer(j, "無法判定", "缺件")
        self.assertEqual(j["phase"], "missing")
        self.assertNotIn("result", j)

    def test_expired_answer_waits_for_fresh_unchanged_snapshot(self):
        now = self.data["stale_at"]
        d = Desk(self.state, self.packet, now)
        j = d.queue(send(self.a, channel="mac"))
        d.answer(j, self.choice, SECRET)
        self.assertEqual(j["phase"], "held")
        with self.assertRaises(Rejected):
            d.action(dict(op="agree", request=j["id"]))
        self.data.update(updated_at=now, stale_at="2099-12-31T16:00:00+00:00")
        self.packet["sha256"] = digest(self.data)
        Desk(self.state, self.packet, now)
        self.assertEqual(j["phase"], "automatic")

    def test_new_scope_only_reopens_changed_part_and_rejects_late_return(self):
        j = self.desk.queue(send(self.a, channel="mac"))
        self.desk.answer(j, self.choice, SECRET)
        row = {**self.a, "parts": {**self.a["parts"], "evidence": digest("change")}}
        row["version"] = digest(row["parts"])
        self.data["decisions"][self.data["decisions"].index(self.a)] = row
        desk = Desk(self.state, self.packet, self.now)
        self.assertEqual(j["phase"], "superseded")
        with self.assertRaises(Rejected):
            desk.get(j["id"])
        with self.assertRaises(Rejected):
            desk.queue(send(self.a))
        self.assertEqual(desk.queue(send(row))["changed"], ["evidence"])

    def test_refresh_retry_and_spacing_are_not_substantive(self):
        rows = {r["id"]: r for r in load_data(ROOT / "data/dashboard.json")["decisions"]}
        row = rows[self.a["id"]]
        previous = sections(row, rows)
        row.update(attempt=3, updated_at="later", question="  " + row["question"] + " ")
        self.assertEqual(previous, sections(row, rows))
        row["options"][0]["label"] += " changed"
        self.assertNotEqual(previous["options"], sections(row, rows)["options"])

    def test_one_link_per_task_and_multiple_tasks_per_decision(self):
        t1, t2 = list(self.data["reports"]["tasks"])[:2]
        for task in (t1, t2):
            self.desk.link(task, self.a["id"])
        self.assertEqual(len(self.desk.view()["snapshot"]["links"]), 2)
        with self.assertRaises(Rejected):
            self.desk.link(t1, self.b["id"])
        with self.assertRaises(Rejected):
            self.desk.link("not-a-task", self.a["id"])

    def test_projection_never_includes_private_details_or_controls(self):
        j = self.desk.queue(send(self.a))
        self.desk.relay("claude", THREAD, "ack", j["id"])
        self.desk.relay("claude", THREAD, "reply", j["id"], self.choice, SECRET)
        public = self.desk.view()
        private = self.desk.view(private=True)
        self.assertEqual(public["sha256"], private["sha256"])
        self.assertIn(SECRET, json.dumps(private))
        for marker in (SECRET, THREAD, "messageHandlers", j["id"], "本人同意此選項", "route_pin"):
            self.assertNotIn(marker, html(public))
        self.assertEqual(public["snapshot"]["local_reviews"][0]["result"], self.choice)
        self.assertNotIn("private", public)

    def test_only_verified_public_evidence_links_leave_the_ledger(self):
        url = "https://github.com/kelvinhuang0327/agent-dashboard-data/commit/" + "a" * 40
        self.assertEqual(shared_evidence(url), url)
        for ref in [url.replace("agent-dashboard-data", "not-verified"), "https://example.invalid/private"]:
            self.assertNotIn("://", shared_evidence("see " + ref))

    def test_all_providers_have_the_same_pairing_and_auto_review_flow(self):
        for name in ("claude", "codex", "gemini"):
            d = Desk(empty(), self.packet, self.now)
            d.pair(name, THREAD)
            d.action(send(self.a, name))
            j = d.jobs[0]
            d.relay(name, THREAD, "ack", j["id"])
            d.relay(name, THREAD, "reply", j["id"], self.choice, SECRET)
            self.assertEqual(j["phase"], "automatic")
            self.assertEqual(d.view()["snapshot"]["local_reviews"][0]["provider"], name)

    def test_disk_round_trip_fresh_file_pin_and_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "local"
            with transaction(folder, when=self.now) as desk:
                desk.pair("claude", THREAD)
                key = desk.queue(send(self.a))["id"]
            with transaction(folder, when=self.now) as desk:
                desk.relay("claude", THREAD, "ack", key)
                desk.relay("claude", THREAD, "reply", key, self.choice, SECRET)
                pin = desk.view()["sha256"]
            file = folder / "shared/snapshot.json"
            verified = check_copy(file, pin)
            self.assertIn("automatic", file.read_text())
            self.assertNotIn(SECRET, file.read_text())
            self.assertEqual((folder / "shared/index.html").read_text(), html(verified))
            self.assertEqual((folder / "reviews.json").stat().st_mode & 0o077, 0)
            original = file.read_bytes()
            with self.assertRaises(Rejected):
                with transaction(folder, when=self.now) as desk:
                    desk.relay("claude", OTHER, "ack", key)
            self.assertEqual(original, file.read_bytes())
            file.write_bytes(original.replace(b"automatic", b"owner"))
            with self.assertRaises(ValueError):
                check_copy(file, pin)

    def test_inventory_is_explicit_and_never_derived_from_totals(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(ROOT / "data", root / "data")
            p = root / "data/progress-evidence.json"
            raw = load_data(p)
            metric = raw["metrics"][0]
            member = {"id": "sample", "repo": "Demo", "state": "not_started", "evidence": "synthetic"}
            metric["inventory"] = {"members": [member], "metric_id": metric["id"], "as_of": metric["as_of"],
                                   "source": "synthetic", "complete": False}
            p.write_text(json.dumps(raw))
            snap = package(root)["snapshot"]
            self.assertEqual([len(x["members"]) for x in snap["ledgers"]], [1, 0])
            self.assertEqual(snap["ledgers"][0]["members"][0]["state"], "not_started")
            link = {"task_id": metric["id"] + ":sample", "decision_id": self.a["id"]}
            (root / "data/task-links.json").write_text(json.dumps([link, link]))
            with self.assertRaises(ValueError):
                package(root)
