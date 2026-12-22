"""One-shot handoff to a connected desktop client after a definite CLI refusal.

The client receives only a specific reserved question. There is no API for it
to supply an answer. The journal reads the pinned original session itself.
"""
import argparse
import json
from pathlib import Path

from .desk_dispatch import collect, verify_open
from .desk_managers import CLAUDE_SLOTS, discover
from .desk_queue import need, transaction
from .desk_receipts import desktop_question, local_records
from .desk_snapshot import digest
from .desk_transport import question
from .desk_trial import session_for


REFUSALS = {
    "claude1": {"account", "busy"},
    "claude2": {"account", "busy"},
    "codex": {"busy"},
    "gemini": {"desktop-only", "busy"},
}


def reserve(desk, key, client, base=None):
    row = verify_open(desk, key, "blocked")
    provider = row["provider"]
    need(client == ("codex_app" if provider == "codex" else "cua_repl"), "傳送介面不符。")
    need(row.get("delivery_error") in REFUSALS.get(provider, set()), "未確認派送失敗，請勿重送。")
    need(desk.current(row) and not row.get("outbox"), "請求已過期或已經取出。")
    thread = desk.routes[provider]
    group = "claude" if provider in CLAUDE_SLOTS else provider
    candidates = discover(base)["candidates"][group]
    need(sum(c["thread"] == thread for c in candidates) == 1, "找不到唯一的原對話。")
    need(not any(key in body for _, body in local_records(desk, row, base)), "原對話已有本題，請勿再送。")
    text = desktop_question(row) if row["synthetic"] and client == "cua_repl" else question(row)
    row.update(delivery="reserved", outbox=client, reserved_at=desk.now, request_digest=digest(text))
    return envelope(desk, row)


def envelope(desk, row):
    provider = row["provider"]
    need(row["phase"] == "queued" and row["delivery"] == "reserved" and desk.current(row),
         "桌面請求已失效。")
    need(row["route_pin"] == desk.route_pin(provider), "配對已變更。")
    text = desktop_question(row) if row["synthetic"] and row["outbox"] == "cua_repl" else question(row)
    need(digest(text) == row["request_digest"], "提問內容已變更。")
    return {"provider": provider, "request": row["id"], "thread": desk.routes[provider],
            "text": text, "until": row["until"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trial", type=Path, help="isolated trial directory")
    cmd = parser.add_subparsers(dest="cmd", required=True)
    entry = cmd.add_parser("reserve")
    entry.add_argument("client", choices=["codex_app", "cua_repl"])
    entry.add_argument("request")
    cmd.add_parser("collect")
    cmd.add_parser("pending")
    args = parser.parse_args()
    session = session_for(args.trial) if args.trial else transaction
    with session() as desk:
        if args.cmd == "reserve":
            result = reserve(desk, args.request, args.client)
        elif args.cmd == "pending":
            result = [{"provider": j["provider"], "request": j["id"], "until": j["until"]}
                      for j in desk.latest.values() if j.get("auto_send") and desk.current(j)
                      and j["phase"] == "queued" and j["delivery"] == "blocked"
                      and j.get("delivery_error") in REFUSALS.get(j["provider"], set())]
        else:
            collect(desk)
            result = [{"provider": j["provider"], "delivery": j["delivery"], "phase": j["phase"]}
                      for j in desk.latest.values() if j.get("auto_send")]
    # A failed commit must never expose a prompt to a sender.
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
