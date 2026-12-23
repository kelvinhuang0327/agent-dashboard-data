import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from tools.desk_codex_history import capture, observe, refresh, validated


class CodexHistoryTests(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home = self.root / "codex"
        self.sessions = self.home / "sessions"
        self.sessions.mkdir(parents=True)
        self.folder = self.root / "preview"
        self.folder.mkdir(mode=0o700)
        self.thread = "00000000-0000-4000-8000-000000000000"
        self.file = self.sessions / "conversation.jsonl"
        with closing(sqlite3.connect(self.home / "state_5.sqlite")) as db:
            db.execute("CREATE TABLE threads (id TEXT, rollout_path TEXT, archived INTEGER)")
            db.execute("INSERT INTO threads VALUES (?, ?, 0)", (self.thread, str(self.file)))
            db.commit()
        self.config = {"format": 1, "threads": [{"id": self.thread, "label": "總管"}]}
        self.file.write_text("")

    def event(self, typ, stamp):
        with self.file.open("a") as f:
            f.write(json.dumps({"timestamp": stamp, "type": "event_msg",
                                "payload": {"type": typ, "turn_id": "turn"}}) + "\n")

    def test_start_and_completion_are_not_task_completion(self):
        self.event("task_started", "2026-12-18T13:00:00Z")
        with self.file.open("a") as f:
            f.write(json.dumps({"type": "response_item", "payload": {"secret": "private log"}}) + "\n")
        v = capture(self.config, self.home, "2026-12-18T13:15:00+00:00")
        self.assertEqual(v["body"]["rows"][0]["state"], "started")
        self.assertNotIn("private log", str(v))
        self.assertNotIn(self.thread, str(v))
        self.event("task_complete", "2026-12-18T13:20:00Z")
        later = capture(self.config, self.home, "2026-12-18T13:30:00+00:00")
        self.assertEqual(later["body"]["rows"][0]["state"], "completed")
        self.assertEqual(later["body"]["rows"][0]["event_at"], "2026-12-18T13:20:00Z")

    def test_unknown_when_truncated_or_source_not_available(self):
        self.event("task_started", "2026-12-18T13:00:00Z")
        with self.file.open("a") as f:
            f.write("x" * 300 + "\n")
        self.assertIsNone(observe(self.file, self.sessions, limit=100))
        self.file.write_text('{"type":"event_msg"')
        value = capture(self.config, self.home, "2026-12-18T13:15:00+00:00")
        self.assertEqual(value["body"]["rows"][0]["state"], "unknown")
        with self.assertRaises(ValueError):
            observe(self.root / "outside.jsonl", self.sessions)

    def test_manual_refresh_does_not_renew_event_time_and_detects_tampering(self):
        self.event("task_started", "2026-12-18T13:00:00Z")
        config = self.folder / "codex-conversations.json"
        config.write_text(json.dumps(self.config))
        config.chmod(0o600)
        first = refresh(self.folder, self.home)
        second = refresh(self.folder, self.home)
        self.assertEqual(first["rows"][0]["event_at"], second["rows"][0]["event_at"])
        saved = self.folder / "codex-conversation-status.json"
        self.assertEqual(validated(saved)["rows"], second["rows"])
        value = json.loads(saved.read_text())
        value["body"]["rows"][0]["state"] = "completed"
        saved.write_text(json.dumps(value))
        with self.assertRaises(ValueError):
            validated(saved)
