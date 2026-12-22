import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "audit_handoff_worktrees.py"


def run_git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "--no-optional-locks", "-C", str(repo), *args],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    return result.stdout.strip()


def filesystem_snapshot(root: Path) -> dict[str, tuple[str, int, str]]:
    snapshot: dict[str, tuple[str, int, str]] = {}
    for directory, subdirectories, filenames in os.walk(root, followlinks=False):
        for name in subdirectories + filenames:
            path = Path(directory) / name
            relative = str(path.relative_to(root))
            if path.is_symlink():
                snapshot[relative] = ("symlink", 0, os.readlink(path))
            elif path.is_dir():
                snapshot[relative] = ("directory", 0, "")
            else:
                data = path.read_bytes()
                snapshot[relative] = ("file", len(data), hashlib.sha256(data).hexdigest())
    return snapshot


class AuditHandoffWorktreesTests(unittest.TestCase):
    def test_classifies_worktrees_without_changing_any_files(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo = root / "repo"
            repo.mkdir()
            run_git(repo, "init", "-b", "target")
            run_git(repo, "config", "user.name", "Unit Test")
            run_git(repo, "config", "user.email", "unit@example.invalid")
            (repo / "base.txt").write_text("base\n", encoding="utf-8")
            run_git(repo, "add", "base.txt")
            run_git(repo, "commit", "-m", "base")
            base = run_git(repo, "rev-parse", "HEAD")

            merged = root / "hf-merged-clean"
            run_git(repo, "worktree", "add", "-b", "merged-clean", str(merged), base)
            (merged / "merged.txt").write_text("merged\n", encoding="utf-8")
            run_git(merged, "add", "merged.txt")
            run_git(merged, "commit", "-m", "merged change")
            merged_head = run_git(merged, "rev-parse", "HEAD")
            run_git(repo, "merge", "--no-ff", "merged-clean", "-m", "merge")

            dirty = root / "hf-merged-dirty"
            run_git(repo, "worktree", "add", "-b", "merged-dirty", str(dirty), merged_head)
            (dirty / "untracked.txt").write_text("keep me\n", encoding="utf-8")

            unmerged = root / "hf-unmerged-clean"
            run_git(repo, "worktree", "add", "-b", "unmerged-clean", str(unmerged), base)
            (unmerged / "unmerged.txt").write_text("unmerged\n", encoding="utf-8")
            run_git(unmerged, "add", "unmerged.txt")
            run_git(unmerged, "commit", "-m", "unmerged change")

            outside = root / "dashboard-task-view-p0"
            run_git(repo, "worktree", "add", "-b", "dashboard-task-view-p0", str(outside), merged_head)

            target_release = root / "HF-target-release"
            run_git(repo, "worktree", "add", "--detach", str(target_release), "target")

            worktree_roots = [repo, merged, dirty, unmerged, outside, target_release]
            before = {str(path): filesystem_snapshot(path) for path in worktree_roots}
            completed = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(SCRIPT),
                    "--repo",
                    str(repo),
                    "--target-ref",
                    "target",
                    "--json",
                ],
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            after = {str(path): filesystem_snapshot(path) for path in worktree_roots}
            self.assertEqual(before, after)

            import json

            result = json.loads(completed.stdout)
            classifications = {
                Path(item["path"]).name: item["classification"]
                for item in result["worktrees"]
            }
            self.assertEqual(classifications[repo.name], "KEEP_MAIN_WORKTREE")
            self.assertEqual(classifications[merged.name], "RECLAIMABLE_MERGED_CLEAN")
            self.assertEqual(classifications[dirty.name], "PROTECTED_DIRTY")
            self.assertEqual(classifications[unmerged.name], "PROTECTED_UNMERGED")
            self.assertEqual(classifications[outside.name], "SKIP_OUT_OF_SCOPE")
            self.assertEqual(classifications[target_release.name], "KEEP_TARGET_RELEASE")
            self.assertEqual(result["reclaimable_count"], 1)
            self.assertGreater(result["reclaimable_bytes"], 0)


if __name__ == "__main__":
    unittest.main()
