"""No live desktop access. Only synthetic receipts in a temporary folder."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID

from tools.desk_dispatch import collect
from tools.desk_managers import open_antigravity
from tools.desk_native import ack_native, codex_anchor, reserve_native, resume_unsent
from tools.desk_queue import Rejected
from tools.desk_receipts import match_record
from tools.desk_snapshot import digest, html
from tools.desk_transport import question
from tools.desk_trial import initialize, session_for


class NativeTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.folder = self.base / "trial"
        self.routes = {"codex": str(UUID(int=1)), "gemini": str(UUID(int=2))}
        initialize(self.folder, self.routes, series=3)
        self.session = session_for(self.folder)
        self.file = self.base / ".codex/sessions" / ("rollout-" + self.routes["codex"] + ".jsonl")
        self.file.parent.mkdir(parents=True)
        self.pin = "1" * 32

    def receipt(self, request, role="assistant", phase="final_answer", choice="A"):
        text = json.dumps(dict(request=request, choice=choice, reason="private fixture"))
        payload = dict(type="message", role=role, phase=phase, content=[dict(type="output_text", text=text)])
        return json.dumps(dict(type="response_item", payload=payload)) + "\n"

    def test_previous_receipt_only_from_original_manager(self):
        self.file.write_text(self.receipt(self.pin, "user") + self.receipt(self.pin, phase="commentary"))
        self.assertFalse(codex_anchor(self.routes["codex"], self.base))
        with self.session() as d:
            key = d.jobs[0]["id"]
            self.assertIsNone(reserve_native(d, key, self.base))
            self.assertEqual(d.get(key)["delivery_error"], "anchor")
        self.file.write_text(self.receipt(self.pin))
        self.assertEqual(codex_anchor(self.routes["codex"], self.base), self.pin)
        self.assertFalse(codex_anchor(self.routes["gemini"], self.base))

    def test_native_send_requires_actual_reply(self):
        self.file.write_text(self.receipt(self.pin))
        with self.session() as d:
            j = d.jobs[0]
            key = j["id"]
            out = reserve_native(d, key, self.base)
            if out is None:
                self.fail("missing Codex envelope")
            self.assertEqual(out["anchor"], self.pin)
            self.assertEqual(digest(out["text"]), j["request_digest"])
            self.assertEqual(out["thread"], self.routes["codex"])
            with self.assertRaises(Rejected):
                reserve_native(d, key, self.base)
            ack_native(d, {key: "submitted"})
            ack_native(d, {key: "permission"})
            self.assertEqual(j["delivery"], "reserved")
            self.assertNotIn("answer", j)
            collect(d, self.base)
            self.assertNotIn("result", j)
            payload = dict(type="message", role="user", content=[dict(type="input_text", text=out["text"])])
            with self.file.open("a") as f:
                f.write(json.dumps(dict(type="response_item", payload=payload)) + "\n")
                f.write(self.receipt(key))
            collect(d, self.base)
            self.assertEqual(j["phase"], "automatic")
            self.assertEqual(j["result"], "A")
            shared = html(d.view())
            for private in [key, self.pin, out["thread"], "private fixture", "AXIsProcessTrusted"]:
                self.assertNotIn(private, shared)

    def test_draft_or_changed_target_stops_without_retry(self):
        with self.session() as d:
            j = d.jobs[1]
            reserve_native(d, j["id"], self.base)
            ack_native(d, {j["id"]: "draft"})
            self.assertEqual(j["delivery"], "blocked")
            self.assertNotIn("answer", j)
            with self.assertRaises(Rejected):
                reserve_native(d, j["id"], self.base)

    def test_ambiguous_send_late_answer_manual(self):
        with self.session() as d:
            j = d.jobs[1]
            j["manual"] = True
            row = reserve_native(d, j["id"], self.base)
            if row is None:
                self.fail("missing Antigravity envelope")
            ack_native(d, {j["id"]: "unknown"})
            self.assertEqual(j["delivery"], "uncertain")
            reply = json.dumps(dict(request=j["id"], choice="B", reason="fixture"))
            with patch("tools.desk_dispatch.local_answer", return_value=(row["text"], reply)):
                collect(d, self.base)
            self.assertEqual(j["phase"], "waiting")
            self.assertNotIn("result", j)
            self.assertEqual(d.view()["snapshot"]["local_reviews"][1]["return_path"], "local")

    def test_formal_shaped_fixture_requires_exact_question(self):
        self.file.write_text(self.receipt(self.pin))
        with self.session() as d:
            # Remains a fabricated fixture in a temporary directory. No transport is invoked.
            d.data.pop("synthetic")
            j = d.jobs[0]
            j["synthetic"] = False
            item = reserve_native(d, j["id"], self.base)
            if item is None:
                self.fail("missing native question")
            text = item["text"]
            self.assertEqual(text, "　".join(question(j).splitlines()))
            self.assertIn(j["subject"]["version"], text)
            response = json.dumps(dict(request=j["id"], choice="A", reason="fixture"))
            self.assertIsNone(match_record([("user", text + "!"), ("assistant", response)], j))
            self.assertEqual(match_record([("user", text), ("assistant", response)], j), (text, response))
            self.assertNotIn("return_path", d.view()["snapshot"]["local_reviews"][0])

    def test_no_send_after_expiry_or_close(self):
        with self.session() as d:
            j = d.jobs[1]
            key, until = j["id"], j["until"]
        with self.session(when=until) as d:
            with self.assertRaises(Rejected):
                reserve_native(d, key, self.base)
        with self.session() as d:
            d.action(dict(op="close", request=key))
            with self.assertRaises(Rejected):
                reserve_native(d, key, self.base)

    def test_explicit_continue_only_before_submit(self):
        with self.session() as d:
            d.jobs[0].update(phase="automatic", result="A", delivery="returned")
            j = d.jobs[1]
            key = j["id"]
            row = reserve_native(d, key, self.base)
            ack_native(d, {key: "draft"})
            with patch("tools.desk_native.local_records", return_value=[("user", key)]):
                with self.assertRaises(Rejected):
                    resume_unsent(d, d, self.base)
            with patch("tools.desk_native.local_records", return_value=[]):
                resume_unsent(d, d, self.base)
            self.assertEqual(d.jobs[0]["delivery"], "returned")
            self.assertEqual(j["unsent_attempts"][0]["native_result"], "draft")
            self.assertEqual(reserve_native(d, key, self.base), {**(row or {}), "resume": "draft"})
            ack_native(d, {key: "unknown"})
            with self.assertRaises(Rejected):
                resume_unsent(d, d, self.base)

    def test_live_index_sees_only_committed_answers_and_is_readonly(self):
        folder = self.base / ".gemini/antigravity"
        folder.mkdir(parents=True)
        with closing(sqlite3.connect(folder / "conversation_summaries.db")) as writer:
            writer.execute("PRAGMA journal_mode=WAL")
            writer.execute("CREATE TABLE answers(id)")
            writer.execute("INSERT INTO answers VALUES (1)")
            writer.commit()
            writer.execute("INSERT INTO answers VALUES (2)")
            with closing(open_antigravity(self.base)) as reader:
                self.assertEqual(reader.execute("SELECT * FROM answers").fetchall(), [(1,)])
                with self.assertRaises(sqlite3.OperationalError):
                    reader.execute("INSERT INTO answers VALUES (3)")
