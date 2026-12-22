"""Reserve a question once and pass the private envelope to the Swift AX helper."""
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .desk_dispatch import collect, verify_open
from .desk_dot import prepare_return, resumable, resume_dot_trial
from .desk_managers import dot_target, muse_target, valid_id
from .desk_muse import muse_question
from .desk_queue import OPEN, Rejected, home, need, transaction
from .desk_receipts import blocks, desktop_question, local_records
from .desk_snapshot import ROOT, digest, write_once
from .desk_transport import DeliveryError, question
from .desk_trial import NATIVE, initialize, session_for
from .generate import safe
from .validate import _unique, load_data

DESKTOP = ("claude1", "codex", "gemini", "dot", "muse")
ERRORS = ("permission", "not-open", "identity", "target", "stale", "draft", "input", "check-draft",
          "unknown", "submitted", "anchor", "busy-window", "dot-access")


def executable():
    files = [ROOT / "tools" / name for name in ("DeskAX.h", "ManagerAX.swift", "MuseAX.swift", "DeskSender.swift")]
    fingerprint = hashlib.sha256(b"\0".join(f.read_bytes() for f in files)).hexdigest()
    return home() / ("DeskSender-" + fingerprint[:20]), files


def build_sender():
    binary, files = executable()
    binary.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    need(not binary.parent.is_symlink() and binary.parent.stat().st_uid == os.getuid()
         and not binary.parent.stat().st_mode & 0o077, "請檢查私人操作區的權限。")
    if not binary.exists():
        temp = binary.with_suffix("." + secrets.token_hex(6))
        subprocess.run(["/usr/bin/swiftc", "-swift-version", "5", "-import-objc-header",
                        *map(str, files), "-o", str(temp)], check=True)
        temp.chmod(0o700)
        temp.replace(binary)
    return binary


def checked_sender():
    binary, _ = executable()
    need(binary.is_file() and not binary.is_symlink() and binary.stat().st_uid == os.getuid()
         and not binary.stat().st_mode & 0o077, "請重新建置 Swift AX 派送工具。")
    return binary


def run_sender(rows, *, locate_sk=False, verify_muse=False):
    if locate_sk or verify_muse:
        need(not (locate_sk and verify_muse) and len(rows) == 1
             and rows[0]["provider"] == ("dot" if locate_sk else "muse") and rows[0]["text"] == "",
             "檢查連線不得包含問題。")
    binary = checked_sender()
    try:
        command = [str(binary)]
        if locate_sk or verify_muse:
            command.append("--locate-sk" if locate_sk else "--verify")
        result = subprocess.run(command, input=json.dumps(rows, ensure_ascii=False).encode(),
                                capture_output=True, timeout=90, check=True)
        outcomes = json.loads(result.stdout, object_pairs_hook=_unique)
        if (isinstance(outcomes, dict) and set(outcomes) == {r["request"] for r in rows}
                and all(v in ERRORS or ((locate_sk or verify_muse) and v == "verified") for v in outcomes.values())):
            return outcomes
    except (subprocess.SubprocessError, OSError, ValueError):
        pass
    return {r["request"]: "unknown" for r in rows}


def locate_dot(binding):
    """No job, clipboard, typed message, reply file or submit action."""
    with transaction() as real:
        target = dot_target(binding)
        if target is None or binding != real.routes.get("dot"):
            raise Rejected("SK 配對已變更，請重新核對。")
    thread, message, anchor = target
    key = secrets.token_hex(16)
    expires = datetime.now(timezone.utc) + timedelta(minutes=1)
    row = dict(request=key, provider="dot", text="", thread=thread, message=message,
               anchor=anchor, until=expires.isoformat(timespec="seconds"))
    return run_sender([row], locate_sk=True)[key]


def verify_muse(binding):
    target = muse_target(binding)
    if not target:
        raise Rejected("請核對 Muse 主聊天室的名稱與識別句。")
    thread, name, anchor = target
    key = secrets.token_hex(16)
    expires = datetime.now(timezone.utc) + timedelta(minutes=1)
    row = dict(request=key, provider="muse", text="", thread=thread, message=name,
               anchor=anchor, until=expires.isoformat(timespec="seconds"))
    return run_sender([row], verify_muse=True)[key]


