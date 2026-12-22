"""Synthetic directory trees. No access to real home directories or accounts."""
import json
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID

from tools.desk_managers import claude_match, discover
from tools.desk_queue import Desk, Rejected, empty
from tools.desk_snapshot import package, shared_files


def uid(n):
    return str(UUID(int=n))


class ManagerTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.root = self.home / "Library/Application Support/Claude/claude-code-sessions"
        self.one = self.record(1, 101)
        self.older = self.record(1, 102)
        self.two = self.record(2, 201)
        packet = package()
        self.desk = Desk(empty(), packet, packet["snapshot"]["updated_at"])
        self.subject = next(r for r in packet["snapshot"]["decisions"] if r["status"] == "pending")
        mock = patch("tools.desk_queue.claude_match", side_effect=lambda t: claude_match(t, self.home))
        mock.start()
        self.addCleanup(mock.stop)

    def record(self, group, key, **fields):
        folder = self.root / uid(group) / uid(10 + group)
        folder.mkdir(parents=True, exist_ok=True)
        thread = "local_" + uid(key)
        (folder / (thread + ".json")).write_text(json.dumps({
            "sessionId": thread, "cliSessionId": uid(1000 + key),
            "title": "總管", "isArchived": False, "preview": "hidden marker", **fields}))
        return thread

    def test_discover_groups_not_credentials(self):
        self.record(1, 301, title="專案總管")
        self.record(1, 302, isArchived=True)
        self.record(2, 303, cliSessionId="bad-id")
        index = discover(self.home)
        self.assertEqual(index["missing"], ["codex", "gemini"])
        rows = {r["thread"]: r for r in index["candidates"]["claude"]}
        self.assertEqual(set(rows), {self.one, self.two, self.older})
        self.assertEqual(rows[self.one]["group"], rows[self.older]["group"])
        self.assertNotEqual(rows[self.one]["group"], rows[self.two]["group"])
        self.assertNotIn("hidden marker", json.dumps(index))
        self.assertEqual(self.desk.routes, {})

    def test_only_current_codex_titles_and_top_level_desktop_threads(self):
        root = self.home / ".codex"
        (root / "sessions").mkdir(parents=True)
        (root / "session_index.jsonl").write_text("\n".join(
            json.dumps({"id": uid(n), "thread_name": title, "updated_at": "2026-12-17T05:00:00Z"})
            for n, title in [(3, "總管"), (4, "總管"), (4, "舊名"), (5, "總管")]))
        for n in [3, 4]:
            (root / "sessions" / ("rollout-" + uid(n) + ".jsonl")).touch()
        folder = self.home / ".gemini/antigravity"
        folder.mkdir(parents=True)
        db = sqlite3.connect(folder / "conversation_summaries.db")
        try:
            db.execute("CREATE TABLE conversation_summaries(conversation_id, title, last_modified_time, parent_conversation_id)")
            db.executemany("INSERT INTO conversation_summaries VALUES (?, '總管', '2026-12-17T01:00:00Z', ?)",
                           [(uid(6), None), (uid(7), uid(6))])
            db.commit()
        finally:
            db.close()
        rows = discover(self.home)["candidates"]
        self.assertEqual([r["thread"] for r in rows["codex"]], [uid(3)])
        self.assertEqual([r["thread"] for r in rows["gemini"]], [uid(6)])

    def test_edit_unpair_and_duplicate_groups(self):
        desk = self.desk
        desk.pair("claude1", self.one)
        with self.assertRaises(Rejected):
            desk.pair("claude2", self.older)
        desk.pair("claude2", self.two)
        with self.assertRaises(Rejected):
            desk.action({"op": "unpair", "provider": "claude2", "previous": self.one})
        desk.action({"op": "pair", "provider": "claude1", "previous": self.one, "thread": self.older})
        desk.action({"op": "unpair", "provider": "claude2", "previous": self.two})
        self.assertEqual(desk.routes, {"claude1": self.older})
        self.assertNotIn("claude2", desk.state["profiles"])

    def test_revalidate_on_save_and_dispatch(self):
        original = claude_match(self.one, self.home)
        self.record(1, 101, cliSessionId=uid(901))
        with self.assertRaises(Rejected):
            self.desk.pair("claude1", self.one, original)
        self.desk.pair("claude1", self.one)
        self.record(1, 101, isArchived=True)
        with self.assertRaises(Rejected):
            self.desk.queue(self.request())
        self.assertEqual(self.desk.jobs, [])

    def request(self):
        return {"provider": "claude1", "decision": self.subject["id"],
                "version": self.subject["version"], "channel": "manager"}

    def test_account_isolation_and_private_projection(self):
        desk = self.desk
        desk.pair("claude1", self.one)
        desk.pair("claude2", self.two)
        job = desk.queue(self.request())
        self.assertEqual(desk.relay("claude2", self.two, "pull"), [])
        with self.assertRaises(Rejected):
            desk.relay("claude2", self.two, "ack", job["id"])
        with self.assertRaises(Rejected):
            desk.unpair("claude1")
        with self.assertRaises(Rejected):
            desk.pair("claude1", self.older)
        desk.relay("claude1", self.one, "ack", job["id"])
        desk.relay("claude1", self.one, "reply", job["id"], self.subject["options"][0]["id"], "fixture")
        view = desk.view()
        self.assertEqual(view["snapshot"]["local_reviews"][0]["provider"], "claude")
        payload = "".join(shared_files(view).values())
        for private in (self.one, self.two, uid(1101), desk.state["profiles"]["claude1"]["group"],
                        "claude1", "claude2", "hidden marker"):
            self.assertNotIn(private, payload)

    def test_legacy_pairing_must_be_explicitly_released(self):
        self.desk.pair("claude", "legacy-id")
        with self.assertRaises(Rejected):
            self.desk.pair("claude1", self.one)
        self.desk.unpair("claude")
        self.desk.pair("claude1", self.one)
        with self.assertRaises(Rejected):
            self.desk.pair("claude", "legacy-id")
