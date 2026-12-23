"""Import explicit local exports at the existing desk refresh boundary."""
import json
import os
import re
from datetime import datetime, timezone

from adapters.claude_adapter import to_event
from adapters.codex import from_report
from adapters.gemini import normalize_gemini_event

from .desk_inbox_bridge import _safe_event
from .task_events import validate_event
from .desk_report_inbox import append_once, normalize_report
from .desk_rounds import ERRORS, read
from .validate import _unique

SLOTS = ("codex", "claude1", "claude2", "gemini")


def convert(slot, raw, published, owner):
    if not isinstance(raw, dict) or raw.get("synthetic") or raw.get("is_synthetic"):
        raise ValueError("expected an explicit production export")
    provider = "claude" if slot in SLOTS[1:3] else slot
    if slot not in SLOTS or raw.get("source_provider", provider) != provider:
        raise ValueError("wrong export source")
    if slot.startswith("claude"):
        event = to_event(raw["report"], published)
        alias = slot.capitalize()
        aliases = {event.get("actor"), event.get("executor")} & {"Claude1", "Claude2"}
        if (not owner or raw["repo_owner"] != owner or event["repo"] != owner + "/" + raw["repo"]
                or aliases != {alias} or event.get("verification") or event.get("synthetic")):
            raise ValueError("unbound Claude report")
        event.update(repo=raw["repo"], revision=raw["revision"], scope=raw["scope"],
                     source_ref="sha256:" + event["adapter"]["source_digest"].removeprefix("sha256:"))
        # Export prose and its private evidence remain in the original file.
        event["evidence"] = []
        label = event["adapter"]["reported_status"]
        if label in ("FAIL", "FAILED", "NOT_RUN"):
            event.update(state="NOT_RUN" if label == "NOT_RUN" else "FAILED", blocker=None, next_step=None)
    elif slot == "codex" and "status_text" in raw:
        fields = {k: raw[k] for k in ("repo", "task_id", "attempt", "revision",
                  "observed_at", "source_ref", "summary", "actor", "executor",
                  "blocker", "next_step", "evidence", "not_run") if k in raw}
        # Preserve explicit failure and NOT RUN, which the public schema folds into UNKNOWN.
        pattern = r"(?im)^([ \t]*(?:[-*] )?(?:\*\*)?STATUS(?:\*\*)?[:：](?:\*\*)?[ \t]*)(NOT[ _]RUN|FAIL(?:ED)?)[ \t]*\r?$"
        status = re.search(pattern, raw["status_text"])
        text = re.sub(pattern, r"\1UNKNOWN", raw["status_text"])
        # The report entry only accepts SHA-256 pins as evidence; from_report accepts only
        # public links. Keep the pins in the private row, as _safe_event never projects them.
        evidence = fields.get("evidence", [])
        pins = [item for item in evidence if re.fullmatch(r"sha256:[0-9a-fA-F]{64}", str(item))]
        fields["evidence"] = [item for item in evidence if item not in pins]
        event = from_report(text, **fields, published_at=published)
        event["evidence"] += pins
        if status:
            event["state"] = "FAILED" if status[2].upper().startswith("FAIL") else "NOT_RUN"
        event["scope"] = raw["scope"]
    elif slot == "gemini" and str(raw.get("state")).upper().replace(" ", "_") in ("FAILED", "NOT_RUN"):
        event = dict(raw, state=raw["state"].upper().replace(" ", "_"))
    elif slot == "gemini":
        if not raw.get("state") or not raw.get("observed_at"):
            raise ValueError("missing observation")
        # Never change identity on re-import. Apply source TTL at display time.
        converted = normalize_gemini_event(raw, published_at=published, now=raw["observed_at"])
        event = dict(raw, state={"pending_acceptance": "REPORTED"}.get(converted["state"], converted["state"]))
        event.update({k: converted.get(k) for k in ("actor", "executor", "summary", "blocker", "next_step")})
    else:
        event = dict(raw)
    if (str(event.get("source_ref")).lower() in {"unknown", "none", "manual:gemini-import"}
            or event.get("blocker") == "Blocked (reason not specified in manual report)"):
        raise ValueError("missing source evidence")
    event["source_provider"] = provider
    return normalize_report(event, published)


def refresh_exports(folder, repos, owner, *, diagnostics=None):
    """Count valid files currently present, not newly written events.

    Optional private diagnostics use fixed reason labels, without raw file names or exception text.
    """
    inbox = folder / "task-reports.jsonl"
    published = datetime.now(timezone.utc).isoformat(timespec="seconds")
    result = {}
    for slot in SLOTS:
        directory = folder / (slot + "-exports")
        count = result[slot] = {"loaded": 0, "skipped": 0}
        if not directory.exists() and not directory.is_symlink():
            continue
        try:
            st = directory.stat()
            if (not directory.is_dir() or directory.resolve() != directory.absolute()
                    or st.st_uid != os.getuid() or st.st_mode & 0o077):
                raise ValueError("private directory required")
            paths = sorted(directory.glob("*.json"))
        except ERRORS:
            count["skipped"] += 1
            if diagnostics is not None:
                diagnostics.append((slot, 0, "匯出目錄無法核對"))
            continue
        for position, file in enumerate(paths, 1):
            reason = "檔案或 JSON 無法核對"
            try:
                raw = json.loads(read(file)[0], object_pairs_hook=_unique)
                reason = "Repo 不在清單"
                if raw["repo"] not in repos:
                    raise ValueError("unexpected repository")
                reason = "回報欄位或來源身分不符"
                event = convert(slot, raw, published, owner)
                validate_event(_safe_event(event))
                reason = "收件檔無法寫入或事件內容衝突"
                action = append_once(inbox, event)
                if diagnostics is not None:
                    diagnostics.append((slot, position, action))
                count["loaded"] += 1
            except ERRORS:
                count["skipped"] += 1
                if diagnostics is not None:
                    diagnostics.append((slot, position, reason))
    return result
