#!/usr/bin/env python3
"""Read-only diagnostics for cloud-sync copies in a Handoff workspace."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional


SCAN_DIRS = ("tasks", "state-logs", "signals")
TEMP_SUFFIXES = (".tmp", ".part", ".partial", ".download", ".crdownload")


def _main_name(name: str) -> Optional[str]:
    """Return the likely original name for a recognized sync-copy name."""
    match = re.match(r"^(.*) \(\d+\)(\..*)?$", name)
    if match:
        return match.group(1) + (match.group(2) or "")

    match = re.match(r"^(.*?)(?:\s*\(conflicted copy(?:\s+[^)]*)?\))(\.[^.]+)?$", name, re.IGNORECASE)
    if match:
        return match.group(1) + (match.group(2) or "")

    match = re.match(r"^(.*?)[\s_-]+conflicted copy(?:\s+\d[^/]*)?(\.[^.]+)?$", name, re.IGNORECASE)
    if match:
        return match.group(1) + (match.group(2) or "")

    match = re.match(r"^(.*)\.conflict(\.[^.]+)?$", name, re.IGNORECASE)
    if match:
        return match.group(1) + (match.group(2) or "")

    match = re.match(r"^(.*?)[\s_-]+conflict(\.[^.]+)?$", name, re.IGNORECASE)
    if match:
        return match.group(1) + (match.group(2) or "")
    return None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _relative(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _finding(path: Path, root: Path, kind: str, severity: str, **details: Any) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "path": _relative(path, root),
        "type": kind,
        "severity": severity,
    }
    result.update(details)
    return result


def scan_workspace(root_value: str) -> Dict[str, Any]:
    """Scan the named Handoff directories without following symlinks."""
    root = Path(os.path.abspath(os.path.expanduser(root_value)))
    findings: List[Dict[str, Any]] = []

    if root.is_symlink():
        findings.append(_finding(root, root, "SYMLINK", "HIGH"))
        return {
            "root": str(root),
            "clean": False,
            "summary": {
                "total": 1,
                "by_type": {"CONFLICT_COPY": 0, "TEMP_LEFTOVER": 0, "SYMLINK": 1, "SCAN_ERROR": 0},
            },
            "findings": findings,
        }

    def visit(path: Path) -> None:
        try:
            with os.scandir(str(path)) as directory_entries:
                entries = sorted(directory_entries, key=lambda entry: entry.name)
        except OSError as exc:
            findings.append(_finding(path, root, "SCAN_ERROR", "HIGH", message=str(exc)))
            return

        for entry in entries:
            child = path / entry.name
            if entry.is_symlink():
                findings.append(_finding(child, root, "SYMLINK", "HIGH"))
                continue

            if entry.is_dir(follow_symlinks=False):
                visit(child)
                continue
            if not entry.is_file(follow_symlinks=False):
                continue

            original_name = _main_name(entry.name)
            if original_name is not None:
                original = child.with_name(original_name)
                classification = "DIVERGENT_MANUAL_DIFF_REQUIRED"
                main_sha256: Optional[str] = None
                copy_sha256: Optional[str] = None
                if original.is_file() and not original.is_symlink():
                    try:
                        main_sha256 = _sha256(original)
                        copy_sha256 = _sha256(child)
                        if main_sha256 == copy_sha256:
                            classification = "BYTE_IDENTICAL_ARCHIVE_CANDIDATE"
                    except OSError:
                        classification = "DIVERGENT_MANUAL_DIFF_REQUIRED"
                findings.append(
                    _finding(
                        child,
                        root,
                        "CONFLICT_COPY",
                        "MEDIUM",
                        classification=classification,
                        main_file=_relative(original, root),
                        main_sha256=main_sha256,
                        copy_sha256=copy_sha256,
                    )
                )
                continue

            lowered = entry.name.lower()
            if lowered == ".tmp" or lowered == ".part" or any(lowered.endswith(suffix) for suffix in TEMP_SUFFIXES):
                findings.append(_finding(child, root, "TEMP_LEFTOVER", "MEDIUM"))

    for directory in SCAN_DIRS:
        target = root / directory
        if target.is_symlink():
            findings.append(_finding(target, root, "SYMLINK", "HIGH"))
        elif target.is_dir():
            visit(target)

    counts = {kind: sum(1 for item in findings if item["type"] == kind) for kind in ("CONFLICT_COPY", "TEMP_LEFTOVER", "SYMLINK", "SCAN_ERROR")}
    return {
        "root": str(root),
        "clean": not findings,
        "summary": {"total": len(findings), "by_type": counts},
        "findings": findings,
    }


def _render_text(report: Dict[str, Any]) -> None:
    if report["clean"]:
        print("Clean: no sync copies, temporary leftovers, or symlinks found.")
        return
    print("Findings in {}:".format(report["root"]))
    for item in report["findings"]:
        description = "{} [{}]".format(item["type"], item["severity"])
        if item["type"] == "CONFLICT_COPY":
            description += " {} (main: {})".format(item["classification"], item["main_file"])
        print("- {}: {}".format(item["path"], description))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", help="Handoff workspace root")
    parser.add_argument("--json", action="store_true", help="emit a JSON report")
    args = parser.parse_args(argv)

    supplied = Path(args.root).expanduser()
    if not supplied.exists() or not supplied.is_dir():
        if args.json:
            print(json.dumps({"root": str(supplied.absolute()), "clean": False, "summary": {"total": 0, "by_type": {}}, "findings": [], "error": "root path does not exist or is not a directory"}, indent=2, sort_keys=True))
        else:
            print("error: root path does not exist or is not a directory: {}".format(supplied), file=sys.stderr)
        return 2

    report = scan_workspace(str(supplied))
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        _render_text(report)
    return 1 if report["findings"] else 0


if __name__ == "__main__":
    sys.exit(main())
