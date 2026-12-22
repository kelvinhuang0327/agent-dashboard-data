"""Synthetic private evidence. No platform, formal database, manager, or real local path."""
import hashlib
import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tools import desk_evidence as ev, desk_rulings as rules
from tools.desk_dispatch import finish, request_send
from tools.desk_queue import Desk, Rejected, empty
from tools.desk_snapshot import digest, package
from tools.desk_transport import question
from tools.validate import _stamp, load_data

NOW = "2026-12-18T10:00:00+08:00"
EARLY = "2026-12-18T09:00:00+08:00"
LATE = "2026-12-18T10:04:00+08:00"
SHA = "a" * 40
KEY = ev.RUNS
FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "board-20261218"


def group(*rows):
    return dict(totalCount=len(rows), nodes=list(rows))


def job(index):
    return dict(number=37 + index, head=ev.SEED if index == 0 else str(index) * 40,
                merged=NOW, run=900 + index, job=1000 + index, attempt=1, success=True,
                completed=EARLY, clean=True)


class Evidence(TestCase):
    def setUp(self):
        self.packet = package(FIXTURE_ROOT)
        self.packet["sync"] = dict(online=True, source=SHA, state="ok")
        board = load_data(FIXTURE_ROOT / "data/dashboard.json")
        self.rows = {r["id"]: r for r in board["decisions"]}
        repos = {n: dict(sha=SHA, branch="main", pulls={}, open=0)
                 for n in (ev.SPS, ev.NOVELS, ev.MSA, "FamilyPlatform", "Healthy")}
        self.source = dict(raw=board, source=SHA, decisions_sha=digest(board["decisions"]), repos=repos,
                           observed_at=NOW, completed_at=NOW, refs={}, warnings=[])
        self.proof: dict = dict(main=SHA, workflow=ev.CI, rules=ev.RULES, config=ev.CONFIG, jobs=[job(i) for i in range(5)])
        self.info: dict[str, dict] = {KEY: self.proof}
        self.state = empty()
        self.state["routes"]["codex"] = "fixture"

    def desk(self, at=NOW):
        packet = deepcopy(self.packet)
        packet["rulings"] = rules.issue(self.source, packet, {"pending_v1": self.info}, 120)
        return Desk(self.state, packet, at)

    def test_five_first_attempts_restore_one_scoped_review(self):
        desk = self.desk()
        self.assertEqual([k for k in desk.rows if desk.ready(k)], [KEY])
        msg = dict(channel="manager", provider="codex", decision=KEY, version=desk.rows[KEY]["version"],
                   review_scope=desk.check(KEY)["scope"])
        request = request_send(desk, msg)
        record = desk.get(request)
        self.assertIn("5/5", question(record))
        self.assertNotIn(ev.SEED, question(record))
        record["delivery"] = "sending"
        answer = json.dumps(dict(request=request, choice="keep-if-clean", reason="synthetic"))
        self.assertEqual(finish(desk, request, record["route_pin"], answer), "automatic")
        again = self.desk()
        with self.assertRaises(Rejected):
            request_send(again, msg)
        row = next(r for r in again.local_snapshot()["snapshot"]["decisions"] if r["id"] == KEY)
        self.assertEqual((row["status"], row["review"]["result"], row["result"]),
                         ("reviewed", "keep-if-clean", None))
        self.assertFalse(again.rulings["execution_allowed"])
        self.assertEqual(len(again.jobs), 1)

    def test_three_gates_time_connection_and_unchanged_subject(self):
        self.assertFalse(self.desk(LATE).ready(KEY))
        with patch.dict(self.packet["sync"], online=False):
            self.assertFalse(self.desk().ready(KEY))
        for change in (dict(question="other"), dict(repo="Healthy"), dict(claimed_by="other"),
                       dict(owner_action_required=True), dict(depends_on=["other"]),
                       dict(target_repos=["other/" + ev.NOVELS]), dict(options=[])):
            with self.subTest(change=change), patch.dict(self.rows[KEY], change):
                self.assertFalse(self.desk().ready(KEY))

    def test_missing_repeated_failed_or_stale_evidence_blocks(self):
        for attrs in (dict(main="b" * 40), dict(workflow="b" * 40), dict(config="b" * 40), dict(rules="changed")):
            with patch.dict(self.proof, attrs):
                self.assertFalse(self.desk().ready(KEY))
        for attrs in (dict(clean=False), dict(head=ev.SEED), dict(number=37), dict(attempt=2),
                      dict(success=False), dict(merged=LATE), dict(job=1000), dict(run=900)):
            with patch.dict(self.proof["jobs"][-1], attrs):
                self.assertFalse(self.desk().ready(KEY))
        self.proof["jobs"].pop()
        self.assertIn("4/5", self.desk().check(KEY)["note"])
        self.assertFalse(self.desk().ready(KEY))

    def test_reported_progress_neither_unlocks_nor_overrules_actions(self):
        row = self.rows[KEY]
        with patch.dict(row, question=row["question"].replace("2/5", "5/5")):
            self.assertTrue(self.desk().ready(KEY))
            self.proof["jobs"].pop()
            self.assertFalse(self.desk().ready(KEY))

    def test_actual_job_is_required_even_when_merged(self):
        run = dict(databaseId=9, runAttempt=1, event="pull_request", workflow=dict(name="CI"))
        check = dict(name="e2e", databaseId=1, conclusion="SUCCESS", startedAt=EARLY, completedAt=NOW)
        jobs = group(check)
        suite = dict(workflowRun=run, checkRuns=jobs)
        commit = dict(oid=SHA, checkSuites=group(suite))
        pr = dict(commits=group(dict(commit=commit)), createdAt=EARLY, mergedAt=NOW)
        self.assertTrue(ev.series_job(pr, SHA)["clean"])
        for obj, change in ((run, dict(runAttempt=2)), (run, dict(event="push")), (check, dict(name="unit")),
                            (check, dict(conclusion="SKIPPED")), (check, dict(completedAt=LATE)),
                            (commit, dict(checkSuites=group(suite, suite)))):
            with patch.dict(obj, change):
                self.assertFalse(ev.series_job(pr, SHA)["clean"])
        with patch.dict(jobs, totalCount=2), self.assertRaises(ValueError):
            ev.series_job(pr, SHA)
        with self.assertRaises(ValueError):
            ev.series_job(pr, "b" * 40)

    def test_include_seed_and_fail_closed_on_partial_history(self):
        prs = [dict(number=j["number"], headRefOid=j["head"], mergedAt=NOW) for j in self.proof["jobs"]]
        index: dict = dict(ledger={}, ci=ev.CI, cfg=ev.CONFIG, recent=group(*reversed(prs)))
        data = {}
        for i, pr in enumerate(prs):
            data[f"p{i}"] = dict(pr, state="MERGED", baseRefName="main")
            data[f"c{i}"], data[f"w{i}"] = ev.CONFIG, ev.CI
        with (patch.object(ev, "pinned", side_effect=[index, data, index]),
              patch.object(ev.gh, "blob_bytes", return_value=b"rule"),
              patch.object(ev, "RULES", hashlib.sha256(b"rule").hexdigest()),
              patch.object(ev, "blob_id", side_effect=lambda value: value),
              patch.object(ev, "series_job", return_value={"clean": True})):
            self.assertEqual([r["number"] for r in ev.series(SHA)["jobs"]], [37, 38, 39, 40, 41])
            index["recent"]["totalCount"] += 1
            with self.assertRaises(ValueError):
                ev.series(SHA)

    def test_workflow_candidate_is_not_an_assignment(self):
        filename = "private-action-name.yml"
        pr = dict(number=1, headRefOid=SHA, files=group(dict(path=".github/workflows/" + filename)))
        row = dict(nameWithOwner=ev.gh.OWNER + "/" + ev.SPS, defaultBranchRef=dict(name="main", target=dict(oid=SHA)),
                   prs=group(pr))
        repos = {ev.SPS: dict(open=1, branch="main", sha=SHA)}
        with patch.object(ev.gh, "query", return_value={"r0": row}):
            scan = ev.workflow_changes(repos)
            self.assertEqual(len(scan["candidates"]), 1)
            self.assertNotIn(filename, json.dumps(scan))
            self.info[ev.WORKFLOW] = scan
            self.assertFalse(self.desk().ready(ev.WORKFLOW))
            with patch.dict(pr["files"], totalCount=2), self.assertRaises(ValueError):
                ev.workflow_changes(repos)

    def test_partial_mac_read_does_not_open_gates_or_leak_private_fields(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            base = root / ev.MSA
            leases = base / ".task-data/_scratch/space-leases"
            leases.mkdir(parents=True)
            for name, until in (("old", EARLY), ("new", LATE)):
                (leases / (name + ".json")).write_text(json.dumps(dict(expires_at=until, paths=["private-marker"])))
            stats = ev.disk(base, _stamp(NOW))
            self.assertEqual((stats["expired"], stats["unexpired"]), (1, 1))
            log = base / "data/databases/MERGE_CHANGELOG.jsonl"
            log.parent.mkdir(parents=True)
            log.write_text(json.dumps(dict(operation="chain_multi_version_cohorts_terminal_evidence",
                                           chained_cohorts=12, retired_versions=11, activated_terminals=9,
                                           skipped_cohorts=2, time_utc=EARLY, authorization="private-marker")))
            self.info.update(history=ev.history(base), **{ev.MSA + "-disk": stats})
            desk = self.desk()
            for key in (*ev.NEXT, *ev.DRILLS, ev.PATCH, ev.WORKFLOW):
                self.assertFalse(desk.ready(key))
                self.assertTrue(desk.check(key)["next_step"])
            self.assertNotIn("private-marker", json.dumps(desk.rulings))
            self.assertNotIn("chained_cohorts", json.dumps(desk.view()))
            self.assertNotIn("free_bytes", json.dumps(desk.view()))
            (leases / "other.json").symlink_to(leases / "old.json")
            with self.assertRaises(ValueError):
                ev.disk(base, _stamp(NOW))

    def test_later_lineage_receipt_expires_when_database_or_log_changes(self):
        with TemporaryDirectory() as temp:
            workspace = Path(temp).resolve()
            db = workspace / ev.MSA / "data/databases/replay-backfill.sqlite3"
            db.parent.mkdir(parents=True)
            db.write_bytes(b"synthetic")
            st = db.stat()
            body = dict(format=1, lottery="BIG_LOTTO", db_stat=[st.st_size, st.st_mtime_ns, st.st_ino], log_sha256="a" * 64,
                        latest=NOW, sha256="b" * 64, cohorts=141, new=110, extended=31, retired=321, rows=460)
            log = dict(log="a" * 64, chain_time=NOW, chained=141, activated=110, retired=321)
            record = dict(body=body, sha256=digest(body))
            receipt = ev.checked_lineage(workspace, record, log)
            self.assertEqual((receipt["cohorts"], receipt["extended"]), (141, 31))
            with patch.dict(log, log="c" * 64), self.assertRaises(ValueError):
                ev.checked_lineage(workspace, record, log)
            db.write_bytes(b"different synthetic contents")
            with self.assertRaises(ValueError):
                ev.checked_lineage(workspace, record, log)

    def test_lineage_must_pair_distinct_executions_and_match_manifest_bytes(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            folder = root / "replay-lineage-terminal-evidence"
            folder.mkdir()
            manifest = folder / "run-manifest-a.json"
            manifest.write_text("{}")
            record = dict(lottery_type="POWER_LOTTO", strategy_id="private-marker", strategy_version="v0",
                          execution_version="a", terminal_execution_version="b",
                          terminal_run_manifest_sha256=hashlib.sha256(b"{}").hexdigest())
            first = folder / "prior-identity-1.json"
            first.write_text(json.dumps(record))
            result = ev.lineage(root)
            self.assertEqual(result["power"], 1)
            self.assertNotIn("private-marker", json.dumps(result))
            manifest.write_text("[]")
            with self.assertRaises(ValueError):
                ev.lineage(root)
            manifest.write_text("{}")
            (folder / "prior-identity-2.json").write_text(first.read_text())
            with self.assertRaises(ValueError):
                ev.lineage(root)

    def test_failure_of_one_probe_cannot_close_unrelated_review(self):
        with (patch.object(ev, "pinned", side_effect=OSError("private-marker")),
              patch.object(ev, "series", return_value=self.proof)):
            self.info = ev.collect(self.source, self.rows, None)
        self.assertTrue(self.desk().ready(KEY))
        self.assertFalse(self.desk().ready(ev.PATCH))
        self.assertNotIn("private-marker", str(self.source["warnings"]))

    def test_stage_ignores_untrusted_path_and_never_confers_approval(self):
        with TemporaryDirectory() as temp:
            scratch = Path(temp).resolve()
            folder = scratch / "bl77-cloud-v2"
            folder.mkdir()
            manifest = dict(task_id="BL77-biglotto-structural-cloud-replay", lottery_types=["BIG_LOTTO"],
                            db_path="/private-marker", db_sha256="a" * 64,
                            strategies=[dict(strategy_id=i) for i in ("a", "b_layout", "a_layout")])
            (folder / "MERGE_PENDING.json").write_text(json.dumps(manifest))
            with self.assertRaises(ValueError):
                ev.stage(scratch)
            (folder / "replay.sqlite3").write_bytes(b"synthetic")
            self.info["stage"] = result = ev.stage(scratch)
            self.assertEqual((result["strategies"], result["layout"], result["pairs"]), (3, 2, 1))
            self.assertNotIn("private-marker", str(result))
            self.assertFalse(self.desk().ready(ev.V2))
