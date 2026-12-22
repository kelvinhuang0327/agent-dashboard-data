#!/usr/bin/env python3
"""Build separated, content-addressed manifests for DASH14 local artifacts."""
from __future__ import annotations

import csv
import argparse
import hashlib
import io
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

SCHEMA = "dash14.artifact-manifest.v1"
EXCLUDED_NAMES = {"artifact-manifest.json", "SHA256SUMS"}
EXCLUDED_DIRS = {
    ".git",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    ".cache",
    ".pytest-tmp",
    "__pycache__",
    "node_modules",
}
DATA_SUFFIXES = {".csv", ".json", ".jsonl", ".ndjson", ".tsv"}
HTML_SUFFIXES = {".htm", ".html"}
DOC_SUFFIXES = {".md", ".rst", ".txt"}
PACKAGE_SUFFIXES = {".7z", ".dmg", ".gz", ".tar", ".tgz", ".zip"}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _git(root: Path, *args: str) -> bytes | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *args],
            check=True,
            capture_output=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return result.stdout


def _safe_file(path: Path) -> bytes | None:
    if path.is_symlink():
        raise ValueError(f"refusing to follow symlink: {path}")
    if not path.exists():
        return None
    if not path.is_file():
        return None
    return path.read_bytes()


def _worktree_records(git_root: Path) -> tuple[str | None, list[dict[str, Any]]]:
    raw = _git(git_root, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    if raw is None:
        return None, []
    tokens = raw.split(b"\0")
    records: list[dict[str, Any]] = []
    index = 0
    while index < len(tokens):
        entry = tokens[index]
        index += 1
        if not entry:
            continue
        if len(entry) < 4 or entry[2:3] != b" ":
            raise ValueError("unrecognized git porcelain record")
        status = entry[:2].decode("ascii", errors="replace")
        relative = os.fsdecode(entry[3:])
        prior: str | None = None
        if "R" in status or "C" in status:
            if index >= len(tokens):
                raise ValueError("incomplete rename record")
            prior = os.fsdecode(tokens[index])
            index += 1
        file_path = git_root / relative
        content = _safe_file(file_path)
        records.append(
            {
                "status": status,
                "path": relative,
                "previous_path": prior,
                "size_bytes": len(content) if content is not None else None,
                "content_sha256": sha256(content) if content is not None else None,
            }
        )
    return sha256(raw), records


def _category(relative: str) -> str:
    name = PurePosixPath(relative).name.lower()
    suffixes = PurePosixPath(relative).suffixes
    suffix = suffixes[-1].lower() if suffixes else ""
    if name.endswith((".tar.gz", ".tgz")) or suffix in PACKAGE_SUFFIXES:
        return "complete_packages"
    if suffix in HTML_SUFFIXES:
        return "html"
    if suffix in DOC_SUFFIXES:
        return "explanatory_docs"
    if suffix in DATA_SUFFIXES:
        return "data_rows"
    return "other"


def _row_count(relative: str, raw: bytes) -> int | None:
    suffix = PurePosixPath(relative).suffix.lower()
    text = raw.decode("utf-8-sig")
    if suffix in {".jsonl", ".ndjson"}:
        return sum(bool(line.strip()) for line in text.splitlines())
    if suffix == ".json":
        value = json.loads(text)
        if isinstance(value, list):
            return len(value)
        if isinstance(value, dict):
            for key in ("rows", "tasks", "events", "records", "items", "entries", "decisions"):
                if isinstance(value.get(key), list):
                    return len(value[key])
        return None
    if suffix in {".csv", ".tsv"}:
        delimiter = "\t" if suffix == ".tsv" else ","
        rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
        return max(0, len(rows) - 1) if rows else 0
    return None


def _files_digest(files: list[dict[str, Any]]) -> str:
    payload = json.dumps(files, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return sha256(payload)


def _artifact_files(root: Path) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    for current, directory_names, file_names in os.walk(root, followlinks=False):
        current_path = Path(current)
        kept: list[str] = []
        for name in sorted(directory_names):
            path = current_path / name
            if path.is_symlink():
                raise ValueError(f"refusing to follow symlink directory: {path}")
            if name not in EXCLUDED_DIRS:
                kept.append(name)
        directory_names[:] = kept
        for name in sorted(file_names):
            path = current_path / name
            if name in EXCLUDED_NAMES:
                continue
            if path.is_symlink():
                raise ValueError(f"refusing to follow symlink file: {path}")
            if not path.is_file():
                continue
            raw = path.read_bytes()
            relative = path.relative_to(root).as_posix()
            category = _category(relative)
            item: dict[str, Any] = {
                "path": relative,
                "category": category,
                "size_bytes": len(raw),
                "sha256": sha256(raw),
            }
            if category == "data_rows":
                try:
                    item["row_count"] = _row_count(relative, raw)
                except (UnicodeDecodeError, json.JSONDecodeError, csv.Error):
                    item["row_count"] = None
                    item["row_count_error"] = "unparseable"
            files.append(item)
    return sorted(files, key=lambda item: item["path"])


def build(
    root: Path,
    *,
    git_root: Path | None = None,
    edition: str | None = None,
    observed_at: str | None = None,
) -> dict[str, Any]:
    """Hash artifact content and current WIP without following symlinks."""
    root = root.absolute()
    if not root.is_dir() or root.is_symlink():
        raise ValueError("artifact root must be a non-symlink directory")
    source_root = (git_root or root).absolute()
    head_raw = _git(source_root, "rev-parse", "HEAD")
    head = head_raw.decode("ascii").strip() if head_raw is not None else None
    status_sha, wip_files = _worktree_records(source_root)
    artifacts = _artifact_files(root)
    groups: dict[str, dict[str, Any]] = {}
    for category in ("data_rows", "complete_packages", "html", "explanatory_docs", "other"):
        selected = [item for item in artifacts if item["category"] == category]
        group: dict[str, Any] = {
            "file_count": len(selected),
            "files_digest": _files_digest(selected),
            "files": selected,
        }
        if category == "data_rows":
            known_counts = [item["row_count"] for item in selected if isinstance(item.get("row_count"), int)]
            group["known_rows"] = sum(known_counts)
            group["unknown_row_files"] = sum(not isinstance(item.get("row_count"), int) for item in selected)
        groups[category] = group
    result = {
        "schema": SCHEMA,
        "observed_at": observed_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "edition": edition,
        "git_head": head,
        "wip": {
            "porcelain_sha256": status_sha,
            "files_digest": _files_digest(wip_files),
            "files": wip_files,
        },
        "artifacts": {
            "file_count": len(artifacts),
            "files_digest": _files_digest(artifacts),
            "files": artifacts,
        },
        "groups": groups,
    }
    return json.loads(json.dumps(result))


def write_manifest(
    root: Path,
    *,
    git_root: Path | None = None,
    edition: str | None = None,
    observed_at: str | None = None,
) -> dict[str, Any]:
    manifest = build(root, git_root=git_root, edition=edition, observed_at=observed_at)
    root = root.absolute()
    (root / "artifact-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    lines = [f"{item['sha256']}  {item['path']}" for item in manifest["artifacts"]["files"]]
    (root / "SHA256SUMS").write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return manifest


def verify_sums(root: Path, sums_file: Path) -> dict[str, Any]:
    """Verify a sha256sum-style list, rejecting traversal and symlink paths."""
    root = root.absolute()
    passed: list[str] = []
    failed: list[str] = []
    missing: list[str] = []
    lines = sums_file.read_text(encoding="utf-8").splitlines()
    for line in lines:
        if not line.strip():
            continue
        fields = line.split(maxsplit=1)
        if len(fields) != 2:
            failed.append(line)
            continue
        expected, relative_text = fields
        relative = relative_text.lstrip("*").strip()
        parsed = PurePosixPath(relative)
        if parsed.is_absolute() or ".." in parsed.parts:
            failed.append(relative)
            continue
        path = root.joinpath(*parsed.parts)
        component = root
        unsafe_parent = False
        for part in parsed.parts:
            component = component / part
            if component.is_symlink():
                unsafe_parent = True
                break
        if unsafe_parent:
            failed.append(relative)
            continue
        try:
            raw = _safe_file(path)
        except ValueError:
            failed.append(relative)
            continue
        if raw is None:
            missing.append(relative)
        elif sha256(raw) == expected:
            passed.append(relative)
        else:
            failed.append(relative)
    return {
        "total": len(passed) + len(failed) + len(missing),
        "passed": passed,
        "failed": failed,
        "missing": missing,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="artifact directory to inventory")
    parser.add_argument("--git-root", type=Path, help="candidate worktree to fingerprint")
    parser.add_argument("--edition", help="explicit edition or snapshot pin")
    parser.add_argument("--observed-at", help="timezone-aware observation time")
    args = parser.parse_args()
    manifest = write_manifest(
        args.root,
        git_root=args.git_root,
        edition=args.edition,
        observed_at=args.observed_at,
    )
    print(
        json.dumps(
            {
                "manifest": str(args.root.absolute() / "artifact-manifest.json"),
                "artifact_files": manifest["artifacts"]["file_count"],
                "files_digest": manifest["artifacts"]["files_digest"],
                "git_head": manifest["git_head"],
                "wip_files_digest": manifest["wip"]["files_digest"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
