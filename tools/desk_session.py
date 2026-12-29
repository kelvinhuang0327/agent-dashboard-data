"""Private Mac window backend. Only the native host receives web-view messages."""
import json
import os
import sqlite3
import sys
from pathlib import Path

from .desk_dispatch import collect, launch, request_send
from .desk_codex_history import refresh as refresh_codex_history
from .desk_managers import discover, muse_binding
from .desk_native import (DESKTOP, ack_native, locate_dot, new_dot_trial, new_muse_trial, new_trial,
                          reserve_native, run_sender, single_trial_status, verify_muse)
from .desk_outbox import envelope
from .desk_queue import Rejected, home, need, transaction
from .desk_snapshot import ROOT, digest, html
from .desk_refresh_meta import refresh_metadata
from .desk_sync import schedule
from .desk_transport import question
from .desk_trial import session_for
from .local_reviews import local_view
from .validate import _unique


def run(register="", trial="", native=False):
    try:
        msg = json.loads(sys.stdin.buffer.read(8193), object_pairs_hook=_unique)
        if msg.get("op") == "template":
            print(html())
            return
        if msg.get("op") == "codex_observe":
            need(native and not trial and set(msg) == {"op"}, "僅可在 Mac 本機核對對話。")
            refresh_codex_history(home())
            msg = {"op": "read"}
        start = msg["op"] == "start_trial"
        if start:
            need(native and not trial, "試送需要本機桌面程式。")
            if msg.get("provider") == "dot":
                need(set(msg) <= {"op", "provider", "thread", "previous", "resume"}
                     and ("resume" not in msg or isinstance(msg["resume"], str))
                     and type(msg.get("previous", False)) is bool, "請核對 Dot 試送模式。")
                trial = new_dot_trial(msg.get("thread"), previous=msg.get("previous") is True,
                                      resume=msg.get("resume"))
            elif msg.get("provider") == "muse":
                need(set(msg) <= {"op", "provider", "thread", "previous"}
                     and type(msg.get("previous", False)) is bool, "請核對 Muse 試送模式。")
                trial = new_muse_trial(msg.get("thread"), previous=msg.get("previous") is True)
            else:
                need(set(msg) == {"op"}, "試送平台不符。")
                trial = new_trial()
            register = ""
        elif trial:
            need(not register and msg["op"] == "read", "隔離測試僅供檢視。")
        if msg.get("op") == "discover":
            if msg.get("provider") == "muse":
                need(native and not trial, "請使用 Mac 本機操作區。")
                with transaction() as desk:
                    need(desk.routes.get("muse") == msg.get("thread"), "Muse 配對已變更。")
                print(json.dumps({"muse_check": verify_muse(msg.get("thread"))}))
                return
            if msg.get("provider") == "dot":
                need(native and not trial, "請使用 Mac 本機操作區。")
                print(json.dumps({"sk_check": locate_dot(msg.get("thread"))}))
                return
            print(json.dumps(discover()))
            return
        keys, cli, outbound = [], [], []
        session = session_for(Path(trial)) if trial else transaction
        with session() as desk:
            trials = {}
            if native and not trial:
                for provider in ("dot", "muse"):
                    if provider not in desk.routes:
                        continue
                    try:
                        info = single_trial_status(desk, provider)
                        if info:
                            trials[provider] = {k: v for k, v in info.items() if k != "name"}
                    except (OSError, ValueError, TypeError, KeyError):
                        trials[provider] = {"error": True, "pending": True}
            if msg.get("provider") in ("dot", "muse") and msg["op"] in ("dispatch", "pair", "unpair"):
                need(native, "僅能由本機 App 操作。")
                need(not trials.get(msg["provider"], {}).get("pending"), "試送尚未完成或紀錄無法核對。")
                if msg["provider"] == "muse" and msg["op"] == "pair":
                    need(verify_muse(muse_binding(msg["name"], msg["quote"])) == "verified",
                         "未核對到 Muse 主聊天室、識別句或空白輸入欄，沒有更改配對。")
            if start:
                if msg.get("previous") is not True:
                    keys = [j["id"] for j in desk.jobs if j.get("delivery") == "ready" and j["phase"] == "queued"]
            elif msg["op"] == "dispatch":
                need(msg.get("thread") and msg["thread"] == desk.routes.get(msg["provider"]),
                     "指定對話已變更，請重新核對。")
                keys.append(request_send(desk, msg))
            else:
                desk.action(msg)
                if msg["op"] == "read":
                    collect(desk)
            for key in keys:
                if native and desk.get(key)["provider"] in DESKTOP:
                    row = reserve_native(desk, key)
                    if row:
                        outbound.append(row)
                else:
                    cli.append(key)
            packet = desk.view(private=True)
            for provider, info in trials.items():
                packet["private"][provider + "_trial"] = info
            if start:
                packet["_trial"] = trial
            packet["private"]["trial_viewer"] = bool(trial)
            packet["private"]["refresh_meta"] = refresh_metadata(
                packet["private"].get("sync"),
                snapshot_updated_at=packet.get("snapshot", {}).get("updated_at"),
                build_id=os.environ.get("DASHBOARD_BUILD_ID"),
            )
            if desk.private_feed is not None and desk.folder is not None:
                from .desk_auto_reports import private_source_intake
                packet["private"]["source_intake"] = private_source_intake(desk.folder, desk.private_feed)
                from .desk_task_queue import load_if_present as load_task_queue
                try:
                    queue = load_task_queue(desk.folder, desk.now, desk.private_feed.get("rows", []))
                except (OSError, ValueError, TypeError, KeyError):
                    # A damaged planner record must not take down the rest of the board.
                    queue = {"error": "共用清單的本機紀錄無法核對，其他頁面不受影響。"}
                if queue is not None:
                    packet["private"]["task_queue"] = queue
                    packet["private"]["task_queue_sha"] = digest(queue)
            pending = []
            for j in packet["private"]["jobs"]:
                if (j.get("delivery") == "blocked" and j["phase"] == "queued" and desk.current(j)
                        and not j.get("outbox") and j["provider"] not in ("dot", "muse")):
                    j["prompt"] = question(j)
                if (j.get("outbox") == "cua_repl" and j["delivery"] == "reserved"
                        and j["phase"] == "queued" and desk.current(j)):
                    try:
                        pending.append(envelope(desk, j))
                    except Rejected:
                        continue
            packet["private"]["outbox"] = pending
            packet["private"]["etag"] = digest([packet["private"]["etag"], pending, desk.fresh, trials])
            if register:
                overlay = local_view(ROOT, register)
                private = packet["private"]
                private["reports"] = overlay
                private["etag"] = digest([private["etag"], overlay])
        for key in cli:
            launch(key, trial)
        if outbound:
            outcomes = run_sender(outbound)
            with session() as desk:
                ack_native(desk, outcomes)
                collect(desk)
                current = desk.view(private=True)
                packet.update(snapshot=current["snapshot"], sha256=current["sha256"])
                packet["private"].update(current["private"])
        if msg.get("op") in ("pair", "unpair"):
            packet["saved"] = msg["op"]
        if native and not trial:
            private = packet["private"]
            if msg["op"] == "read":
                schedule(home())
        print(json.dumps(packet, ensure_ascii=False))
    except Rejected as exc:
        print(json.dumps({"error": str(exc)}))
    except (KeyError, TypeError, AttributeError, ValueError, OSError, OverflowError, sqlite3.Error):
        print(json.dumps({"error": "本機資料無法核對，請檢查來源版本和私人目錄。"}))
