"""Verify and add a repository to both private dashboard source lists."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

if __package__:
    from .desk_github import OWNER
    from .validate import _unique
else:  # support the documented ``python tools/board_add_repo.py`` form
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from tools.desk_github import OWNER
    from tools.validate import _unique

REPO_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}\Z")
SOURCE_FILES = ("repo-sources.json", "pr-sources.json")
PREVIEW_SOURCES = "preview-sources.json"


def _gh_binary() -> str:
    for candidate in ("/opt/homebrew/bin/gh", "/usr/local/bin/gh"):
        if Path(candidate).is_file():
            return candidate
    raise ValueError("GitHub CLI is unavailable")


def _verified_repo(name: str) -> str:
    if not isinstance(name, str) or REPO_NAME.fullmatch(name) is None:
        raise ValueError("invalid repository name")
    env = {key: os.environ[key] for key in ("HOME", "TMPDIR", "LANG", "USER") if key in os.environ}
    env.update(PATH="/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin", GH_PROMPT_DISABLED="1",
               GH_NO_UPDATE_NOTIFIER="1", GH_NO_EXTENSION_UPDATE_NOTIFIER="1")
    try:
        result = subprocess.run(
            [_gh_binary(), "repo", "view", f"{OWNER}/{name}", "--json", "nameWithOwner"],
            env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20, check=True,
        )
        document = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        raise ValueError("GitHub could not confirm this repository") from None
    full_name = document.get("nameWithOwner") if isinstance(document, dict) else None
    if not isinstance(full_name, str) or "/" not in full_name:
        raise ValueError("GitHub could not confirm this repository")
    owner, canonical = full_name.split("/", 1)
    if owner.casefold() != OWNER.casefold() or canonical.casefold() != name.casefold():
        raise ValueError("repository is not owned by the configured account")
    if REPO_NAME.fullmatch(canonical) is None:
        raise ValueError("GitHub returned an invalid repository name")
    return canonical


def _read_config(path: Path) -> tuple[bytes, dict]:
    info = path.lstat()
    if (stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600):
        raise ValueError("source files must be regular user-owned files with mode 0600")
    raw = path.read_bytes()
    if len(raw) > 2_000_000:
        raise ValueError("source file is too large")
    document = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    if not isinstance(document, dict) or not isinstance(document.get("repos"), list):
        raise ValueError("source file must contain a repository list")
    repos = document["repos"]
    if any(not isinstance(repo, str) or REPO_NAME.fullmatch(repo) is None for repo in repos):
        raise ValueError("source file contains an invalid repository name")
    folded = [repo.casefold() for repo in repos]
    if len(folded) != len(set(folded)):
        raise ValueError("source file contains duplicate repositories")
    return raw, document


def _read_preview_sources(path: Path) -> tuple[bytes, dict]:
    info = path.lstat()
    if (stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600):
        raise ValueError("preview-sources.json must be a regular user-owned file with mode 0600")
    raw = path.read_bytes()
    if len(raw) > 2_000_000:
        raise ValueError("preview-sources.json is too large")
    document = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    if not isinstance(document, dict) or not isinstance(document.get("sources"), dict):
        raise ValueError("preview-sources.json must contain a source map")
    return raw, document


def _stage(board: Path, content: bytes) -> Path:
    descriptor, name = tempfile.mkstemp(prefix=".board-add-repo-", suffix=".tmp", dir=board)
    path = Path(name)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        try:
            os.close(descriptor)
        except OSError:
            pass
        path.unlink(missing_ok=True)
        raise
    return path


def add_repo(board: str | Path, repo: str) -> bool:
    """Add one verified repo to both config files; return whether files changed."""
    board = Path(board).expanduser()
    if board.is_symlink() or not board.is_dir():
        raise ValueError("board directory is unavailable")
    board = board.resolve(strict=True)
    canonical = _verified_repo(repo)
    paths = [board / name for name in SOURCE_FILES]
    original_bytes: list[bytes] = []
    documents: list[dict] = []
    for path in paths:
        raw, document = _read_config(path)
        original_bytes.append(raw)
        documents.append(document)

    changed = False
    new_bytes = []
    for raw, document in zip(original_bytes, documents, strict=True):
        if canonical.casefold() not in {name.casefold() for name in document["repos"]}:
            document["repos"].append(canonical)
            changed = True
            new_bytes.append((json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        else:
            new_bytes.append(raw)
    if not changed:
        return False

    manifest_path = board / PREVIEW_SOURCES
    manifest_present = manifest_path.exists() or manifest_path.is_symlink()
    if not manifest_present:
        if documents[0].get("preview_guard_required") is True:
            raise ValueError("preview-sources.json is required when preview_guard_required is true")
    else:
        manifest_raw, manifest = _read_preview_sources(manifest_path)
        sources = manifest["sources"]
        updated_manifest = False
        for index, name in enumerate(SOURCE_FILES):
            if name not in sources:
                continue
            current_hash = hashlib.sha256(original_bytes[index]).hexdigest()
            if sources[name] != current_hash:
                raise ValueError(f"preview-sources.json hash does not match {name}")
            if new_bytes[index] != original_bytes[index]:
                sources[name] = hashlib.sha256(new_bytes[index]).hexdigest()
                updated_manifest = True
        if updated_manifest:
            new_bytes.append((json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
            paths = [*paths, manifest_path]
            original_bytes.append(manifest_raw)

    staged: dict[Path, Path] = {}
    backups: dict[Path, Path] = {}
    preserve_backups = False
    try:
        for path, content in zip(paths, new_bytes, strict=True):
            staged[path] = _stage(board, content)
        for path, content in zip(paths, original_bytes, strict=True):
            backups[path] = _stage(board, content)
        try:
            for path in paths:
                os.replace(staged[path], path)
                staged.pop(path)
        except BaseException as exc:
            rollback_errors = []
            for path in reversed(paths):
                try:
                    if path.read_bytes() == new_bytes[paths.index(path)]:
                        os.replace(backups[path], path)
                        backups.pop(path)
                except OSError as rollback_error:
                    rollback_errors.append(rollback_error)
            if rollback_errors:
                preserve_backups = True
                raise RuntimeError("source update failed and rollback was incomplete") from exc
            raise
    finally:
        for path in staged.values():
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        if not preserve_backups:
            for path in backups.values():
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--board", required=True, type=Path, help="private dashboard data directory")
    parser.add_argument("--repo", required=True, help="repository name under the configured account")
    args = parser.parse_args(argv)
    try:
        changed = add_repo(args.board, args.repo)
    except (OSError, ValueError, TypeError, json.JSONDecodeError, RuntimeError) as exc:
        print(f"board_add_repo: {exc}", file=sys.stderr)
        return 1
    print("repository added" if changed else "repository already present")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
