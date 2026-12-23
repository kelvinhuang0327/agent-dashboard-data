#!/usr/bin/env python3
"""Claude source adapter: exported fable-method v2 reports -> shared task events.

Read-only status, not a dispatcher. It reads only report files that a coordinator
exported on purpose (see adapters/claude_adapter.md). It never opens Claude
conversations, transcripts or logs, and copies only labelled report fields after
redaction. Nothing here assigns, claims, approves, reruns or merges work.

The event shape follows the 2026-12-17 handoff field list. Codex owns the final
schema (schema/task-event.schema.json); until it exists this is a draft contract.
"""
import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

DESCRIPTION = "Claude source adapter: exported fable-method v2 reports -> shared task events."
ADAPTER_VERSION = "claude-adapter/0.1"
REPORT_FORMAT = "claude-task-report/v1"
PROVIDER = "claude"
DEFAULT_PUBLIC_REPOS = ("kelvinhuang0327/agent-dashboard-data",)

EVENT_FIELDS = (
    "event_id", "task_id", "attempt", "repo", "source_provider", "actor", "executor",
    "model",
    "observed_at", "published_at", "source_ref", "state", "summary", "blocker",
    "next_step", "evidence", "not_run", "metrics", "verification", "stale_at",
    "synthetic", "adapter")
STATES = ("in_progress", "blocked", "reported", "accepted", "unknown")
# Freshness is measured from observed_at, so re-importing or re-rendering never
# extends it. accepted is final and does not expire.
TTL_HOURS = {"in_progress": 4, "blocked": 24, "reported": 72,
             "unknown": 0, "accepted": None}
DISPLAY = {"in_progress": "進行中", "blocked": "阻塞", "reported": "已回報待驗",
           "accepted": "已驗收", "unknown": "尚無回報",
           "last_known": "最後已知回報"}

STATUS_MAP = {
    "IN_PROGRESS": "in_progress", "RUNNING": "in_progress", "STARTED": "in_progress",
    "BLOCKED": "blocked", "NOT_RUN": "blocked", "PENDING": "blocked",
    "PASS": "reported", "DONE": "reported", "PARTIAL": "reported",
    # A FAIL is shown as reported; adapter.reported_status keeps the FAIL.
    "FAIL": "reported", "FAILED": "reported",
    # Being assigned or claimed is not a start report; the task did not run here.
    "ASSIGNED": "unknown", "CLAIMED": "unknown", "QUEUED": "unknown",
    "DUPLICATE_RUN": "unknown", "WRONG_CONVERSATION": "unknown",
}
HEADER_KEYS = {"format", "kind", "task_id", "attempt", "repo", "actor", "model",
               "executor", "model_verified_by", "model_ref", "observed_at", "source_ref",
               "synthetic", "worker"}
FIELD_ALIASES = {
    "STATUS": "STATUS", "SUMMARY": "SUMMARY", "SOURCE + PIN": "SOURCE", "SOURCE+PIN": "SOURCE",
    "CHANGED": "CHANGED", "VERIFIED": "VERIFIED", "NOT RUN": "NOT_RUN", "NOT_RUN": "NOT_RUN",
    "NEXT": "NEXT", "BLOCKER": "BLOCKER", "PENDING": "PENDING", "EVIDENCE": "EVIDENCE",
    "RESULT": "RESULT", "SCOPE": "SCOPE", "METRIC": "METRIC",
}
SINGLE_FIELDS = {"STATUS", "RESULT", "SCOPE"}
EMPTY_VALUES = {"", "none", "無", "-", "—", "n/a", "na", "null"}
CI_ACTORS = {"ci", "github-actions", "github actions", "actions", "bot", "self", "worker"}

FIELD_RE = re.compile(
    r"^\s*(?:[-*]\s+)?(?:\*\*)?("
    + "|".join(re.escape(k) for k in sorted(FIELD_ALIASES, key=len, reverse=True))
    + r")(?:\*\*)?\s*[:：]\s*(?:\*\*)?\s*(.*)$")
