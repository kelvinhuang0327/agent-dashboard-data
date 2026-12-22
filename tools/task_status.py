"""Import reviewed summaries into the local read-only task snapshot, or --check it."""
import argparse
import hashlib
import json
import re
import sys
from datetime import timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile

from .generate import md, safe
from .task_events import PROVIDERS, ROOT, validate_event
from .validate import _stamp, load_data

LABELS = {"IN_PROGRESS": "進行中", "BLOCKED": "阻塞", "REPORTED": "已回報待驗",
          "ACCEPTED": "已驗收", "UNKNOWN": "未知"}
GITHUB_PIN = re.compile(r"github:([\w.-]+/[\w.-]+)@([0-9a-f]{40})")


def export_metric(raw, repo):
    if not isinstance(raw, dict):
        raise ValueError("invalid exported metric")
    metric = raw.copy()
    for key in ("before", "after"):
        value = metric.get(key)
        if isinstance(value, str):
            if not re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?", value):
                raise ValueError("metric needs a numeric value and a separate unit")
            metric[key] = json.loads(value)
    pin = GITHUB_PIN.fullmatch(str(metric.get("source_pin")))
    if pin and pin[1] == repo:
        metric["source_pin"] = pin[2]
    return metric


def export_review(event):
    """A verifier's observation describes the worker's version, never its own."""
    review = event["verification"]
    if (not isinstance(review, dict) or review.get("verifier") != event.get("actor")
            or review.get("verified_at") != event.get("observed_at")
            or not isinstance(review.get("evidence"), list)
            or not isinstance(review.get("scope"), str)):
        raise ValueError("invalid verifier or review time")
    prefix = f"{event['task_id']}#{event['attempt']} "
    if not review["scope"].startswith(prefix):
        raise ValueError("scope does not name this attempt")
    event["scope"] = review["scope"][len(prefix):].strip()
    event["actor"] = review.get("worker")
    # The report's model describes its author, not necessarily the original worker.
    event["model"] = None
    event.pop("model_ref", None)
    event["verification"] = {
        "task_id": event["task_id"], "attempt": event["attempt"],
        "revision": event.get("revision"), "scope": event["scope"],
        "verifier": review["verifier"], "result": review.get("result"),
        "evidence": [x.get("ref") for x in review["evidence"] if isinstance(x, dict) and x.get("ref")],
    }


