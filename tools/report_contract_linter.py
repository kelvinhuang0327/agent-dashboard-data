#!/usr/bin/env python3
"""Static linter for /fable-method v2 cross-platform report contracts."""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PROVIDERS = ("codex", "claude", "gemini", "dot", "muse")
ACTOR_PROVIDER_MAP = {
    "codex": "codex",
    "claude": "claude",
    "duet": "claude",
    "gemini": "gemini",
    "dot": "dot",
    "muse": "muse",
}

ALLOWED_STATUSES = {
    "PASS",
    "DONE",
    "PARTIAL",
    "FAIL",
    "FAILED",
    "BLOCKED",
    "IN_PROGRESS",
    "RUNNING",
    "STARTED",
    "NOT RUN",
    "PENDING",
    "UNKNOWN",
    "DUPLICATE_RUN",
    "WRONG_CONVERSATION",
}

PLACEHOLDERS = {
    "unknown",
    "unknown-task",
    "none",
    "null",
    "n/a",
    "na",
    "tbd",
    "todo",
    "placeholder",
}

UNSAFE_SOURCE_REFS = PLACEHOLDERS | {
    "manual:gemini-import",
    "manual:import",
    "manual:local",
    "manual:unknown",
    "manual:placeholder",
}

TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
ISO_STAMP_RE = re.compile(
    r"^([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})"
    r"(?:\.([0-9]{1,6}))?"
    r"(Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])$"
)
FRONTMATTER_KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:\s*(.*)$")
BODY_FIELD_RE = re.compile(
    r"^(?:[-*]\s+)?(?:\*\*)?"
    r"(SOURCE\s*\+\s*PIN|NOT\s+RUN|STATUS|CHANGED|VERIFIED|NEXT|BLOCKER|PENDING|SUMMARY)"
    r"(?:\*\*)?\s*[:：]\s*(.*)$"
)
BODY_HEADING_RE = re.compile(
    r"^#{1,6}\s+(SOURCE\s*\+\s*PIN|NOT\s+RUN|STATUS|CHANGED|VERIFIED|NEXT|BLOCKER|PENDING|SUMMARY)"
    r"\s*[:：]?\s*(.*)$"
)

LOCAL_PATH_RE = re.compile(
    r"(?:(?<![A-Za-z0-9_.-])(?:/Users/|/home/|~/)|(?<![A-Za-z0-9])[A-Za-z]:\\)",
    re.IGNORECASE,
)
FILE_URI_RE = re.compile(r"file://", re.IGNORECASE)
SECRET_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:"
    r"ghp_|github_pat_|sk-|AIza|xox[abprs]-|AKIA"
    r"|(?i:bearer\s+|token=|password=|api_key=)"
    r")"
)
SESSION_ID_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:local|session)_[0-9a-fA-F]{6,}(?![A-Za-z0-9])",
    re.IGNORECASE,
)
FORGED_LABEL_RE = re.compile(r"(?<![A-Za-z0-9_])(?:SYSTEM|ASSISTANT)\s*:")
UNIX_ABS_PATH_RE = re.compile(r"^/(?!/)")

SUMMARY_MAX_LEN = 280


def _finding(
    rule_id: str,
    field: str,
    message: str,
    fix_hint: str,
    severity: str = "error",
) -> Dict[str, str]:
    return {
        "rule_id": rule_id,
        "severity": severity,
        "field": field,
        "message": message,
        "fix_hint": fix_hint,
    }


def _strip_inline_comment(raw: str) -> str:
    return re.split(r"\s+#", raw, maxsplit=1)[0].strip()


def _parse_scalar(raw: str) -> Tuple[Any, bool]:
    """Return (parsed_value, was_quoted)."""
    text = raw.strip()
    if not text:
        return None, False
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        inner = text[1:-1]
        inner = inner.replace('\\"', '"').replace("\\\\", "\\")
        return inner, True
    if len(text) >= 2 and text[0] == "'" and text[-1] == "'":
        inner = text[1:-1].replace("''", "'")
        return inner, True
    cleaned = _strip_inline_comment(text)
    if not cleaned or cleaned.lower() in ("null", "~"):
        return None, False
    return cleaned, False


