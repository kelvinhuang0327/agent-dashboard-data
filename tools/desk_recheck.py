"""Optional private index of reviewed evidence. No network, writes, or execution."""
import hashlib
import json
import os
import re
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from .desk_acceptance import apply_receipt, receipts
from .desk_rounds import ERRORS, check_id, clean, explicit, item, read, stamp
from .validate import _stamp, _unique


def local_path(root, relative):
    path = Path(relative)
    if not path.parts or path.is_absolute() or ".." in path.parts:
        raise ValueError("invalid source")
    return root / path


def proof(root, entry):
    file = local_path(root, entry["file"])
    text, ref = read(file)
    ref["file"] = file.parent.name + "/" + file.name
    n = entry.get("line")
    if n is not None:
        if type(n) is not int or n < 1:
            raise ValueError("invalid line")
        text = text.splitlines()[n-1]
        pin = hashlib.sha256(text.encode()).hexdigest()
        ref["line"] = n
    else:
        pin = ref["sha"]
    if pin != entry["pin"] or not clean(ref["file"]):
        raise ValueError("source pin changed")
    return text, ref


def plans(base, index, tasks, repos):
    """A numbered shared work item has one identity, even in several repo filters."""
    for entry in index.get("plans", []):
        raw, ref = proof(base, entry["proof"])
        number = entry["number"]
        if type(number) is not int or number < 1:
            raise ValueError("invalid number")
        parts = re.findall(r"（" + str(number) + r"）([^：]+)：(.+?)(?=（\d+）|$)", raw)
        members = list(dict.fromkeys(check_id(r) for r in entry["repos"]))
        if (len(parts) != 1 or parts[0][0].strip() != entry["label"] or not members
                or not set(members) <= repos or not clean(parts[0][1])):
            raise ValueError("unverified mapping")
        repo = members[0] if len(members) == 1 else "跨專案"
        code = check_id(index["list_id"] + "-" + str(number))
        if (repo, code) in tasks:
            raise ValueError("duplicate plan")
        tasks[repo, code] = item(repo, code, parts[0][1], ref, members=members,
                                 group="plan", plan_no=str(number), list_name=clean(index["list_name"]),
                                 note="跨專案原清單的編號項目。列入計畫不代表已開工。")


def watchdog(base, row, directory):
    """One clocked, task-bound watchdog. A lease or unrelated progress file alone never starts a timer."""
    folder = local_path(base, directory)
    raw, ref = read(folder / "watchdog.log")
    ref["file"] = check_id(folder.name) + "/watchdog.log"
    lines = raw.splitlines()
    latest, bound, previous_tail = None, False, None
    last_progress = None
    for i, line in enumerate(lines):
        hit = re.fullmatch(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d [+-]\d{4}) (WATCHDOG_START|CHECK|STOPPED|DONE) (.*)", line)
        if not hit:
            continue
        when = datetime.strptime(hit[1], "%Y-%m-%d %H:%M:%S %z")
        if latest and when < latest[0]:
            raise ValueError("reversed watchdog clock")
        action, detail = hit[2], hit[3]
        if action == "WATCHDOG_START":
            bound, previous_tail, last_progress = False, None, None
        if action == "CHECK":
            if latest and latest[1] in ("DONE", "STOPPED"):
                raise ValueError("restart needs a marker")
            if i+1 >= len(lines) or not lines[i+1].startswith("LEASE CHECK " + row["code"] + " "):
                bound, previous_tail, last_progress = False, None, None
            else:
                bound = True
                tail = detail.partition("log_last=")[2]
                if (re.match(r"lease_rc=0 ", detail) and tail and previous_tail is not None
                        and tail != previous_tail):
                    last_progress = when, i+1
                previous_tail = tail
        latest = when, action, detail, i+1
    if not latest or not bound or latest[0] < _stamp(row["registered"]):
        raise ValueError("unbound watchdog")
    when, action, detail, number = latest
    source = dict(ref, line=number)
    if action == "STOPPED" or (action == "CHECK" and not detail.startswith("lease_rc=0 ")):
        explicit(row, "BLOCKED", source, "看門狗回報停止或容量檢查失敗。",
                 "確認原程序、可用空間及預約後再由原線處理。", when.isoformat())
    elif action == "DONE":
        code = re.fullmatch(r"exit_code=(-?\d+)", detail)
        if code:
            explicit(row, "REPORTED" if code[1] == "0" else "FAILED", source,
                     "重建程序退出碼 " + code[1], observed=when.isoformat())
            row["note"] = "重建程序已結束，尚待下一步核對。"
        else:
            explicit(row, "UNKNOWN", source, observed=when.isoformat())
            row.update(state="conflict", note="程序已結束，無法核對退出碼。")
    elif action == "CHECK" and last_progress and last_progress[0] >= _stamp(row["registered"]):
        # Two ten-minute intervals. Re-reading an unchanged tail never renews the observation.
        at, pos = last_progress
        explicit(row, "RUNNING", dict(ref, line=pos), observed=at.isoformat(),
                 until=(at + timedelta(minutes=20)).isoformat())
        row["note"] = "看門狗每十分鐘核對一次。只有任務輸出變動才更新時效，二十分鐘後轉為最後已知。"
    else:
        raise ValueError("no current execution proof")
    progress, p_ref = read(folder / "progress-rebuild.log")
    ticks = [(n, m[1], m[2]) for n, line in enumerate(progress.splitlines(), 1)
             if (m := re.fullmatch(r"ticket cells=(\d{1,12})/(\d{1,12})", line)) and 0 < int(m[1]) <= int(m[2])]
    if ticks:
        n, done, total = ticks[-1]
        row["metric"] = f"最近記錄的票格數　{int(done):,} / {int(total):,}"
        row["refs"].append(dict(p_ref, line=n, file=folder.name + "/progress-rebuild.log"))


