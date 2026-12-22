#!/usr/bin/env python3
"""Read-only reconciliation of independent task and acceptance ledgers."""
import argparse
import json
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data"
UNITS = {"seven-repo-88": "task", "formal-acceptance-gates": "gate"}
GATE_REPOS = {"MathStatisticalAnalysis", "MatchAnalysis", "MoneyMarketStrategies",
              "number-pattern-research", "InnovativeNovels", "Healthy", "FamilyPlatform"}
ACTIVE = {"done", "pending", "not_started", "blocked", "failed"}
EXCLUDED = {"skipped", "superseded"}
STATES = ACTIVE | EXCLUDED | {"unknown"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unique(pairs):
    obj = {}
    for key, value in pairs:
        require(key not in obj, f"duplicate key: {key}")
        obj[key] = value
    return obj


def label(value, field):
    require(isinstance(value, str) and value.strip() == value and value
            and value.lower() not in {"unknown", "tbd", "n/a"}, f"invalid {field}")
    return value


def index(rows):
    require(isinstance(rows, list), "expected array")
    return unique((label(row["id"], "id"), row) for row in rows)


def counts(row):
    done, total = row["done"], row["total"]
    require(type(done) is int and type(total) is int and 0 <= done <= total and total > 0,
            "expected 0 <= done <= total and total > 0")
    return done, total


def counted(counter):
    return counter["done"], sum(counter[s] for s in ACTIVE)


def check_bounds(counter, expected, declared_complete, where):
    done, total = counted(counter)
    require(done <= expected[0] and total - done <= expected[1] - expected[0],
            f"{where}: known states exceed reported counts")
    if declared_complete:
        require(total + counter["unknown"] >= expected[1],
                f"{where}: declared inventory too short")


def reconcile(metric, canonical):
    key = metric["id"]
    require(metric["unit"] == UNITS[key], f"{key}: wrong unit")
    for field in ("definition", "source", "as_of"):
        label(metric[field], field)
        require(isinstance(canonical[field], str) and canonical[field].strip(),
                f"{key}: dashboard {field} missing")
    when = date.fromisoformat(metric["as_of"])
    require(when.isoformat() == metric["as_of"] == canonical["as_of"], f"{key}: date drift")
    done, total = counts(metric["reported"])
    percent = ((2000 * done + total) // (2 * total)) / 10  # one decimal, half up
    require(counts(canonical) == (done, total) and type(canonical["percent"]) in (int, float)
            and canonical["percent"] == percent, f"{key}: dashboard count/percent drift")
    groups = metric.get("rollup", {})
    require(isinstance(groups, dict), f"{key}: invalid rollup")
    if metric["unit"] == "gate":
        require(set(groups) == GATE_REPOS and all(counts(v)[1] == 4 for v in groups.values()),
                f"{key}: expected seven named projects with four gates each")
    if groups:
        pairs = [counts(v) for v in groups.values()]
        require(tuple(map(sum, zip(*pairs))) == (done, total), f"{key}: rollup mismatch")

    inv = metric["inventory"]
    members, declared_complete = {}, False
    if inv is not None:
        label(inv["source"], "inventory.source")
        require(inv["metric_id"] == key and inv["as_of"] == metric["as_of"],
                f"{key}: wrong inventory scope/date")
        declared_complete = inv["complete"]
        require(type(declared_complete) is bool, "complete must be boolean")
        members = index(inv["members"])
    states, per_repo = Counter(), defaultdict(Counter)
    for mid, member in members.items():
        repo = label(member["repo"], "repo")
        require(not groups or repo in groups, f"{key}/{mid}: out of scope")
        state = member["state"]
        require(state in STATES, f"{key}/{mid}: invalid state")
        label(member["evidence"], "evidence")
        if state == "superseded":
            target = members.get(member["replaced_by"])
            require(target and target["repo"] == repo and target["state"] in ACTIVE,
                    f"{key}/{mid}: expected active replacement in same repo")
        else:
            require("replaced_by" not in member, f"{key}/{mid}: not superseded")
        states[state] += 1
        per_repo[repo][state] += 1
    complete = declared_complete and not states["unknown"]
    check_bounds(states, (done, total), declared_complete, key)
    for name, row in groups.items():
        check_bounds(per_repo[name], counts(row), declared_complete, name)
    if not complete:
        label(metric["gap"], "gap")
    return {
        "id": key, "unit": metric["unit"], "as_of": metric["as_of"],
        "definition": metric["definition"], "source": metric["source"],
        "reported": {"done": done, "total": total, "percent": percent},
        "rollup": groups or None, "listed": len(members),
        "inventory_source": inv["source"] if inv else None,
        "declared_complete": declared_complete,
        "known_counts": {"done": states["done"], "active": counted(states)[1],
                         "excluded": sum(states[s] for s in EXCLUDED)} if inv else None,
        "policy": {"numerator": ["done"], "denominator": sorted(ACTIVE),
                   "excluded": sorted(EXCLUDED), "blocks_reconciliation": ["unknown"]},
        "by_state": {s: states[s] for s in sorted(STATES)} if inv is not None else None,
        "status": "reconciled" if complete else "incomplete",
        "gap": None if complete else metric["gap"],
    }


def report(ledger, dashboard):
    require(type(ledger["schema_version"]) is int and ledger["schema_version"] == 1,
            "unsupported progress evidence schema")
    metrics = index(ledger["metrics"])
    canonical = index(dashboard["progress"]["metrics"])
    require(metrics.keys() == UNITS.keys(), "missing or extra ledger scope")
    return [reconcile(metrics[key], canonical[key]) for key in UNITS]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dashboard", type=Path, default=DATA / "dashboard.json")
    parser.add_argument("--evidence", type=Path, default=DATA / "progress-evidence.json")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--require-complete", action="store_true")
    args = parser.parse_args(argv)
    try:
        rows = report(*(json.loads(p.read_text(encoding="utf-8"), object_pairs_hook=unique)
                        for p in (args.evidence, args.dashboard)))
    except (ValueError, OSError, TypeError, KeyError) as exc:
        print(f"progress: invalid: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        for row in rows:
            r = row["reported"]
            print(f"{row['id']} ({row['as_of']}): reported {r['done']}/{r['total']} "
                  f"({r['percent']}%) | listed={row['listed']} | {row['status']}")
            if row["gap"]:
                print(" ", row["gap"])
    return 2 if args.require_complete and any(r["status"] != "reconciled" for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