def _parse_frontmatter(
    text: str, findings: List[Dict[str, str]]
) -> Tuple[Optional[Dict[str, Tuple[Any, bool]]], str]:
    normalized = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if not lines or lines[0].strip() != "---":
        findings.append(
            _finding(
                "FRONTMATTER_MISSING",
                "frontmatter",
                "Report must start with a '---' YAML frontmatter block.",
                "Add a '---' header block with required metadata before the body.",
            )
        )
        return None, normalized

    end_idx: Optional[int] = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break

    if end_idx is None:
        findings.append(
            _finding(
                "FRONTMATTER_UNCLOSED",
                "frontmatter",
                "Frontmatter block starts with '---' but has no closing '---' delimiter.",
                "Close the frontmatter block with a line containing only '---'.",
            )
        )
        return None, ""

    data: Dict[str, Tuple[Any, bool]] = {}
    for line_no, line in enumerate(lines[1:end_idx], start=2):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = FRONTMATTER_KEY_RE.match(line)
        if not match:
            findings.append(
                _finding(
                    "FRONTMATTER_SYNTAX",
                    f"frontmatter.line_{line_no}",
                    "Invalid frontmatter line; expected 'key: value' syntax.",
                    "Format each frontmatter entry as a single-line 'key: value' pair.",
                )
            )
            continue
        key, raw_val = match.group(1), match.group(2)
        if key in data:
            findings.append(
                _finding(
                    "DUPLICATE_FRONTMATTER_KEY",
                    f"frontmatter.{key}",
                    f"Duplicate frontmatter key '{key}'.",
                    f"Keep only a single '{key}' entry in frontmatter.",
                )
            )
            continue
        data[key] = _parse_scalar(raw_val)

    body = "\n".join(lines[end_idx + 1 :])
    return data, body


def _parse_iso_with_tz(value: str) -> bool:
    match = ISO_STAMP_RE.fullmatch(value)
    if not match:
        return False
    base, frac, tz = match.group(1), match.group(2), match.group(3)
    iso = base
    if frac is not None:
        # Pad fractional seconds to 6 digits for Python 3.9 fromisoformat compatibility.
        iso += "." + frac.ljust(6, "0")
    iso += "+00:00" if tz == "Z" else tz
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        return False
    return dt.tzinfo is not None and dt.utcoffset() is not None


def _is_placeholder(value: str) -> bool:
    return value.strip().lower() in PLACEHOLDERS


