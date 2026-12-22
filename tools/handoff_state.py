#!/usr/bin/env python3
"""Handoff state header: parse, state machine, TTL staleness, event_id dedupe."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from datetime import datetime, timedelta

STATES = ("DRAFT", "IN_PROGRESS", "BLOCKED", "REPORTED", "READY_FOR_HUMAN", "PUBLISHED")
REQUIRED = ("task_id", "attempt", "state", "current_owner", "artifact_version", "updated_at", "ttl_minutes", "stop_after")
OPTIONAL = ("event_id", "blocker", "next_step", "actor_kind")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
VER_RE = re.compile(r"^v[1-9][0-9]{0,3}$")
EVENT_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}$")
TRANSITIONS = {
    "DRAFT": {"IN_PROGRESS", "BLOCKED"},
    "IN_PROGRESS": {"BLOCKED", "REPORTED"},
    "BLOCKED": {"IN_PROGRESS", "REPORTED"},
    "REPORTED": {"IN_PROGRESS", "BLOCKED", "READY_FOR_HUMAN"},
    "READY_FOR_HUMAN": {"PUBLISHED", "IN_PROGRESS", "BLOCKED"},
    "PUBLISHED": set(),
}
EXPIRING = ("IN_PROGRESS", "BLOCKED", "REPORTED")


def _has_visible_text(value: str) -> bool:
    if not isinstance(value, str):
        return False
    normalized = unicodedata.normalize("NFKC", value)
    return any(
        not ch.isspace() and unicodedata.category(ch) not in ("Cf", "Cc")
        for ch in normalized
    )


def _require_int(value, field: str) -> int:
    if type(value) is not int:
        raise ValueError(f"{field} must be an integer")
    return value


def parse_time(value, field="time"):
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field} is required")
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{field} is not ISO-8601: {value!r}") from None
    if moment.tzinfo is None:
        raise ValueError(f"{field} must carry an explicit timezone")
    return moment


def _frontmatter(text):
    lines = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        raise ValueError("header must start with '---'")
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        raise ValueError("header is not closed with '---'") from None
    return lines[1:end]


def parse_header(markdown_text):
    raw = {}
    for line in _frontmatter(markdown_text):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if not sep or key not in REQUIRED + OPTIONAL:
            raise ValueError(f"unknown or malformed header line: {line!r}")
        if key in raw:
            raise ValueError(f"duplicate key: {key}")
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        raw[key] = value
    missing = [k for k in REQUIRED if k not in raw]
    if missing:
        raise ValueError(f"missing keys: {', '.join(missing)}")
    h = dict(raw)
    for k in ("attempt", "ttl_minutes"):
        if not isinstance(raw[k], str) or not re.fullmatch(r"[0-9]+", raw[k]):
            raise ValueError(f"{k} must be an integer")
        h[k] = _require_int(int(raw[k]), k)
    if h["attempt"] < 1:
        raise ValueError("attempt must be >= 1")
    if not 1 <= h["ttl_minutes"] <= 10080:
        raise ValueError("ttl_minutes must be 1..10080")
    if h["state"] not in STATES:
        raise ValueError(f"invalid state: {h['state']!r}")
    for k in ("task_id", "current_owner"):
        if not ID_RE.fullmatch(h[k]):
            raise ValueError(f"invalid {k}: {h[k]!r}")
    if not VER_RE.fullmatch(h["artifact_version"]):
        raise ValueError(f"invalid artifact_version: {h['artifact_version']!r}")
    if not _has_visible_text(h["stop_after"]):
        raise ValueError("stop_after must be non-empty")
    if len(h["stop_after"]) > 280:
        raise ValueError("stop_after too long")
    parse_time(h["updated_at"], "updated_at")
    if "actor_kind" in h and h["actor_kind"] not in ("agent", "human"):
        raise ValueError("actor_kind must be agent or human")
    if h["state"] == "BLOCKED" and not (h.get("blocker") and h.get("next_step")):
        raise ValueError("BLOCKED requires blocker and next_step")
    if "event_id" in h:
        if not EVENT_RE.fullmatch(h["event_id"]):
            raise ValueError("invalid event_id")
    else:
        ident = [h["task_id"], h["attempt"], h["state"], h["current_owner"], h["artifact_version"], h["updated_at"]]
        digest = hashlib.sha256(json.dumps(ident, separators=(",", ":")).encode()).hexdigest()
        h["event_id"] = "hf-" + digest[:32]
    return h


def validate_transition(prev, nxt, *, actor_kind="agent"):
    """Raise ValueError when prev -> nxt is not allowed."""
    if prev["task_id"] != nxt["task_id"]:
        raise ValueError("task_id changed")
    prev_attempt = _require_int(prev["attempt"], "attempt")
    nxt_attempt = _require_int(nxt["attempt"], "attempt")
    if "ttl_minutes" in prev:
        _require_int(prev["ttl_minutes"], "ttl_minutes")
    if "ttl_minutes" in nxt:
        _require_int(nxt["ttl_minutes"], "ttl_minutes")
    if nxt_attempt < prev_attempt:
        raise ValueError("attempt cannot go backwards")
    if nxt["state"] == "PUBLISHED" and actor_kind != "human":
        raise ValueError("only a human may move a task to PUBLISHED")
    if nxt["state"] == "BLOCKED" and not (nxt.get("blocker") and nxt.get("next_step")):
        raise ValueError("BLOCKED requires blocker and next_step")
    same_attempt_state = nxt_attempt == prev_attempt and nxt["state"] == prev["state"]
    if not same_attempt_state and nxt["state"] not in TRANSITIONS[prev["state"]]:
        if nxt_attempt > prev_attempt and nxt["state"] in ("DRAFT", "IN_PROGRESS"):
            return True  # a new attempt may restart
        raise ValueError(f"illegal transition {prev['state']} -> {nxt['state']}")
    return True


def effective_state(header, now_iso):
    now = parse_time(now_iso, "now")
    if "attempt" in header:
        _require_int(header["attempt"], "attempt")
    ttl_minutes = _require_int(header["ttl_minutes"], "ttl_minutes")
    stale_at = parse_time(header["updated_at"]) + timedelta(minutes=ttl_minutes)
    if header["state"] in EXPIRING and now >= stale_at:
        return {"effective_state": "STALE", "last_known_state": header["state"], "stale_at": stale_at.isoformat()}
    return {"effective_state": header["state"], "last_known_state": None, "stale_at": stale_at.isoformat()}


def dedupe_events(headers):
    seen = {}
    for h in headers:
        old = seen.get(h["event_id"])
        if old is not None and old != h:
            raise ValueError(f"conflicting content for event_id {h['event_id']}")
        seen.setdefault(h["event_id"], h)
    return list(seen.values())


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("parse"); a.add_argument("file")
    b = sub.add_parser("check-transition"); b.add_argument("prev"); b.add_argument("next")
    b.add_argument("--actor-kind", default="agent", choices=["agent", "human"])
    c = sub.add_parser("status"); c.add_argument("file"); c.add_argument("--now", required=True)
    d = sub.add_parser("dedupe"); d.add_argument("files", nargs="+")
    args = p.parse_args(argv)
    load = lambda path: parse_header(open(path, encoding="utf-8").read())  # noqa: E731
    try:
        if args.cmd == "parse":
            print(json.dumps(load(args.file), ensure_ascii=False, indent=2, sort_keys=True))
        elif args.cmd == "check-transition":
            validate_transition(load(args.prev), load(args.next), actor_kind=args.actor_kind)
            print("OK")
        elif args.cmd == "status":
            print(json.dumps(effective_state(load(args.file), args.now), indent=2, sort_keys=True))
        else:
            print(json.dumps(dedupe_events([load(f) for f in args.files]), ensure_ascii=False, indent=2, sort_keys=True))
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
