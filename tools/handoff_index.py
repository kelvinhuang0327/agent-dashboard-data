#!/usr/bin/env python3
"""Read-only multi-task overview and audit indexer for handoff workspaces.

Reuses existing HF1/HF2/HF3 verifiers without modifying any file under <root>:
  - tools.handoff_packet.verify
  - tools.handoff_state.parse_header / effective_state
  - tools.untrusted_signals.verify_brief_isolation

Layout under <root>:
  tasks/<task_id>/                           # HF1 one-writer packet
  state-logs/<task_id>.jsonl                 # append-only HF2 header log
  signals/<task_id>-untrusted-signals.json   # optional HF3 data-plane quarantine
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from typing import Optional

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tools import handoff_packet as hp  # noqa: E402
from tools import handoff_state as hs  # noqa: E402
from tools import handoff_actor_auth as auth  # noqa: E402
from tools import untrusted_signals as us  # noqa: E402

ATTENTION_STATES = frozenset({"STALE", "BLOCKED", "READY_FOR_HUMAN"})
FAIL_STATES = frozenset({"STALE", "BLOCKED"})


def _empty_task_record(task_id: str) -> dict:
    return {
        "task_id": task_id,
        "attempt": None,
        "artifact_version": None,
        "current_owner": None,
        "raw_state": None,
        "effective_state": "UNKNOWN",
        "last_known_state": None,
        "stale_at": None,
        "audit_ok": True,
        "packet_problems": [],
        "brief_isolation_problems": [],
        "signal_high_findings_count": 0,
        "needs_human_attention": False,
    }


def _finalize_task(rec: dict) -> dict:
    rec["audit_ok"] = (
        not rec["packet_problems"]
        and not rec["brief_isolation_problems"]
        and rec.get("attestation_status") != "INVALID"
    )
    rec["needs_human_attention"] = (
        rec["effective_state"] in ATTENTION_STATES
        or not rec["audit_ok"]
        or rec["signal_high_findings_count"] > 0
        or rec.get("attestation_status") in ("MISSING", "INVALID")
    )
    return rec


def _attestation_result(
    root: str,
    task: dict,
    attestations_dir: str,
    keys_dir: str,
    auth_now: str,
) -> tuple[str, list[str]]:
    """Read and verify one task's attestation without following symlinks."""
    task_id = task["task_id"]

    for label, path in (("attestations", attestations_dir), ("keys", keys_dir)):
        try:
            hp._check_no_symlink_components(path, f"{label} directory")
        except (hp.PacketError, OSError, ValueError) as exc:
            return "INVALID", [f"{label}: {exc}"]

    task_path = os.path.join(root, "tasks", task_id)
    try:
        hp._check_no_symlink_components(task_path, "task path")
    except (hp.PacketError, OSError, ValueError) as exc:
        return "INVALID", [f"attestation: {exc}"]

    attestation_path = os.path.join(attestations_dir, f"{task_id}.attestation.json")
    if os.path.islink(attestation_path):
        return "INVALID", [f"attestation: symlink not allowed: {task_id}.attestation.json"]
    if not os.path.exists(attestation_path):
        return "MISSING", []
    if not os.path.isfile(attestation_path):
        return "INVALID", [f"attestation: path is not a file: {task_id}.attestation.json"]

    try:
        manifest = hp._load_manifest(os.path.join(root, "tasks", task_id))
        entries = manifest.get("entries")
        if not isinstance(entries, list) or not entries:
            raise ValueError("manifest has no artifact entries")
        artifact = entries[-1]
        if not isinstance(artifact, dict):
            raise ValueError("latest manifest artifact is not an object")
        owner = artifact.get("owner")
        role = artifact.get("role")
        version = artifact.get("version")
        sha256 = artifact.get("sha256")
        if not all(isinstance(value, str) and value for value in (owner, role, version)):
            raise ValueError("latest manifest artifact has invalid owner, role, or version")
        if not isinstance(sha256, str) or len(sha256) != 64 or any(ch not in "0123456789abcdef" for ch in sha256):
            raise ValueError("latest manifest artifact has invalid sha256")
        if task.get("attempt") is None:
            raise ValueError("state log does not provide the current attempt")

        canonical_actor = auth._canonical_actor(owner)
        key_path = os.path.join(keys_dir, f"{canonical_actor}.key")
        key_bytes = auth.load_key(key_path)
        raw = hp._read_bytes_nofollow(attestation_path, "attestation")
        envelope = json.loads(raw.decode("utf-8"), object_pairs_hook=auth._unique_object)
        auth.verify_attestation(
            envelope,
            key_bytes=key_bytes,
            expected_actor=owner,
            expected_task_id=task_id,
            expected_attempt=task["attempt"],
            expected_role=role,
            expected_version=version,
            expected_sha256=sha256,
            now_iso=auth_now,
        )
    except (auth.AuthError, auth.KeyfileError, hp.PacketError, OSError, ValueError, TypeError, UnicodeError) as exc:
        return "INVALID", [f"attestation: {exc}"]
    return "VERIFIED", []