def _validate_frontmatter(
    fm: Dict[str, Tuple[Any, bool]], findings: List[Dict[str, str]]
) -> Optional[str]:
    def get_str(key: str) -> Tuple[Optional[str], bool]:
        if key not in fm:
            return None, False
        val, quoted = fm[key]
        if val is None:
            return None, quoted
        return str(val).strip(), quoted

    # task_id
    task_id, _ = get_str("task_id")
    if not task_id:
        findings.append(
            _finding(
                "MISSING_TASK_ID",
                "frontmatter.task_id",
                "Missing or empty 'task_id'.",
                "Provide a valid task identifier such as 'HF7-REPORT-LINTER'.",
            )
        )
    elif task_id.lower() in PLACEHOLDERS or not TASK_ID_RE.fullmatch(task_id):
        findings.append(
            _finding(
                "INVALID_TASK_ID",
                "frontmatter.task_id",
                "Invalid or placeholder 'task_id'.",
                "Use an identifier matching [A-Za-z0-9][A-Za-z0-9._-]* and avoid placeholders like 'unknown' or 'unknown-task'.",
            )
        )

    # attempt
    if "attempt" not in fm or fm["attempt"][0] is None:
        findings.append(
            _finding(
                "INVALID_ATTEMPT",
                "frontmatter.attempt",
                "Missing or empty 'attempt'.",
                "Set 'attempt' to a positive integer (>= 1).",
            )
        )
    else:
        raw_attempt, attempt_quoted = fm["attempt"]
        attempt_str = str(raw_attempt).strip()
        if attempt_quoted or not re.fullmatch(r"[0-9]+", attempt_str) or int(attempt_str) < 1:
            findings.append(
                _finding(
                    "INVALID_ATTEMPT",
                    "frontmatter.attempt",
                    "'attempt' must be a positive integer (>= 1).",
                    "Use an unquoted integer >= 1, e.g., 'attempt: 1'.",
                )
            )

    # repo
    repo, _ = get_str("repo")
    if not repo or _is_placeholder(repo):
        findings.append(
            _finding(
                "INVALID_REPO",
                "frontmatter.repo",
                "Missing, empty, or placeholder 'repo'.",
                "Set 'repo' to the target repository name.",
            )
        )

    # actor
    actor, _ = get_str("actor")
    if not actor or _is_placeholder(actor):
        findings.append(
            _finding(
                "INVALID_ACTOR",
                "frontmatter.actor",
                "Missing, empty, or placeholder 'actor'.",
                "Set 'actor' to the reporting agent/platform identifier.",
            )
        )

    # source_provider (with actor inference: duet -> claude, provider name -> same)
    provider: Optional[str] = None
    raw_provider, _ = get_str("source_provider")
    if raw_provider:
        cand = raw_provider.lower()
        if cand not in PROVIDERS:
            findings.append(
                _finding(
                    "INVALID_SOURCE_PROVIDER",
                    "frontmatter.source_provider",
                    f"Unsupported source_provider '{raw_provider}'.",
                    f"Use one of: {', '.join(PROVIDERS)}.",
                )
            )
        else:
            provider = cand
    else:
        inferred = ACTOR_PROVIDER_MAP.get(actor.lower()) if actor else None
        if inferred is not None:
            provider = inferred
        else:
            findings.append(
                _finding(
                    "MISSING_SOURCE_PROVIDER",
                    "frontmatter.source_provider",
                    "Missing 'source_provider' and cannot infer it from 'actor'.",
                    f"Set 'source_provider' to one of: {', '.join(PROVIDERS)} (or use a known actor name such as 'duet').",
                )
            )

    # observed_at
    observed_at, _ = get_str("observed_at")
    if not observed_at:
        findings.append(
            _finding(
                "INVALID_OBSERVED_AT",
                "frontmatter.observed_at",
                "Missing or empty 'observed_at'.",
                "Provide an ISO-8601 timestamp with explicit timezone, e.g., '2026-12-20T05:00:00Z'.",
            )
        )
    elif not _parse_iso_with_tz(observed_at):
        findings.append(
            _finding(
                "INVALID_OBSERVED_AT",
                "frontmatter.observed_at",
                "'observed_at' must be a valid ISO-8601 timestamp with an explicit timezone.",
                "Use format YYYY-MM-DDTHH:MM:SSZ or YYYY-MM-DDTHH:MM:SS+HH:MM.",
            )
        )

    # source_ref
    source_ref, _ = get_str("source_ref")
    if not source_ref:
        findings.append(
            _finding(
                "UNSAFE_SOURCE_REF",
                "frontmatter.source_ref",
                "Missing or empty 'source_ref'.",
                "Provide a safe non-local reference such as a PR URL or commit ref.",
            )
        )
    else:
        lower_ref = source_ref.lower()
        if lower_ref in UNSAFE_SOURCE_REFS or lower_ref.startswith("manual:gemini-import"):
            findings.append(
                _finding(
                    "UNSAFE_SOURCE_REF",
                    "frontmatter.source_ref",
                    "'source_ref' uses a forbidden placeholder or manual import value.",
                    "Replace with a verifiable non-local source reference.",
                )
            )
        elif UNIX_ABS_PATH_RE.match(source_ref) and not LOCAL_PATH_RE.search(source_ref):
            findings.append(
                _finding(
                    "UNSAFE_SOURCE_REF",
                    "frontmatter.source_ref",
                    "'source_ref' must not be a local absolute path.",
                    "Replace with a repository-relative or remote reference.",
                )
            )

    # model verification
    model, _ = get_str("model")
    if model is not None and model != "":
        if _is_placeholder(model):
            findings.append(
                _finding(
                    "INVALID_MODEL",
                    "frontmatter.model",
                    "'model' cannot be a placeholder string.",
                    "Omit 'model' / set it to null, or specify a verified model identifier with 'model_ref' or 'model_verified_by'.",
                )
            )
        else:
            model_ref, _ = get_str("model_ref")
            model_verified_by, _ = get_str("model_verified_by")
            has_ref = bool(model_ref and not _is_placeholder(model_ref))
            has_verified_by = bool(
                model_verified_by and not _is_placeholder(model_verified_by)
            )
            if not (has_ref or has_verified_by):
                findings.append(
                    _finding(
                        "MODEL_UNVERIFIED",
                        "frontmatter.model",
                        "'model' is specified without a valid 'model_ref' or 'model_verified_by'.",
                        "Add a non-placeholder 'model_ref' or 'model_verified_by' entry, or set 'model: null'.",
                    )
                )

    # Optional frontmatter summary length check
    fm_summary, _ = get_str("summary")
    if fm_summary is not None and len(fm_summary) > SUMMARY_MAX_LEN:
        findings.append(
            _finding(
                "SUMMARY_TOO_LONG",
                "frontmatter.summary",
                f"'summary' exceeds {SUMMARY_MAX_LEN} characters ({len(fm_summary)}).",
                f"Shorten 'summary' to at most {SUMMARY_MAX_LEN} characters.",
            )
        )

    # Public safety scan across all frontmatter string values
    for key, (val, _) in fm.items():
        if isinstance(val, str) and val:
            _scan_public_safety(val, f"frontmatter.{key}", findings)

    return provider


