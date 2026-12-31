"""Import explicit local exports at the existing desk refresh boundary."""
import json
import os
import re
import stat
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from adapters.claude_adapter import to_event
from adapters.codex import from_report
from adapters.gemini import normalize_gemini_event

from .desk_inbox_bridge import _safe_event
from .task_events import validate_event
from .desk_report_inbox import append_once, normalize_report
from .desk_rounds import ERRORS, check_id, read
from .validate import _unique

SLOTS = ("codex", "claude1", "claude2", "gemini")
PRIVATE_INTAKE_FILE = "task-report-intake-local.json"
IMPORT_REASONS = (
    "匯出目錄不存在", "匯出目錄無法核對", "來源讀取時間無法核對",
    "檔案或 JSON 無法核對", "Repo 不在清單", "回報欄位或來源身分不符",
    "收件檔無法寫入或事件內容衝突",
)


def _private_timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        return None
    return value if parsed.tzinfo is not None and parsed.utcoffset() is not None else None


def _write_private_source_reads(folder, source_reads):
    path = folder / PRIVATE_INTAKE_FILE
    if path.is_symlink() or path.exists() and (
            not path.is_file() or path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077):
        raise ValueError("private source-read record required")
    payload = {"format": 1, "sources": {
        slot: {"last_success_at": _private_timestamp(source_reads.get(slot))} for slot in SLOTS
    }}
    descriptor, temporary = tempfile.mkstemp(prefix=".task-report-intake-", dir=folder)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        if path.is_symlink():
            raise ValueError("private source-read record cannot be a symlink")
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _read_private_source_reads(folder):
    path = folder / PRIVATE_INTAKE_FILE
    if not path.exists():
        return {}
    if path.is_symlink() or not path.is_file() or path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077:
        return {}
    payload = json.loads(read(path)[0], object_pairs_hook=_unique)
    if not isinstance(payload, dict) or payload.get("format") != 1 or not isinstance(payload.get("sources"), dict):
        return {}
    source_reads = payload["sources"]
    if set(source_reads) != set(SLOTS):
        return {}
    result = {}
    for slot in SLOTS:
        value = source_reads[slot]
        if not isinstance(value, dict) or set(value) != {"last_success_at"}:
            return {}
        timestamp = value["last_success_at"]
        if timestamp is not None and _private_timestamp(timestamp) is None:
            return {}
        result[slot] = timestamp
    return result


def private_source_intake(folder, feed):
    """Combine local last-read times with fixed rejection counts and reasons."""
    try:
        source_reads = _read_private_source_reads(folder)
    except ERRORS:
        source_reads = {}
    counts = feed.get("intake", {}) if isinstance(feed, dict) else {}
    details = feed.get("import_details", []) if isinstance(feed, dict) else []
    result = {}
    for slot in SLOTS:
        source_count = counts.get(slot, {}) if isinstance(counts, dict) else {}
        reasons = []
        if isinstance(details, list):
            for detail in details:
                if (isinstance(detail, (tuple, list)) and len(detail) == 3 and detail[0] == slot
                        and detail[2] in IMPORT_REASONS and detail[2] not in reasons):
                    reasons.append(detail[2])
        timestamp = source_reads.get(slot) if slot in counts else None
        if timestamp is None and not reasons:
            reasons.append("來源讀取時間無法核對")
        skipped = source_count.get("skipped") if isinstance(source_count, dict) else None
        result[slot] = {
            "last_success_at": timestamp,
            "skipped": skipped if type(skipped) is int and skipped >= 0 else None,
            "reasons": reasons,
        }
    return result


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


def _configured_workspace(folder):
    """Read the configured workspace without following a config or workspace symlink."""
    config = folder / "repo-sources.json"
    try:
        payload = json.loads(read(config)[0], object_pairs_hook=_unique)
        value = payload.get("workspace") if isinstance(payload, dict) else None
        if not isinstance(value, str):
            return None
        workspace = Path(value)
        if (not workspace.is_absolute() or workspace.is_symlink() or not workspace.is_dir()
                or workspace.resolve() != workspace.absolute()):
            return None
        return workspace
    except ERRORS:
        return None


