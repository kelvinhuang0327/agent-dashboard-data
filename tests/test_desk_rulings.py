"""Isolated clock, repository and manager fixtures. Never call a platform."""
import hashlib
import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tools import desk_rulings as rules
from tools.desk_dispatch import finish, request_send
from tools.desk_queue import Desk, Rejected, empty, transaction
from tools.desk_snapshot import digest, package
from tools.desk_transport import question
from tools.validate import load_data

NOW = "2026-12-18T09:00:00+08:00"
LATE = "2026-12-18T09:04:00+08:00"
KEY = rules.DOC_ID
SHA = "d"*40
FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "board-20261218"


def blob(text):
    raw = text.encode()
    return dict(text=text, byteSize=len(raw), isTruncated=False,
                oid=hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest())


class LocalRulings(TestCase):
    def setUp(self):
        self.packet = package(FIXTURE_ROOT)
        board = load_data(FIXTURE_ROOT/"data/dashboard.json")
        self.repos: dict[str, dict] = {name: dict(sha=SHA, branch="main", pulls={})
                                      for name in [rules.MSA, rules.MMS, rules.NOVELS, "FamilyPlatform"]}
        self.source = dict(raw=board, source=SHA, decisions_sha=digest(board["decisions"]), repos=self.repos,
                           observed_at=NOW, completed_at=NOW, refs={}, warnings=[])
        for key, numbers in rules.GROUPS.items():
            self.source["refs"][key] = [[rules.MSA, n] for n in numbers]
            for n in numbers:
                merged = n != 845
                self.repos[rules.MSA]["pulls"][str(n)] = dict(
                    number=n, state="MERGED" if merged else "CLOSED", head=SHA, base="main", base_sha=SHA,
                    merged=merged, closed_at=NOW, merged_at=NOW if merged else None, merge_sha=SHA if merged else None)
        self.probes = {KEY: dict(files=3, hits=4, affected=2, tree=SHA)}
        self.packet["sync"] = dict(online=True, source=SHA, state="ok")
        self.state = empty()
        self.state["routes"]["codex"] = "fixture"

    def desk(self, now=NOW):
        p = deepcopy(self.packet)
        p["rulings"] = rules.issue(self.source, p, self.probes, 120)
        return Desk(self.state, p, now)

    def message(self, d, key=KEY):
        return dict(channel="manager", provider="codex", decision=key, version=d.rows[key]["version"],
                    review_scope=d.check(key)["scope"])

    def test_only_the_checked_scope_can_send(self):
        desk = self.desk()
        self.assertFalse(desk.fresh)
        self.assertEqual([k for k in desk.rows if desk.ready(k)], [KEY])
        for key in (*rules.GROUPS, "mac-p2-execute", "mac-readonly-precheck", "workflow-patches"):
            with self.assertRaises(Rejected):
                request_send(desk, self.message(desk, key))
        with self.assertRaises(Rejected):
            request_send(desk, {**self.message(desk), "review_scope": "w"*64})
        request_send(desk, self.message(desk))
        self.assertEqual(desk.jobs[0]["until"], LATE)
        with self.assertRaises(Rejected):
            request_send(desk, self.message(desk))

    def test_terminal_group_is_not_a_ruling_and_requires_both_pins(self):
        d = self.desk()
        for key in rules.GROUPS:
            self.assertEqual(d.check(key)["state"], "ended")
            self.assertIsNone(d.rows[key]["result"])
            self.assertEqual(d.rows[key]["status"], "pending")
        for part in (dict(state="OPEN"), dict(merged=True), dict(closed_at=LATE), dict(base="other")):
            r = self.repos[rules.MSA]["pulls"]["845"]
            with patch.dict(r, part):
                self.assertEqual(self.desk().check("msa-844-845-merge")["state"], "missing")
        del self.repos[rules.MSA]["pulls"]["842"]
        self.assertEqual(self.desk().check("msa-842-843-update")["state"], "missing")

    def test_fresh_at_send_stale_on_return_and_no_cross_version_acceptance(self):
        d = self.desk()
        key = request_send(d, self.message(d))
        job = d.get(key)
        job["delivery"] = "sending"
        reply = json.dumps(dict(request=key, choice="redact", reason="private opinion"))
        late = self.desk(LATE)
        self.assertFalse(late.ready(KEY))
        self.assertEqual(finish(late, key, job["route_pin"], reply), "held")
        self.source.update(observed_at=LATE, completed_at=LATE)
        self.probes[KEY]["tree"] = "e"*40
        self.desk(LATE)
        self.assertEqual(job["phase"], "superseded")
        self.assertNotIn("result", job)

    def test_offline_hold_then_same_evidence_recovers_without_resend(self):
        d = self.desk()
        key = request_send(d, self.message(d))
        job = d.get(key)
        job["delivery"] = "sending"
        reply = json.dumps(dict(request=key, choice="redact", reason="private opinion"))
        self.packet["sync"]["online"] = False
        self.assertEqual(finish(self.desk(), key, job["route_pin"], reply), "held")
        self.packet["sync"]["online"] = True
        self.source.update(observed_at=LATE, completed_at=LATE)
        new = self.desk(LATE)
        self.assertEqual(job["phase"], "automatic")
        self.assertEqual(len(new.jobs), 1)
        self.assertEqual(job["final_snapshot"], new.rulings["sha256"])
        self.assertNotEqual(job["final_snapshot"], job["review_snapshot"])

    def test_private_projection_and_prompt(self):
        d = self.desk()
        key = request_send(d, self.message(d))
        job = d.get(key)
        body = question(job)
        self.assertIn("共 4 處", body)
        for text in ("Phase 17", "PROJECT_PROFILE", job["review_target"], "裁定後修改"):
            self.assertNotIn(text, body)
        job["delivery"] = "sending"
        reply = json.dumps(dict(request=key, choice="redact", reason="private opinion"))
        self.assertEqual(finish(d, key, job["route_pin"], reply), "automatic")
        with TemporaryDirectory() as temp:
            folder = Path(temp).resolve()
            with transaction(folder, when=NOW, loader=lambda root: d.packet) as local:
                local.state.update(d.state)
                local.latest = d.latest
            file = folder/"decision-snapshot.json"
            private = load_data(file)
            self.assertEqual(file.stat().st_mode & 0o777, 0o600)
            self.assertEqual(private["sha256"], digest(private["snapshot"]))
            rows = {r["id"]: r for r in private["snapshot"]["decisions"]}
            self.assertEqual(rows[KEY]["status"], "reviewed")
            self.assertEqual(rows[KEY]["review"]["result"], "redact")
            self.assertIsNone(rows[KEY]["result"])
            self.assertFalse(private["snapshot"]["execution_allowed"])
            shared = (folder/"shared/snapshot.json").read_text()
            for item in ("review_proof", "private opinion", "共 4 處", "review_scope"):
                self.assertNotIn(item, shared)

    def test_intermittent_missing_evidence_preserves_the_recorded_answer(self):
        desk = self.desk()
        key = request_send(desk, self.message(desk))
        job = desk.get(key)
        job["delivery"] = "sending"
        finish(desk, key, job["route_pin"], json.dumps(dict(request=key, choice="redact", reason="fixture")))
        proof = self.probes.pop(KEY)
        self.source.update(observed_at=LATE, completed_at=LATE)
        for current in (False, True):
            d = self.desk(LATE)
            record = next(r for r in d.local_snapshot()["snapshot"]["decisions"] if r["id"] == KEY)
            self.assertEqual(record["status"], "reviewed")
            self.assertEqual(record["review"]["result"], "redact")
            self.assertEqual(record["review"]["evidence_current"], current)
            self.assertFalse(record["can_request_review"])
            with self.assertRaises(Rejected):
                request_send(d, self.message(d))
            self.assertEqual(len(d.jobs), 1)
            self.probes[KEY] = proof
        self.probes[KEY] = dict(proof, tree="b"*40, hits=0, affected=0)
        self.desk(LATE)
        self.assertEqual(job["phase"], "superseded")

    def test_docs_are_pinned_and_redacted(self):
        content: dict[str, object] = dict(nameWithOwner=rules.gh.OWNER + "/" + rules.MMS)
        entries = []
        for i, name in enumerate(rules.FILES):
            doc = blob("/home/fixture-private/context" if i else "no path")
            content[f"f{i}"] = doc
            entries.append(dict(name=name, type="blob", oid=doc["oid"]))
        content["tree"] = dict(entries=entries, oid=SHA)
        with patch.object(rules.gh, "query", return_value={"r0": content}):
            result = rules.context(self.repos[rules.MMS])
            self.assertEqual(result, dict(affected=2, files=3, hits=2, tree=SHA))
            entries[0]["oid"] = SHA
            with self.assertRaises(ValueError):
                rules.context(self.repos[rules.MMS])

    def test_no_evidence_or_future_observation_cannot_issue(self):
        self.assertFalse(self.desk("2026-12-18T08:59:59+08:00").ready(KEY))
        self.probes[KEY]["hits"] = 0
        self.assertFalse(self.desk().ready(KEY))
        self.probes.clear()
        self.assertFalse(self.desk().ready(KEY))
        self.source["completed_at"] = LATE
        with self.assertRaises(ValueError):
            self.desk()
