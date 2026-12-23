"""Private reconciliation of the original P2 cohort list against L1 and the formal readback.

A completed historical operation retires the question about executing it. This module
cannot authorize an action. No replay database is opened, including on a refresh.
"""
import hashlib
import re
from collections import Counter

from .desk_github import decode
from .desk_rounds import read
from .desk_snapshot import digest

REGISTER = "chain-verification.json"
KEY = "mac-chain-execute"
MSA = "MathStatisticalAnalysis"
COUNTS = {"DAILY_539": 62, "POWER_LOTTO": 23}
P2 = "p2-539-power-stage-all-20261213"
PLAN = "l1r-chain-terminal-evidence-takeover/lineage-preview.fresh.log"
SNAPSHOT = "ov-chain-verify-20261216/after.json"
SOURCES = ("next-round-20261214/a4r-684-reacceptance-after-p2.txt",
           "next-round-20261215/l1-chain-terminal-evidence.txt", PLAN) + tuple(
    f"{P2}/{lot}/{filename}.json" for lot in COUNTS for filename in ("inventory", "comparison"))


def require(condition):
    if not condition:
        raise ValueError("unmatched P2 evidence")


def snapshot_stat(file):
    require(file.is_absolute() and file.resolve() == file and file.is_file())
    st = file.stat()
    require(0 < st.st_size <= 80_000_000)
    return [st.st_size, st.st_mtime_ns, st.st_ino]


def inputs(workspace):
    root = workspace / MSA
    scratch = root / ".task-data/_scratch"
    docs = [read(scratch / name) for name in SOURCES]
    # Only the original import and execution records are material. Later batches may append.
    log = read(root / "data/databases/MERGE_CHANGELOG.jsonl")[0].splitlines()
    rows = [decode(s) for s in log[:11]]
    event = rows[10]
    require(event["operation"] == "chain_multi_version_cohorts_terminal_evidence"
            and [event[k] for k in ("chained_cohorts", "activated_terminals", "retired_versions",
                                    "skipped_cohorts")] == [116, 110, 214, 92])
    pin = digest([[ref["sha"] for _, ref in docs], rows, snapshot_stat(scratch / SNAPSHOT)])
    return pin, rows, {k: text for k, (text, _) in zip(SOURCES, docs)}


def originals(lot, inventory, comparison):
    require(inventory["lottery_type"] == lot)
    ids = [r["strategy_id"] for r in comparison["original_api"] if r["window"] == "FULL"]
    require(len(ids) == len(set(ids)) == COUNTS[lot])
    return {(lot, i, inventory["strategies"][i]["strategy_version"]) for i in ids}


def check_plan(text, wanted):
    blocks = {}
    for row in text.splitlines():
        kind, _, data = row.partition(" ")
        if kind not in ("ACTIVATE", "RETIRE", "EFFECTIVE"):
            continue
        parts = data.split("|")
        key = tuple(parts[:3])
        if key[0] in COUNTS:
            require(key in wanted and kind not in blocks.setdefault(key, {}))
            blocks[key][kind] = parts[3:]
    require(set(blocks) == wanted)
    return blocks


def verify_rows(wanted, plan, results, receipts, runs):
    """Join by lottery, strategy, version, run, execution and the two evidence hashes."""
    require(len(receipts) == len(wanted))
    index = {(lot, ident): (prior, manifest) for lot, ident, prior, manifest in receipts}
    require(len(index) == len(wanted))
    checked = []
    for key in sorted(wanted):
        lot, strategy, version = key
        ident = digest(key)
        prior, manifest = index[lot, ident]
        group = plan[key]
        new, run, manifest_field = group["ACTIVATE"]
        old, *_, prior_field = group["RETIRE"]
        require(old and new and old != new and group["EFFECTIVE"] == [new]
                and run == "run=" + runs[lot] and manifest_field == "sha256=" + manifest
                and prior_field == "sha256=" + prior)
        # The same strategy may also appear under another history window.
        row, = [r for r in results[lot + "/FULL"]
                if (r["strategy_id"], r["strategy_version"], r["run_id"]) == (strategy, version, runs[lot])]
        require(row["execution_version"] == new and row["evaluated"] == 750 and row["missing"] == 0
                and row["unknown"] == 0 and row["rate"] is not None and row["ranking_exclusion_reason"] is None
                and type(row["rank"]) is int and row["rank"] > 0)
        checked.append(dict(lottery=lot, identity=ident, prior=prior, manifest=manifest,
                            run=runs[lot], execution=new, previous=old, evaluated=row["evaluated"]))
    return checked