def _safe_repo_directory_name(name):
    return (isinstance(name, str) and bool(name) and name not in {".", ".."}
            and "/" not in name and "\\" not in name
            and os.sep not in name and (os.altsep is None or os.altsep not in name))


def _origin_identity(remote):
    """Return an origin's owner and repository for URL and scp-style remotes."""
    if not isinstance(remote, str) or not remote:
        return None
    parsed = urlsplit(remote)
    if parsed.scheme:
        if parsed.scheme.lower() not in {"https", "http", "ssh", "git"} or not parsed.hostname:
            return None
        path = parsed.path
    else:
        match = re.fullmatch(r"(?:[^@/:\s]+@)?[^/:\s]+:([^\s]+)", remote)
        if not match:
            return None
        path = match.group(1)
    pieces = path.strip("/").split("/")
    if len(pieces) != 2:
        return None
    repo = pieces[1]
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not pieces[0] or not repo:
        return None
    return pieces[0], repo


def _repo_alias(workspace, name, repos, owner):
    """Map a local checkout folder to its configured repo name when origin proves it."""
    if workspace is None or not owner or not _safe_repo_directory_name(name):
        return None
    directory = workspace / name
    try:
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode):
            return None
        result = subprocess.run(
            ["git", "-C", str(directory), "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=2.0, check=False,
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    identity = _origin_identity(result.stdout.strip())
    if identity is None:
        return None
    remote_owner, repo = identity
    if remote_owner.casefold() != owner.casefold() or repo not in repos:
        return None
    return repo


def refresh_exports(folder, repos, owner, *, diagnostics=None, unlisted=None):
    """Count valid files currently present, not newly written events.

    Optional private diagnostics use fixed reason labels, without raw file names or exception text.
    Optional ``unlisted`` counts valid repo names that stay outside the list after folder mapping.
    """
    inbox = folder / "task-reports.jsonl"
    published = datetime.now(timezone.utc).isoformat(timespec="seconds")
    result = {}
    source_reads = {}
    workspace = _configured_workspace(folder)
    repo_aliases = {}
    for slot in SLOTS:
        directory = folder / (slot + "-exports")
        count = result[slot] = {"loaded": 0, "skipped": 0}
        if not directory.exists() and not directory.is_symlink():
            source_reads[slot] = None
            if diagnostics is not None:
                diagnostics.append((slot, 0, "匯出目錄不存在"))
            continue
        try:
            st = directory.stat()
            if (not directory.is_dir() or directory.resolve() != directory.absolute()
                    or st.st_uid != os.getuid() or st.st_mode & 0o077):
                raise ValueError("private directory required")
            paths = sorted(directory.glob("*.json"))
        except ERRORS:
            source_reads[slot] = None
            count["skipped"] += 1
            if diagnostics is not None:
                diagnostics.append((slot, 0, "匯出目錄無法核對"))
            continue
        source_reads[slot] = published
        for position, file in enumerate(paths, 1):
            reason = "檔案或 JSON 無法核對"
            try:
                raw = json.loads(read(file)[0], object_pairs_hook=_unique)
                reason = "Repo 不在清單"
                raw_repo = raw["repo"]
                if raw_repo not in repos:
                    if raw_repo not in repo_aliases:
                        repo_aliases[raw_repo] = _repo_alias(workspace, raw_repo, repos, owner)
                    canonical_repo = repo_aliases[raw_repo]
                    if canonical_repo is None:
                        if unlisted is not None:
                            unlisted[check_id(raw_repo)] += 1
                        raise ValueError("unexpected repository")
                    raw = dict(raw, repo=canonical_repo)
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
    _write_private_source_reads(folder, source_reads)
    return result
