"""Offline checks shared by the source adapter and the public snapshot importer."""
import re
import unicodedata
from pathlib import Path

from .generate import PRIVATE
from .validate import _shape, _stamp, load_data

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = load_data(ROOT / "schema/task-event.schema.json")
PROVIDERS = tuple(SCHEMA["properties"]["source_provider"]["enum"])
# Add a repository here only after independently checking public visibility.
PUBLIC_REPOS = {"kelvinhuang0327/agent-dashboard-data"}
LINK = re.compile(
    r"https://github\.com/([\w.-]+/[\w.-]+)/"
    r"(?:commit/[0-9a-f]{40}|(?:pull|issues)/[1-9][0-9]*(?:#issuecomment-[0-9]+)?"
    r"|actions/runs/[1-9][0-9]*|blob/[0-9a-f]{40}/[\w.-]+(?:/[\w.-]+)*(?:#L\d+(?:-L\d+)?)?)"
)
UNSAFE = re.compile(
    r"[<>@\\`]|(?:^|[^0-9])\/|\/(?![0-9])|%[a-f0-9]{2}|(?:mailto|javascript|data|file):"
    r"|\b(?:user(?:name)?|account|login|token|password|secret|api[_-]?key|authorization)\s*[:=]"
    r"|\b(?:gh[pousr]_|github_pat_|sk-|AKIA|AIza|xox[baprs]-)[\w-]+|\bBearer\s+"
    r"|(?:\d{1,3}\.){3}\d{1,3}|\b(?:localhost|[\w-]+\.(?:local|internal|lan|com|net|org))\b"
    r"|(?:帳號|密碼|金鑰)\s*[:=]",
    re.IGNORECASE,
)
REPORT_LABEL = re.compile(r"(?:^|\s)(?:STATUS|CHANGED|VERIFIED|NOT RUN|SYSTEM|ASSISTANT|USER)\s*:", re.I)


def public_text(value, *, reference=False):
    text = unicodedata.normalize("NFKC", value)
    # A Git branch or a repository schema name in a reviewed handoff is safe.
    text = re.sub(r"(?<=branch )(?:claude|codex|gemini)/[a-z0-9-]+\b", "branch-name", text)
    text = text.replace("schema/task-event.schema.json", "event-schema")
    if (not text.strip() or len(value) > 280 or not text.isprintable()
            or (not reference and REPORT_LABEL.search(text))
            or PRIVATE.search(text) or UNSAFE.search(text)):
        raise ValueError("unsafe, empty or oversized public field")


def check_public(record, local_proofs=(), *, model_proof=False):
    for key, value in record.items():
        if key == "evidence":
            for url in value:
                if model_proof and isinstance(url, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", url):
                    continue
                if url in local_proofs:
                    continue
                match = LINK.fullmatch(url)
                if not match or match[1] not in PUBLIC_REPOS or "/." in url or PRIVATE.search(url):
                    raise ValueError("unapproved public evidence URL")
        elif key == "version" and value == "claude-adapter/0.1":
            continue
        elif isinstance(value, str):
            public_text(value, reference=key in {"source_ref", "model_ref"})
        elif isinstance(value, dict):
            check_public(value, local_proofs if key == "verification" else (), model_proof=key == "model_evidence")
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    check_public(item)
                else:
                    public_text(item)


def validate_event(event, reviews=(), *, synthetic=False, local_proofs=()):
    errors = []
    _shape(event, SCHEMA, "event", SCHEMA["$defs"], errors)
    if errors:
        raise ValueError(errors[0])
    check_public(event, local_proofs)
    if event.get("synthetic", False) != synthetic:
        raise ValueError("synthetic and public data must stay separate")
    if _stamp(event["observed_at"]) > _stamp(event["published_at"]):
        raise ValueError("observation after publication")
    if "last_known_state" in event and event["state"] != "UNKNOWN":
        raise ValueError("last-known state is historical only")
    if "adapter" in event:
        info = event["adapter"]
        if (event["source_provider"] != "claude"
                or event["source_ref"] != "claude-report:" + info["source_digest"]
                or event["event_id"] != "claude-" + info["source_digest"][7:39]):
            raise ValueError("inconsistent export reference")
        if (event["state"] == "IN_PROGRESS"
                and info["reported_status"] not in {"IN_PROGRESS", "RUNNING", "STARTED"}):
            raise ValueError("no start report")
    if any(event[k].lower() in {"unknown", "unknown-task", "none", "manual:gemini-import"}
           for k in ("task_id", "repo", "source_ref")):
        raise ValueError("missing task identity or source reference")
    if event["model"] is not None:
        if not event.get("model_ref") or event["model"].lower() in {"unknown", "null", "none"}:
            raise ValueError("model needs a verified source or null")
    if event["state"] == "BLOCKED" and (
        not event["blocker"] or not event["next_step"]
        or event["blocker"] == "Blocked (reason not specified in manual report)"
    ):
        raise ValueError("blocked needs a reason and an unlocking condition")
    for metric in event.get("metrics", []):
        if metric.get("denominator", 1) <= 0:
            raise ValueError("invalid metric denominator")

    review = event["verification"]
    if review is not None:
        if any(review[key] != event.get(key) for key in ("task_id", "attempt", "revision", "scope")):
            raise ValueError("verification does not match this exact task version")
        if not event["actor"] or review["verifier"].lower() in {
            event["actor"].lower(), event["source_provider"], "self", "worker", "ci", "unknown",
            "github-actions", "actions", "bot", "none",
        }:
            raise ValueError("independent verifier required")
        if not review["evidence"] or any("/blob/" not in url and url not in local_proofs
                                         for url in review["evidence"]):
            raise ValueError("pinned verification report required")
        # Only a coordinator can register a separately checked public result.
        # Incoming batches can never add to or modify this register.
        if {"repo": event["repo"], **review} not in reviews:
            raise ValueError("unregistered verification")
    if (event["state"] == "ACCEPTED") != bool(review and review["result"] == "PASS"):
        raise ValueError("acceptance requires a matching PASS")
