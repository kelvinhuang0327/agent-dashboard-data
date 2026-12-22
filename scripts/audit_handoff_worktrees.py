#!/usr/bin/env python3
"""Read-only inventory of clean Handoff worktrees merged into a target ref."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import asdict, dataclass
from typing import Sequence


@dataclass
class Worktree:
    path: str
    head: str
    branch: str | None
    classification: str
    dirty: bool | None = None
    reclaimable_bytes: int | None = None


def git(repo: str, *args: str) -> str:
    result = subprocess.run(
        ["git", "--no-optional-locks", "-C", repo, *args],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if result.returncode != 0:
        message = result.stderr.strip() or f"git {' '.join(args)} failed"
        raise ValueError(message)
    return result.stdout


def parse_worktrees(output: str) -> list[tuple[str, str, str | None]]:
    entries: list[tuple[str, str, str | None]] = []
    current: dict[str, str] = {}
    for line in output.splitlines() + [""]:
        if not line:
            if "worktree" in current:
                entries.append(
                    (current["worktree"], current.get("HEAD", ""), current.get("branch"))
                )
            current = {}
            continue
        key, separator, value = line.partition(" ")
        if separator:
            current[key] = value
    return entries


def directory_bytes(root: str) -> int:
    total = 0

    def fail(error: OSError) -> None:
        raise error

    for directory, subdirectories, filenames in os.walk(
        root, followlinks=False, onerror=fail
    ):
        subdirectories[:] = [
            name
            for name in subdirectories
            if not os.path.islink(os.path.join(directory, name))
        ]
        for filename in filenames:
            total += os.stat(
                os.path.join(directory, filename), follow_symlinks=False
            ).st_size
    return total


def audit(repo: str, target_ref: str, prefix: str) -> dict[str, object]:
    target_sha = git(repo, "rev-parse", "--verify", f"{target_ref}^{{commit}}").strip()
    symbolic_target = git(repo, "rev-parse", "--symbolic-full-name", target_ref).strip()
    target_branch = symbolic_target if symbolic_target.startswith("refs/heads/") else None

    raw_worktrees = parse_worktrees(git(repo, "worktree", "list", "--porcelain"))
    results: list[Worktree] = []
    prefix_folded = prefix.casefold()
    for index, (path, head, branch) in enumerate(raw_worktrees):
        if index == 0:
            results.append(Worktree(path, head, branch, "KEEP_MAIN_WORKTREE"))
            continue
        if not os.path.basename(os.path.normpath(path)).casefold().startswith(prefix_folded):
            results.append(Worktree(path, head, branch, "SKIP_OUT_OF_SCOPE"))
            continue
        if head == target_sha or (target_branch is not None and branch == target_branch):
            results.append(Worktree(path, head, branch, "KEEP_TARGET_RELEASE"))
            continue
        dirty = bool(git(path, "status", "--porcelain"))
        if dirty:
            results.append(Worktree(path, head, branch, "PROTECTED_DIRTY", dirty=True))
            continue
        ancestor = subprocess.run(
            ["git", "--no-optional-locks", "-C", repo, "merge-base", "--is-ancestor", head, target_sha],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        if ancestor.returncode not in (0, 1):
            raise ValueError(ancestor.stderr.strip() or "git merge-base failed")
        if ancestor.returncode != 0:
            results.append(Worktree(path, head, branch, "PROTECTED_UNMERGED", dirty=False))
            continue
        results.append(
            Worktree(
                path,
                head,
                branch,
                "RECLAIMABLE_MERGED_CLEAN",
                dirty=False,
                reclaimable_bytes=directory_bytes(path),
            )
        )

    reclaimable = [item for item in results if item.classification == "RECLAIMABLE_MERGED_CLEAN"]
    return {
        "repo": os.path.abspath(repo),
        "target_ref": target_ref,
        "target_sha": target_sha,
        "prefix": prefix,
        "reclaimable_count": len(reclaimable),
        "reclaimable_bytes": sum(item.reclaimable_bytes or 0 for item in reclaimable),
        "worktrees": [asdict(item) for item in results],
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, help="Git repository directory")
    parser.add_argument("--target-ref", default="HEAD", help="Target commit or ref")
    parser.add_argument("--prefix", default="hf", help="Case-insensitive worktree name prefix")
    parser.add_argument("--json", action="store_true", help="Emit JSON")
    args = parser.parse_args(argv)
    try:
        result = audit(args.repo, args.target_ref, args.prefix)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        for item in result["worktrees"]:
            print(f"{item['classification']}\t{item['path']}")
        print(
            f"reclaimable_count={result['reclaimable_count']} "
            f"reclaimable_bytes={result['reclaimable_bytes']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
