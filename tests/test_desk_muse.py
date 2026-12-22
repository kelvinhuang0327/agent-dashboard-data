"""Only temporary data. No platform, desktop, file grant or genuine message."""
import hashlib
import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tools import desk_session
from tools.desk_dispatch import collect, now, request_send
from tools.desk_managers import muse_binding, muse_target
from tools.desk_native import ack_native, reserve_native, run_sender, verify_muse
from tools.desk_queue import Desk, Rejected, empty
from tools.desk_snapshot import digest, html
from tools.desk_trial import initialize, session_for, trial_packet

NAME = "Example"
QUOTE = "An existing test response in the main chat."
BINDING = muse_binding(NAME, QUOTE)


class MuseTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.folder = self.base / "trial"
        initialize(self.folder, {"muse": BINDING}, series=5)
        self.session = session_for(self.folder)
        with self.session() as desk:
            (job,) = desk.jobs
            self.key = job["id"]
            self.answer = dict(request=self.key, version=job["subject"]["version"], synthetic=True,
                               choice="A", reason="沒有獨立驗收")

    def reserve(self, outcome="submitted"):
        with self.session() as desk:
            row = reserve_native(desk, self.key)
            assert row is not None
            self.assertEqual(row["provider"], "muse")
            self.assertEqual(row["thread"], "main")
            self.assertIn('"request":"' + self.key + '"', row["text"])
            self.assertIn(self.answer["version"], row["text"])
            self.assertTrue(row["text"].endswith("請直接回覆。"))
            for item in (NAME, QUOTE, str(self.base), "reply.json", "result.json", "\n", BINDING):
                self.assertNotIn(item, row["text"])
            ack_native(desk, {self.key: outcome})
            with self.assertRaises(Rejected):
                reserve_native(desk, self.key)

    def test_preflight_never_submits(self):
        self.assertFalse(muse_binding(NAME, "short"))
        for invalid in (NAME, None, BINDING + ":extra", BINDING.replace("main", "side")):
            self.assertFalse(muse_target(invalid))
        with patch("tools.desk_native.run_sender", return_value={"test": "verified"}) as send, \
                patch("tools.desk_native.secrets.token_hex", return_value="test"):
            self.assertEqual(verify_muse(BINDING), "verified")
            self.assertTrue(send.call_args.kwargs["verify_muse"])
            self.assertEqual(send.call_args.args[0][0]["text"], "")
        with self.assertRaises(Rejected):
            run_sender([{"provider": "muse", "text": "never"}], verify_muse=True)

    def test_bound_answer_exactly_once_and_private(self):
        self.reserve()
        raw = json.dumps(self.answer, ensure_ascii=False)
        with self.session() as desk, patch("tools.desk_muse.read_reply", return_value=raw) as read:
            collect(desk)
            collect(desk)
            read.assert_called_once()
            j = desk.get(self.key)
            self.assertEqual((j["phase"], j["delivery"], j["result"]), ("automatic", "returned", "A"))
            self.assertEqual(j["reply_source"], "muse_ax")
            self.assertEqual(j["reply_sha256"], hashlib.sha256(raw.encode()).hexdigest())
            self.assertEqual(j["request_digest"], digest(read.call_args.args[0]["text"]))
            self.assertEqual(len(desk.view()["snapshot"]["local_reviews"]), 1)
            self.assertNotIn("試送 Muse", html(desk.view()))
            self.assertIn("試送 Muse", html())
            shared = json.dumps(desk.view(), ensure_ascii=False)
            for value in (BINDING, NAME, QUOTE, self.key, self.answer["reason"], j["reply_sha256"]):
                self.assertNotIn(value, shared)

    def test_fail_closed_for_wrong_or_partial_answers(self):
        self.reserve()
        invalid = [{**self.answer, **change} for change in
                   (dict(request="0"*32), dict(version="0"*64), dict(synthetic=False), dict(synthetic=1),
                    dict(choice="Z"), dict(reason=""), dict(reason="line\nbreak"), dict(extra="forbidden"))]
        good = json.dumps(self.answer)
        with self.session() as desk, patch("tools.desk_muse.read_reply") as read:
            for text in ["", "{}", good[:-2], good + good, '{"choice":"B",' + good[1:],
                         *map(json.dumps, invalid)]:
                read.return_value = text
                collect(desk)
                self.assertEqual(desk.get(self.key)["phase"], "queued")
                self.assertNotIn("answer", desk.get(self.key))
            read.return_value = good
            collect(desk)
            self.assertEqual(desk.get(self.key)["result"], "A")

    def test_only_original_route_and_envelope(self):
        self.reserve("unknown")
        with self.session() as desk, patch("tools.desk_muse.read_reply") as read:
            with self.assertRaises(Rejected):
                desk.unpair("muse")
            with self.assertRaises(Rejected):
                desk.relay("muse", BINDING, "reply", self.key, "A", "代答")
            with patch.dict(desk.routes, muse=muse_binding("Other", QUOTE)):
                collect(desk)
            with patch.dict(desk.get(self.key), request_digest="wrong"):
                collect(desk)
            read.assert_not_called()
            self.assertNotIn("answer", desk.get(self.key))

    def test_no_receipt_for_blocked_send(self):
        self.reserve("draft")
        with self.session() as desk, patch("tools.desk_muse.read_reply") as read:
            collect(desk)
            read.assert_not_called()
            self.assertEqual(desk.get(self.key)["delivery"], "blocked")

    def test_uncertain_submission_reads_only_and_keeps_original_outcome(self):
        self.reserve("check-draft")
        with self.session() as desk, patch("tools.desk_native.checked_sender", return_value="fixture"), \
                patch("tools.desk_muse.subprocess.run") as run:
            run.return_value.stdout = json.dumps({self.key: json.dumps(self.answer)}).encode()
            collect(desk)
            collect(desk)
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0], ["fixture", "--read-muse"])
            job = desk.get(self.key)
            self.assertNotIn("submitted", job)
            self.assertEqual(job["native_result"], "check-draft")
            self.assertEqual(job["phase"], "automatic")
            self.assertEqual(desk.view()["snapshot"]["local_reviews"][0]["return_path"], "muse_ax")

    def test_expired_trial_never_autoadopts(self):
        self.reserve()
        with self.session(when="2099-01-01T00:00:00+00:00") as desk, \
                patch("tools.desk_muse.read_reply", return_value=json.dumps(self.answer)):
            collect(desk)
            self.assertEqual(desk.get(self.key)["phase"], "held")
            self.assertNotIn("result", desk.get(self.key))

    def test_regular_mode_synthetic_data_only_manual_and_auto(self):
        for manual in (True, False):
            created = now()
            fixture = trial_packet(created, 5)
            fixture["snapshot"].pop("synthetic")
            fixture["sha256"] = digest(fixture["snapshot"])
            desk = Desk(empty(), fixture, created)
            desk.pair("muse", BINDING)
            row = desk.rows["synthetic-muse"]
            msg = dict(provider="muse", decision=row["id"], version=row["version"], channel="manager", manual=manual)
            with self.assertRaises(Rejected):
                desk.queue(msg)
            with self.assertRaises(Rejected):
                desk.queue({**msg, "channel": "mac"})
            key = request_send(desk, msg)
            reserve_native(desk, key)
            ack_native(desk, {key: "submitted"})
            obj = dict(self.answer, request=key, version=row["version"])
            with patch("tools.desk_muse.read_reply", return_value=json.dumps(obj)) as read:
                collect(desk)
                self.assertEqual(desk.get(key)["phase"], "queued")
                read.return_value = json.dumps(dict(obj, synthetic=False))
                collect(desk)
                self.assertEqual(desk.get(key)["phase"], "waiting" if manual else "automatic")
                self.assertEqual("result" in desk.get(key), not manual)

    def test_app_restart_history_and_overlapping_attempts(self):
        def call(op, **params):
            raw = io.BytesIO(json.dumps(dict(op=op, **params)).encode())
            with patch("sys.stdin", io.TextIOWrapper(raw)), redirect_stdout(io.StringIO()) as stream:
                desk_session.run(native=True)
            return json.loads(stream.getvalue())

        local = self.base / "private"
        target = dict(provider="muse", thread=BINDING)
        with (patch("tools.desk_queue.home", return_value=local),
              patch("tools.desk_native.home", return_value=local),
              patch("tools.desk_session.home", return_value=local),
              patch("tools.desk_handoffs.private_sources", return_value=None),
              patch("tools.desk_session.verify_muse", return_value="target") as verify,
              patch("tools.desk_muse.read_reply", return_value="") as read,
              patch("tools.desk_session.run_sender", side_effect=lambda rows: {rows[0]["request"]: "submitted"}) as send,
              patch("tools.desk_session.launch") as cli):
            self.assertIn("error", call("pair", provider="muse", name=NAME, quote=QUOTE))
            verify.return_value = "verified"
            self.assertIn("saved", call("pair", provider="muse", name=NAME, quote=QUOTE))
            self.assertEqual(call("discover", **target)["muse_check"], "verified")
            self.assertIn("error", call("start_trial", provider="muse", thread="wrong"))
            self.assertIn("error", call("start_trial", **target, previous=True))
            send.assert_not_called()
            data = call("start_trial", **target)
            (job,) = data["private"]["jobs"]
            self.assertEqual(call("start_trial", **target)["_trial"], data["_trial"])
            self.assertTrue(call("read")["private"]["muse_trial"]["pending"])
            self.assertIn("error", call("unpair", provider="muse", previous=BINDING))
            read.return_value = json.dumps(dict(self.answer, request=job["id"], version=job["subject"]["version"]))
            result = call("read")
            self.assertEqual(result["private"]["muse_trial"]["phase"], "automatic")
            self.assertEqual(result["snapshot"]["local_reviews"], [])
            self.assertEqual(call("start_trial", **target, previous=True)["snapshot"]["local_reviews"][0]["result"], "A")
            send.assert_called_once()
            read.return_value = ""
            other = call("start_trial", **target)["private"]["jobs"][0]
            self.assertNotEqual(other["subject"]["question"], job["subject"]["question"])
            self.assertNotEqual(other["id"], job["id"])
            self.assertEqual(other["phase"], "queued")
            self.assertEqual(send.call_count, 2)
            cli.assert_not_called()
