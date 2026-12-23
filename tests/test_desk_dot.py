"""Only temporary SK fixtures. Never launch Chrome or address a real conversation."""
import hashlib
import io
import json
import os
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import UUID

from tools import desk_session
from tools.desk_dispatch import collect, now, request_send
from tools.desk_dot import resume_dot_trial
from tools.desk_managers import dot_binding, dot_target
from tools.desk_native import ack_native, locate_dot, reserve_native, run_sender
from tools.desk_queue import Desk, Rejected, empty
from tools.desk_snapshot import digest, html
from tools.desk_trial import initialize, session_for, trial_packet

THREAD = f"{UUID(int=4)}~" + "a" * 32
LINK = "https://chatgpt.com/dots?id=" + THREAD + "&message_id=Sentinel_" + "b" * 32
QUOTE = "SK 識別測試用的完整句子。"
BINDING = dot_binding(LINK, QUOTE)


class DotTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.folder = self.base / "trial"
        initialize(self.folder, {"dot": BINDING}, series=4)
        self.session = session_for(self.folder)
        with self.session() as desk:
            (job,) = desk.jobs
            self.key = job["id"]
            self.obj = dict(request=self.key, version=job["subject"]["version"], synthetic=True,
                            choice="B", reason="第二次只有自測")
        self.file = self.folder / ("sk-" + self.key) / "reply.json"

    def reserve(self, outcome="submitted"):
        with self.session() as desk:
            row = reserve_native(desk, self.key)
            self.assertIsNotNone(row)
            assert row is not None
            self.assertEqual(row["thread"], THREAD)
            self.assertIn(str(self.file), row["text"])
            self.assertNotIn("\n", row["text"])
            self.assertNotIn(QUOTE, row["text"])
            self.assertIn('"request":"' + self.key + '"', row["text"])
            self.assertNotIn(THREAD, row["text"])
            ack_native(desk, {self.key: outcome})

    def check(self, expected):
        with self.session() as desk:
            collect(desk)
            (job,) = desk.jobs
            self.assertEqual(job["phase"], expected)
            if expected == "queued":
                self.assertNotIn("answer", job)
            return job

    def test_paired_message_only(self):
        self.assertEqual(dot_target(BINDING), (THREAD, "Sentinel_" + "b" * 32, hashlib.sha256(QUOTE.encode()).hexdigest()))
        for invalid in (LINK + "&extra=1", LINK.replace("chatgpt.com", "chatgpt.com.fake"),
                        LINK.replace("https:", "http:"), LINK[:-1], LINK.split("&")[0]):
            self.assertFalse(dot_binding(invalid, QUOTE))
        self.assertFalse(dot_binding(LINK, "SK"))
        self.assertFalse(dot_target(BINDING + ":test"))
        with self.session() as desk:
            job = desk.get(self.key)
            with self.assertRaises(Rejected):
                desk.action(dict(op="unpair", provider="dot", previous=BINDING))
            with self.assertRaises(Rejected):
                desk.relay("dot", BINDING, "reply", self.key, "B", "不可手動帶回")
            self.assertEqual(job["phase"], "queued")

    def test_single_reply_and_private_fields(self):
        self.reserve()
        self.check("queued")
        raw = json.dumps(self.obj, ensure_ascii=False).encode()
        self.file.write_bytes(raw)
        j = self.check("automatic")
        self.assertEqual((j["result"], j["reply_source"]), ("B", "dot_file"))
        self.assertEqual(j["reply_sha256"], hashlib.sha256(raw).hexdigest())
        self.file.write_text(json.dumps({**self.obj, "choice": "A"}))
        self.assertEqual(self.check("automatic"), j)
        shared = (self.folder / "shared/snapshot.json").read_text()
        for private in (self.key, QUOTE, THREAD, str(self.file), self.obj["reason"], j["reply_sha256"]):
            self.assertNotIn(private, shared)
        self.assertEqual(json.loads(shared)["snapshot"]["local_reviews"][0]["result"], "B")

    def test_preflight_has_no_message_or_job(self):
        local = self.base / "local"
        with (patch("tools.desk_queue.home", return_value=local),
              patch("tools.desk_native.run_sender") as sender):
            with desk_session.transaction() as desk:
                desk.pair("dot", BINDING)
            with self.assertRaises(Rejected):
                locate_dot(dot_binding(LINK, QUOTE + "異"))
            sender.assert_not_called()
            sender.side_effect = lambda rows, *, locate_sk: {rows[0]["request"]: "verified" if locate_sk else "error"}
            self.assertEqual(locate_dot(BINDING), "verified")
            self.assertEqual(sender.call_args.args[0][0]["text"], "")
            self.assertEqual(sender.call_args.kwargs, {"locate_sk": True})
            with desk_session.transaction() as desk:
                self.assertEqual(desk.jobs, [])
            self.assertFalse(any(local.glob("sk-*")))
        with self.assertRaises(Rejected):
            run_sender([{"provider": "dot", "text": "not a preflight"}], locate_sk=True)

    def test_reservation_alone_cannot_confirm_answer(self):
        with self.session() as desk:
            reserve_native(desk, self.key)
            self.file.write_text(json.dumps(self.obj))
            collect(desk)
            self.assertNotIn("answer", desk.jobs[0])
            ack_native(desk, {self.key: "check-draft"})
        self.assertEqual(self.check("queued")["delivery"], "blocked")

    def test_closed_or_revised_questions_do_not_collect(self):
        self.reserve()
        self.file.write_text(json.dumps(self.obj))
        with self.session() as desk:
            desk.action(dict(op="close", request=self.key))
            collect(desk)
            self.assertEqual(desk.jobs[0]["phase"], "closed")
            self.assertNotIn("answer", desk.jobs[0])

    def test_invalid_answers_do_not_settle(self):
        self.reserve()
        for changes in (dict(request="b" * 32), dict(version="c" * 64), dict(choice="D"), dict(choice=[]),
                        dict(synthetic=1), dict(synthetic=False), dict(reason=""), dict(reason="a\nb"), dict(extra=1)):
            self.file.write_text(json.dumps({**self.obj, **changes}))
            self.assertEqual(self.check("queued")["delivery_error"], "invalid-reply")
        for bad in (b"\xff", b" " * 4097, (json.dumps(self.obj)[:-1] + ',"choice":"A"}').encode()):
            self.file.write_bytes(bad)
            self.check("queued")
        self.file.write_text(json.dumps({**self.obj, "choice": "無法判定"}))
        self.assertNotIn("result", self.check("missing"))

    def test_replaced_directory_is_rejected(self):
        self.reserve()
        self.file.parent.rename(self.base / "old")
        self.file.parent.mkdir(mode=0o700)
        self.file.write_text(json.dumps(self.obj))
        self.check("queued")

    def test_links_old_and_writable_files_are_rejected(self):
        self.reserve()
        other = self.base / "fixture"
        other.write_text(json.dumps(self.obj))
        self.file.symlink_to(other)
        self.check("queued")
        self.file.unlink()
        os.link(other, self.file)
        self.check("queued")
        other.unlink()
        self.file.chmod(0o666)
        self.check("queued")
        self.file.chmod(0o600)
        os.utime(self.file, (1, 1))
        self.check("queued")

    def test_unknown_never_resends_and_late_answer_is_held(self):
        self.reserve("unknown")
        with self.session() as desk:
            with self.assertRaises(Rejected):
                reserve_native(desk, self.key)
            ack_native(desk, {self.key: "submitted"})
            self.assertNotIn("submitted", desk.get(self.key))
        self.file.write_text(json.dumps(self.obj))
        with self.session(when="2099-01-01T00:00:00+00:00") as desk:
            collect(desk)
            self.assertEqual(desk.jobs[0]["phase"], "held")
            self.assertNotIn("result", desk.jobs[0])

    def test_denied_workspace_never_accepts_reply(self):
        self.reserve("dot-access")
        self.file.write_text(json.dumps(self.obj))
        self.assertEqual(self.check("queued")["delivery"], "blocked")

    def test_no_answer_for_altered_question_or_binding(self):
        self.reserve()
        self.file.write_text(json.dumps(self.obj))
        with self.session() as desk:
            desk.routes["dot"] = dot_binding(LINK, QUOTE + "異")
            collect(desk)
            self.assertNotIn("answer", desk.jobs[0])
            desk.routes["dot"] = BINDING
            desk.jobs[0]["request_digest"] = "0" * 64
            collect(desk)
            self.assertNotIn("answer", desk.jobs[0])

    def test_real_shaped_fixture_requires_approval_when_selected(self):
        # A non-synthetic envelope in a temporary folder, without real ledger data.
        stamp = now()
        packet = trial_packet(stamp, 4)
        del packet["snapshot"]["synthetic"]
        packet["sha256"] = digest(packet["snapshot"])
        desk = Desk(empty(), packet, stamp, self.base)
        desk.action(dict(op="pair", provider="dot", link=LINK, quote=QUOTE))
        row = desk.data["decisions"][0]
        msg = dict(provider="dot", decision=row["id"], version=row["version"], manual=True, channel="manager")
        with self.assertRaises(Rejected):
            desk.queue(msg)
        key = request_send(desk, msg)
        reserve_native(desk, key)
        ack_native(desk, {key: "submitted"})
        dest = self.base / ("sk-" + key) / "reply.json"
        reply = {**self.obj, "request": key, "version": row["version"]}
        dest.write_text(json.dumps(reply))
        collect(desk)
        self.assertEqual(desk.get(key)["phase"], "queued")
        dest.write_text(json.dumps({**reply, "synthetic": False}))
        collect(desk)
        self.assertEqual(desk.get(key)["phase"], "waiting")
        self.assertNotIn("result", desk.get(key))
        desk.action(dict(op="agree", request=key))
        self.assertEqual(desk.get(key)["result"], "B")
        self.assertEqual(row["status"], "pending")

    def test_only_explicit_resume_revalidates_the_same_expired_test(self):
        self.reserve("dot-access")
        previous = self.check("queued")
        later = "2099-01-02T00:00:00+00:00"
        with self.session(when=later) as desk:
            self.assertFalse(desk.fresh)
            collect(desk)
            self.assertEqual(desk.jobs[0], previous)
            resume_dot_trial(desk, desk, self.key)
        with self.session(when=later) as desk:
            self.assertTrue(desk.fresh)
            job = desk.get(self.key)
            self.assertEqual(job["until"], "2099-01-02T01:00:00+00:00")
            self.assertEqual(job["created"], previous["created"])
            self.assertEqual(job["subject"], previous["subject"])
            self.assertEqual(job["unsent_attempts"][0]["until"], previous["until"])
            row = reserve_native(desk, self.key)
            assert row is not None
            self.assertIn(str(self.file), row["text"])
            self.assertEqual(row["request"], self.key)
            ack_native(desk, {self.key: "submitted"})
            with self.assertRaises(Rejected):
                resume_dot_trial(desk, desk, self.key)
        self.file.write_text(json.dumps(self.obj))
        from datetime import datetime
        stamp = datetime.fromisoformat(later).timestamp()
        os.utime(self.file, (stamp, stamp))
        with self.session(when=later) as desk:
            collect(desk)
            self.assertEqual(desk.get(self.key)["phase"], "automatic")
        with self.session(when="2099-01-02T01:00:01+00:00") as desk:
            self.assertFalse(desk.fresh)

    def test_resume_fails_for_uncertain_delivery_changed_prompt_or_nonempty_inbox(self):
        self.reserve("dot-access")
        with self.session() as desk:
            job = desk.get(self.key)
            for change in ({"native_result": "unknown"}, {"delivery": "uncertain"},
                           {"request_digest": "bad"}, {"submitted": now()}, {"route_pin": "other"}):
                with patch.dict(job, change), self.assertRaises(Rejected):
                    resume_dot_trial(desk, desk, self.key)
            self.file.write_text(json.dumps(self.obj))
            with self.assertRaises(Rejected):
                resume_dot_trial(desk, desk, self.key)
            self.assertEqual(job["delivery"], "blocked")

    def test_dashboard_restart_and_history_do_not_redispatch(self):
        def call(op, **kw):
            raw = io.BytesIO(json.dumps(dict(op=op, **kw)).encode())
            with patch("sys.stdin", io.TextIOWrapper(raw)), redirect_stdout(io.StringIO()) as stream:
                desk_session.run(native=True)
            return json.loads(stream.getvalue())

        def fake_send(rows):
            (row,) = rows
            self.assertEqual(row["provider"], "dot")
            return {row["request"]: "submitted"}

        local = self.base / "private"
        with (patch("tools.desk_queue.home", return_value=local),
              patch("tools.desk_native.home", return_value=local),
              patch("tools.desk_session.home", return_value=local),
              patch("tools.desk_handoffs.private_sources", return_value=None),
              patch("tools.desk_session.run_sender", side_effect=fake_send) as sender,
              patch("tools.desk_session.launch") as cli):
            self.assertIn("error", call("start_trial", provider="invalid"))
            self.assertIn("error", call("start_trial", provider="dot", thread="not-paired"))
            self.assertIn("saved", call("pair", provider="dot", link=LINK, quote=QUOTE))
            msg = dict(provider="dot", thread=BINDING)
            data = call("start_trial", **msg)
            (j,) = data["private"]["jobs"]
            self.assertEqual(call("start_trial", **msg)["_trial"], data["_trial"])
            self.assertIn("error", call("unpair", provider="dot", previous=BINDING))
            self.assertTrue(call("read")["private"]["dot_trial"]["pending"])
            dest = Path(data["_trial"]) / ("sk-" + j["id"]) / "reply.json"
            dest.write_text(json.dumps({**self.obj, "request": j["id"], "version": j["subject"]["version"]}))
            home = call("read")
            self.assertEqual(home["private"]["dot_trial"]["phase"], "automatic")
            self.assertEqual(home["snapshot"]["local_reviews"], [])
            self.assertEqual(call("start_trial", previous=True, **msg)["snapshot"]["local_reviews"][0]["result"], "B")
            sender.assert_called_once()
            sender.side_effect = lambda rows: {rows[0]["request"]: "dot-access"}
            stopped = call("start_trial", **msg)
            key = stopped["private"]["jobs"][0]["id"]
            self.assertIn("error", call("start_trial", resume=j["id"], **msg))
            self.assertEqual(call("read")["private"]["dot_trial"]["resume_id"], key)
            sender.side_effect = fake_send
            retried = call("start_trial", resume=key, **msg)
            self.assertEqual(retried["_trial"], stopped["_trial"])
            self.assertEqual(retried["private"]["jobs"][0]["id"], key)
            self.assertEqual(retried["private"]["jobs"][0]["native_result"], "submitted")
            self.assertIn("error", call("start_trial", resume=key, **msg))
            self.assertEqual(sender.call_count, 3)
            cli.assert_not_called()
        self.assertNotIn("試送 Dot", html(trial_packet(now(), 4)))
        self.assertIn("試送 Dot", html())