def _format_header(fields: dict) -> str:
    lines = ["---"]
    for key in hs.REQUIRED + hs.OPTIONAL:
        if key in fields and fields[key] is not None:
            val = fields[key]
            if isinstance(val, bool) or not isinstance(val, (str, int)):
                raise ValueError(f"invalid type for header key {key}")
            text = str(val)
            if "\n" in text or "\r" in text:
                raise ValueError(f"newline not allowed in header key {key}")
            lines.append(f"{key}: {text}")
    lines.append("---")
    lines.append("")
    return "\n".join(lines)


def _read_latest_state(root: str, task_id: str) -> tuple[Optional[dict], list[str]]:
    """Read and validate <root>/state-logs/<task_id>.jsonl without writing."""
    sdir = os.path.join(root, "state-logs")
    if os.path.islink(sdir):
        return None, ["state-log: symlink not allowed: state-logs"]
    if not os.path.exists(sdir):
        return None, [f"state-log: missing state log for task: {task_id}"]
    if not os.path.isdir(sdir):
        return None, ["state-log: state-logs is not a directory"]

    path = os.path.join(sdir, f"{task_id}.jsonl")
    if os.path.islink(path):
        return None, [f"state-log: symlink not allowed: state-logs/{task_id}.jsonl"]
    if not os.path.isfile(path):
        return None, [f"state-log: missing state log for task: {task_id}"]

    headers: list[dict] = []
    try:
        with open(path, encoding="utf-8") as fh:
            for lineno, raw in enumerate(fh, start=1):
                line = raw.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError as exc:
                    return None, [f"state-log: malformed JSON at line {lineno}: {exc}"]
                if not isinstance(entry, dict) or not isinstance(entry.get("header"), dict):
                    return None, [f"state-log: malformed entry at line {lineno}"]
                try:
                    parsed = hs.parse_header(_format_header(entry["header"]))
                except ValueError as exc:
                    return None, [f"state-log: invalid header at line {lineno}: {exc}"]
                if parsed["task_id"] != task_id:
                    return None, [f"state-log: task_id mismatch at line {lineno}"]
                headers.append(parsed)
    except (OSError, UnicodeDecodeError) as exc:
        return None, [f"state-log: unreadable state log: {exc}"]

    if not headers:
        return None, [f"state-log: empty state log for task: {task_id}"]

    try:
        hs.dedupe_events(headers)
    except ValueError as exc:
        return None, [f"state-log: {exc}"]

    return headers[-1], []


