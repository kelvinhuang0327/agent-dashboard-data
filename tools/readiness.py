"""Offline consistency rehearsal. Even a perfect simulation grants no authority."""
import argparse
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

FRESH = timedelta(minutes=5)
RECEIPTS = {"precheck_passed": "mac_precheck", "inventory_verified": "mac_inventory",
            "copy_verified": "mac_copy", "serial_merge_verified": "pr_merge"}
ACTIONS = {"precheck": "mac_precheck", "inventory": "mac_inventory", "copy_view": "mac_copy",
           "replay": "mac_replay", "write": "mac_write", "drill": "mac_drill", "merge": "pr_merge"}


class Blocked(Exception):
    pass


def need(ok, reason):
    if not ok:
        raise Blocked(reason)


def digest(value):
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True,
                     allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def timestamp(value):
    need(isinstance(value, str) and "T" in value, "invalid_timestamp")
    t = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    need(t.tzinfo is not None, "missing_timezone")
    return t


def positive(value):
    return type(value) is int and value > 0


def exact(live, scope, keys):
    for key in keys:
        need(type(live[key]) is type(scope[key]) and live[key] == scope[key],
             "changed_" + key)


def check_pr(scope, live):
    exact(live, scope, ("number", "head_sha", "base_sha", "base_ref",
                        "required_checks", "required_reviews"))
    need(positive(scope["number"]) and scope["base_ref"] == "main"
         and all(re.fullmatch("[0-9a-f]{40}", scope[k]) for k in ("head_sha", "base_sha")),
         "incomplete_pr_pins")
    need(live["state"] == "OPEN" and live["draft"] is False and live["mergeable"] is True
         and type(live["behind"]) is int and live["behind"] == 0
         and positive(live["ahead"]) and live["main_sha"] == scope["base_sha"]
         and live["serial_ready"] is True and live["pair_conflict"] is False,
         "not_current_serial_candidate")
    checks = scope["required_checks"]
    need(isinstance(checks, list) and checks and len(set(checks)) == len(checks)
         and all(isinstance(k, str) and k.strip() for k in checks)
         and isinstance(live["checks"], dict) and set(checks) <= live["checks"].keys()
         and all(v == "SUCCESS" for v in live["checks"].values())
         and live["checks_head_sha"] == scope["head_sha"]
         and live["checks_base_sha"] == scope["base_sha"], "checks_not_green")
    reviews = live["reviews"]
    need(positive(scope["required_reviews"]) and isinstance(reviews, dict)
         and len(reviews) >= scope["required_reviews"] and live["review_decision"] == "APPROVED"
         and all(name.strip() and r["state"] == "APPROVED" and r["head_sha"] == scope["head_sha"]
                 for name, r in reviews.items()), "reviews_not_current")


def check_mac(scope, live, now):
    exact(live, scope, ("source_sha256", "destination_id", "lease_id", "lease_bytes"))
    need(re.fullmatch("[0-9a-f]{64}", scope["source_sha256"])
         and all(re.fullmatch("[A-Za-z0-9_-]{1,128}", scope[k])
                 and scope[k].lower() not in {"unknown", "none", "null"}
                 for k in ("destination_id", "lease_id"))
         and live["destination_safe"] is True, "unsafe_mac_target")
    need(positive(scope["min_free_bytes"]) and positive(scope["lease_bytes"])
         and positive(live["free_bytes"])
         and live["free_bytes"] >= scope["min_free_bytes"] + scope["lease_bytes"]
         and live["lease_active"] is True and now < timestamp(live["lease_expires_at"]),
         "insufficient_space_or_lease")


def ruling(row, now, updated):
    need(row["status"] == "decided" and row["owner_action_required"] is False
         and row["superseded_by"] == [], "not_final:" + row["id"])
    if row.get("review_after") is not None:
        need(now < timestamp(row["review_after"]), "review_due:" + row["id"])
    result, approval = row["result"], row.get("approval")
    action = row["option_actions"][result]
    need(result in {o["id"] for o in row["options"]} and result in ACTIONS
         and action == ACTIONS[result],
         "unsupported_or_deferred:" + row["id"])
    need(approval and approval["authority"] == "owner" and approval["status"] == "approved"
         and approval["decision_id"] == row["id"] and approval["action"] == action
         and approval["result"] == result and re.fullmatch("[0-9a-f]{64}", approval["scope_sha256"])
         and timestamp(row["decided_at"]) <= timestamp(approval["approved_at"]) <= updated <= now
         < timestamp(approval["expires_at"]), "missing_or_invalid_approval:" + row["id"])
    required = {"mac_write": "precheck_passed", "mac_replay": "copy_verified",
                "mac_copy": "inventory_verified"}.get(action)
    if required:
        need(required in {r["receipt_kind"] for r in row["requires"]},
             "missing_safety_prerequisite:" + row["id"])
    return action


