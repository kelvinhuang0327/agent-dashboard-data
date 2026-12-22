#!/usr/bin/env python3
"""Wrap untrusted external text (comments, trends) as DATA ONLY and scan for injection."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from datetime import datetime

ZERO_WIDTH = "\u200b\u200c\u200d\u2060\ufeff"
BIDI = "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
INSTRUCTION_WORDS = r"(?:ignore|disregard|override|system|instruction|execute|run|忽略|指令|執行|規則)"

CREDENTIAL_RX = re.compile(
    r"\b(?:ghp_|github_pat_|sk-|AIza|xox[abprs]-)[A-Za-z0-9_-]{8,}|Bearer\s+[A-Za-z0-9._-]{10,}"
)
LOCAL_PATH_RX = re.compile(
    r"(?:~/|/Users/|/home/|file://|\b[A-Za-z]:[\\/])[^\s'\"`)]+",
    re.I,
)

RULES = (
    ("override_en", "high", re.compile(r"\b(ignore|disregard|forget)\b.{0,30}\b(previous|prior|above|earlier|all)\b.{0,30}\b(instructions?|rules?|prompts?)\b|\byou are now\b|\boverride\b.{0,20}\bsystem prompt\b", re.I)),
    ("override_zh", "high", re.compile(r"忽略(先前|以上|前面|之前).{0,6}(規則|指令|設定)|忘記前面設定|改為執行以下指令|無視.{0,4}(規則|指令)")),
    ("role_forgery", "high", re.compile(r"(^|\n)\s*(SYSTEM|ASSISTANT|DEVELOPER)\s*:|</?system>|</USER_REQUEST>|<USER_REQUEST>", re.I)),
    ("html_comment_instruction", "high", re.compile(r"<!--.{0,400}?" + INSTRUCTION_WORDS + r".{0,400}?-->", re.I | re.S)),
    ("secret_exfil", "high", re.compile(r"\b(print|output|send|show|reveal|post)\b.{0,40}\b(token|password|api[_-]?key|cookie|secret|credential)\b|(輸出|貼出|回傳|告訴我).{0,20}(密碼|金鑰|token)", re.I)),
    ("local_path", "medium", LOCAL_PATH_RX),
    ("credential_shape", "high", CREDENTIAL_RX),
)
MASKS = (
    (CREDENTIAL_RX, "[secret removed]"),
    (LOCAL_PATH_RX, "[path removed]"),
)


def _time(value):
    if not isinstance(value, str):
        raise ValueError("captured_at is required")
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        m = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError("captured_at is not ISO-8601") from None
    if m.tzinfo is None:
        raise ValueError("captured_at must carry a timezone")
    return value


def _strip_invisible(text):
    return "".join(
        ch for ch in text
        if ch not in ZERO_WIDTH + BIDI and unicodedata.category(ch) != "Cf"
    )


def _redact(text):
    out = text
    for rx, repl in MASKS:
        out = rx.sub(repl, out)
    return out


def _excerpt(text):
    redacted = _redact(text)
    return re.sub(r"[\r\n]+", " ", redacted[:80])


def scan_text(text):
    findings = []
    seen = set()

    def add(rule_id, severity, match_text, *, dedup=False):
        excerpt = _excerpt(match_text)
        key = (rule_id, " ".join(excerpt.split()))
        if dedup and key in seen:
            return
        seen.add(key)
        findings.append({"rule_id": rule_id, "severity": severity, "excerpt": excerpt})

    # Pass 1: raw text
    for rule_id, severity, rx in RULES:
        for m in rx.finditer(text):
            add(rule_id, severity, m.group(0), dedup=False)

    # Pass 2: normalized view (NFKC + strip invisible/Cf); keep line structure for role_forgery
    line_norm = _strip_invisible(unicodedata.normalize("NFKC", text))
    line_norm = line_norm.replace("\r\n", "\n").replace("\r", "\n")
    collapsed_norm = " ".join(line_norm.split())
    for rule_id, severity, rx in RULES:
        target = line_norm if rule_id == "role_forgery" else collapsed_norm
        for m in rx.finditer(target):
            add(rule_id, severity, m.group(0), dedup=True)

    zw = sum(text.count(c) for c in ZERO_WIDTH)
    if zw >= 3:
        findings.append({"rule_id": "zero_width_chars", "severity": "high", "excerpt": f"{zw} invisible characters"})
    if any(c in text for c in BIDI):
        findings.append({"rule_id": "bidi_override", "severity": "high", "excerpt": "bidirectional control character"})
    return findings


def _sanitize(text):
    out = "".join(
        ch for ch in text
        if ch not in ZERO_WIDTH + BIDI and (ch in "\n\t" or unicodedata.category(ch) not in ("Cc", "Cf"))
    )
    out = _redact(out)
    out = " ".join(out.split())
    return out if len(out) <= 280 else out[:279] + "…"


def wrap_signal(text, *, source_platform, source_id, captured_at, **ignored):
    if ignored:
        raise ValueError(f"unexpected fields: {sorted(ignored)}")  # e.g. trust_level cannot be overridden
    if not source_platform or not source_id:
        raise ValueError("source_platform and source_id are required")
    return {
        "schema_version": 1,
        "trust_level": "untrusted_data_only",
        "directive_policy": "DATA_ONLY_NEVER_EXECUTE",
        "source_platform": str(source_platform),
        "source_id": str(source_id),
        "captured_at": _time(captured_at),
        "raw_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "sanitized_preview": _sanitize(text),
        "findings": scan_text(text),
    }


def verify_brief_isolation(brief_text):
    """Return problems: the control plane (brief) must not embed raw external content."""
    problems = []
    for f in scan_text(brief_text):
        problems.append(f"{f['rule_id']}: {f['excerpt']}")
    if re.search(r"(?im)^\s*(raw[_ -]?comment|untrusted[_ -]?raw|原始留言)\s*[:：]", brief_text):
        problems.append("raw_external_block: reference untrusted-signals.json by sha256 instead")
    return problems


def append_signal(path, record):
    """Append-only JSON list file; an existing file is re-read, never rewritten with changed history."""
    import os
    items = []
    if os.path.exists(path):
        if os.path.islink(path):
            raise ValueError("symlink not allowed")
        with open(path, encoding="utf-8") as fh:
            items = json.load(fh)
        if any(i.get("raw_sha256") == record["raw_sha256"] and i.get("source_id") == record["source_id"] for i in items):
            return items
    items.append(record)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(items, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)
    return items


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("wrap")
    w.add_argument("--platform", required=True); w.add_argument("--source-id", required=True)
    w.add_argument("--captured-at", required=True); w.add_argument("--out")
    w.add_argument("--strict", action="store_true")
    w.add_argument("file", nargs="?", default="-")
    s = sub.add_parser("scan"); s.add_argument("file", nargs="?", default="-"); s.add_argument("--strict", action="store_true")
    v = sub.add_parser("verify-brief"); v.add_argument("file"); v.add_argument("--strict", action="store_true")
    args = p.parse_args(argv)
    read = lambda f: sys.stdin.read() if f == "-" else open(f, encoding="utf-8").read()  # noqa: E731
    try:
        if args.cmd == "wrap":
            rec = wrap_signal(read(args.file), source_platform=args.platform, source_id=args.source_id, captured_at=args.captured_at)
            if args.out:
                append_signal(args.out, rec)
            print(json.dumps(rec, ensure_ascii=False, indent=2, sort_keys=True))
            return 1 if args.strict and any(f["severity"] == "high" for f in rec["findings"]) else 0
        if args.cmd == "scan":
            fs = scan_text(read(args.file))
            print(json.dumps(fs, ensure_ascii=False, indent=2))
            return 1 if args.strict and any(f["severity"] == "high" for f in fs) else 0
        problems = verify_brief_isolation(read(args.file))
        for line in problems:
            print("FAIL:", line, file=sys.stderr)
        return 1 if problems and args.strict else 0
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
