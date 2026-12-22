"""Read local manager identifiers on demand. No account credentials or transcript output."""
import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID


CLAUDE_SLOTS = ("claude1", "claude2")


def muse_target(binding):
    if isinstance(binding, str) and re.fullmatch(r"main:[0-9a-f]{64}:[0-9a-f]{64}", binding):
        return tuple(binding.split(":"))
    return None


def muse_binding(name, quote):
    """Pin the connected assistant and a prior reply. Never store the supplied text."""
    if not (isinstance(name, str) and 1 <= len(name) <= 80 and name.isprintable() and name.strip()
            and isinstance(quote, str) and 12 <= len(quote) <= 500 and quote.isprintable()):
        return ""
    return "main:" + ":".join(hashlib.sha256(s.encode()).hexdigest() for s in (name, quote))


def dot_target(binding):
    if not isinstance(binding, str):
        return None
    fields = binding.split(":")
    if len(fields) != 3:
        return None
    thread, message, anchor = fields
    owner, _, channel = thread.partition("~")
    if (not valid_id(owner) or not re.fullmatch("[0-9a-f]{32}", channel)
            or not re.fullmatch("Sentinel_[0-9a-f]{32}", message)
            or not re.fullmatch("[0-9a-f]{64}", anchor)):
        return None
    return thread, message, anchor


def dot_binding(link, quote):
    """Only an explicit SK message link and the fingerprint of its visible text."""
    m = re.fullmatch(r"https://chatgpt\.com/dots\?id=([a-f0-9-]+)~([0-9a-f]+)&message_id=(Sentinel_[a-f0-9]+)", link)
    if not m or not 12 <= len(quote) <= 360 or not quote.isprintable() or "SK" not in quote:
        return ""
    pin = hashlib.sha256(quote.encode()).hexdigest()
    value = f"{m[1]}~{m[2]}:{m[3]}:{pin}"
    return value if dot_target(value) else ""


def valid_id(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except ValueError:
        return False


def profile_code(file):
    group = file.parent.parent.name + "/" + file.parent.name
    return hashlib.sha256(group.encode()).hexdigest()


def claude_rows(home, thread=None):
    root = home / "Library/Application Support/Claude/claude-code-sessions"
    if thread is not None and (not thread.startswith("local_") or not valid_id(thread[6:])):
        return
    pattern = "*/*/" + (thread or "local_*") + ".json"
    for file in root.glob(pattern):
        if (not valid_id(file.parent.parent.name) or not valid_id(file.parent.name)
                or any(p.is_symlink() for p in (root, file.parent.parent, file.parent, file))):
            continue
        try:
            stat = file.stat()
            if not file.is_file() or stat.st_size > 2_000_000:
                continue
            record = json.loads(file.read_bytes())
            if (not isinstance(record, dict) or record.get("title") != "總管"
                    or record.get("isArchived") is not False or file.stem != record.get("sessionId")
                    or not valid_id(file.stem[6:]) or not valid_id(record.get("cliSessionId"))):
                continue
            yield {"thread": file.stem, "cli": record["cliSessionId"], "group": profile_code(file),
                   "updated": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat()}
        except (ValueError, OSError):
            continue


def claude_match(thread, home=None):
    hits = list(claude_rows(home or Path.home(), thread))
    if len(hits) != 1:
        return None
    return {key: hits[0][key] for key in ("group", "cli")}


def codex_rows(home):
    index = home / ".codex/session_index.jsonl"
    if index.is_symlink():
        return
    latest = {}
    with index.open(encoding="utf-8") as lines:
        for line in lines:
            row = json.loads(line)
            if isinstance(row, dict) and valid_id(row.get("id")):
                latest[row["id"]] = (row.get("thread_name"), row.get("updated_at"))
    for thread, (title, when) in latest.items():
        if title == "總管" and isinstance(when, str):
            if any((index.parent / "sessions").glob("**/*" + thread + ".jsonl")):
                yield {"thread": thread, "updated": datetime.fromisoformat(
                    when.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()}


def open_antigravity(home):
    """Read the last committed snapshot, including the active desktop's WAL."""
    file = home / ".gemini/antigravity/conversation_summaries.db"
    wal = file.with_name(file.name + "-wal")
    shm = file.with_name(file.name + "-shm")
    if (not file.is_file() or any(p.is_symlink() for p in (file.parent, file, wal, shm))
            or (wal.exists() and not (wal.is_file() and shm.is_file()))):
        raise ValueError("index unavailable")
    # Only use the live reader if the platform already owns both sidecars.
    options = "?mode=ro" if wal.is_file() else "?mode=ro&immutable=1"
    db = sqlite3.connect(file.as_uri() + options, uri=True, timeout=0.2)
    try:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        return db
    except sqlite3.Error:
        db.close()
        raise


def antigravity_rows(home):
    db = open_antigravity(home)
    try:
        query = ("SELECT conversation_id,last_modified_time FROM conversation_summaries "
                 "WHERE title=? AND coalesce(parent_conversation_id,'')=''")
        for thread, when in db.execute(query, ("總管",)):
            if valid_id(thread):
                yield {"thread": thread, "updated": datetime.fromisoformat(
                    str(when).replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()}
    finally:
        db.close()


def discover(home=None):
    home = home or Path.home()
    candidates, missing = {}, []
    for provider, loader in (("claude", claude_rows), ("codex", codex_rows), ("gemini", antigravity_rows)):
        try:
            rows = sorted(loader(home), key=lambda r: r["updated"], reverse=True)
        except (OSError, ValueError, sqlite3.Error, OverflowError):
            rows = []
        if not rows:
            missing.append(provider)
        candidates[provider] = rows
    return {"candidates": candidates, "missing": missing}
