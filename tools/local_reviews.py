"""Render a private read-only view with hash-checked independent reports, offline."""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

from .task_status import ROOT, read_snapshot, render, snapshot
from .validate import _finite, _stamp, _unique, load_data

REVIEW_FIELDS = ("task_id", "attempt", "revision", "scope", "verifier", "result")


def local_view(root, register):
    """Only the coordinator's separate local register can introduce local evidence."""
    data, registered = read_snapshot(root)
    events = [e for history in data["tasks"].values() for e in history]
    subjects = {e["event_id"]: e for e in events}
    register = Path(register).resolve()
    pins = load_data(register)
    if not isinstance(pins, list) or not pins:
        raise ValueError("expected at least one registered report")
    proofs = set()
    for pin in pins:
        if not isinstance(pin, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", pin) or pin in proofs:
            raise ValueError("invalid or duplicate report pin")
        path = register.parent / (pin[7:] + ".json")
        if path.is_symlink() or not path.is_file():
            raise ValueError("expected a local regular report")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != pin[7:]:
            raise ValueError("report digest mismatch")
        report = json.loads(raw, object_pairs_hook=_unique, parse_constant=_finite, parse_float=_finite)
        if not isinstance(report, dict) or not isinstance(report.get("report"), str) or not report["report"].strip():
            raise ValueError("independent report missing")
        subject = subjects[report["subject_event_id"]]
        if (subject["verification"] or subject["state"] not in ("BLOCKED", "REPORTED")
                or any(subject[k] != report[k] for k in ("repo", "task_id", "revision", "attempt"))
                or subject["actor"] != report["worker"]
                or ("scope" in subject and subject["scope"] != report["scope"])
                or _stamp(report["observed_at"]) < _stamp(subject["observed_at"])):
            raise ValueError("report does not match a delivered version")
        review = {k: report[k] for k in REVIEW_FIELDS}
        review["evidence"] = [pin]
        registered.append({"repo": report["repo"], **review})
        proofs.add(pin)
        # Do not project the private report, file names, raw notes or its paths.
        events.append({
            **{k: subject[k] for k in ("task_id", "attempt", "repo", "source_provider", "actor", "revision")},
            "event_id": "local-review-" + pin[7:], "source_ref": subject["event_id"],
            "observed_at": report["observed_at"], "published_at": report["published_at"],
            "scope": review["scope"], "model": None, "verification": review, "evidence": [],
            "state": "ACCEPTED" if review["result"] == "PASS" else "REPORTED",
            "summary": report["summary"], "not_run": report["not_run"], "blocker": None,
            "next_step": report.get("next_step"),
        })
    result = snapshot(data["sources"], events, registered, local_proofs=proofs)
    result["local_only"] = True
    return result


def main():
    parser = argparse.ArgumentParser(description="Print the local verification view as HTML.")
    parser.add_argument("register", type=Path, help="private SHA-256 register outside the checkout")
    args = parser.parse_args()
    try:
        print(render(local_view(ROOT, args.register)))
    except (OSError, ValueError, KeyError, TypeError, OverflowError, AttributeError):
        print("Local verification failed. Check pins, scope and event identity.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
