#!/usr/bin/env python3
"""Version-bound review sheet -> public-safe shared task-event (never ACCEPTED)."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime

PROVIDERS = ("codex", "claude", "gemini", "dot", "muse")
ALIASES = {"duet": "claude"}  # actor name -> source_provider
FORBIDDEN_REVIEWERS = {"self", "worker", "ci", "bot", "github-actions", "actions", "unknown", "none"}
KEYS = ("TARGET", "PRODUCER", "REVIEWER", "SOURCE_PROVIDER", "OBSERVED_AT", "VERIFIED", "NOT RUN", "DECISION", "NEXT")
MULTI = {"VERIFIED", "NOT RUN", "NEXT"}
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
VER_RE = re.compile(r"^v[1-9][0-9]{0,3}$")
LINE_RE = re.compile(r"^\s*(?:\*\*)?(TARGET|PRODUCER|REVIEWER|SOURCE_PROVIDER|OBSERVED_AT|VERIFIED|NOT RUN|DECISION|NEXT)(?:\*\*)?\s*[:：]\s*(.*)$")
UNSAFE = re.compile(
    r"/Users/|/home/|file://|[<>@`\\]|\b(?:token|password|passwd|secret|api[_-]?key|cookie)\s*[:=]"
    r"|\b(?:ghp_|github_pat_|sk-|AIza|xox[abprs]-)[\w-]+|\bBearer\s+|(?:^|\s)(?:STATUS|CHANGED|SYSTEM|ASSISTANT|USER)\s*:",
    re.I,
)
EMPTY = {"", "none", "無", "n/a", "-"}


class ReviewError(ValueError):
    pass


def canonical_actor(name: str) -> str:
    if not isinstance(name, str):
        raise ReviewError("actor name must be a string")
    normalized = name.strip().lower()
    return ALIASES.get(normalized, normalized)


def _require_attempt(value, field):
    if type(value) is not int or value < 1:
        raise ReviewError(f"{field} must be a positive int")
    return value


def _check_reviewer_independence(review):
    producer_raw, reviewer_raw = review["producer"], review["reviewer"]
    if not isinstance(producer_raw, str) or not isinstance(reviewer_raw, str):
        raise ReviewError("producer and reviewer must be strings")
    producer = canonical_actor(producer_raw)
    reviewer = canonical_actor(reviewer_raw)
    reviewer_norm = reviewer_raw.strip().lower()
    if (
        not producer
        or not reviewer
        or reviewer == producer
        or reviewer in FORBIDDEN_REVIEWERS
        or reviewer_norm in FORBIDDEN_REVIEWERS
        or reviewer_raw in FORBIDDEN_REVIEWERS
    ):
        raise ReviewError("reviewer must be independent of the producer and not CI/self")


def _time(value, field):
    if not value:
        raise ReviewError(f"{field} is required")
    try:
        m = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        raise ReviewError(f"{field} is not ISO-8601") from None
    if m.tzinfo is None:
        raise ReviewError(f"{field} must carry a timezone")
    return m


def _public(text, field):
    if not text or len(text) > 280 or UNSAFE.search(text):
        raise ReviewError(f"unsafe, empty or oversized public text in {field}")
    return text


def normalize(text):
    return "\n".join(l.rstrip() for l in text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").split("\n")).strip() + "\n"


def parse_review(markdown_text):
    fields, current = {}, None
    for line in normalize(markdown_text).split("\n"):
        m = LINE_RE.match(line)
        if m:
            current = m.group(1)
            if current in fields:
                raise ReviewError(f"duplicate field: {current}")
            fields[current] = []
            if m.group(2).strip():
                fields[current].append(re.sub(r"^[-*]\s+", "", m.group(2).strip()))
        elif current in MULTI and re.match(r"^\s*[-*]\s+\S", line):
            fields[current].append(re.sub(r"^\s*[-*]\s+", "", line).strip())
        elif line.strip():
            current = None  # free prose is dropped, never copied
    for k in ("TARGET", "PRODUCER", "REVIEWER", "OBSERVED_AT", "VERIFIED", "NOT RUN", "DECISION"):
        if k not in fields or not fields[k]:
            raise ReviewError(f"{k} is required" + (" (write 'none' if nothing was left unverified)" if k == "NOT RUN" else ""))
    need = ("task_id", "attempt", "version", "sha256")
    allowed = set(need)
    kv = {}
    for token in " ".join(fields["TARGET"]).split():
        if "=" not in token:
            raise ReviewError(f"invalid TARGET token: {token!r}")
        k, v = token.split("=", 1)
        if k not in allowed:
            raise ReviewError(f"unknown TARGET key: {k!r}")
        if not v:
            raise ReviewError(f"empty TARGET value for {k!r}")
        if k in kv:
            raise ReviewError(f"duplicate TARGET key: {k!r}")
        kv[k] = v
    if any(k not in kv for k in need):
        raise ReviewError("TARGET needs task_id, attempt, version, sha256")
    if not kv["attempt"].isascii() or not kv["attempt"].isdigit():
        raise ReviewError("invalid TARGET task_id/attempt")
    attempt = int(kv["attempt"])
    if not ID_RE.fullmatch(kv["task_id"]) or attempt < 1:
        raise ReviewError("invalid TARGET task_id/attempt")
    if not VER_RE.fullmatch(kv["version"]) or not SHA_RE.fullmatch(kv["sha256"]):
        raise ReviewError("invalid TARGET version/sha256")
    decision = fields["DECISION"][0].strip().upper()
    if decision not in ("PASS_TO_HUMAN", "REWORK"):
        raise ReviewError("DECISION must be PASS_TO_HUMAN or REWORK")
    if decision == "REWORK" and not fields.get("NEXT"):
        raise ReviewError("REWORK requires NEXT")
    producer, reviewer = fields["PRODUCER"][0].strip().lower(), fields["REVIEWER"][0].strip().lower()
    declared = (fields.get("SOURCE_PROVIDER") or [reviewer])[0].strip().lower()
    provider = canonical_actor(declared)
    if provider not in PROVIDERS:
        raise ReviewError(f"unknown source provider: {declared!r}")
    not_run = [x for x in fields["NOT RUN"] if x.strip().lower() not in EMPTY]
    return {
        "task_id": kv["task_id"], "attempt": attempt, "artifact_version": kv["version"],
        "artifact_sha256": kv["sha256"], "producer": producer, "reviewer": reviewer,
        "source_provider": provider, "observed_at": fields["OBSERVED_AT"][0].strip(),
        "verified": fields["VERIFIED"], "not_run": not_run, "decision": decision,
        "next": fields.get("NEXT", []),
        "digest": hashlib.sha256(normalize(markdown_text).encode("utf-8")).hexdigest(),
    }


def verify_review_binding(review, *, expected_task_id, expected_attempt, expected_version, expected_sha256):
    attempt = _require_attempt(review["attempt"], "attempt")
    exp_attempt = _require_attempt(expected_attempt, "expected_attempt")
    if (review["task_id"], attempt, review["artifact_version"], review["artifact_sha256"]) != (
        expected_task_id, exp_attempt, expected_version, expected_sha256,
    ):
        raise ReviewError("review is bound to a different task/attempt/version/sha256")
    _check_reviewer_independence(review)
    return True


def to_task_event(review, *, repo, published_at, model=None, model_ref=None, revision=None, synthetic=False):
    _require_attempt(review["attempt"], "attempt")
    _check_reviewer_independence(review)
    observed, published = _time(review["observed_at"], "observed_at"), _time(published_at, "published_at")
    if observed > published:
        raise ReviewError("observed_at is after published_at")
    if not isinstance(repo, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", repo):
        raise ReviewError("invalid repo")
    verified_n, not_run = len(review["verified"]), [_public(x, "NOT RUN") for x in review["not_run"]]
    for item in review["verified"]:
        _public(item, "VERIFIED")
    next_step = "; ".join(_public(x, "NEXT") for x in review["next"]) if review["next"] else None
    if next_step:
        _public(next_step, "NEXT")
    summary = (f"Peer review {review['decision']} for {review['task_id']} {review['artifact_version']} "
               f"by {review['reviewer']}: {verified_n} checked, {len(not_run)} not run. Not an acceptance.")
    ident = json.dumps([review["source_provider"], review["task_id"], review["attempt"], review["artifact_version"],
                        review["artifact_sha256"], review["reviewer"], review["observed_at"], review["decision"]],
                       separators=(",", ":"))
    event = {
        "event_id": f"{review['source_provider']}-" + hashlib.sha256(ident.encode()).hexdigest()[:32],
        "task_id": review["task_id"], "attempt": review["attempt"], "repo": repo,
        "source_provider": review["source_provider"], "source_ref": "review-report:sha256:" + review["digest"],
        "actor": review["reviewer"], "model": model if (model and model_ref) else None,
        "observed_at": review["observed_at"], "published_at": published_at,
        "state": "REPORTED",  # peer review is never ACCEPTED here
        "summary": _public(summary, "summary"), "blocker": None, "next_step": next_step,
        "evidence": [], "not_run": not_run, "verification": None,
    }
    if model and model_ref:
        event["model_ref"] = model_ref
    if revision:
        event["revision"] = revision
    if synthetic:
        event["synthetic"] = True
    return event


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("verify"); v.add_argument("file")
    for k in ("task-id", "attempt", "version", "sha256"):
        v.add_argument("--" + k, required=True)
    e = sub.add_parser("to-event"); e.add_argument("file")
    e.add_argument("--repo", required=True); e.add_argument("--published-at", required=True)
    e.add_argument("--revision"); e.add_argument("--synthetic", action="store_true")
    args = p.parse_args(argv)
    try:
        review = parse_review(open(args.file, encoding="utf-8").read())
        if args.cmd == "verify":
            verify_review_binding(review, expected_task_id=args.task_id, expected_attempt=int(args.attempt),
                                  expected_version=args.version, expected_sha256=args.sha256)
            print("PASS")
        else:
            print(json.dumps(to_task_event(review, repo=args.repo, published_at=args.published_at,
                                           revision=args.revision, synthetic=args.synthetic),
                             ensure_ascii=False, indent=2, sort_keys=True))
    except (ReviewError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
