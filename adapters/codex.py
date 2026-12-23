"""Read a Codex /fable-method v2 report on stdin. Emit only a reviewed summary."""
import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone

from tools.task_events import validate_event

STATES = {
    "STARTED": "IN_PROGRESS", "RUNNING": "IN_PROGRESS", "IN_PROGRESS": "IN_PROGRESS",
    "BLOCKED": "BLOCKED", "PASS": "REPORTED", "REPORTED": "REPORTED",
    "NOT RUN": "UNKNOWN", "UNKNOWN": "UNKNOWN", "ASSIGNED": "UNKNOWN", "CLAIMED": "UNKNOWN",
}
MODEL_REF = re.compile(r"^sha256:[0-9a-f]{64}$")


def _known_identity(value):
    if not isinstance(value, str) or not value.strip():
        return None
    identity = value.strip()
    if identity.lower() in {"unknown", "none", "null", "n/a"}:
        return None
    return identity


def from_report(text, *, task_id, attempt, repo, observed_at, published_at, source_ref,
                summary, blocker=None, next_step=None, evidence=(), not_run=(),
                revision=None, actor=None, executor=None, model=None, model_ref=None,
                synthetic=False):
    # Never copy CHANGED, VERIFIED, logs, account names or source paths. The
    # caller supplies public wording, including any omissions, separately.
    fields = re.findall(
        r"^[ \t]*(?:[-*] )?(?:\*\*)?(STATUS|NOT RUN)(?:\*\*)?[:：](?:\*\*)?[ \t]*([^\r\n]*)",
        text, re.MULTILINE | re.IGNORECASE,
    )
    statuses = [value for key, value in fields if key.upper() == "STATUS"]
    if len(statuses) != 1 or statuses[0].strip().upper() not in STATES:
        raise ValueError("one explicit supported STATUS required")
    if any(key.upper() == "NOT RUN" for key, _ in fields) and not not_run:
        raise ValueError("supply the reviewed NOT RUN summary")
    identity = ["codex", repo, task_id, attempt, observed_at, source_ref]
    key = json.dumps(identity, separators=(",", ":")).encode()
    verified_model_ref = model_ref if isinstance(model_ref, str) and MODEL_REF.fullmatch(model_ref) else None
    verified_model = model if verified_model_ref and isinstance(model, str) and model.strip() else None
    event = {
        "event_id": "codex-" + hashlib.sha256(key).hexdigest()[:32],
        "task_id": task_id, "attempt": attempt, "repo": repo,
        "source_provider": "codex", "actor": _known_identity(actor),
        "executor": _known_identity(executor), "source_ref": source_ref,
        "model": verified_model,
        "observed_at": observed_at, "published_at": published_at,
        "state": STATES[statuses[0].strip().upper()], "summary": summary,
        "blocker": blocker, "next_step": next_step, "evidence": list(evidence),
        "not_run": list(not_run), "verification": None,
    }
    if verified_model:
        event["model_ref"] = verified_model_ref
    if revision:
        event["revision"] = revision
    if synthetic:
        event["synthetic"] = True
    validate_event(event, synthetic=synthetic)
    return event


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("task-id", "repo", "observed-at", "source-ref", "summary"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--attempt", type=int, required=True)
    parser.add_argument("--published-at", default=datetime.now(timezone.utc).isoformat())
    for name in ("blocker", "next-step", "revision", "actor", "executor", "model", "model-ref"):
        parser.add_argument("--" + name)
    parser.add_argument("--evidence", action="append", default=[])
    parser.add_argument("--not-run", action="append", default=[])
    parser.add_argument("--synthetic", action="store_true")
    try:
        event = from_report(sys.stdin.read(), **vars(parser.parse_args()))
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(event, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