def original_plan(rows, docs):
    wanted = set()
    runs = {}
    for lot, i in (("DAILY_539", 7), ("POWER_LOTTO", 6)):
        require(rows[i]["task_id"] == "p2-539-power-stage-all")
        runs[lot], = rows[i]["run_ids"]
        wanted.update(originals(lot, decode(docs[f"{P2}/{lot}/inventory.json"]),
                                decode(docs[f"{P2}/{lot}/comparison.json"])))
    require(len(set(runs.values())) == 2)
    plan = check_plan(docs[PLAN], wanted)
    effective = Counter(s.split("|")[0] for s in docs[PLAN].splitlines() if s.startswith("EFFECTIVE "))
    require(effective == {"EFFECTIVE DAILY_539": 62, "EFFECTIVE POWER_LOTTO": 23, "EFFECTIVE BIG_LOTTO": 31})
    return wanted, plan, runs


def receipt_files(scratch):
    """Derive the 87 evidence filenames using MSA's own identity convention. Ignore other batches."""
    _, rows, docs = inputs(scratch.parents[2])
    wanted, plan, runs = original_plan(rows, docs)
    folder = scratch / "replay-lineage-terminal-evidence"
    manifests = {}
    for lot, run in runs.items():
        name = hashlib.sha256(run.encode()).hexdigest()
        manifests[lot] = read(folder / f"run-manifest-{name}.json")[1]["sha"]
    pairs = []
    for key in sorted(wanted):
        lot = key[0]
        old = plan[key]["RETIRE"][0]
        name = hashlib.sha256("\0".join((*key, old)).encode()).hexdigest()
        raw, ref = read(folder / f"prior-identity-{name}.json")
        source = decode(raw)
        require((source["lottery_type"], source["strategy_id"], source["strategy_version"]) == key
                and source["terminal_run_manifest_sha256"] == manifests[lot]
                and source["execution_version"] == old != source["terminal_execution_version"]
                and plan[key]["EFFECTIVE"] == [source["terminal_execution_version"]])
        pairs.append([lot, digest(key), ref["sha"], manifests[lot]])
    return dict(fingerprint=digest(sorted(pairs)), daily=COUNTS["DAILY_539"], power=COUNTS["POWER_LOTTO"])


def reconcile(workspace, decision, audit, expected_snapshot):
    """One-time independent check. Return an aggregate register and a private per-row report."""
    before, rows, docs = inputs(workspace)
    require(decision["id"] == KEY and decision["repo"] == MSA and decision["status"] == "pending"
            and decision["question"] == "MSA：是否執行 85 組正式串接？")
    wanted, plan, runs = original_plan(rows, docs)
    pairs = audit["pairs"]
    require(audit["lineage_rows"] == 2 * len(wanted) and audit["group_counts"] == COUNTS
            and audit["matched_clone_files"] == audit["files"] == len({sha for p in pairs for sha in p[2:]})
            and digest(sorted(pairs)) == audit["fingerprint"])
    raw = (workspace / MSA / ".task-data/_scratch" / SNAPSHOT).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == expected_snapshot)
    checked = verify_rows(wanted, plan, decode(raw)["rankings"], pairs, runs)
    require(inputs(workspace)[0] == before)
    body = dict(format=1, scope=digest(decision), inputs=before, lineage=audit["fingerprint"],
                readback=expected_snapshot, checked=digest(checked), counts=COUNTS, executed_at=rows[10]["time_utc"])
    return dict(body=body, sha256=digest(body)), checked


def registered(workspace, decision, record, lineage):
    """Validate local evidence on every observation without reading the large snapshot again."""
    body = record["body"]
    require(record["sha256"] == digest(body) and body["format"] == 1 and body["scope"] == digest(decision)
            and decision["id"] == KEY and decision["repo"] == MSA and body["counts"] == COUNTS
            and all(re.fullmatch("[0-9a-f]{64}", body[k]) for k in ("readback", "checked", "lineage"))
            and lineage == dict(fingerprint=body["lineage"], daily=62, power=23))
    pin, log, _ = inputs(workspace)
    require(pin == body["inputs"] and log[10]["time_utc"] == body["executed_at"])
    return dict(receipt=record["sha256"], lineage=body["lineage"], readback=body["readback"],
                executed_at=body["executed_at"], scope=body["scope"], counts=COUNTS)
