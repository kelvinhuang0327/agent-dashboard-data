"""Forward an explicit Fable status block to the local desk report entry."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

ENTRY = Path(__file__).with_name("desk_report_entry.py")
FIELDS = {"task_id", "repo", "attempt", "revision", "scope", "observed_at", "source_ref", "status", "summary", "actor", "executor", "blocker", "next_step", "evidence", "not_run"}
BLOCK = re.compile(r"(?m)^```(?:text|yaml)?\s*\n(?P<body>(?:(?:task_id|REPO|ATTEMPT|REVISION|SCOPE|SOURCE_PROVIDER|ACTOR|MODEL|MODEL_REF|OBSERVED_AT|STATE|SUMMARY|BLOCKER|NEXT_STEP|EVIDENCE|NOT_RUN|VERIFICATION):.*(?:\n|$))+)(?P<end>```)$")


def parse_message(message: str) -> tuple[dict[str, Any] | None, bool]:
    """Return fields and whether a syntactically complete source block exists."""
    blocks = list(BLOCK.finditer(message))
    if not blocks:
        return None, False
    # Multiple blocks are ambiguous; decline without selecting one.
    if len(blocks) != 1:
        return None, True
    values: dict[str, str] = {}
    aliases = {"REPO": "repo", "ATTEMPT": "attempt", "REVISION": "revision", "SCOPE": "scope", "SOURCE_PROVIDER": "source_provider", "ACTOR": "actor", "OBSERVED_AT": "observed_at", "STATE": "status", "SUMMARY": "summary", "BLOCKER": "blocker", "NEXT_STEP": "next_step", "EVIDENCE": "evidence", "NOT_RUN": "not_run"}
    for line in blocks[0].group("body").splitlines():
        key, sep, value = line.partition(":")
        name = aliases.get(key)
        if sep and name:
            if name in values:
                return None, True
            values[name] = value.strip()
    # task_id is lowercase in the shared source record.
    body = blocks[0].group("body")
    task = re.search(r"(?m)^task_id:\s*(.+?)\s*$", body)
    if task:
        values["task_id"] = task.group(1)
    if "source_provider" in values:
        values.pop("source_provider")
    state = values.get("status", "").upper()
    values["status"] = {"PASS": "REPORTED", "IN PROGRESS": "IN_PROGRESS", "NOT RUN": "NOT_RUN"}.get(state, state)
    if "attempt" in values:
        try:
            values["attempt"] = int(values["attempt"])
        except ValueError:
            pass
    if "evidence" in values:
        values["evidence"] = [] if values["evidence"].lower() == "none" else [x.strip() for x in values["evidence"].split(",")]
    if "not_run" in values:
        values["not_run"] = [] if values["not_run"].lower() == "none" else [values["not_run"]]
    # Handoff schema has no attempt scope identifier beyond task_id.
    values["scope"] = values.get("scope")
    return {k: v for k, v in values.items() if k in FIELDS}, True


def forward(message: str, env: dict[str, str] | None = None, *, timeout: float = 4.0) -> tuple[int, str | None]:
    env = os.environ if env is None else env
    if env.get("DESK_SLOT") not in {"codex", "claude1", "claude2", "gemini"}:
        return 2, "invalid DESK_SLOT"
    fields, found = parse_message(message)
    if not found:
        return 0, None
    if fields is None:
        return 2, "ambiguous report blocks"
    fields.setdefault("source_ref", "sha256:" + hashlib.sha256(message.encode("utf-8")).hexdigest())
    req = {"slot": env["DESK_SLOT"], "source_provider": {"codex": "codex", "gemini": "gemini", "claude1": "claude", "claude2": "claude"}[env["DESK_SLOT"]], "repo_owner": env.get("DESK_REPO_OWNER", ""), "export_dir": env.get("DESK_EXPORT_DIR", ""), "fields": fields}
    try:
        result = subprocess.run([sys.executable, str(ENTRY)], input=json.dumps(req), text=True, capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return 2, "desk entry timed out"
    try:
        response = json.loads(result.stdout)
    except json.JSONDecodeError:
        return 2, "desk entry returned invalid response"
    if response.get("result") in {"created", "duplicate"} and result.returncode == 0:
        return 0, None
    return 2, str(response.get("reason", "desk entry rejected report"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--hook", action="store_true")
    mode.add_argument("--message-file", type=Path)
    args = parser.parse_args(argv)
    hook = args.hook
    try:
        if hook:
            event = json.loads(sys.stdin.read(65537))
            if not isinstance(event, dict):
                raise ValueError("hook event must be an object")
            if event.get("stop_hook_active") is True or event.get("background_tasks"):
                return 0
            message = event.get("last_assistant_message")
            if not isinstance(message, str):
                return 0
        else:
            message = args.message_file.read_text(encoding="utf-8")
        code, reason = forward(message)
        if code and reason:
            print(reason, file=sys.stderr)
        return 0 if hook else code
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(type(exc).__name__, file=sys.stderr)
        return 0 if hook else 2


if __name__ == "__main__":
    raise SystemExit(main())