def _check_brief_isolation(pdir: str) -> list[str]:
    """Validate the task brief exists (non-symlink) and passes HF3 isolation."""
    try:
        manifest = hp._load_manifest(pdir)
    except (hp.PacketError, OSError, ValueError, UnicodeDecodeError) as exc:
        return [f"brief check unavailable: {exc}"]

    entries = manifest.get("entries", [])
    if not isinstance(entries, list):
        return ["brief check unavailable: malformed manifest entries"]

    brief_entries = [e for e in entries if isinstance(e, dict) and e.get("role") == "brief"]
    if len(brief_entries) == 0:
        return ["brief missing from manifest"]
    if len(brief_entries) > 1:
        return [f"expected exactly 1 brief entry, found {len(brief_entries)}"]

    brief_file = brief_entries[0].get("file")
    if (
        not isinstance(brief_file, str)
        or not brief_file
        or os.path.basename(brief_file) != brief_file
        or brief_file in (".", "..")
    ):
        return [f"invalid brief filename in manifest: {brief_file!r}"]

    bpath = os.path.join(pdir, brief_file)
    if os.path.islink(bpath):
        return [f"symlink not allowed: {brief_file}"]
    if not os.path.isfile(bpath):
        return [f"brief file missing: {brief_file}"]

    try:
        with open(bpath, encoding="utf-8") as fh:
            brief_text = fh.read()
    except (OSError, UnicodeDecodeError) as exc:
        return [f"brief unreadable: {exc}"]

    return us.verify_brief_isolation(brief_text)


def _count_high_signal_findings(root: str, task_id: str) -> tuple[int, list[str]]:
    """Count high-severity findings in <root>/signals/<task_id>-untrusted-signals.json."""
    sdir = os.path.join(root, "signals")
    if os.path.islink(sdir):
        return 0, ["signals: symlink not allowed: signals"]
    if not os.path.exists(sdir):
        return 0, []
    if not os.path.isdir(sdir):
        return 0, ["signals: signals is not a directory"]

    spath = os.path.join(sdir, f"{task_id}-untrusted-signals.json")
    if os.path.islink(spath):
        return 0, [f"signals: symlink not allowed: signals/{task_id}-untrusted-signals.json"]
    if not os.path.exists(spath):
        return 0, []
    if not os.path.isfile(spath):
        return 0, [f"signals: path is not a file: signals/{task_id}-untrusted-signals.json"]

    try:
        with open(spath, encoding="utf-8") as fh:
            items = json.load(fh)
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        return 0, [f"signals: corrupt signals file: {exc}"]

    if not isinstance(items, list):
        return 0, ["signals: expected JSON list"]

    high_count = 0
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            return high_count, [f"signals: entry {idx} is not an object"]
        findings = item.get("findings", [])
        if not isinstance(findings, list):
            return high_count, [f"signals: entry {idx} findings is not a list"]
        for finding in findings:
            if not isinstance(finding, dict):
                return high_count, [f"signals: entry {idx} contains non-object finding"]
            if finding.get("severity") == "high":
                high_count += 1
    return high_count, []


def _scan_single_task(root: str, tasks_dir: str, name: str, now_iso: str) -> dict:
    rec = _empty_task_record(name)
    entry_path = os.path.join(tasks_dir, name)

    # Fail-closed before any verifier can follow a symlinked task directory.
    if os.path.islink(entry_path):
        rec["packet_problems"].append(f"symlink not allowed: tasks/{name}")
        return _finalize_task(rec)

    try:
        hp._check_id(name, "task_id")
    except hp.PacketError as exc:
        rec["packet_problems"].append(str(exc))
        return _finalize_task(rec)

    if not os.path.isdir(entry_path):
        rec["packet_problems"].append(f"task entry is not a directory: tasks/{name}")
        return _finalize_task(rec)

    try:
        packet_problems = list(hp.verify(root, name))
    except (hp.PacketError, OSError, ValueError, KeyError, TypeError, UnicodeDecodeError) as exc:
        packet_problems = [f"packet verification error: {exc}"]
    rec["packet_problems"].extend(packet_problems)

    rec["brief_isolation_problems"].extend(_check_brief_isolation(entry_path))

    latest_header, state_problems = _read_latest_state(root, name)
    if state_problems:
        rec["packet_problems"].extend(state_problems)
    elif latest_header is not None:
        state_info = hs.effective_state(latest_header, now_iso)
        rec["attempt"] = latest_header["attempt"]
        rec["artifact_version"] = latest_header["artifact_version"]
        rec["current_owner"] = latest_header["current_owner"]
        rec["raw_state"] = latest_header["state"]
        rec["effective_state"] = state_info["effective_state"]
        rec["last_known_state"] = state_info["last_known_state"]
        rec["stale_at"] = state_info["stale_at"]

    high_count, signal_problems = _count_high_signal_findings(root, name)
    rec["signal_high_findings_count"] = high_count
    if signal_problems:
        rec["packet_problems"].extend(signal_problems)

    return _finalize_task(rec)


