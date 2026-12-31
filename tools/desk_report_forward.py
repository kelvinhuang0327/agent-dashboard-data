"""Forward an explicit Fable status block to the local desk report entry."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

if not __package__:  # run directly as a script: make the desk packages importable
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ENTRY = Path(__file__).with_name("desk_report_entry.py")
FIELDS = {"task_id", "repo", "attempt", "revision", "scope", "observed_at", "source_ref", "status", "summary", "actor", "executor", "blocker", "next_step", "evidence", "not_run"}
KEYS = "task_id|REPO|ATTEMPT|REVISION|SCOPE|SOURCE_PROVIDER|SOURCE_REF|ACTOR|EXECUTOR|MODEL|MODEL_REF|OBSERVED_AT|STATE|SUMMARY|BLOCKER|NEXT_STEP|EVIDENCE|NOT_RUN|VERIFICATION"
BLOCK = re.compile(r"(?m)^```(?:text|yaml)?\s*\n(?P<body>(?:(?:" + KEYS + r"):.*(?:\n|$))+)(?P<end>```)$")
# Models often leave the fence out. Read only a contiguous run of labelled rows
# that begins at task_id; forward() names any missing required fields.
BARE = re.compile(
    r"(?m)^(?P<body>task_id:[ \t]*(?![ \t<])[^\r\n]*(?:\r?\n|$)"
    r"(?:(?:" + KEYS + r"):[^\r\n]*(?:\r?\n|$))*)"
)
STARTED = re.compile(r"(?m)^task_id:[ \t]*[^<\s].*\n(?:.*\n)*?OBSERVED_AT:")
FENCE = re.compile(r"(?m)^[ \t]*```")
# Placeholders in these optional fields mean "not filled", never literal text.
EMPTY = {"", "null", "none", "unknown"}
OPTIONAL = ("actor", "executor", "blocker", "next_step", "source_ref")
REQUIRED_REPORT_FIELDS = (
    ("task_id", "task_id"),
    ("repo", "REPO"),
    ("attempt", "ATTEMPT"),
    ("revision", "REVISION"),
    ("scope", "SCOPE"),
    ("observed_at", "OBSERVED_AT"),
    ("status", "STATE"),
    ("summary", "SUMMARY"),
)
# Lines the desk never receives. They are still screened before being dropped.
WITHHELD = ("SOURCE_PROVIDER", "MODEL", "MODEL_REF", "VERIFICATION", "EVIDENCE")
LINK_SCHEME = re.compile(r"(?i)https?://")
PUBLIC_PR = re.compile(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/[1-9][0-9]*(?:#[A-Za-z0-9_-]+)?", re.I)
# Fixed entry messages (never report content) mapped to the source field.
REASON_FIELDS = (
    ("invalid Repo owner", "DESK_REPO_OWNER"),
    ("explicit private destination", "DESK_EXPORT_DIR"),
    ("invalid Repo", "REPO"),
    ("invalid task id", "task_id"),
    ("invalid attempt", "ATTEMPT"),
    ("invalid revision", "REVISION"),
    ("invalid scope", "SCOPE"),
    ("observation time", "OBSERVED_AT"),
    ("invalid observation time", "OBSERVED_AT"),
    ("invalid source pin", "SOURCE_REF"),
    ("unsupported status", "STATE"),
    ("invalid summary", "SUMMARY"),
    ("invalid blocker", "BLOCKER"),
    ("blocker is only valid", "BLOCKER"),
    ("invalid next step", "NEXT_STEP"),
    ("invalid actor", "ACTOR"),
    ("invalid executor", "EXECUTOR"),
    ("Claude slot needs", "ACTOR/EXECUTOR"),
    ("evidence must", "EVIDENCE"),
    ("invalid NOT RUN", "NOT_RUN"),
    ("NOT RUN requires", "NOT_RUN"),
)


def _outside_fence(message: str, match: re.Match[str]) -> bool:
    return len(FENCE.findall(message, 0, match.start())) % 2 == 0


def _mostly_filled(body: str) -> bool:
    """Tell a report with a missing row from prose or a template that only names some labels."""
    filled = {key for key, _, value in (line.partition(":") for line in body.splitlines())
              if value.strip() and not value.strip().startswith("<")}
    return 2 * sum(label in filled for _, label in REQUIRED_REPORT_FIELDS) > len(REQUIRED_REPORT_FIELDS)


def _blocks(message: str) -> list[re.Match[str]]:
    bare = (
        m for m in BARE.finditer(message)
        if _outside_fence(message, m) and _mostly_filled(m.group("body"))
        and not re.match(r"[ \t]*\r?\n[ \t]*(?:" + KEYS + r"):", message[m.end():])
    )
    return [*BLOCK.finditer(message), *bare]


def parse_message(message: str) -> tuple[dict[str, Any] | None, bool]:
    """Return fields and whether a syntactically complete source block exists."""
    blocks = _blocks(message)
    if not blocks:
        # A started block that cannot be read must be reported, not dropped in silence.
        return None, any(_outside_fence(message, m) for m in STARTED.finditer(message))
    # Multiple blocks are ambiguous; decline without selecting one.
    if len(blocks) != 1:
        return None, True
    values: dict[str, str] = {}
    aliases = {"task_id": "task_id", "SOURCE_REF": "source_ref", "EXECUTOR": "executor", "REPO": "repo", "ATTEMPT": "attempt", "REVISION": "revision", "SCOPE": "scope", "SOURCE_PROVIDER": "source_provider", "ACTOR": "actor", "OBSERVED_AT": "observed_at", "STATE": "status", "SUMMARY": "summary", "BLOCKER": "blocker", "NEXT_STEP": "next_step", "EVIDENCE": "evidence", "NOT_RUN": "not_run"}
    for line in blocks[0].group("body").splitlines():
        key, sep, value = line.partition(":")
        name = aliases.get(key)
        if sep and name:
            if name in values:
                return None, True
            values[name] = value.strip()
    for name in OPTIONAL:
        if name in values and values[name].lower() in EMPTY:
            del values[name]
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
    return {k: v for k, v in values.items() if k in FIELDS}, True


def _block_lines(message: str) -> list[tuple[str, str]]:
    blocks = _blocks(message)
    if not blocks:
        return []
    return [(key, value.strip()) for key, _, value in (line.partition(":") for line in blocks[0].group("body").splitlines())]


def _ambiguity(message: str) -> str:
    seen: set[str] = set()
    blocks = _blocks(message)
    if not blocks:
        return "report block: unreadable"
    if len(blocks) == 1:
        for key, _ in _block_lines(message):
            if key in seen:
                return f"{key}: field repeated"
            seen.add(key)
    return "ambiguous report blocks"


def _withheld_private(message: str) -> str | None:
    """Name a dropped line holding a local path or secret; a plain link is only dropped."""
    from tools import desk_report_entry

    for key, value in _block_lines(message):
        if key in WITHHELD and desk_report_entry.PRIVATE.search(LINK_SCHEME.sub("", value)):
            return key
    return None


def _prepare(fields: dict[str, Any], slot: str) -> None:
    """Adapt standard-format values to what the entry accepts, without loosening it."""
    from tools import desk_report_entry

    if slot.startswith("claude") and "actor" not in fields and "executor" not in fields:
        fields["executor"] = slot.capitalize()
    # The turn has just ended, so a later time was guessed; the receive time is the closest known one.
    observed = fields.get("observed_at", "")
    if desk_report_entry.TIME.fullmatch(observed):
        now = datetime.now(timezone.utc)
        try:
            if datetime.fromisoformat(observed.replace("Z", "+00:00")) > now:
                fields["observed_at"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            pass  # The entry names an impossible date.
    scope = " ".join(fields.get("scope", "").split())
    # Private text is left unchanged so that the entry refuses the whole report.
    if scope and not desk_report_entry.IDENTITY.fullmatch(scope) and not desk_report_entry.PRIVATE.search(scope):
        fields["scope"] = "scope-" + hashlib.sha256(scope.encode("utf-8")).hexdigest()[:16]
    if "evidence" in fields:
        items = [item for item in fields["evidence"] if item.lower() not in EMPTY]
        fields["evidence"] = [item for item in items if desk_report_entry.PIN.fullmatch(item)]
        skipped = len(items) - len(fields["evidence"])
        if skipped:
            print(f"EVIDENCE: skipped {skipped} item(s) without a sha256 pin", file=sys.stderr)
    if slot == "codex":
        # Check sensitive text before making the syntax safe for the public-text
        # validator. This deliberately does not weaken the entry point rules.
        for name in ("summary", "blocker", "next_step", "not_run"):
            values = fields.get(name) or []
            for value in [values] if isinstance(values, str) else values:
                candidate = PUBLIC_PR.sub("public pull request link", value)
                # The public-text validator reads full-width forms as ASCII, so look at them the same way.
                if desk_report_entry.PRIVATE.search(" ".join(unicodedata.normalize("NFKC", candidate).split())):
                    return
        # Use visibly similar Unicode separators that do not NFKC-fold back to
        # the blocked ASCII syntax in task_events.public_text. URLs are made
        # non-clickable while retaining their recognizable parts.
        substitutions = str.maketrans({
            "/": "∕", "／": "∕", "\\": "∖", "＼": "∖", "@": " (at) ", "＠": " (at) ",
            "<": "'", "＜": "'", ">": "'", "＞": "'", "`": "'", "｀": "'"})
        for name in ("summary", "blocker", "next_step", "not_run"):
            value = fields.get(name)
            if isinstance(value, str):
                clean = value.translate(substitutions)
                fields[name] = re.sub(r"(?i)https?:(∕)+([^\s]+)", lambda m: m.group(0).replace(".", "⋅"), clean)
            elif isinstance(value, list):
                fields[name] = [re.sub(r"(?i)https?:(∕)+([^\s]+)", lambda m: m.group(0).replace(".", "⋅"), item.translate(substitutions)) for item in value]


def _refused_field(request: dict[str, Any], reason: str) -> str:
    """Say which field caused a refusal, without echoing any report content."""
    from adapters.claude_adapter import TASK_ID_RE
    from tools import desk_atomic_export, desk_report_entry, desk_report_inbox, task_events

    fields = request["fields"]
    try:
        desk_report_entry._raw(request)
    except (ValueError, TypeError, KeyError) as exc:
        message = str(exc)
        if message == "required source field missing":
            required = ("repo", "task_id", "attempt", "revision", "scope", "observed_at", "status", "summary")
            names = [{"repo": "REPO", "task_id": "task_id", "status": "STATE"}.get(n, n.upper()) for n in required if n not in fields]
            return f"{', '.join(names)}: {message}"
        if message == "blocked status needs blocker and next step":
            names = [n.upper() for n in ("blocker", "next_step") if not fields.get(n)]
            return f"{', '.join(names)}: {message}"
        if message == "private text refused":
            texts = {n.upper(): [fields.get(n)] for n in ("scope", "summary", "blocker", "next_step")}
            texts["NOT_RUN"] = fields.get("not_run", [])
            for name, values in texts.items():
                if any(isinstance(v, str) and desk_report_entry.PRIVATE.search(" ".join(v.split())) for v in values):
                    return f"{name}: {message}"
        for prefix, name in REASON_FIELDS:
            if message.startswith(prefix):
                return f"{name}: {message}"
        return reason
    try:
        desk_atomic_export._private_export_dir(request["slot"], request["export_dir"])
    except ValueError as exc:
        return f"DESK_EXPORT_DIR: {exc}"
    if reason == "existing export conflicts with this task identity":
        return f"task_id/ATTEMPT: {reason}"
    for label, name in (("task_id", "task_id"), ("REPO", "repo"), ("SCOPE", "scope")):
        if fields.get(name, "").lower() in EMPTY:
            return f"{label}: an explicit value is required"
    if request["slot"].startswith("claude") and not TASK_ID_RE.match(fields["task_id"]):
        return "task_id: Claude slots need 2-80 letters, digits, '.', '_' or '-'"
    for name in ("summary", "blocker", "next_step", "not_run"):
        value = fields.get(name) or []
        for text in [value] if isinstance(value, str) else value:
            if desk_report_inbox.UNSAFE_TEXT_RE.search(text):
                return f"{name.upper()}: unsafe text refused"
            if request["slot"] == "codex":
                # The Codex converter applies the stricter public-text rule.
                try:
                    task_events.public_text(text)
                except ValueError:
                    return f"{name.upper()}: unsafe text refused (Codex public-text rule)"
    return f"unidentified field: {reason}"


def forward(message: str, env: dict[str, str] | None = None, *, timeout: float = 20.0) -> tuple[int, str | None]:
    env = os.environ if env is None else env
    if env.get("DESK_SLOT") not in {"codex", "claude1", "claude2", "gemini"}:
        return 2, "invalid DESK_SLOT"
    fields, found = parse_message(message)
    if not found:
        return 0, None
    if fields is None:
        return 2, _ambiguity(message)
    missing = [label for name, label in REQUIRED_REPORT_FIELDS if name not in fields]
    if missing:
        return 2, f"{', '.join(missing)}: required field missing"
    if str(fields.get("revision", "")).lower() in EMPTY:
        return 2, "REVISION: missing revision; an exact commit is required"
    withheld = _withheld_private(message)
    if withheld:
        return 2, f"{withheld}: private text refused"
    if env["DESK_SLOT"] == "codex":
        from tools import desk_report_entry

        for key, value in _block_lines(message):
            candidate = PUBLIC_PR.sub("public pull request link", value)
            if key in {"SUMMARY", "BLOCKER", "NEXT_STEP", "NOT_RUN"} and desk_report_entry.PRIVATE.search(" ".join(candidate.split())):
                return 2, f"{key}: private text refused"
    _prepare(fields, env["DESK_SLOT"])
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
    return 2, _refused_field(req, str(response.get("reason", "desk entry rejected report")))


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
    except (ImportError, OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        print(type(exc).__name__, file=sys.stderr)
        return 0 if hook else 2


if __name__ == "__main__":
    raise SystemExit(main())