def check(data, key, evidence, now, snapshot_hash):
    need(data.get("schema_revision") == "2.2", "unsupported_snapshot")
    source = data.get("source")
    need(isinstance(source, str) and source.strip()
         and not source.strip().lower().startswith(("unknown", "unverified", "未知")), "unknown_source")
    updated, stale = timestamp(data["updated_at"]), timestamp(data["stale_at"])
    need(updated <= now < stale <= updated + timedelta(hours=1), "stale_snapshot")
    rows = {row["id"]: row for row in data["decisions"]}
    need(key in rows and len(rows) == len(data["decisions"]), "unknown_or_duplicate_id")
    row = rows[key]
    action = ruling(row, now, updated)
    need(evidence and evidence["decision_id"] == key
         and evidence["dashboard_sha256"] == snapshot_hash, "snapshot_mismatch")
    scope, live = evidence["scope"], evidence["live"]
    need(evidence["source"] == ("github" if action == "pr_merge" else "mac"), "unknown_source")
    observed = timestamp(evidence["observed_at"])
    need(max(updated, now - FRESH, timestamp(row["approval"]["approved_at"])) <= observed <= now,
         "stale_or_future_observation")
    need(row["approval"]["scope_sha256"] == digest(scope)
         and row["target_repos"] == [scope["repo"]]
         and scope["repo"].startswith(data["owner"] + "/")
         and data["owner"].lower() != "unknown"
         and re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", scope["repo"]),
         "scope_mismatch")
    exact(live, scope, ("repo",))
    need(live["previous_outcome"] == "NONE", "reconcile_previous_outcome")
    if action == "pr_merge":
        check_pr(scope, live)
    else:
        check_mac(scope, live, now)

    def dependencies(current, path):
        reqs = current.get("requires", [])
        ids = [r["decision_id"] for r in reqs]
        need(len(set(ids)) == len(ids) and sorted(ids) == sorted(current["depends_on"]),
             "incomplete_dependencies")
        for req in reqs:
            dep = req["decision_id"]
            need(dep in rows and dep not in path, "missing_or_cyclic_dependency")
            other = rows[dep]
            need(other["target_repos"] == current["target_repos"]
                 and other["result"] == req["result"]
                 and ruling(other, now, updated) == RECEIPTS.get(req["receipt_kind"]),
                 "wrong_dependency_result:" + dep)
            receipt = evidence["receipts"][dep]
            exact(receipt, req, ("decision_id", "result", "receipt_kind"))
            need(receipt["status"] == "PASS" and receipt["scope_sha256"] ==
                 other["approval"]["scope_sha256"] and receipt["target_scope_sha256"] ==
                 current["approval"]["scope_sha256"] and
                 max(now - FRESH, timestamp(other["approval"]["approved_at"])) <=
                 timestamp(receipt["observed_at"]) <= observed, "invalid_receipt:" + dep)
            dependencies(other, path | {dep})

    dependencies(row, {key})


def evaluate(dashboard, decision_id, observations, now=None, dashboard_sha256=None):
    """Return the first failed gate, never an execution permit."""
    try:
        check(dashboard, decision_id, observations, now or datetime.now(timezone.utc),
              dashboard_sha256 or digest(dashboard))
    except Blocked as error:
        reasons = [str(error)]
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError, RecursionError):
        reasons = ["missing_or_malformed_input"]
    else:
        reasons = []
    return {"status": "BLOCKED" if reasons else "REVIEW_ONLY",
            "execution_allowed": False, "reasons": reasons}


def unique(items):
    obj = dict(items)
    need(len(obj) == len(items), "duplicate_json_key")
    return obj


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("decision_id")
    parser.add_argument("--dashboard", type=Path, default=Path("data/dashboard.json"))
    parser.add_argument("--observations", type=Path)
    args = parser.parse_args(argv)
    try:
        raw = args.dashboard.read_bytes()
        obs = json.loads(args.observations.read_bytes(), object_pairs_hook=unique) if args.observations else {}
        verdict = evaluate(json.loads(raw, object_pairs_hook=unique), args.decision_id, obs,
                           dashboard_sha256=hashlib.sha256(raw).hexdigest())
    except (OSError, ValueError, Blocked, RecursionError):
        verdict = {"status": "BLOCKED", "execution_allowed": False, "reasons": ["invalid_input_file"]}
    print(json.dumps(verdict, sort_keys=True))
    return 2 if verdict["reasons"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