def canonical(raw):
    """Bridge the narrow wire differences in pre-contract adapter deliveries."""
    if not isinstance(raw, dict):
        raise ValueError("event object required")
    event = raw.copy()
    if isinstance(event.get("repo"), str):
        event["repo"] = event["repo"].removeprefix("kelvinhuang0327/")
    if "is_synthetic" in event:
        if "synthetic" in event:
            raise ValueError("ambiguous synthetic marker")
        event["synthetic"] = event.pop("is_synthetic")
    if isinstance(event.get("state"), str):
        state = event["state"].upper()
        event["state"] = {"PENDING_ACCEPTANCE": "REPORTED"}.get(state, state)
    if (event.get("source_provider") == "claude" and "adapter" in event
            and raw.get("state") != event.get("state")):
        metadata = event["adapter"]
        if not isinstance(metadata, dict) or metadata.get("version") != "claude-adapter/0.1":
            raise ValueError("unknown export format")
        # Keep the report fingerprint. Never project a transcript, the adapter's
        # free-form evidence text or an unvetted URL from the header.
        pin = GITHUB_PIN.fullmatch(str(event.get("source_ref")))
        if pin and pin[1] == raw.get("repo"):
            event["revision"] = pin[2]
        event["source_ref"] = "claude-report:" + str(metadata.get("source_digest", ""))
        if event.get("model"):
            # A report reference cannot replace missing model evidence.
            model_ref = event.get("model_ref")
            if not isinstance(model_ref, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", model_ref):
                event["model"] = None
                event.pop("model_ref", None)
        if isinstance(event.get("metrics"), list):
            event["metrics"] = [export_metric(m, raw.get("repo")) for m in event["metrics"]]
        if event.get("verification") is not None:
            export_review(event)
        if not isinstance(event.get("evidence"), list) or not all(
            isinstance(item, dict) and "ref" in item for item in event["evidence"]
        ):
            raise ValueError("invalid exported evidence")
        event["evidence"] = [
            GITHUB_PIN.sub(r"https://github.com/\1/commit/\2", item["ref"])
            for item in event["evidence"] if item["ref"]
        ]
        if event.get("stale_at") is None:
            event.pop("stale_at", None)
    if event.get("source_provider") == "gemini":
        if event.pop("stale", False) is not False and event.get("state") == "IN_PROGRESS":
            raise ValueError("stale running signal")
        previous = event.get("last_known_state")
        if previous is None:
            event.pop("last_known_state", None)
        elif isinstance(previous, str):
            event["last_known_state"] = previous.upper()
        if event.get("verification") == {"verifier": None, "result": "unverified",
                                         "evidence": [], "attempt": event.get("attempt")}:
            event["verification"] = None
    return event


def unpack(batch):
    if isinstance(batch, dict) and set(batch) == {"source_provider", "adapter_version", "events"}:
        if (batch["source_provider"] != "claude" or batch["adapter_version"] != "claude-adapter/0.1"
                or not isinstance(batch["events"], list)
                or any(not isinstance(e, dict) or e.get("source_provider") != "claude"
                       for e in batch["events"])):
            raise ValueError("unexpected export batch")
        return batch["events"]
    return batch if isinstance(batch, list) else [batch]


def expiry(event, policy):
    end = _stamp(event["observed_at"]) + timedelta(seconds=policy["ttl_seconds"])
    return min(end, _stamp(event["stale_at"])) if "stale_at" in event else end


def stale_replay(first, later, policy):
    """Some exports re-label an old observation as unknown and change its ID."""
    if (first["source_provider"] != "gemini" or first["state"] != "IN_PROGRESS"
            or later["state"] != "UNKNOWN" or later.get("last_known_state") != first["state"]
            or _stamp(later["published_at"]) < expiry(first, policy)):
        return False
    expected = {**first, "published_at": later["published_at"], "event_id": later["event_id"],
                "state": "UNKNOWN", "last_known_state": first["state"],
                "not_run": first["not_run"] or ["live Gemini source unavailable or stale"]}
    return expected == later


def snapshot(sources, events, reviews, *, synthetic=False, local_proofs=()):
    if not isinstance(sources, dict) or set(sources) != set(PROVIDERS):
        raise ValueError("expected five source policies")
    for policy in sources.values():
        if (not isinstance(policy, dict) or set(policy) != {"ttl_seconds", "offline"}
                or type(policy["ttl_seconds"]) is not int or not 0 < policy["ttl_seconds"] <= 86400
                or type(policy["offline"]) is not bool):
            raise ValueError("invalid source policy")
    if not isinstance(reviews, list):
        raise ValueError("invalid verification register")
    unique = {}
    for event in events:
        validate_event(event, reviews, synthetic=synthetic, local_proofs=local_proofs)
        key = event["event_id"]
        if key in unique:
            old = unique[key]
            if {**event, "published_at": old["published_at"]} != old:
                raise ValueError("conflicting event_id")
            # Resending a report cannot refresh it. Keep the first import.
            if (_stamp(old["published_at"]), old["published_at"]) <= (
                    _stamp(event["published_at"]), event["published_at"]):
                continue
        unique[key] = event
    tasks = {}
    receipts = {}
    for event in unique.values():
        task = tasks.setdefault(event["task_id"], [])
        if task and task[0]["repo"] != event["repo"]:
            raise ValueError("task_id reused for another repository")
        task.append(event)
        if event["verification"]:
            review = {"repo": event["repo"], **event["verification"]}
            for link in review["evidence"]:
                if receipts.setdefault(link, review) != review:
                    raise ValueError("verification reused across different results")
    if any(item not in receipts.values() for item in reviews):
        raise ValueError("unmatched verification in public register")

    for task_id, history in tasks.items():
        observations = {}
        for event in sorted(history, key=lambda e: _stamp(e["published_at"])):
            slot = event["attempt"], _stamp(event["observed_at"])
            if slot in observations:
                if stale_replay(observations[slot], event, sources[event["source_provider"]]):
                    continue
                raise ValueError("ambiguous observations at the same time in one attempt")
            observations[slot] = event
        tasks[task_id] = [observations[k] for k in sorted(observations, reverse=True)]
    return {"schema_version": 1, "read_only": True, "sources": sources, "tasks": tasks}


def encode(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def history_page(data, digest):
    lines = [
        "# 任務回報紀錄", "",
        "以下只列最後一次觀測。下載 [唯讀看板](task-status.html) 開啟，可依目前時間判斷時效並展開每次交接。",
        "同一任務只列一行，驗收僅適用於列出的版本與嘗試。", "",
        "| 來源 | 回報 | 時效 |", "|---|---|---|",
    ]
    for provider in PROVIDERS:
        policy = data["sources"][provider]
        seen = [e for history in data["tasks"].values() for e in history
                if e["source_provider"] == provider and not e["verification"]]
        report = max(seen, key=lambda x: _stamp(x["observed_at"]))["observed_at"] if seen else "尚無回報"
        if policy["offline"]:
            report = "離線 · " + report
        lines.append(f"| {provider.title()} | {report} | {policy['ttl_seconds']} 秒 |")
    lines += ["", "| 任務 · 次數 | 來源 | 當時狀態 | 摘要 | 阻塞 | 下一步 | 觀測 | 到期 | 未執行 | 回溯 |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for task_id, history in sorted(data["tasks"].items()):
        event = history[0]
        provider = event["source_provider"]
        end = expiry(event, data["sources"][provider])
        state = LABELS[event["state"]]
        if event["verification"]:
            state += " · " + event["verification"]["verifier"] + " " + event["verification"]["result"]
        if event.get("last_known_state"):
            state += " · 原為" + LABELS[event["last_known_state"]]
        cells = [f"{task_id} · {event['attempt']}", provider, state, event["summary"],
                 event["blocker"], event["next_step"], event["observed_at"], end.isoformat(),
                 event["not_run"], event["source_ref"]]
        lines.append("| " + " | ".join(map(md, cells)) + " |")
    lines += ["", f"[完整事件](../data/task-status.json) · SHA-256 `{digest}`", ""]
    return "\n".join(lines)


def render(data, *, demo_time=None):
    body = encode(data)
    digest = hashlib.sha256(body.encode()).hexdigest()
    template = (ROOT / "tools/task-board.html").read_text(encoding="utf-8")
    script = (ROOT / "tools/task-board.js").read_text(encoding="utf-8")
    return (template.replace("{{SCRIPT}}", script).replace("{{DIGEST}}", digest)
            .replace("{{DEMO_TIME}}", json.dumps(demo_time))
            .replace("{{DATA}}", body.replace("<", "\\u003c")))


def read_snapshot(root, incoming=()):
    source = safe(root / "data/task-status.json")
    data = load_data(source)
    reviews = load_data(safe(root / "data/task-verifications.json"))
    if not isinstance(data, dict) or set(data) != {"schema_version", "read_only", "sources", "tasks"}:
        raise ValueError("invalid task snapshot keys")
    if data["schema_version"] != 1 or data["read_only"] is not True or not isinstance(data["tasks"], dict):
        raise ValueError("invalid snapshot version or mode")
    events = []
    for task_id, history in data["tasks"].items():
        if not isinstance(history, list) or not history or any(
            not isinstance(e, dict) or e.get("task_id") != task_id for e in history
        ):
            raise ValueError("invalid task history")
        events.extend(history)
    events.extend(canonical(e) for e in incoming)
    return snapshot(data["sources"], events, reviews), reviews


def sync(root, incoming=(), *, check=False):
    result, _ = read_snapshot(root, incoming)
    source = safe(root / "data/task-status.json")
    body = encode(result)
    digest = hashlib.sha256(body.encode()).hexdigest()
    outputs = {
        source: body,
        safe(root / "views/task-status.md"): history_page(result, digest),
        safe(root / "views/task-status.html"): render(result),
    }
    dirty = [p for p, content in outputs.items() if not p.exists() or p.read_bytes() != content.encode()]
    if check and dirty:
        print("Inconsistent task snapshot:", ", ".join(p.name for p in dirty), file=sys.stderr)
        return 1
    for target in dirty:
        with NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
            tmp.write(outputs[target].encode())
        temp = Path(tmp.name)
        temp.chmod(0o644)
        temp.replace(target)
    print(f"{len(result['tasks'])} tasks, {sum(map(len, result['tasks'].values()))} events, {len(dirty)} changed")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--build", action="store_true", help="rebuild after editing source policies")
    mode.add_argument("--import-reviewed", nargs="+", metavar="JSON", help="public summaries only")
    args = parser.parse_args()
    try:
        incoming = []
        for filename in args.import_reviewed or []:
            batch = load_data(filename)
            incoming.extend(unpack(batch))
        return sync(ROOT, incoming, check=args.check)
    except (OSError, ValueError, TypeError, OverflowError) as exc:
        print(f"Task snapshot rejected ({type(exc).__name__}). Check schema and public fields.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