def codex_anchor(thread, base=None):
    """The Codex web area URL is constant. Match an earlier, locally observed manager reply too."""
    if not valid_id(thread):
        return ""
    folder = (base or Path.home()) / ".codex/sessions"
    paths = list(folder.glob("**/*" + thread + ".jsonl"))
    if len(paths) != 1 or paths[0].is_symlink() or not paths[0].is_file():
        return ""
    with paths[0].open("rb") as f:
        f.seek(max(0, paths[0].stat().st_size - 2_000_000))
        tail = f.read().splitlines()
    for line in reversed(tail):
        if b"request" not in line or b"choice" not in line or b"reason" not in line:
            continue
        try:
            event = json.loads(line, object_pairs_hook=_unique)
            msg = event["payload"]
            if (event["type"] != "response_item" or msg["type"] != "message"
                    or msg["role"] != "assistant" or msg.get("phase") != "final_answer"):
                continue
            obj = json.loads(blocks(msg).strip(), object_pairs_hook=_unique)
            if set(obj) == {"request", "choice", "reason"} and re.fullmatch("[0-9a-f]{32}", obj["request"]):
                return obj["request"]
        except (TypeError, ValueError, AttributeError, KeyError):
            continue
    return ""


def reserve_native(desk, key, base=None):
    job = verify_open(desk, key, "ready")
    provider = job["provider"]
    need(provider in DESKTOP and desk.current(job), "無法派送至此桌面總管或本題核對已過期。")
    thread = desk.routes[provider]
    message = ""
    if provider == "muse":
        target = muse_target(thread)
        if not target:
            raise Rejected("Muse 主聊天室配對無效。")
        thread, message, anchor = target
        job["muse_format"] = 2
        text = muse_question(job)
    elif provider == "dot":
        target = dot_target(thread)
        if not target:
            job.update(delivery="blocked", delivery_error="identity")
            return None
        thread, message, anchor = target
        try:
            text = prepare_return(desk, job)
        except DeliveryError:
            job.update(delivery="blocked", delivery_error="inbox")
            return None
    else:
        need(valid_id(thread[6:] if provider == "claude1" and thread.startswith("local_") else thread),
             "固定對話 ID 格式不符。")
        text = desktop_question(job) if job["synthetic"] else "　".join(question(job).splitlines())
        anchor = codex_anchor(thread, base) if provider == "codex" else ""
    if provider == "codex" and not anchor:
        job.update(delivery="blocked", delivery_error="anchor")
        return None
    job.update(outbox="swift_ax", delivery="reserved", reserved_at=desk.now, request_digest=digest(text))
    previous = job.get("unsent_attempts", [{}])[-1]
    return {"request": key, "thread": thread, "provider": provider, "text": text,
            "message": message,
            "until": job["until"], "anchor": anchor, "resume": previous.get("native_result", "")}


def ack_native(desk, results):
    for key, outcome in results.items():
        if outcome not in ERRORS:
            continue
        job = next((j for j in desk.jobs if j["id"] == key), None)
        if (not job or job.get("outbox") != "swift_ax" or job.get("delivery") != "reserved"
                or job["phase"] != "queued" or job.get("native_result")):
            continue
        job.update(native_result=outcome, checked=desk.now)
        if outcome == "submitted":
            job.update(submitted=desk.now)
        elif outcome == "unknown" or (outcome in ("check-draft", "input") and job["provider"] != "dot"):
            job.update(delivery="uncertain", delivery_error=outcome)
        else:
            job.update(delivery="blocked", delivery_error=outcome)


def resume_unsent(desk, active, base=None):
    """An explicit test click may continue only definitively unsubmitted rows."""
    need(desk.fresh and desk.data.get("synthetic"), "無法續接此試送。")
    for j in desk.jobs:
        if j["phase"] not in OPEN:
            continue
        p = j["provider"]
        need(j.get("outbox") == "swift_ax" and j.get("native_result") in
             ("draft", "input", "permission", "target", "not-open", "busy-window", "check-draft")
             and not j.get("submitted") and j["route_pin"] == active.route_pin(p) == desk.route_pin(p),
             "上一輪尚待回覆或配對已變更，沒有重送。")
        need(not any(j["id"] in text for _, text in local_records(desk, j, base)),
             "已在對話中找到試題，請等待回覆。")
        j.setdefault("unsent_attempts", []).append({k: j.pop(k) for k in
            ("delivery_error", "native_result", "checked", "reserved_at", "outbox") if k in j})
        j.update(delivery="ready")