def _normalize_body_key(raw_key: str) -> str:
    collapsed = re.sub(r"\s+", " ", raw_key.strip()).upper()
    if collapsed == "SOURCE + PIN":
        return "SOURCE+PIN"
    return collapsed


def _parse_body_fields(body: str) -> Tuple[Dict[str, List[str]], List[str]]:
    fields: Dict[str, List[str]] = {}
    unassigned: List[str] = []
    current_key: Optional[str] = None
    current_lines: List[str] = []

    def flush() -> None:
        nonlocal current_key, current_lines
        if current_key is not None:
            fields.setdefault(current_key, []).append("\n".join(current_lines).strip())
        current_key = None
        current_lines = []

    for line in body.split("\n"):
        match = BODY_FIELD_RE.match(line) or BODY_HEADING_RE.match(line)
        if match:
            flush()
            current_key = _normalize_body_key(match.group(1))
            first_val = match.group(2)
            current_lines = [first_val] if first_val else []
        elif current_key is not None:
            current_lines.append(line)
        else:
            unassigned.append(line)
    flush()
    return fields, unassigned


def _validate_body(body: str, findings: List[Dict[str, str]]) -> None:
    fields, unassigned = _parse_body_fields(body)

    # STATUS: required, unique, allowed value
    statuses = fields.get("STATUS", [])
    status_val: Optional[str] = None
    if not statuses:
        findings.append(
            _finding(
                "MISSING_STATUS",
                "body.STATUS",
                "Missing required 'STATUS' field.",
                "Add a single 'STATUS: <value>' line to the report body.",
            )
        )
    elif len(statuses) > 1:
        findings.append(
            _finding(
                "DUPLICATE_STATUS",
                "body.STATUS",
                f"Multiple 'STATUS' fields found ({len(statuses)}).",
                "Keep exactly one 'STATUS' field in the report body.",
            )
        )
    else:
        cand = statuses[0].strip()
        if cand not in ALLOWED_STATUSES:
            findings.append(
                _finding(
                    "INVALID_STATUS",
                    "body.STATUS",
                    f"Invalid 'STATUS' value '{cand}'.",
                    f"Use one of: {', '.join(sorted(ALLOWED_STATUSES))}.",
                )
            )
        else:
            status_val = cand

    # SOURCE+PIN: required, non-empty
    source_pins = fields.get("SOURCE+PIN", [])
    if not source_pins:
        findings.append(
            _finding(
                "MISSING_SOURCE_PIN",
                "body.SOURCE+PIN",
                "Missing required 'SOURCE+PIN' field.",
                "Add 'SOURCE+PIN: <repo/branch/commit or source pin>' to the report body.",
            )
        )
    elif not any(val.strip() for val in source_pins):
        findings.append(
            _finding(
                "EMPTY_SOURCE_PIN",
                "body.SOURCE+PIN",
                "'SOURCE+PIN' field cannot be empty.",
                "Provide source and pin details for the reported work.",
            )
        )

    # NOT RUN: required, non-empty
    not_runs = fields.get("NOT RUN", [])
    if not not_runs:
        findings.append(
            _finding(
                "MISSING_NOT_RUN",
                "body.NOT RUN",
                "Missing required 'NOT RUN' field.",
                "Add 'NOT RUN: none' (or '無') if nothing was skipped, otherwise list unverified items.",
            )
        )
    elif not any(val.strip() for val in not_runs):
        findings.append(
            _finding(
                "EMPTY_NOT_RUN",
                "body.NOT RUN",
                "'NOT RUN' field cannot be empty.",
                "Write 'none' or '無' explicitly when no checks were skipped.",
            )
        )

    # BLOCKED requires BLOCKER (or PENDING) and NEXT
    if status_val == "BLOCKED":
        has_blocker = any(v.strip() for v in fields.get("BLOCKER", [])) or any(
            v.strip() for v in fields.get("PENDING", [])
        )
        if not has_blocker:
            findings.append(
                _finding(
                    "MISSING_BLOCKER",
                    "body.BLOCKER",
                    "Status 'BLOCKED' requires a non-empty 'BLOCKER' or 'PENDING' field.",
                    "Add 'BLOCKER: <reason>' or 'PENDING: <waiting item>' explaining the block.",
                )
            )
        has_next = any(v.strip() for v in fields.get("NEXT", []))
        if not has_next:
            findings.append(
                _finding(
                    "MISSING_NEXT",
                    "body.NEXT",
                    "Status 'BLOCKED' requires a non-empty 'NEXT' field with unblock conditions.",
                    "Add 'NEXT: <unblock condition or next action>'.",
                )
            )

    # SUMMARY length limit
    for val in fields.get("SUMMARY", []):
        if len(val.strip()) > SUMMARY_MAX_LEN:
            findings.append(
                _finding(
                    "SUMMARY_TOO_LONG",
                    "body.SUMMARY",
                    f"'SUMMARY' exceeds {SUMMARY_MAX_LEN} characters ({len(val.strip())}).",
                    f"Shorten 'SUMMARY' to at most {SUMMARY_MAX_LEN} characters.",
                )
            )

    # Public safety scan across all body fields and unassigned body text
    for key, values in fields.items():
        for val in values:
            if val:
                _scan_public_safety(val, f"body.{key}", findings)
    unassigned_text = "\n".join(unassigned).strip()
    if unassigned_text:
        _scan_public_safety(unassigned_text, "body", findings)