ITEM_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+(.*\S)\s*$|^\s{2,}(\S.*?)\s*$")
FENCE_RE = re.compile(r"^\s*(```|~~~)")
TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,79}$")
REPO_RE = re.compile(r"^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$")
IDENTITY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")
MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
SHA256_REF_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
TIME_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])$")
GH_REF_RE = re.compile(r"github:[A-Za-z0-9-]+/[A-Za-z0-9._-]+(?:@[0-9a-f]{7,40}|#\d+)")
DIGEST_REF_RE = re.compile(r"claude-report:sha256:[0-9a-f]{64}")
STATUS_TOKEN_RE = re.compile(r"^\s*(IN[ _]PROGRESS|NOT[ _]RUN|[A-Z_]+)\b\s*[-–—:：(]?\s*(.*?)\)?\s*$", re.I)

URL_RE = re.compile(r"(?:https?|file)://[^\s)\]>'\"`]+")
PATH_RE = re.compile(
    r"(?:~/|(?<![\w.])/(?:Users|home|private|tmp|var|Volumes|opt|etc|root|mnt|Library|System)\b)"
    r"[^\s'\"`)\],;]*")
WIN_PATH_RE = re.compile(r"\b[A-Za-z]:\\[^\s'\"`,;]*")
SECRET_RES = (
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\b(?:token|password|passwd|secret|api[_-]?key|cookie)\s*[=:]\s*\S+"),
)
EMAIL_RE = re.compile(r"[\w.+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
SESSION_RE = re.compile(r"\b(?:local|session)_[0-9a-f]{8}[0-9a-f-]{4,}")
MAX_TEXT = 280


class AdapterError(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise AdapterError(message)


def parse_time(value, field):
    require(isinstance(value, str) and TIME_RE.fullmatch(value),
            f"{field} must be an ISO-8601 timestamp with timezone")
    require(not value.endswith("-00:00"), f"{field} timezone offset must be known")
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise AdapterError(f"{field} is not ISO-8601: {value!r}") from None
    require(moment.tzinfo is not None, f"{field} must carry a timezone")
    return moment


def safe_identity(value, redactor):
    """Keep only a source-supplied, schema-safe identity token."""
    if not value:
        return None
    cleaned = redactor.clean(value)
    return cleaned if IDENTITY_RE.fullmatch(cleaned) else None


def public_url(url, public_repos):
    lowered = url.lower()
    return any(lowered == f"https://github.com/{r}".lower()
               or lowered.startswith(f"https://github.com/{r}/".lower()) for r in public_repos)


class Redactor:
    """Removes private material from one text field at a time and counts removals."""

    def __init__(self, public_repos):
        self.public_repos = tuple(public_repos)
        self.count = 0

    def _sub(self, pattern, repl, text):
        text, n = pattern.subn(repl, text)
        self.count += n
        return text

    def clean(self, text):
        def link(match):
            url = match.group(0).rstrip(".,;:")
            tail = match.group(0)[len(url):]
            if public_url(url, self.public_repos):
                return match.group(0)
            self.count += 1
            return "[link removed]" + tail

        text = URL_RE.sub(link, text)
        for pattern in SECRET_RES:
            text = self._sub(pattern, "[secret removed]", text)
        text = self._sub(EMAIL_RE, "[email removed]", text)
        text = self._sub(PATH_RE, "[path removed]", text)
        text = self._sub(WIN_PATH_RE, "[path removed]", text)
        text = self._sub(SESSION_RE, "[session removed]", text)
        text = " ".join(text.split())
        return text if len(text) <= MAX_TEXT else text[:MAX_TEXT - 1] + "…"


def leaks(value, public_repos):
    """Every private-looking string left anywhere in an event (should be empty)."""
    found = []
    if isinstance(value, dict):
        for item in value.values():
            found += leaks(item, public_repos)
    elif isinstance(value, list):
        for item in value:
            found += leaks(item, public_repos)
    elif isinstance(value, str):
        found += [u for u in URL_RE.findall(value)
                  if not public_url(u.rstrip(".,;:"), public_repos)]
        for pattern in (PATH_RE, WIN_PATH_RE, EMAIL_RE, SESSION_RE) + SECRET_RES:
            found += [m.group(0) for m in pattern.finditer(value)]
    return found


def normalize(text):
    text = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.rstrip() for line in text.split("\n")).strip("\n") + "\n"


def split_header(text):
    lines = text.split("\n")
    require(lines and lines[0] == "---", "report must start with a '---' header")
    try:
        end = lines.index("---", 1)
    except ValueError:
        raise AdapterError("report header is not closed with '---'") from None
    header = {}
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        key, value = key.strip(), value.strip()
        require(sep and key in HEADER_KEYS, f"unknown header line: {key!r}")
        require(key not in header, f"duplicate header key: {key}")
        header[key] = None if value.lower() in EMPTY_VALUES else value
    return header, lines[end + 1:]


def parse_fields(lines):
    """Labelled fields only. Anything else (prose, transcripts, code, logs) is dropped."""
    fields, current, dropped, fenced = {}, None, 0, False
    for line in lines:
        if FENCE_RE.match(line):
            fenced, current = not fenced, None
            dropped += 1
            continue
        if fenced:
            dropped += 1
            continue
        if not line.strip():
            continue
        match = FIELD_RE.match(line)
        if match:
            current = FIELD_ALIASES[match.group(1)]
            require(not (current in SINGLE_FIELDS and current in fields),
                    f"field {current} appears twice")
            values = fields.setdefault(current, [])
            if match.group(2).strip():
                values.append(match.group(2).strip())
            continue
        item = ITEM_RE.match(line)
        if current and item:
            fields[current].append((item.group(1) or item.group(2)).strip())
            continue
        current = None
        dropped += 1
    return {k: [v for v in vs if v.lower() not in EMPTY_VALUES] for k, vs in fields.items()}, dropped


def parse_metric(text, redactor):
    parts = [p.strip() for p in text.split("|")]
    require(len(parts) == 6 and all(parts),
            "METRIC must be 'name | before | after | unit or denominator | scope | source pin'")
    keys = ("name", "before", "after", "unit", "scope", "source_pin")
    return {k: redactor.clean(v) for k, v in zip(keys, parts)}


def evidence_item(text, kind, redactor):
    ref = None
    for url in URL_RE.findall(text):
        url = url.rstrip(".,;:")
        if public_url(url, redactor.public_repos):
            ref = url
            break
    if ref is None:
        match = GH_REF_RE.search(text)
        ref = match.group(0) if match else None
    return {"kind": kind, "text": redactor.clean(text), "ref": ref}


def status_of(fields):
    values = fields.get("STATUS") or []
    require(len(values) >= 1, "STATUS is required")
    match = STATUS_TOKEN_RE.match(values[0])
    if match is None:
        raise AdapterError(f"unreadable STATUS: {values[0]!r}")
    token = match.group(1).upper().replace(" ", "_")
    require(token in STATUS_MAP, f"unknown STATUS {token!r}; not guessing a state")
    return token, match.group(2).strip(" -–—")


def joined(items, redactor):
    text = "; ".join(items)
    return redactor.clean(text) if text else None


def to_event(text, published_at, public_repos=DEFAULT_PUBLIC_REPOS):
    """Convert one exported report into one event. Raises AdapterError, never guesses."""
    text = normalize(text)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    header, body = split_header(text)
    require(header.get("format") == REPORT_FORMAT, f"format must be {REPORT_FORMAT}")
    kind = header.get("kind") or "status"
    require(kind in ("status", "verification"), f"unknown kind {kind!r}")
    redactor = Redactor(public_repos)

    task_id = header.get("task_id")
    require(task_id and TASK_ID_RE.match(task_id), "task_id is required (2-80 letters, digits, . _ -)")
    require(header.get("attempt") and header["attempt"].isdigit() and int(header["attempt"]) >= 1,
            "attempt is required (integer >= 1)")
    repo = header.get("repo")
    require(repo and REPO_RE.match(repo), "repo is required as owner/name")
    # No import or file timestamp can stand in for the source's observation time.
    observed = parse_time(header.get("observed_at"), "observed_at")
    published = parse_time(published_at, "published_at")
    require(observed <= published, "observed_at is after published_at")
    synthetic = (header.get("synthetic") or "false").lower()
    require(synthetic in ("true", "false"), "synthetic must be true or false")
    # Actor and executor are independent source fields. In particular, the actor
    # is never copied into executor, nor is the verification-only worker reused.
    actor = safe_identity(header.get("actor"), redactor)
    executor = safe_identity(header.get("executor"), redactor)
    # A model survives only as an exact identifier with a supplied verifier and
    # an auditable SHA-256 reference to its evidence. Otherwise keep it unknown.
    raw_model = header.get("model")
    verifier = safe_identity(header.get("model_verified_by"), redactor)
    model_ref = header.get("model_ref")
    model_verified = (isinstance(raw_model, str) and MODEL_RE.fullmatch(raw_model)
                      and verifier and isinstance(model_ref, str)
                      and SHA256_REF_RE.fullmatch(model_ref))
    model = raw_model if model_verified else None
    model_ref = model_ref if model_verified else None

    source_ref = header.get("source_ref")
    if not (source_ref and (GH_REF_RE.fullmatch(source_ref) or DIGEST_REF_RE.fullmatch(source_ref)
                            or (URL_RE.fullmatch(source_ref) and public_url(source_ref, public_repos)))):
        if source_ref:
            redactor.count += 1
        source_ref = f"claude-report:sha256:{digest}"

    fields, dropped = parse_fields(body)
    not_run = [redactor.clean(v) for v in fields.get("NOT_RUN", [])]
    metrics = [parse_metric(v, redactor) for v in fields.get("METRIC", [])]
    next_step = joined(fields.get("NEXT", []), redactor)
    blocker, verification = None, None

    if kind == "verification":
        worker = safe_identity(header.get("worker"), redactor)
        if not actor or not worker:
            raise AdapterError("verification needs actor (the verifier) and worker (who did the attempt)")
        require(actor.lower() not in CI_ACTORS and actor.lower() != worker.lower(),
                "verifier must be independent of the worker and not CI alone")
        results = fields.get("RESULT") or []
        require(len(results) == 1 and results[0].split()[0].upper() in ("PASS", "FAIL"),
                "verification needs RESULT: PASS or FAIL")
        result = results[0].split()[0].upper()
        scope = (fields.get("SCOPE") or [""])[0]
        wanted = f"{task_id}#{int(header['attempt'])}"
        require(scope.split()[:1] == [wanted],
                f"SCOPE must start with {wanted}; another attempt's verification cannot be reused")
        proof = [evidence_item(v, "verifier", redactor) for v in fields.get("EVIDENCE", [])]
        require(result == "FAIL" or any(item["ref"] for item in proof),
                "PASS needs at least one evidence item with a public link or github: ref")
        state = "accepted" if result == "PASS" else "reported"
        reported = f"VERIFICATION_{result}"
        verification = {"verifier": actor, "worker": redactor.clean(worker), "result": result,
                        "scope": redactor.clean(scope), "evidence": proof,
                        "verified_at": observed.isoformat()}
        evidence = []
        summary_default = f"Verification {result} by {actor} for {task_id}#{int(header['attempt'])}"
    else:
        reported, rest = status_of(fields)
        state = STATUS_MAP[reported]
        evidence = ([evidence_item(v, "source_pin", redactor) for v in fields.get("SOURCE", [])]
                    + [evidence_item(v, "self_reported", redactor)
                       for v in fields.get("VERIFIED", []) + fields.get("EVIDENCE", [])])
        if state == "blocked":
            reasons = fields.get("BLOCKER") or fields.get("PENDING") or ([rest] if rest else [])
            if not reasons and reported == "NOT_RUN":
                reasons = fields.get("NOT_RUN", [])
            require(reasons, f"STATUS {reported} needs a BLOCKER (or PENDING) reason")
            blocker = joined(reasons, redactor)
        changed = fields.get("CHANGED", [])
        summary_default = f"{reported} self-reported by Claude"
        if changed:
            summary_default += f"; {len(changed)} changed item(s)"
    summary = joined(fields.get("SUMMARY", []), redactor) or redactor.clean(summary_default)

    ttl = TTL_HOURS[state]
    event = {
        "event_id": f"claude-{digest[:32]}",
        "task_id": task_id,
        "attempt": int(header["attempt"]),
        "repo": repo,
        "source_provider": PROVIDER,
        "actor": actor,
        "executor": executor,
        "model": model,
        "observed_at": observed.isoformat(),
        "published_at": published.isoformat(),
        "source_ref": source_ref,
        "state": state,
        "summary": summary,
        "blocker": blocker,
        "next_step": next_step,
        "evidence": evidence,
        "not_run": not_run,
        "metrics": metrics,
        "verification": verification,
        "stale_at": None if ttl is None else (observed + timedelta(hours=ttl)).isoformat(),
        "synthetic": synthetic == "true",
        "adapter": {"version": ADAPTER_VERSION, "reported_status": reported,
                    "source_digest": f"sha256:{digest}", "redactions": redactor.count,
                    "dropped_lines": dropped},
    }
    if model_ref:
        event["model_ref"] = model_ref
    found = leaks(event, public_repos)
    require(not found, f"private content survived redaction ({len(found)} item(s))")
    return event


def display_state(event, now):
    """What a read-only view may show at `now`. Stale signals are only last-known."""
    moment = parse_time(now, "now") if isinstance(now, str) else now
    if event["state"] == "unknown":
        return "unknown"
    if event["stale_at"] and moment >= parse_time(event["stale_at"], "stale_at"):
        return "last_known"
    return event["state"]


def report_paths(inputs):
    paths = []
    for item in inputs:
        path = Path(item)
        paths += sorted(path.glob("*.md")) if path.is_dir() else [path]
    return paths


def convert(paths, published_at, public_repos=DEFAULT_PUBLIC_REPOS, previous=None):
    """Events sorted and de-duplicated by event_id. A re-sent report keeps the
    published_at of its first import (from `previous`), so re-runs are byte-identical."""
    first_seen = {e["event_id"]: e["published_at"] for e in (previous or {}).get("events", [])}
    events = {}
    for path in paths:
        text = Path(path).read_text(encoding="utf-8")
        probe = to_event(text, published_at, public_repos)
        when = first_seen.get(probe["event_id"])
        event = to_event(text, when, public_repos) if when else probe
        events.setdefault(event["event_id"], event)
    ordered = sorted(events.values(),
                     key=lambda e: (e["task_id"], e["attempt"], e["observed_at"], e["event_id"]))
    return {"source_provider": PROVIDER, "adapter_version": ADAPTER_VERSION, "events": ordered}


def dumps(document):
    return json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument("inputs", nargs="+", help="report files or folders of *.md reports")
    parser.add_argument("--published-at", required=True,
                        help="import time with timezone; kept for already-imported events")
    parser.add_argument("--public-repo", action="append", default=[],
                        help="owner/name whose github.com links may appear (repeatable)")
    parser.add_argument("--out", help="write events JSON here (default: stdout)")
    parser.add_argument("--check", action="store_true", help="fail if --out would change")
    args = parser.parse_args(argv)
    public = tuple(DEFAULT_PUBLIC_REPOS) + tuple(args.public_repo)
    out = Path(args.out) if args.out else None
    previous = json.loads(out.read_text(encoding="utf-8")) if out and out.exists() else None
    try:
        text = dumps(convert(report_paths(args.inputs), args.published_at, public, previous))
    except (AdapterError, OSError) as error:
        print(f"claude adapter: {error}", file=sys.stderr)
        return 2
    if not out:
        sys.stdout.write(text)
        return 0
    same = out.exists() and out.read_text(encoding="utf-8") == text
    if args.check:
        print("unchanged" if same else f"would change: {out}")
        return 0 if same else 1
    if not same:
        out.write_text(text, encoding="utf-8")
    print("unchanged" if same else f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
