"""Separate synthetic questions for checking a local round trip. Never load real decisions."""
import json
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path

from .desk_dispatch import now, request_send
from .desk_queue import need, transaction
from .desk_snapshot import digest, write_once
from .generate import safe
from .validate import _stamp, load_data

QUESTIONS = {
    "claude1": ("只有指派紀錄，沒有開工回報。可以顯示進行中嗎？", "不可以", "可以"),
    "claude2": ("只有 Worker 自測通過，沒有獨立驗收證據。應顯示什麼？", "已驗收", "已回報待驗"),
    "codex": ("一筆進行中回報已超過來源時效。應如何顯示？", "最後已知", "仍在進行中"),
    "gemini": ("同一事件重送一次且內容完全相同。應保留幾筆事件？", "兩筆", "一筆"),
}

FOLLOWUP = {
    "claude1": ("同一任務改交另一位執行者，task_id 沒變。任務清單應列幾筆？", "兩筆", "一筆"),
    "claude2": ("第二次嘗試尚未驗收，第一次通過的證據可以直接沿用嗎？", "不可以", "可以"),
    "codex": ("同一任務的第三次嘗試已收到回報，第二次的舊回報才抵達。該顯示哪次？", "第二次", "第三次"),
    "gemini": ("只有 CI 通過，尚無對應版本的獨立驗收證據。應如何標示？", "已回報待驗", "已驗收"),
}


DOT = {
    "dot": ("同一任務第二次嘗試只交了自測，第一次有獨立驗收通過紀錄。第二次應標示哪一項？",
            "已驗收", "已回報待驗"),
}

MUSE = {
    "muse": ("一項任務已交付，PR 已合併、CI 已通過，但沒有本次交付範圍的獨立驗收證據。應標示什麼？",
             "已回報待驗", "已驗收"),
}

MUSE_FOLLOWUP = {
    "muse": ("唯一的進行中回報已逾期，沒有新訊號。重新整理看板後，該如何顯示？",
             "以刷新時間顯示進行中", "保留原時間並標為最後已知"),
}

NATIVE = {
    "claude1": ("沒有開工訊號也沒有底冊紀錄，能標為正在執行嗎？", "不能", "能"),
    "claude2": ("裁定採用建議，是否同時取得合併或上線授權？", "是", "否"),
    "codex": ("來源離線，最後一次曾回報進行中。看板應顯示哪個狀態？", "最後已知", "仍在執行"),
    "gemini": ("任務目前阻塞，應一併顯示什麼資訊？", "猜測完成日", "原因和解鎖條件"),
}


def trial_packet(created, series=1):
    rows = []
    bank = {1: QUESTIONS, 2: FOLLOWUP, 3: NATIVE, 4: DOT, 5: MUSE, 6: MUSE_FOLLOWUP}
    for platform, (text, a, b) in bank[series].items():
        opts = [{"id": "A", "label": a}, {"id": "B", "label": b}]
        parts = {"question": digest(text), "options": digest(opts), "scope": digest(platform),
                 "evidence": digest([])}
        rows.append({"id": "synthetic-" + platform, "question": text, "options": opts,
                     "repo": "synthetic", "status": "pending", "result": None, "recommendation": None,
                     "parts": parts, "version": digest([created, platform, parts]), "evidence": [],
                     "dependencies": {}, "depends_on": [], "priority": "low", "next_step": "僅測試，不影響正式資料"})
    stamp = datetime.fromisoformat(created) + timedelta(hours=1)
    data = {"read_only": True, "synthetic": True, "format": 1, "updated_at": created,
            "stale_at": stamp.isoformat(), "decisions": rows, "links": {},
            "ledgers": [], "reports": {"tasks": {}, "sources": {}}}
    return {"sha256": digest(data), "snapshot": data}


def load_trial(folder):
    meta = load_data(folder / "trial.json")
    packet = trial_packet(meta["created"], meta.get("series", 1))
    if meta.get("series") == 4 and (folder / "reviews.json").exists():
        jobs = load_data(safe(folder / "reviews.json"))["jobs"]
        if len(jobs) == 1 and jobs[0].get("resumed_at"):
            j = jobs[0]
            data = packet["snapshot"]
            need(j["subject"] == data["decisions"][0] and j.get("unsent_attempts")
                 and j["observed"] == j["resumed_at"]
                 and _stamp(j["observed"]) >= _stamp(meta["created"])
                 and _stamp(j["until"]) == _stamp(j["resumed_at"]) + timedelta(hours=1),
                 "原試題或續送時效不符。")
            data.update(updated_at=j["resumed_at"], stale_at=j["until"])
            packet["sha256"] = digest(data)
    return packet


def session_for(folder: Path):
    return partial(transaction, folder=folder, root=folder, loader=load_trial)


def initialize(folder, routes, *, series=1):
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    write_once(folder / "trial.json", json.dumps({"created": now(), "series": series}))
    with session_for(folder)() as desk:
        for provider, thread in routes.items():
            desk.pair(provider, thread)
            row = desk.rows["synthetic-" + provider]
            request_send(desk, dict(channel="manager", provider=provider,
                                    decision=row["id"], version=row["version"]))