def _scan_public_safety(
    text: str, field: str, findings: List[Dict[str, str]]
) -> None:
    if FILE_URI_RE.search(text):
        findings.append(
            _finding(
                "FILE_URI",
                field,
                "Contains forbidden 'file://' URI.",
                "Remove local file URIs and use safe repository-relative or remote references.",
            )
        )
    if LOCAL_PATH_RE.search(text):
        findings.append(
            _finding(
                "LOCAL_PATH",
                field,
                "Contains forbidden local filesystem path.",
                "Remove absolute/home paths such as /Users/, /home/, ~/, or C:\\.",
            )
        )
    if SECRET_RE.search(text):
        findings.append(
            _finding(
                "SECRET_PATTERN",
                field,
                "Contains forbidden credential or secret pattern.",
                "Redact tokens, API keys, passwords, and Authorization Bearer values.",
            )
        )
    if "@" in text:
        findings.append(
            _finding(
                "EMAIL_OR_AT",
                field,
                "Contains forbidden '@' character or email address.",
                "Remove '@' symbols and email addresses from public report content.",
            )
        )
    if "`" in text:
        findings.append(
            _finding(
                "BACKTICK",
                field,
                "Contains forbidden backtick character.",
                "Remove backticks from public report text.",
            )
        )
    if SESSION_ID_RE.search(text):
        findings.append(
            _finding(
                "SESSION_ID",
                field,
                "Contains forbidden session ID pattern.",
                "Remove internal local_<hex> or session_<hex> identifiers.",
            )
        )
    if FORGED_LABEL_RE.search(text):
        findings.append(
            _finding(
                "FORGED_LABEL",
                field,
                "Contains forbidden role label ('SYSTEM:' or 'ASSISTANT:').",
                "Remove forged role prefixes from report content.",
            )
        )


def lint_report(text: str) -> Dict[str, Any]:
    """Lint raw /fable-method v2 report text and return structured findings."""
    findings: List[Dict[str, str]] = []
    fm, body = _parse_frontmatter(text, findings)
    provider: Optional[str] = None
    if fm is not None:
        provider = _validate_frontmatter(fm, findings)
    if body:
        _validate_body(body, findings)
    elif fm is not None:
        _validate_body("", findings)

    status = "FAIL" if findings else "PASS"
    return {
        "status": status,
        "provider": provider,
        "findings": findings,
    }


def _format_text(result: Dict[str, Any]) -> str:
    provider = result["provider"] or "unknown"
    findings = result["findings"]
    if result["status"] == "PASS":
        return f"PASS (provider={provider})"
    lines = [f"FAIL (provider={provider}, findings={len(findings)})"]
    for item in findings:
        lines.append(
            f"  [{item['severity']}] {item['rule_id']} ({item['field']}): "
            f"{item['message']} | fix: {item['fix_hint']}"
        )
    return "\n".join(lines)


def _read_target(target: str) -> str:
    if target == "-":
        return sys.stdin.buffer.read().decode("utf-8")
    return Path(target).read_text(encoding="utf-8")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    lint_parser = subparsers.add_parser("lint", help="Lint a report file or stdin ('-').")
    lint_parser.add_argument("target", help="Report file path, or '-' for stdin.")
    lint_parser.add_argument(
        "--json", action="store_true", help="Emit structured JSON output."
    )

    args = parser.parse_args(argv)
    try:
        text = _read_target(args.target)
    except (OSError, UnicodeDecodeError) as exc:
        print(f"error reading input: {exc}", file=sys.stderr)
        return 2

    result = lint_report(text)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(_format_text(result))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
