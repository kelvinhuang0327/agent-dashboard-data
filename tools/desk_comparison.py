"""Use an explicit, pinned previous edition; never reconstruct missing members."""
from collections import Counter

from .desk_snapshot import check_copy, digest
from .generate import safe
from .progress import EXCLUDED
from .validate import load_data


def edition(folder, feed, now):
    """A reload must not advance the edition or the original observations."""
    try:
        packet = load_data(safe(folder / "shared" / "snapshot.json"))
        previous = dict(packet["snapshot"]["task_feed"])
        timestamp = previous.pop("edition_at")
        if previous == feed and packet["sha256"] == digest(packet["snapshot"]):
            return timestamp
    except (KeyError, OSError, ValueError, TypeError):
        pass
    return now


def ledger_summary(ledger, previous):
    result = {"id": ledger["id"], "complete": ledger["status"] == "reconciled"}
    if not result["complete"]:
        return result

    def members(item):
        return {(v["repo"], v["task_id"]): v["state"] for v in item["members"]}

    current = members(ledger)
    states = Counter(current.values())
    excluded = sum(states[x] for x in EXCLUDED)
    result.update(states=dict(states), excluded=excluded, denominator=len(current)-excluded)
    if previous and previous["status"] == "reconciled" and previous["id"] == ledger["id"]:
        prior = members(previous)
        before = Counter(prior.values())
        result.update(added=len(current.keys()-prior.keys()), removed=len(prior.keys()-current.keys()),
                      delta={s: states[s]-before[s] for s in sorted(set(states) | set(before))})
    return result


def compare(folder, config, rows, ledgers):
    prior = {}
    ref = config.get("comparison")
    if ref:
        if ref["file"] != "previous.json":
            raise ValueError("invalid baseline")
        prior = check_copy(folder / "previous.json", ref["sha256"])["snapshot"]
    old_ledgers = {v["id"]: v for v in prior.get("ledgers", [])}
    output: dict = {"ledgers": [ledger_summary(v, old_ledgers.get(v["id"])) for v in ledgers]}
    if not prior:
        return output

    def task_states(feed):
        return {(r["repo"], r["code"]): r["state"] for r in feed if r.get("kind", "task") == "task"}

    old = task_states(prior["task_feed"]["rows"])
    current = task_states(rows)
    output.update(baseline=ref["sha256"], before=len(old), added=len(current.keys()-old.keys()),
                  removed=len(old.keys()-current.keys()),
                  added_states=dict(Counter(current[k] for k in current.keys()-old.keys())),
                  changed=sum(current[k] != old[k] for k in old.keys() & current.keys()))
    return output