def single_trial_status(real, provider):
    """Continue to collect the isolated return even after leaving the test view."""
    prefix = {"dot": "sk", "muse": "muse"}[provider]
    pointer = safe(home() / f"last-{provider}-trial.json")
    if not pointer.exists():
        return None
    name = load_data(safe(pointer))["name"]
    need(re.fullmatch(prefix + "-trial-[0-9a-f]{24}", name), "無法核對隔離目錄。")
    folder = home() / name
    need(folder.is_dir() and not folder.is_symlink() and safe(folder / "trial.json").is_file(),
         "無法核對隔離測試。")
    with session_for(folder)() as desk:
        need(len(desk.jobs) == 1 and desk.jobs[0]["provider"] == provider
             and desk.jobs[0]["subject"] == desk.rows["synthetic-" + provider], "隔離範圍不符。")
        if desk.routes[provider] != real.routes.get(provider):
            return None
        collect(desk)
        j = desk.jobs[0]
        return dict(name=name, phase=j["phase"], delivery=j["delivery"],
                    resume_id=j["id"] if provider == "dot" and resumable(j) else None,
                    pending=desk.fresh and j["phase"] in OPEN and j["delivery"] != "blocked")


def new_muse_trial(binding, *, previous=False):
    with transaction() as real:
        need(muse_target(binding) and binding == real.routes.get("muse"), "請先核對 Muse 主聊天室。")
        state = single_trial_status(real, "muse")
        if state and (previous or state["pending"]):
            return str(home() / state["name"])
        need(not previous, "沒有對應目前配對的試送紀錄。")
        need(not any(j["phase"] in OPEN and j["provider"] == "muse" for j in real.jobs),
             "仍有 Muse 正式請求尚未完成。")
        folder = home() / ("muse-trial-" + secrets.token_hex(12))
        series = 5
        if state and load_data(safe(home() / state["name"] / "trial.json"))["series"] == 5:
            series = 6
        initialize(folder, {"muse": binding}, series=series)
        write_once(home() / "last-muse-trial.json", json.dumps({"name": folder.name}))
        return str(folder)


def new_dot_trial(binding, *, previous=False, resume=None):
    with transaction() as real:
        need(binding and binding == real.routes.get("dot"), "請先確認 Dot 的 SK 配對。")
        state = single_trial_status(real, "dot")
        if resume is not None:
            if previous or not resume or not state or state["resume_id"] != resume:
                raise Rejected("無法續送這筆試題，沒有建立新題。")
            need(not any(j["phase"] in OPEN and j["provider"] == "dot" for j in real.jobs),
                 "仍有 Dot 正式請求尚未完成。")
            folder = home() / state["name"]
            with session_for(folder)() as old:
                resume_dot_trial(old, real, resume)
            return str(folder)
        if state and (previous or state["pending"]):
            return str(home() / state["name"])
        need(not previous, "沒有對應目前配對的試送紀錄。")
        need(not any(j["phase"] in OPEN and j["provider"] == "dot" for j in real.jobs),
             "仍有 Dot 正式請求尚未完成。")
        folder = home() / ("sk-trial-" + secrets.token_hex(12))
        initialize(folder, {"dot": binding}, series=4)
        write_once(home() / "last-dot-trial.json", json.dumps({"name": folder.name}))
        return str(folder)


def new_trial():
    # Never put synthetic decisions or answers in the normal journal.
    with transaction() as real:
        need(not any(j["phase"] in OPEN and j["channel"] == "manager" for j in real.jobs),
             "仍有正式總管問題等待回覆，請稍後試送。")
        need(set(NATIVE) <= real.routes.keys(), "請先在總管設定完成四個配對。")
        pointer = home() / "last-ax-trial.json"
        if pointer.is_file():
            prev = load_data(pointer)["name"]
            need(re.fullmatch("ax-[0-9a-f]{24}", prev), "試送目錄無法核對。")
            with session_for(home() / prev)() as old:
                if old.fresh and any(j["phase"] in OPEN for j in old.jobs):
                    collect(old)
                    resume_unsent(old, real)
                    return str(home() / prev)
        folder = home() / ("ax-" + secrets.token_hex(12))
        initialize(folder, {p: real.routes[p] for p in NATIVE}, series=3)
        write_once(pointer, json.dumps({"name": folder.name}))
    return str(folder)


if __name__ == "__main__" and sys.argv[1:] == ["--build"]:
    build_sender()
