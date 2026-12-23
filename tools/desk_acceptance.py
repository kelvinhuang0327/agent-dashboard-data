"""Local judge receipts for historical, previously reconciled deliveries only."""
import json
import os
import re
from datetime import datetime, timezone

from .desk_rounds import ERRORS, check_id, clean, read
from .desk_snapshot import digest
from .validate import _stamp, _unique

INDEX = "repo-acceptance.json"
REPORT = "repo-verdicts.json"
STATES = {"VERIFIED": "accepted", "REFUTED": "refuted", "BLOCKED_UNVERIFIABLE": "unverified"}


def _private(file):
    raw, ref = read(file)
    st = file.stat()
    if st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError("private local file required")
    return json.loads(raw, object_pairs_hook=_unique), ref


def receipts(folder, warnings):
    """A separately pinned report, never taken from worktree files or incoming reports."""
    if not (folder / INDEX).exists():
        return {}
    try:
        meta, _ = _private(folder / INDEX)
        report, ref = _private(folder / REPORT)
        if meta["format"] != 1 or meta["sha256"] != ref["sha"] or not report:
            raise ValueError("wrong report")
        result = {}
        for slot, entry in report.items():
            key = check_id(entry["repo"]), check_id(entry["code"])
            if key in result or str(entry["ordinal"]) != slot:
                raise ValueError("ambiguous receipt")
            result[key] = entry, dict(ref, event=slot)
        return result
    except ERRORS:
        warnings.append("私人驗收報告的版本、權限或內容無法核對，保留原回報。")
        return {}


def apply_receipt(row, record, receipt, warnings, base):
    if not receipt or row["state"] != "reported" or record.get("state") != "REPORTED":
        return
    entry, ref = receipt
    try:
        state = STATES[entry["verdict"]]
        when = _stamp(entry["checked_at"])
        reviewer = clean(entry["reviewer"], 80)
        detail = clean(entry["summary"], 340)
        pending = clean(entry["next"], 240)
        candidate = entry["candidate"]
        checks = entry["checks"]
        if (entry["role"] != "independent" or not reviewer or not detail
                or reviewer in (row.get("actor"), record.get("actor"), record.get("worker"))
                or entry["record_sha"] != digest(record) or entry["registered"] != row["registered"]
                or when > datetime.now(timezone.utc) or when < _stamp(row["registered"])
                or when < _stamp(record["checked_at"])
                or (row.get("observed") and when < _stamp(row["observed"]))
                or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", candidate)
                or not isinstance(checks, dict) or not checks
                or any(not clean(k) or type(v) is not bool for k, v in checks.items())
                or (state == "accepted") != all(checks.values())
                or (state != "accepted" and not pending)
                or not isinstance(entry["inputs"], dict) or not entry["inputs"]
                or any(not re.fullmatch("[0-9a-f]{64}", v) for v in entry["inputs"].values())):
            raise ValueError("incomplete or changed review")
        if record.get("pulls"):
            matches = [link for link in record["pulls"] if link["repo"] == entry["delivery_repo"]
                       and link["number"] == entry["pr"] and link["sha"] == entry["merge"]]
            name = "pr-" + str(entry["pr"]) + ".json"
            sources = [p for p in record["proofs"] if p["file"].split("/")[-1] == name]
            if (len(matches) != 1 or len(sources) != 1 or len(candidate) != 40
                    or not re.fullmatch("[0-9a-f]{40}", entry["tree"])):
                raise ValueError("different PR revision")
            # apply_entry has already constrained the proof to the workspace.
            raw, proof = read(base / sources[0]["file"])
            pull = json.loads(raw, object_pairs_hook=_unique)
            if (proof["sha"] != sources[0]["pin"] or pull["head_sha"] != candidate
                    or pull["repo"] != entry["delivery_repo"] or pull["number"] != entry["pr"]
                    or pull["merge_commit_sha"] != entry["merge"]):
                raise ValueError("unbound head")
        elif candidate != digest(record["proofs"]):
            raise ValueError("different artifact")
        # Restrict the native UI to a short allowlist. Never forward file paths or raw evidence.
        review = dict(at=when.isoformat(), by=reviewer, summary=detail, revision=candidate,
                      proof=ref["sha"], ordinal=entry["ordinal"])
        extra = clean(entry["not_run"], 240)
        row.update(state=state, acceptance=review, next=pending,
                   not_run=list(dict.fromkeys([*row.get("not_run", []), *([extra] if extra else [])])))
        row["refs"].append(ref)
    except ERRORS:
        warnings.append(row["code"] + " · 驗收結果與交付版本或證據不符，保留原回報。")