def scan_workspace(
    root: str,
    *,
    now_iso: str,
    attestations_dir: Optional[str] = None,
    keys_dir: Optional[str] = None,
    auth_now: Optional[str] = None,
) -> dict:
    """Read-only scan of all tasks under <root> at timezone-aware timestamp now_iso."""
    hs.parse_time(now_iso, "now")

    if (attestations_dir is None) != (keys_dir is None):
        raise ValueError("--attestations-dir and --keys-dir must be provided together")
    if attestations_dir is None and auth_now is not None:
        raise ValueError("--auth-now requires --attestations-dir and --keys-dir")
    if auth_now is not None:
        hs.parse_time(auth_now, "auth-now")
    effective_auth_now = auth_now or now_iso

    if not isinstance(root, str) or not root:
        raise ValueError("root must be a non-empty path")
    if os.path.islink(root):
        raise ValueError("symlink not allowed in workspace root")
    if not os.path.isdir(root):
        raise OSError(f"workspace root not found or not a directory: {root}")

    tasks: list[dict] = []
    tasks_dir = os.path.join(root, "tasks")
    if os.path.islink(tasks_dir):
        rec = _empty_task_record("tasks")
        rec["packet_problems"].append("symlink not allowed: tasks")
        tasks.append(_finalize_task(rec))
    elif os.path.exists(tasks_dir) and not os.path.isdir(tasks_dir):
        rec = _empty_task_record("tasks")
        rec["packet_problems"].append("tasks path is not a directory")
        tasks.append(_finalize_task(rec))
    elif os.path.isdir(tasks_dir):
        for name in sorted(os.listdir(tasks_dir)):
            tasks.append(_scan_single_task(root, tasks_dir, name, now_iso))

    tasks.sort(key=lambda t: t["task_id"])
    attestations_enabled = attestations_dir is not None and keys_dir is not None
    if attestations_enabled:
        assert attestations_dir is not None and keys_dir is not None
        for task in tasks:
            status, problems = _attestation_result(
                root, task, attestations_dir, keys_dir, effective_auth_now
            )
            task["attestation_status"] = status
            task["attestation_problems"] = problems
            _finalize_task(task)

    state_counts = Counter(t["effective_state"] for t in tasks)
    report = {
        "now": now_iso,
        "read_only": True,
        "task_count": len(tasks),
        "state_counts": dict(sorted(state_counts.items())),
        "audit_failures": sum(1 for t in tasks if not t["audit_ok"]),
        "needs_human_attention_count": sum(1 for t in tasks if t["needs_human_attention"]),
        "tasks": tasks,
    }
    if attestations_enabled:
        report["attestations_enabled"] = True
    return report


def _md_cell(value: object) -> str:
    text = "-" if value is None else str(value)
    return text.replace("\r", " ").replace("\n", " ").replace("|", "\\|").strip() or "-"


def _task_issues(task: dict) -> list[str]:
    issues: list[str] = []
    issues.extend(task["packet_problems"])
    issues.extend(task["brief_isolation_problems"])
    issues.extend(task.get("attestation_problems", []))
    if task["signal_high_findings_count"] > 0:
        issues.append(f"high_signal_findings={task['signal_high_findings_count']}")
    return issues


