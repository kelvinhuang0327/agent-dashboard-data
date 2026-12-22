#!/usr/bin/env python3
"""Generate a read-only, privacy-checked handoff pull request body."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any


GROUPS = ("tools/", "schema/", "scripts/", "tests/", "docs/", ".github/")
UNSAFE_PATTERNS = (
    re.compile(r"/Users/", re.IGNORECASE),
    re.compile(r"/home/", re.IGNORECASE),
    re.compile(r"C:\\Users\\", re.IGNORECASE),
    re.compile(r"/var/folders/", re.IGNORECASE),
    re.compile(r"(?i)(?:gh[pousr]_[A-Za-z0-9_]{8,}|github_pat_[A-Za-z0-9_]{8,}|sk-[A-Za-z0-9_-]{8,}|AKIA[A-Z0-9]{12,}|xox[baprs]-[A-Za-z0-9-]{8,})"),
    re.compile(r"@[A-Za-z0-9_][A-Za-z0-9_.-]*"),
)


class GenerationError(Exception):
    """A safe-to-display generation error."""


def _git(repo: Path, *args: str) -> str:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), *args],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
    except OSError as exc:
        raise GenerationError(f"could not run git ({type(exc).__name__})") from None
    if result.returncode:
        raise GenerationError("git command failed: " + " ".join(args[:2]))
    return result.stdout


def _paths(repo: Path, base: str, head: str) -> dict[str, list[str]]:
    raw = _git(repo, "diff", "--name-status", "-z", f"{base}..{head}")
    fields = raw.split("\0")
    grouped: dict[str, list[str]] = defaultdict(list)
    i = 0
    while i < len(fields) and fields[i]:
        status = fields[i]
        i += 1
        count = 2 if status.startswith(("R", "C")) else 1
        names = fields[i : i + count]
        i += count
        for name in names:
            group = next((prefix for prefix in GROUPS if name.startswith(prefix)), "other/")
            grouped[group].append(f"{status}\t{name}")
    return {key: sorted(values) for key, values in sorted(grouped.items())}


def _checks(repo: Path) -> dict[str, Any]:
    script = repo / "scripts" / "check_handoff_kit_release.py"
    try:
        result = subprocess.run(
            [sys.executable, "-B", str(script), "--repo", str(repo), "--json"],
            cwd=str(repo), text=True, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, check=False,
        )
    except OSError as exc:
        raise GenerationError(f"release check could not run ({type(exc).__name__})") from None
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        raise GenerationError("release check returned invalid JSON") from None
    demo = next((item for item in payload.get("checks", []) if item.get("name") == "demo_smoke"), {})
    tests = next((item for item in payload.get("checks", []) if item.get("name") == "unit_tests"), {})
    return {
        "python_version": payload.get("python_version", "UNKNOWN"),
        "overall_status": payload.get("overall_status", "FAIL"),
        "tests_run": tests.get("tests_run", 0),
        "demo_smoke": demo.get("status", "UNKNOWN"),
    }


def build_report(repo: Path, base: str, head: str, skip_checks: bool) -> dict[str, Any]:
    base_sha = _git(repo, "rev-parse", "--verify", f"{base}^{{commit}}").strip()
    head_sha = _git(repo, "rev-parse", "--verify", f"{head}^{{commit}}").strip()
    merge = subprocess.run(
        ["git", "-C", str(repo), "merge-tree", "--write-tree", base, head],
        text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    check_data = (
        {"python_version": "NOT RUN", "overall_status": "NOT RUN", "tests_run": "NOT RUN", "demo_smoke": "NOT RUN"}
        if skip_checks else _checks(repo)
    )
    return {
        "base_sha": base_sha,
        "head_sha": head_sha,
        "merge_tree_clean": merge.returncode == 0,
        "files": _paths(repo, base, head),
        "checks": check_data,
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = ["## Handoff release summary", "", f"- Base: `{report['base_sha']}`", f"- Head: `{report['head_sha']}`", f"- Merge tree clean: **{'yes' if report['merge_tree_clean'] else 'no'}**", "", "### Changed files"]
    files = report["files"]
    if not files:
        lines.append("- None")
    for group, entries in files.items():
        lines.append(f"- **{group}** ({len(entries)})")
        lines.extend(f"  - `{entry}`" for entry in entries)
    checks = report["checks"]
    lines.extend(["", "### Self checks", f"- Python: {checks['python_version']}", f"- Overall: {checks['overall_status']}", f"- Tests run: {checks['tests_run']}", f"- Demo smoke: {checks['demo_smoke']}"])
    return "\n".join(lines) + "\n"


def safe_output(value: str) -> bool:
    return not any(pattern.search(value) for pattern in UNSAFE_PATTERNS)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".")
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--skip-checks", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        repo = Path(args.repo).resolve(strict=True)
        report = build_report(repo, args.base, args.head, args.skip_checks)
        output = json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) if args.json else render_markdown(report)
    except (OSError, GenerationError) as exc:
        print(f"generation failed: {exc}", file=sys.stderr)
        return 1
    if not safe_output(output):
        print("generation failed: unsafe content detected", file=sys.stderr)
        return 1
    print(output, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
