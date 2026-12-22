"""Match only the exact outgoing prompt and its final answer in a bound local session."""
import html
import json
from contextlib import closing
from pathlib import Path

from .desk_managers import CLAUDE_SLOTS, open_antigravity, valid_id
from .desk_transport import DeliveryError, parse_answer, question
from .validate import _unique


def desktop_question(job):
    r = job["subject"]
    choices = "、".join(o["id"] + "（" + o["label"] + "）" for o in r["options"])
    return ("synthetic 看板測試。只回答，不用工具、不修改或轉傳。" + r["question"] + choices
            + '。只回一行 JSON，填入選項 ID 和一句理由：{"request":"' + job["id"]
            + '","choice":"<ID>","reason":"<理由>"}')


def blocks(message):
    items = message.get("content", [])
    if isinstance(items, str):
        return items
    return "".join(b.get("text", "") for b in items if b.get("type") in ("text", "input_text", "output_text"))


def transcript(file, job):
    # Only inspect records bearing this request. Never copy the surrounding history.
    key = job["id"].encode()
    with file.open("rb") as stream:
        stream.seek(max(0, file.stat().st_size - 2_000_000))
        for line in stream:
            if key not in line:
                continue
            try:
                event = json.loads(line, object_pairs_hook=_unique)
            except ValueError:
                continue
            if job["provider"] == "codex":
                if event.get("type") != "response_item":
                    continue
                msg = event["payload"]
                if msg.get("type") == "function_call_output" and msg.get("name") == "send_message_to_thread":
                    raw = html.unescape(msg.get("output", ""))
                    q = question(job)
                    if "<input>" + q + "</input>" in raw:
                        yield "user", q
                    continue
                if msg.get("type") != "message":
                    continue
                if msg.get("role") == "assistant" and msg.get("phase") != "final_answer":
                    continue
            else:
                if event.get("type") not in ("user", "assistant"):
                    continue
                msg = event.get("message", {})
                if event["type"] != msg.get("role") or event.get("isSidechain"):
                    continue
            text = blocks(msg).strip()
            if job["provider"] == "codex" and msg.get("role") == "user" and job.get("outbox") == "swift_ax":
                # ProseMirror serializes this literal JSON example as Markdown.
                text = text.replace('"choice":"\\<ID>"', '"choice":"<ID>"')
                text = text.replace('"choice":"\\<選項 ID>"', '"choice":"<選項 ID>"')
            yield msg.get("role"), text


def antigravity(root, thread, key):
    if not (root / ".gemini/antigravity/conversation_summaries.db").is_file():
        return
    # The desktop index separates speakers and stores UTF-8 byte offsets, not character offsets.
    query = """SELECT user_body, user_step_byte_offsets, agent_body, agent_step_byte_offsets
               FROM conversations_fts WHERE conversation_id=? AND archived=0
               AND (instr(user_body,?) OR instr(agent_body,?))"""
    matches = []
    with closing(open_antigravity(root)) as db:
        parent = db.execute("SELECT title, parent_conversation_id FROM conversation_summaries "
                            "WHERE conversation_id=?", (thread,)).fetchall()
        if len(parent) != 1 or parent[0][0] != "總管" or parent[0][1]:
            return
        for user, u, agent, a in db.execute(query, (thread, key, key)):
            for role, body, offsets in (("user", user, u), ("assistant", agent, a)):
                if not body or key not in body:
                    continue
                steps = json.loads(offsets)
                raw = body.encode()
                for i, (step, start) in enumerate(steps):
                    end = steps[i + 1][1] if i + 1 < len(steps) else len(raw)
                    if type(step) is not int or not 0 <= start <= end <= len(raw):
                        return
                    text = raw[start:end].decode().strip()
                    if key in text:
                        matches.append((step, role, text))
    if len({m[0] for m in matches}) == len(matches):
        for _, role, text in sorted(matches):
            yield role, text


def match_record(records, job):
    expected = {question(job)}
    if job.get("outbox") == "swift_ax":
        expected.add("　".join(question(job).splitlines()))
    if job.get("synthetic"):
        expected.add(desktop_question(job))
    seen = None
    final = None
    for role, body in records:
        if role == "user" and body in expected:
            seen = body
        elif role == "assistant" and seen:
            try:
                parse_answer(body, job)
            except DeliveryError:
                continue
            if final and final != (seen, body):
                raise DeliveryError("conflict")
            final = (seen, body)
    return final


def local_records(desk, job, base=None):
    provider = job["provider"]
    root = base or Path.home()
    if desk.route_pin(provider) != job["route_pin"]:
        return ()
    thread = desk.routes[provider]
    if provider == "gemini" and valid_id(thread):
        return antigravity(root, thread, job["id"])
    if provider == "codex" and valid_id(thread):
        files = list((root / ".codex/sessions").glob("**/*" + thread + ".jsonl"))
    elif provider in CLAUDE_SLOTS:
        cli = desk.state["profiles"][provider]["cli"]
        files = list((root / ".claude/projects").glob("*/" + cli + ".jsonl"))
    else:
        return ()
    if len(files) != 1 or files[0].is_symlink() or not files[0].is_file():
        return ()
    return transcript(files[0], job)


def local_answer(desk, job, base=None):
    return match_record(local_records(desk, job, base), job)