def render_markdown(report: dict) -> str:
    """Render a compact single-page Markdown overview from scan_workspace output."""
    lines = [
        "# Handoff Audit Index",
        "",
        (
            f"- Now: `{report['now']}` | Read-only: `{str(report['read_only']).lower()}`"
            f" | Tasks: **{report['task_count']}**"
            f" | Audit failures: **{report['audit_failures']}**"
            f" | Needs human attention: **{report['needs_human_attention_count']}**"
        ),
        "",
        "## State Counts",
        "",
    ]

    state_counts = report.get("state_counts", {})
    if state_counts:
        summary = ", ".join(f"{state}: {count}" for state, count in sorted(state_counts.items()))
        lines.append(summary)
    else:
        lines.append("No tasks found.")

    has_attestations = report.get("attestations_enabled", False)
    table_columns = [
        "task_id", "effective_state", "owner", "version", "attempt", "audit",
    ]
    if has_attestations:
        table_columns.append("attestation")
    table_columns.extend(["high_signals", "attention", "issues"])
    lines.extend([
        "",
        "## Tasks",
        "",
        "| " + " | ".join(table_columns) + " |",
        "| " + " | ".join(["---"] * len(table_columns)) + " |",
    ])

    for t in report.get("tasks", []):
        state_label = t["effective_state"]
        if t["effective_state"] == "STALE" and t["last_known_state"]:
            state_label = f"STALE ({t['last_known_state']})"
        issues = _task_issues(t)
        issues_str = "; ".join(issues) if issues else "-"
        row = [
            _md_cell(t["task_id"]),
            _md_cell(state_label),
            _md_cell(t["current_owner"]),
            _md_cell(t["artifact_version"]),
            _md_cell(t["attempt"]),
            "PASS" if t["audit_ok"] else "FAIL",
        ]
        if has_attestations:
            row.append(_md_cell(t.get("attestation_status")))
        row.extend([
            str(t["signal_high_findings_count"]),
            "YES" if t["needs_human_attention"] else "no",
            _md_cell(issues_str),
        ])
        lines.append("| " + " | ".join(row) + " |")

    attention_tasks = [t for t in report.get("tasks", []) if t["needs_human_attention"]]
    if attention_tasks:
        lines.extend(["", "## Needs Human Attention", ""])
        for t in attention_tasks:
            reasons: list[str] = []
            if t["effective_state"] in ATTENTION_STATES:
                if t["effective_state"] == "STALE" and t["last_known_state"]:
                    reasons.append(f"STALE (last_known={t['last_known_state']}, stale_at={t['stale_at']})")
                else:
                    reasons.append(t["effective_state"])
            if not t["audit_ok"]:
                reasons.append("audit_fail")
            if t["signal_high_findings_count"] > 0:
                reasons.append(f"high_signals={t['signal_high_findings_count']}")
            if t.get("attestation_status") in ("MISSING", "INVALID"):
                reasons.append(f"attestation_{t['attestation_status'].lower()}")
            lines.append(f"- `{t['task_id']}`: {', '.join(reasons)}")

    return "\n".join(lines) + "\n"


def _has_failing_issues(report: dict) -> bool:
    return any(
        (not t["audit_ok"]) or t["effective_state"] in FAIL_STATES
        for t in report["tasks"]
    )


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan", help="Read-only scan of all tasks under <root>")
    s.add_argument("root")
    s.add_argument("--now", required=True, help="ISO-8601 timestamp with explicit timezone")
    s.add_argument("--attestations-dir", help="Directory containing <task_id>.attestation.json files")
    s.add_argument("--keys-dir", help="Directory containing <canonical_actor>.key files")
    s.add_argument("--auth-now", help="ISO-8601 timestamp used to check attestation validity")
    s.add_argument("--format", dest="fmt", default="json", choices=("json", "markdown"))
    s.add_argument(
        "--fail-on-issues",
        action="store_true",
        help="Exit 1 when any task fails audit or is STALE/BLOCKED",
    )
    return p


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.cmd == "scan":
            report = scan_workspace(
                args.root,
                now_iso=args.now,
                attestations_dir=args.attestations_dir,
                keys_dir=args.keys_dir,
                auth_now=args.auth_now,
            )
            if args.fmt == "markdown":
                sys.stdout.write(render_markdown(report))
            else:
                print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
            if args.fail_on_issues and _has_failing_issues(report):
                return 1
            return 0
        raise ValueError(f"unknown command: {args.cmd}")
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
