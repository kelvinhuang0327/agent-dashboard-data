"""Offline tests with synthetic state and simulated CLI replies only."""
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID

from tools.desk_dispatch import collect, deliver, finish, request_send
from tools.desk_outbox import envelope, reserve
from tools.desk_queue import Rejected
from tools.desk_receipts import desktop_question, match_record
from tools.desk_snapshot import ROOT, digest, html
from tools.desk_transport import DeliveryError, extract, parse_answer, prepare, question
from tools.desk_trial import initialize, session_for


def uid(n):
    return str(UUID(int=n))


def response(j, choice="A", **extras):
    return json.dumps(dict(request=j["id"], choice=choice, reason="synthetic-private", **extras))


def codex_output(key, text):
    return "\n".join(map(json.dumps, [
        dict(type="thread.started", thread_id=key),
        dict(type="item.completed", item=dict(type="agent_message", text=text)),
        dict(type="turn.completed")]))


class DispatchTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        folder = self.base / "trial"
        initialize(folder, {"codex": uid(1), "gemini": uid(2)})
        self.session = session_for(folder)
        with self.session() as desk:
            self.job, self.gemini = desk.jobs
        self.key = self.job["id"]
        binary = patch("tools.desk_dispatch.prepare", return_value=(["fake"], self.base, uid(1)))
        self.preflight = binary.start()
        self.addCleanup(binary.stop)
        cli = patch("tools.desk_dispatch.run_cli", return_value=codex_output(uid(1), response(self.job)))
        self.cli = cli.start()
        self.addCleanup(cli.stop)

    def test_dispatch_repeated_click_and_single_worker(self):
        with self.session() as desk:
            job = self.job
            with self.assertRaises(Rejected):
                request_send(desk, dict(channel="manager", provider="codex", decision=job["subject"]["id"],
                                        version=job["subject"]["version"]))
            self.assertEqual(desk.relay("codex", uid(1), "pull"), [])
            with self.assertRaises(Rejected):
                desk.relay("codex", uid(1), "ack", self.key)
        self.assertEqual(deliver(self.key, self.session), "automatic")
        with self.assertRaises(Rejected):
            deliver(self.key, self.session)
        self.cli.assert_called_once_with(["fake"], self.base, question(self.job), timeout=180)
        with self.session() as desk:
            j = desk.get(self.key)
            self.assertEqual(j["result"], "A")
            self.assertEqual(j["request_digest"], digest(question(j)))
            self.assertEqual(j["reply_source"], "cli")
            public = html(desk.view())
            for word in ("synthetic-private", "route_pin", self.key, uid(1), "messageHandlers", "立即派送"):
                self.assertNotIn(word, public)

    def test_racing_worker_and_cancel_during_check(self):
        def cancel(*args):
            with self.assertRaises(Rejected):
                deliver(self.key, self.session)
            with self.session() as desk:
                desk.action(dict(op="close", request=self.key))
            return ["fake"], self.base, uid(1)
        self.preflight.side_effect = cancel
        self.assertEqual(deliver(self.key, self.session), "invalidated")
        self.cli.assert_not_called()

    def test_stale_during_preflight(self):
        late = (datetime.fromisoformat(self.job["until"]) + timedelta(seconds=1)).isoformat()
        with self.session(when=late) as desk:
            with self.assertRaises(Rejected):
                request_send(desk, {"channel": "manager"})
        self.assertEqual(deliver(self.key, lambda: self.session(when=late)), "blocked")
        self.cli.assert_not_called()

    def test_mac_agree_only_by_explicit_action(self):
        with self.session() as desk:
            desk.get(self.key)["manual"] = True
        self.assertEqual(deliver(self.key, self.session), "waiting")
        with self.session() as desk:
            self.assertNotIn("result", desk.get(self.key))
            desk.action(dict(op="agree", request=self.key))
            self.assertEqual(desk.get(self.key)["phase"], "owner")
        app = (ROOT / "tools/Desk.swift").read_text()
        self.assertNotIn("LocalAuthentication", app)
        self.assertNotIn("LAContext", app)
        self.assertNotIn("使用 Mac 身分解鎖", html())
        self.assertIn("本人同意此選項", html())

    def test_invalid_agent_output_no_resend(self):
        self.cli.return_value = codex_output(uid(7), response(self.job))
        self.assertEqual(deliver(self.key, self.session), "uncertain")
        with self.session() as desk:
            collect(desk, self.base)
            self.assertNotIn("answer", desk.get(self.key))
        with self.assertRaises(Rejected):
            deliver(self.key, self.session)
        self.cli.assert_called_once()

    def test_interrupted_worker_does_not_relaunch(self):
        with self.session() as desk:
            desk.get(self.key)["delivery"] = "sending"
        late = (datetime.fromisoformat(self.job["created"]) + timedelta(minutes=6)).isoformat()
        with self.session(when=late) as desk:
            collect(desk, self.base)
            self.assertEqual(desk.get(self.key)["delivery"], "uncertain")
            self.assertEqual(desk.get(self.gemini["id"])["delivery"], "blocked")
        self.cli.assert_not_called()

    def test_format_and_role_enforcement(self):
        j = self.job
        for text in ("x", response(j, "C"), response(j, extra=1), response(self.gemini),
                     response(j).replace("{", '{"choice":"B",'), response(j).replace("synthetic-private", " ")):
            with self.assertRaises(DeliveryError):
                parse_answer(text, j)
        user = ("user", question(j))
        answer = ("assistant", response(j))
        self.assertIsNone(match_record([answer, user], j))
        self.assertIsNone(match_record([user, ("user", response(j))], j))
        self.assertIsNone(match_record([("user", question(j) + "!"), answer], j))
        with self.assertRaises(DeliveryError):
            match_record([user, answer, ("assistant", response(j, "B"))], j)
        self.assertIsNone(match_record([("user", desktop_question(j)), answer], {**j, "synthetic": False}))

    def test_stale_at_reply_and_wrong_scope(self):
        with self.session(when=self.job["until"]) as desk:
            j = desk.get(self.key)
            j["delivery"] = "sending"
            with self.assertRaises(Rejected):
                finish(desk, self.key, "different", response(j))
            j["synthetic"] = False
            with self.assertRaises(Rejected):
                finish(desk, self.key, j["route_pin"], response(j))
            j["synthetic"] = True
            self.assertEqual(finish(desk, self.key, j["route_pin"], response(j)), "held")
            self.assertNotIn("result", j)

    def test_blocked_preflight_recovers_from_exact_codex_transcript(self):
        self.preflight.side_effect = DeliveryError("busy")
        self.assertEqual(deliver(self.key, self.session), "blocked")
        self.cli.assert_not_called()
        folder = self.base / ".codex/sessions/test"
        folder.mkdir(parents=True)

        def message(role, text, phase="final_answer"):
            payload = dict(type="message", role=role, phase=phase, content=[dict(type="output_text", text=text)])
            return json.dumps(dict(type="response_item", payload=payload)) + "\n"
        file = folder / ("rollout-" + uid(1) + ".jsonl")
        file.write_text(message("user", question(self.job)) + message("assistant", response(self.job), "commentary"))
        with self.session() as desk:
            collect(desk, self.base)
            self.assertNotIn("answer", desk.get(self.key))
            with file.open("a") as f:
                f.write(message("assistant", response(self.job)))
            collect(desk, self.base)
            self.assertEqual(desk.get(self.key)["result"], "A")
            self.assertEqual(desk.get(self.key)["reply_source"], "local")
            before = digest(desk.state)
            collect(desk, self.base)
            self.assertEqual(before, digest(desk.state))

    def test_antigravity_byte_offsets_role_and_sequence(self):
        job = self.gemini
        folder = self.base / ".gemini/antigravity"
        folder.mkdir(parents=True)
        file = folder / "conversation_summaries.db"
        prefix = "非英文字\n"
        with closing(sqlite3.connect(file)) as db, db:
            db.execute("CREATE TABLE conversation_summaries(conversation_id,title,parent_conversation_id)")
            db.execute("INSERT INTO conversation_summaries VALUES (?,?,?)", (uid(2), "總管", ""))
            db.execute("CREATE TABLE conversations_fts(conversation_id,archived,user_body,"
                       "user_step_byte_offsets,agent_body,agent_step_byte_offsets)")
            db.execute("INSERT INTO conversations_fts VALUES (?,0,?,?,?,?)", (
                uid(2), prefix + desktop_question(job), json.dumps([[1, 0], [3, len(prefix.encode())]]).encode(),
                response(job, "B"), "[[2,0]]"))
        with self.session() as desk:
            j = desk.get(job["id"])
            j.update(delivery="blocked", delivery_error="desktop-only")
            collect(desk, self.base)
            self.assertNotIn("result", j)
            with closing(sqlite3.connect(file)) as db, db:
                db.execute("UPDATE conversations_fts SET agent_step_byte_offsets='[[4,0]]'")
            collect(desk, self.base)
            self.assertEqual(j["result"], "B")
            self.assertEqual(j["request_digest"], digest(desktop_question(job)))

    def test_claude_different_group_never_contacted(self):
        root = self.base / "Library/Application Support/Claude/claude-code-sessions" / uid(11) / uid(12)
        root.mkdir(parents=True)
        target = "local_" + uid(13)
        (root / (target + ".json")).write_text("{}")
        auth = dict(loggedIn=True, authMethod="claude.ai", orgId=uid(15))
        with patch("tools.desk_transport.Path.home", return_value=self.base), \
             patch("tools.desk_transport.binary", return_value="fake"), \
             patch("tools.desk_transport.json_status", return_value=auth):
            with self.assertRaisesRegex(DeliveryError, "account"):
                prepare("claude1", target, dict(cli=uid(14)))

    def test_extract_cli_identity(self):
        for provider, key in [("gemini", "conversation_id"), ("claude2", "session_id")]:
            result = json.dumps({key: uid(1), "result": response(self.job)})
            self.assertEqual(extract(provider, uid(1), result), response(self.job))
            with self.assertRaises(DeliveryError):
                extract(provider, uid(2), result)
        with self.assertRaises(DeliveryError):
            extract("codex", uid(1), codex_output(uid(1), response(self.job)) + '\n{"type":"turn.failed"}')

    def test_desktop_reservation_once_and_only_after_known_refusal(self):
        candidates = {"candidates": {"codex": [{"thread": uid(1)}]}}
        with self.session() as desk, patch("tools.desk_outbox.discover", return_value=candidates):
            j = desk.get(self.key)
            for stage in ("ready", "sending", "uncertain"):
                j.update(delivery=stage, delivery_error="busy")
                with self.assertRaises(Rejected):
                    reserve(desk, self.key, "codex_app", self.base)
            j["delivery"] = "blocked"
            with self.assertRaises(Rejected):
                reserve(desk, self.key, "cua_repl", self.base)
            outgoing = reserve(desk, self.key, "codex_app", self.base)
            self.assertEqual(outgoing["thread"], uid(1))
            self.assertEqual(outgoing["text"], question(j))
            with self.assertRaises(Rejected):
                reserve(desk, self.key, "codex_app", self.base)
            self.assertNotIn(self.key, html(desk.view()))
            j["request_digest"] = "x"
            with self.assertRaises(Rejected):
                envelope(desk, j)

    def test_missing_index_or_matching_prompt_prevents_desktop_resend(self):
        with self.session() as desk:
            desk.get(self.key).update(delivery="blocked", delivery_error="busy")
            with self.assertRaises(Rejected):
                reserve(desk, self.key, "codex_app", self.base)
            candidates = {"candidates": {"codex": [{"thread": uid(1)}]}}
            with patch("tools.desk_outbox.discover", return_value=candidates), \
                 patch("tools.desk_outbox.local_records", return_value=[("user", question(self.job))]):
                with self.assertRaises(Rejected):
                    reserve(desk, self.key, "codex_app", self.base)

    def test_reserved_receipt_must_match_and_is_not_execution_authority(self):
        key = self.gemini["id"]
        candidates = {"candidates": {"gemini": [{"thread": uid(2)}]}}
        with self.session() as desk, patch("tools.desk_outbox.discover", return_value=candidates):
            j = desk.get(key)
            j.update(delivery="blocked", delivery_error="desktop-only")
            outgoing = reserve(desk, key, "cua_repl", self.base)
            self.assertEqual(outgoing["text"], desktop_question(j))
            with patch("tools.desk_dispatch.local_answer", return_value=(question(j), response(j))):
                collect(desk, self.base)
            self.assertEqual(j["delivery"], "reserved")
        late = (datetime.fromisoformat(self.gemini["created"]) + timedelta(minutes=7)).isoformat()
        with self.session(when=late) as desk:
            j = desk.get(key)
            collect(desk, self.base)
            self.assertEqual(j["delivery"], "uncertain")
            with patch("tools.desk_dispatch.local_answer", return_value=(outgoing["text"], response(j))):
                collect(desk, self.base)
            self.assertEqual(j["phase"], "automatic")
            self.assertEqual(j["result"], "A")
            self.assertEqual(desk.rows[j["subject"]["id"]]["status"], "pending")
            self.cli.assert_not_called()