def apply_entry(row, entry, base, index_ref):
    if row["state"] != "registered":
        return
    pins = {ref["sha"] for ref in row["refs"] if ref["file"].endswith(("/owner.json", ".txt"))}
    if not row.get("registered") or not pins or set(entry["bind"]) != pins:
        raise ValueError("registration or task definition changed")
    refs = [proof(base, e)[1] for e in entry.get("proofs", [])]
    if not refs:
        raise ValueError("no source")
    row["refs"].extend(refs)
    row["refs"].append(dict(index_ref, event=row["code"]))
    if entry.get("title") and clean(entry["title"]):
        row["title"] = clean(entry["title"])
    if "watchdog" in entry:
        watchdog(base, row, entry["watchdog"])
        return
    state = entry["state"]
    note = clean(entry["note"], 340)
    if state not in ("REPORTED", "FAILED", "BLOCKED", "SUPERSEDED", "NOT_RUN") or not note:
        raise ValueError("invalid reviewed result")
    at = stamp(entry.get("observed"))
    if at and _stamp(at) < _stamp(row["registered"]):
        raise ValueError("result predates this registration")
    explicit(row, state, row["refs"][-1], entry.get("blocker"), entry.get("next"), at)
    row["note"] = note
    row["not_run"] = [clean(v) for v in entry.get("not_run", []) if clean(v)]
    row["checked_at"] = _stamp(entry["checked_at"]).isoformat()
    for link in entry.get("pulls", []):
        # Pull request metadata is contextual. It is never used to derive task state.
        project, number = check_id(link["repo"]), link["number"]
        if (type(number) is not int or number < 1 or link["result"] not in ("merged", "closed", "open")
                or not re.fullmatch("[a-f0-9]{40}", link["sha"])):
            raise ValueError("invalid change reference")
        label = {"merged": "已合併", "closed": "關閉未合併", "open": "開啟"}[link["result"]]
        row.setdefault("changes", []).append(f"{project} #{number} · {label} · {link['sha'][:12]}")


def recheck(folder, base, repos, tasks, warnings):
    file = folder / "repo-reconciliation.json"
    if not file.exists():
        return
    try:
        if file.stat().st_uid != os.getuid() or file.stat().st_mode & 0o077:
            raise ValueError("private configuration required")
        raw, ref = read(file)
        index = json.loads(raw, object_pairs_hook=_unique)
        if index["format"] != 1:
            raise ValueError("unsupported version")
        try:
            groups = {}
            plans(folder, index, groups, repos)
            if set(groups) & set(tasks):
                raise ValueError("conflicting keys")
            tasks.update(groups)
        except ERRORS:
            warnings.append("跨專案編號清單與核對版本不符，已略過。")
        judged = receipts(folder, warnings)
        occurrences = Counter((r["repo"], r["code"]) for r in index["reviews"])
        for record in index["reviews"]:
            key = check_id(record["repo"]), check_id(record["code"])
            if key not in tasks:
                continue
            original = tasks[key]
            original["group"] = "review"
            if occurrences[key] != 1:
                warnings.append(key[1] + " · 重複的交付索引，保留原登記。")
                continue
            try:
                updated = dict(original, refs=list(original["refs"]))
                apply_entry(updated, record, base, ref)
                apply_receipt(updated, record, judged.get(key), warnings, base)
                tasks[key] = updated
            except ERRORS:
                warnings.append(key[1] + " · 原始證據或版本已變動，未沿用舊結論。")
    except ERRORS:
        warnings.append("本機核對索引無法讀取，僅顯示原始來源。")
