"""Offline regression tests. All network responses, workspace paths and clocks are isolated."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from adapters.codex import from_report
from tools import desk_github as gh, desk_sync as sync
from tools.desk_handoffs import CONFIG, private_sources
from tools.desk_queue import Desk, empty, transaction
from tools.desk_snapshot import package
from tools.validate import load_data

NOW = "2026-12-18T09:01:00+08:00"
NEXT = "2026-12-18T09:03:00+08:00"
END = "2026-12-18T09:05:00+08:00"
FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "board-20261218"
DASH = gh.DASH
PIN = "1" * 40


def blob(obj):
    raw = json.dumps(obj, ensure_ascii=False).encode()
    return dict(text=raw.decode(), byteSize=len(raw), isTruncated=False,
                oid=hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest())


class ReadOnlySync(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        sync.save(self.folder / CONFIG, dict(repos=["Alpha", DASH], workspace=str(self.folder)))
        sync.save(self.folder / sync.SETTINGS, dict(format=1, enabled=True, interval_seconds=120))
        self.root = FIXTURE_ROOT
        self.board = load_data(self.root / "data/dashboard.json")
        self.ledger = load_data(self.root / "data/progress-evidence.json")
        self.legacy = load_data(self.root / "views/legacy.json")
        self.event = from_report("STATUS: PASS", task_id="alpha-work", attempt=1, repo="Alpha",
                                 source_ref="report:alpha-1", observed_at=NOW,
                                 published_at=NOW, summary="單項測試完成")

    def files(self):
        return dict(board=blob(self.board), ledger=blob(self.ledger), legacy=blob(self.legacy))

    def query(self, fields):
        self.assertEqual(len(fields), 2)
        for field in fields:
            self.assertNotIn("mutation", field)
        base: list[dict[str, object]] = [{"nameWithOwner": gh.OWNER + "/" + name} for name in ("Alpha", DASH)]
        if "defaultBranchRef" in fields[0]:
            for row in base:
                row.update(defaultBranchRef=dict(name="main", target={"oid": PIN}), pullRequests={"totalCount": 3})
        else:
            self.assertIn(PIN + ":data/dashboard.json", fields[1])
            self.assertIn(PIN + ":data/progress-evidence.json", fields[1])
            self.assertIn(PIN + ":handoff.json", fields[0])
            base[0].update(handoff=blob([self.event, self.event]))
            base[1].update(handoff=None, **self.files())
        return {"r0": base[0], "r1": base[1]}

    def run_at(self, at=NOW):
        with patch.object(sync, "utc", return_value=at), patch.object(gh, "query", self.query):
            return sync.refresh(self.folder, self.root)

    def view(self, at=NOW):
        return sync.active(self.root, self.folder, at)

    def update(self):
        self.board.update(updated_at="2026-12-18T09:00:00+08:00", stale_at="2026-12-18T10:00:00+08:00")
        row = next(d for d in self.board["decisions"] if d["status"] == "pending")
        row["question"] = "合成測試題，是否保留此項？"
        return row

    def test_exact_legacy_overlay_reverts_only_legacy_timestamp(self):
        baseline = package(self.root)
        self.board.update(updated_at=NOW, pending_decisions=[], decision_counts={"pending": 12})
        self.assertEqual(self.run_at(), "ok")
        p = self.view()
        self.assertTrue(p["sync"]["overlay"])
        self.assertEqual(p["sha256"], baseline["sha256"])
        self.assertFalse(Desk(empty(), p, NOW).fresh)
        self.update()
        with self.assertRaises(ValueError):
            gh.decisions(self.root, self.files())

    def test_new_version_appears_without_restart_and_private_data_stays_private(self):
        self.assertEqual(self.run_at(), "ok")
        old = self.view()
        row = self.update()
        self.assertEqual(self.run_at(NEXT), "ok")
        with transaction(self.folder, when=NEXT) as desk:
            self.assertNotEqual(old["sha256"], desk.packet["sha256"])
            self.assertEqual(desk.rows[row["id"]]["question"], row["question"])
            self.assertTrue(desk.fresh)
            self.assertIn("sync", desk.view(private=True)["private"])
            self.assertNotIn("private", desk.view())
        body = (self.folder / "shared/snapshot.json").read_text()
        for item in ("alpha-work", "decisions_sha", "github-health", "pulls", "github-observation"):
            self.assertNotIn(item, body)

    def test_bad_clock_or_rollback_retains_last_verified_version(self):
        self.update()
        self.assertEqual(self.run_at(), "ok")
        before = (self.folder / sync.CACHE).read_bytes()
        self.board.update(updated_at="2026-12-18T11:00:00+08:00", stale_at="2026-12-18T12:00:00+08:00")
        self.assertEqual(self.run_at(NEXT), "invalid")
        self.board = load_data(self.root / "data/dashboard.json")
        self.assertEqual(self.run_at(END), "invalid")
        self.assertEqual((self.folder / sync.CACHE).read_bytes(), before)
        self.assertFalse(self.view(END)["sync"]["online"])

    def test_new_pending_item_and_remote_retry_arrive_in_same_read(self):
        self.assertEqual(self.run_at(), "ok")
        first = self.view()["snapshot"]["decisions"]
        template = self.update()
        key = "demo-pending"
        self.board["decisions"].append(dict(template, id=key, decision_file=f"decisions/{key}.md"))
        self.event = from_report("STATUS: PASS", task_id="alpha-work", attempt=2, repo="Alpha",
                                 source_ref="report:alpha-2", observed_at=NEXT,
                                 published_at=NEXT, summary="第二次回報")
        self.assertEqual(self.run_at(NEXT), "ok")
        p = self.view(NEXT)
        current = p["snapshot"]["decisions"]
        self.assertEqual(len(current), len(first)+1)
        self.assertEqual([(r["repo"], r["status"]) for r in current if r["id"] == key],
                         [(template["repo"], "pending")])
        feed = private_sources(self.folder, p["snapshot"]["reports"], exports=p["exports"])
        if feed is None:
            self.fail("no private sources")
        self.assertEqual([r["attempt"] for r in feed["rows"] if r["code"] == "alpha-work"], [2])

    def test_failed_poll_does_not_renew_cache_or_authorize_review(self):
        self.update()
        self.assertEqual(self.run_at(), "ok")
        before = self.view()
        self.assertTrue(Desk(empty(), before, NOW).fresh)
        with patch.object(sync, "utc", return_value=NEXT), patch.object(gh, "query", side_effect=OSError):
            self.assertEqual(sync.refresh(self.folder), "offline")
        after = self.view(NEXT)
        self.assertEqual(after["sha256"], before["sha256"])
        self.assertEqual(after["sync"]["observed_at"], NOW)
        self.assertEqual(after["sync"]["state"], "offline")
        self.assertFalse(Desk(empty(), after, NEXT).fresh)
        self.assertEqual(self.view(END)["sync"]["state"], "late")

    def test_remote_handoff_deduplicated_and_bound_to_repo_and_clock(self):
        self.assertEqual(self.run_at(), "ok")
        p = self.view()
        for online in (True, False):
            feed = private_sources(self.folder, p["snapshot"]["reports"], exports=p["exports"], online=online)
            if feed is None:
                self.fail("no private sources")
            rows = [r for r in feed["rows"] if r["repo"] == "Alpha"]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["offline"], not online)
            self.assertEqual(rows[0]["state"], "reported")
            self.assertTrue(rows[0]["refs"][-1]["remote"])
        self.event["repo"] = DASH
        self.assertEqual(self.run_at(NEXT), "ok")
        self.assertNotIn("Alpha", self.view(NEXT)["exports"])
        self.assertTrue(self.view(NEXT)["sync"]["warnings"])

    def test_timer_coalesces_and_can_be_disabled(self):
        self.assertEqual(self.run_at(), "ok")
        self.assertEqual(self.run_at(), "skipped")
        with patch.object(sync.subprocess, "Popen") as launch:
            with patch.object(sync, "utc", return_value=NOW):
                sync.schedule(self.folder)
            launch.assert_not_called()
            with patch.object(sync, "utc", return_value=NEXT):
                sync.schedule(self.folder)
            launch.assert_called_once()
            sync.save(self.folder / sync.SETTINGS, {"enabled": False})
            sync.schedule(self.folder)
            launch.assert_called_once()
        self.assertNotIn("sync", self.view())

    def test_heartbeat_preserves_form_etag_but_updates_clock(self):
        self.assertEqual(self.run_at(), "ok")
        a = Desk(empty(), self.view(), NOW).view(private=True)["private"]
        self.assertEqual(self.run_at(NEXT), "ok")
        b = Desk(empty(), self.view(NEXT), NEXT).view(private=True)["private"]
        self.assertEqual(a["etag"], b["etag"])
        self.assertNotEqual(a["sync"]["completed_at"], b["sync"]["completed_at"])

    def test_corrupt_cache_cannot_supersede_a_review_or_replace_shared_copy(self):
        row = self.update()
        self.assertEqual(self.run_at(), "ok")
        # Import an existing job from before per-question checks were enabled.
        with transaction(self.folder, when=NOW) as desk:
            previous = Desk(desk.state, {"snapshot": desk.data, "sha256": desk.packet["sha256"]}, NOW)
            previous.queue(dict(decision=row["id"], version=desk.rows[row["id"]]["version"],
                                channel="mac", provider="codex"))
        shared = self.folder / "shared/snapshot.json"
        before = shared.read_bytes()
        sync.save(self.folder / sync.CACHE, {"sha256": "bad"})
        with transaction(self.folder, when=NEXT) as desk:
            self.assertFalse(desk.fresh)
            self.assertNotEqual(desk.jobs[0]["phase"], "superseded")
        self.assertEqual(shared.read_bytes(), before)

    def test_untrusted_repo_or_blob_rejected(self):
        with self.assertRaises(ValueError):
            gh.field(0, 'Bad"){viewer{id}}', "")
        for bad in ({"oid": "0"*40}, {"byteSize": 0}, {"isTruncated": True}):
            with self.assertRaises(ValueError):
                gh.content({**blob(self.board), **bad})

    def test_pr_metadata_cannot_turn_into_a_task_or_a_ruling(self):
        rows = [dict(repo="Alpha", status="pending", id="x", question="看 #12 和 #12"),
                dict(repo="Beta", status="pending", id="y", question="看 #9")]
        nums, refs = gh.tracked(rows, {"rows": [{"changes": ["Alpha #7 · was open"]}]}, ["Alpha"])
        self.assertEqual(nums, {"Alpha": {7, 12}})
        self.assertEqual(refs, {"x": [["Alpha", 12]]})
        for state in ("OPEN", "MERGED", "CLOSED"):
            remote = gh.pull(dict(number=12, isDraft=False, headRefOid=PIN, state=state), 12)
            self.assertEqual(remote["state"], state)
            self.assertEqual(rows[0]["status"], "pending")
