"""Synthetic reconciliation. No live data, database connection or platform calls."""
import hashlib
import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tools import desk_chain as chain, desk_evidence as ev, desk_rulings as rules
from tools.desk_dispatch import request_send
from tools.desk_queue import Desk, Rejected, empty
from tools.desk_snapshot import digest, package
from tools.validate import load_data

NOW = "2026-12-18T09:00:00+08:00"
LOT = "DAILY_539"
FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "board-20261218"


class ChainEvidence(TestCase):
    def setUp(self):
        pool = TemporaryDirectory()
        self.addCleanup(pool.cleanup)
        self.workspace = Path(pool.name).resolve()
        root = self.workspace / chain.MSA
        self.scratch = root / ".task-data/_scratch"
        self.scratch.mkdir(parents=True)
        self.decision = next(r for r in load_data(FIXTURE_ROOT / "data/dashboard.json")["decisions"] if r["id"] == chain.KEY)
        self.log = root / "data/databases/MERGE_CHANGELOG.jsonl"
        self.log.parent.mkdir(parents=True)
        history: list[dict] = [{} for _ in range(11)]
        history[10] = dict(operation="chain_multi_version_cohorts_terminal_evidence",
                           chained_cohorts=116, activated_terminals=110, retired_versions=214,
                           skipped_cohorts=92, time_utc=NOW)
        rows, pairs, plan = {}, [], []
        for name in chain.SOURCES:
            self.put(name, "fixture")
        for lot, size in chain.COUNTS.items():
            run = digest(lot)
            history[7 if lot == LOT else 6] = dict(task_id="p2-539-power-stage-all", run_ids=[run])
            strategies, original = {}, []
            results = rows[lot + "/FULL"] = []
            for i in range(size):
                key = [lot, f"synthetic-{i}", "v1"]
                strategies[key[1]] = dict(strategy_version="v1")
                original.append(dict(strategy_id=key[1], window="FULL"))
                prior, manifest = digest(key + ["old"]), digest(run)
                pairs.append([lot, digest(key), prior, manifest])
                ident = "|".join(key)
                plan.extend([f"ACTIVATE {ident}|new|run={run}|sha256={manifest}",
                             f"RETIRE {ident}|old|sha256={prior}", f"EFFECTIVE {ident}|new"])
                results.append(dict(strategy_id=key[1], strategy_version="v1", run_id=run,
                                    execution_version="new", evaluated=750, missing=0, unknown=0,
                                    rank=i + 1, rate=0.5, ranking_exclusion_reason=None))
            results.append(dict(results[0], run_id="unrelated", evaluated=890))
            self.put(f"{chain.P2}/{lot}/inventory.json", json.dumps(dict(lottery_type=lot, strategies=strategies)))
            self.put(f"{chain.P2}/{lot}/comparison.json", json.dumps(dict(original_api=original)))
        self.log.write_text("\n".join(map(json.dumps, history)) + "\n")
        self.put(chain.PLAN, "\n".join(plan + [f"EFFECTIVE BIG_LOTTO|{n}|v|new" for n in range(31)]))
        self.audit: dict = dict(pairs=pairs, matched_clone_files=87, files=87, group_counts=chain.COUNTS,
                                lineage_rows=170, fingerprint=digest(sorted(pairs)))
        self.live = dict(fingerprint=self.audit["fingerprint"], daily=62, power=23)
        self.results = rows
        self.record, self.checked = self.reconcile()

    def put(self, name, content):
        file = self.scratch / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content)

    def reconcile(self):
        snapshot = json.dumps(dict(rankings=self.results))
        self.put(chain.SNAPSHOT, snapshot)
        return chain.reconcile(self.workspace, self.decision, self.audit, hashlib.sha256(snapshot.encode()).hexdigest())

    def verified(self):
        return chain.registered(self.workspace, self.decision, self.record, self.live)

    def test_only_verified_original_scope_retires_one_question(self):
        self.assertEqual(len(self.checked), 85)
        proof = self.verified()
        self.assertNotIn("synthetic-", json.dumps(proof))
        packet = package(FIXTURE_ROOT)
        board = load_data(FIXTURE_ROOT / "data/dashboard.json")
        source = dict(raw=board, source="f"*40, refs={}, decisions_sha=digest(board["decisions"]),
                      observed_at=NOW, completed_at=NOW, repos={chain.MSA: dict(sha="f"*40, branch="main")})
        probes = {"pending_v1": {"verified_chain": proof}}
        packet["rulings"] = rules.issue(source, packet, probes, 120)
        packet["sync"] = dict(online=True, state="ok")
        desk = Desk(empty(), packet, NOW)
        rows = {r["id"]: r for r in desk.local_snapshot()["snapshot"]["decisions"]}
        row = rows[chain.KEY]
        self.assertEqual((row["source_status"], row["status"], row["result"]), ("pending", "ended", None))
        self.assertFalse(row["can_request_review"])
        self.assertIn("不重跑", row["check"]["note"])
        self.assertEqual(rows[ev.RANK]["status"], "pending")
        with self.assertRaises(Rejected):
            request_send(desk, dict(channel="manager", decision=chain.KEY))
        probes["pending_v1"].clear()
        retry = rules.issue(source, packet, probes, 120)
        self.assertEqual(retry["items"][chain.KEY]["state"], "missing")

    def test_later_chain_is_reported_separately_without_reopening_original(self):
        proof = self.verified()
        info = {"verified_chain": proof, "history": {"chained": 141, "chain_time": "2026-12-18T10:00:00+08:00"}}
        repo = {"sha": "f" * 40}
        prior = ev.mac(chain.KEY, repo, info, self.decision)
        self.assertEqual(prior["state"], "ended")
        rank = ev.mac(ev.RANK, repo, info, {})
        self.assertEqual(rank["state"], "missing")
        self.assertIn("另有 141 組", rank["note"])
        info["history"]["chain_time"] = NOW
        self.assertNotIn("另有 141 組", ev.mac(ev.RANK, repo, info, {})["note"])

    def test_mismatched_or_duplicated_row_cannot_substitute_for_750_draw_scope(self):
        first = self.results[LOT + "/FULL"][0]
        for changes in (dict(run_id="other"), dict(strategy_version="v2"), dict(evaluated=749),
                        dict(rank=None), dict(execution_version="old"), dict(missing=1)):
            with self.subTest(changes=changes), patch.dict(first, changes), self.assertRaises(ValueError):
                self.reconcile()
        self.results[LOT + "/FULL"].append(deepcopy(first))
        with self.assertRaises(ValueError):
            self.reconcile()

    def test_same_totals_cannot_mask_swapped_receipts(self):
        a, b = self.audit["pairs"][:2]
        a[2], b[2] = b[2], a[2]
        self.audit["fingerprint"] = digest(sorted(self.audit["pairs"]))
        with self.assertRaises(ValueError):
            self.reconcile()

    def test_recheck_only_the_original_receipt_files(self):
        _, history, docs = chain.inputs(self.workspace)
        wanted, _, runs = chain.original_plan(history, docs)
        folder = self.scratch / "replay-lineage-terminal-evidence"
        folder.mkdir()
        manifests, expected = {}, []
        for lot, run in runs.items():
            data = json.dumps({"synthetic": run}).encode()
            manifests[lot] = hashlib.sha256(data).hexdigest()
            name = hashlib.sha256(run.encode()).hexdigest()
            (folder / f"run-manifest-{name}.json").write_bytes(data)
        for key in wanted:
            lot, strategy, version = key
            data = json.dumps(dict(lottery_type=lot, strategy_id=strategy, strategy_version=version,
                                   terminal_run_manifest_sha256=manifests[lot], execution_version="old",
                                   terminal_execution_version="new")).encode()
            name = hashlib.sha256("\0".join((*key, "old")).encode()).hexdigest()
            (folder / f"prior-identity-{name}.json").write_bytes(data)
            expected.append([lot, digest(key), hashlib.sha256(data).hexdigest(), manifests[lot]])
        (folder / "prior-identity-unrelated.json").write_text("different batch")
        self.assertEqual(chain.receipt_files(self.scratch)["fingerprint"], digest(sorted(expected)))
        next(folder.glob("run-manifest-*.json")).write_text("{}")
        with self.assertRaises(ValueError):
            chain.receipt_files(self.scratch)

    def test_new_events_do_not_replace_old_evidence_but_edits_are_detected(self):
        before = self.verified()
        with self.log.open("a") as stream:
            stream.write('{"unrelated":true}\n')
        self.assertEqual(before, self.verified())
        for obj, change in ((self.live, dict(fingerprint="0"*64)), (self.decision, dict(question="another batch")),
                            (self.record, dict(sha256="1"*64))):
            with patch.dict(obj, change), self.assertRaises(ValueError):
                self.verified()
        self.put(chain.PLAN, "different identities")
        with self.assertRaises(ValueError):
            self.verified()

    def test_changed_snapshot_or_missing_manifest_cannot_close(self):
        self.put(chain.SNAPSHOT, "{}")
        with self.assertRaises(ValueError):
            self.verified()
        self.audit["matched_clone_files"] = 86
        with self.assertRaises(ValueError):
            self.reconcile()

    def test_historical_ui_comparison_must_cover_each_lottery_and_window(self):
        name = "ui1-official-ranking-page-parity-20261216/comparison-summary.json"
        rows = [dict(lottery=lot, window=period, page_rows=2, acceptance_rows=2, acceptance_matches=2)
                for lot in chain.COUNTS for period in ("FULL", "RECENT_50")]
        self.put(name, json.dumps(rows))
        self.assertEqual(ev.page_comparison(self.scratch)["matches"], 8)
        rows[-1] = rows[0]
        self.put(name, json.dumps(rows))
        with self.assertRaises(ValueError):
            ev.page_comparison(self.scratch)
