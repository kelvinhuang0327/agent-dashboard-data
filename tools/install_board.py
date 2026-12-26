"""Install and update a private, read-only board App in one fixed folder.

Every version runs from its own detached checkout. A new version is checked on a
copy of the private data, so a failed update leaves the App and the data as they were.
This file only uses the standard library: the board keeps its own copy of it.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import plistlib
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

APP = "任務看板.app"
PREVIOUS_APP = "任務看板（前一版）.app"
COMMAND = "更新看板.command"
TOOL = "install_board.py"
# Settings start the report hook from the board folder, because version folders come and go.
HOOK = "desk_report_hook.py"
LAUNCHER = "desk_report_launcher.py"
STATE = "board-install.json"
LOCK = ".update.lock"
BACKUPS = "backups"
MANIFEST = "preview-sources.json"
PR_SOURCES, PR_ROWS = "pr-sources.json", "pr-rows.json"
EXPORTS = ("codex-exports", "claude1-exports", "claude2-exports", "gemini-exports")
# Optional inputs the board reads when present. Pinned sources are never replaced.
ADDABLE = ("history-corrections.json", PR_ROWS, PR_SOURCES, "run-guards.json")
MAX_BYTES = 20_000_000
LAUNCH_SECONDS = 30.0
BACKEND = ("import sys; sys.path.insert(0,sys.argv[1]); "
           "from tools.desk_session import run; run('','',False)")


class BoardError(Exception):
    """A readable reason. The installed App and data are unchanged."""


def _env(home: Path | None = None) -> dict[str, str]:
    keep = ("HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "SSH_AUTH_SOCK")
    env = {key: os.environ[key] for key in keep if key in os.environ}
    env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
    if home is not None:
        env["AGENT_DASHBOARD_PREVIEW_HOME"] = str(home)
    return env


def _run(command: list[str], step: str, *, env: dict[str, str] | None = None, cwd: Path | None = None,
         text: str | None = None, timeout: float = 600) -> str:
    try:
        result = subprocess.run(command, env=env or _env(), cwd=cwd, input=text, text=True,
                                capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BoardError(f"{step}失敗：{type(exc).__name__}") from None
    if result.returncode:
        lines = (result.stderr or result.stdout).strip().splitlines()
        reason = next((line for line in lines if " error: " in line), lines[-1] if lines else "")
        raise BoardError(f"{step}失敗：{reason.strip()[-300:] or result.returncode}")
    return result.stdout


def _git(folder: Path, *args: str, step: str = "Git ") -> str:
    return _run(["git", "-c", "core.fsmonitor=false", "-C", str(folder), *args], step).strip()


def _private(file: Path) -> bytes:
    """Read one private regular file without following links."""
    try:
        descriptor = os.open(file, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        raise BoardError(f"{file.name}：檔案不存在、是符號連結或無法讀取") from None
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_size > MAX_BYTES:
            raise BoardError(f"{file.name}：不是可接受的私人檔案")
        if info.st_mode & 0o077:
            raise BoardError(f"{file.name}：權限過寬，須為 0600")
        raw = stream.read()
    if file.suffix == ".json":
        try:
            json.loads(raw)
        except ValueError:
            raise BoardError(f"{file.name}：JSON 格式錯誤") from None
    return raw


def _write(target: Path, raw: bytes, mode: int = 0o600) -> None:
    descriptor, name = tempfile.mkstemp(prefix=".write-", dir=target.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(name, mode)
        os.replace(name, target)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


def _data_files(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir()
                  if p.suffix in (".json", ".md") and p.name != STATE and not p.name.startswith("."))


def _copy_data(source: Path, destination: Path) -> None:
    """Copy data only: never Apps, senders, locks or derived snapshots."""
    destination.mkdir(mode=0o700)
    for file in _data_files(source):
        _write(destination / file.name, _private(file))
    for name in EXPORTS:
        (destination / name).mkdir(mode=0o700)


def _check_copy(board: Path, destination: Path) -> None:
    _copy_data(board, destination)
    for name in EXPORTS:
        for file in sorted((board / name).glob("*.json")):
            if file.is_file() and not file.is_symlink():
                shutil.copy2(file, destination / name / file.name)


def _backend(python: str, release: Path, home: Path, op: str) -> str:
    return _run([python, "-IB", "-c", BACKEND, str(release)], "讀取看板", env=_env(home),
                text=json.dumps({"op": op}), timeout=180)


def read_board(python: str, release: Path, home: Path) -> dict[str, Any]:
    """Run the same read as the App and require real rows."""
    if not _backend(python, release, home, "template").startswith("<!doctype html>"):
        raise BoardError("看板頁面無法產生")
    try:
        packet = json.loads(_backend(python, release, home, "read"))
    except ValueError:
        raise BoardError("看板回應格式錯誤") from None
    if packet.get("error"):
        raise BoardError(f"看板拒絕讀取：{packet['error']}")
    feed = (packet.get("private") or {}).get("handoffs") or {}
    rows = feed.get("rows") or []
    if not rows:
        raise BoardError("看板沒有讀到任何任務")
    return {"rows": len(rows), "repos": len({row["repo"] for row in rows}),
            "states": dict(sorted(Counter(row["state"] for row in rows).items())),
            "warnings": [str(value) for value in feed.get("warnings", [])]}


def _release(repo: Path, releases: Path, commit: str) -> tuple[Path, bool]:
    path = releases / f"board-{commit[:12]}"
    if path.exists() or path.is_symlink():
        if path.is_symlink() or not _clean_release(path, commit):
            raise BoardError(f"{path.name} 已存在，但版本不符或有未提交變更")
        return path, False
    _git(repo, "worktree", "add", "--quiet", "--detach", str(path), commit, step="建立版本")
    return path, True


def _clean_release(path: Path, commit: str) -> bool:
    try:
        return (_git(path, "rev-parse", "HEAD") == commit
                and Path(_git(path, "rev-parse", "--show-toplevel")).resolve() == path.resolve()
                and not _git(path, "status", "--porcelain"))
    except BoardError:
        return False


def _remove_release(repo: Path, releases: Path, commit: str) -> bool:
    """Remove one checkout that this tool created, only while it is unchanged."""
    path = releases / f"board-{commit[:12]}"
    if not path.is_dir() or path.is_symlink() or not _clean_release(path, commit):
        return False
    _git(repo, "worktree", "remove", str(path), step="移除舊版本")
    return True


def _sign(app: Path) -> None:
    _run(["/usr/bin/codesign", "--force", "--sign", "-", str(app)], "簽署 App ")
    _run(["/usr/bin/codesign", "--verify", "--strict", str(app)], "驗證 App 簽章")


def _build(python: str, release: Path, work: Path, home: Path) -> Path:
    app = work / "candidate.app"
    helper = work / "helper"
    helper.mkdir(mode=0o700)
    # The build also compiles the sender into the private home; keep it out of the board.
    _run([python, "-B", str(release / "tools" / "build_desk.py"), str(app), "--preview-home", str(home)],
         "建置 App ", env=_env(helper), cwd=release)
    if not (app / "Contents" / "Info.plist").is_file():
        raise BoardError("建置 App 沒有產生完整的程式")
    return app


def _wait_for_read(home: Path, seconds: float = 20.0) -> None:
    """Let a read that the closed App already started finish before the copy is removed."""
    with (home / "desk.lock").open("a") as lock:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError:
                time.sleep(0.2)


def check_launch(app: Path, home: Path, seconds: float = LAUNCH_SECONDS) -> float:
    """Open the App on the copy. Success means that the App itself finished a read.

    A failed App stays alive behind an alert, so a living process proves nothing.
    """
    info = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
    evidence = home / "shared" / "snapshot.json"
    evidence.unlink(missing_ok=True)
    started = time.monotonic()
    process = subprocess.Popen([str(app / "Contents" / "MacOS" / info["CFBundleExecutable"])], env=_env(),
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        while time.monotonic() - started < seconds:
            if process.poll() is not None:
                raise BoardError("新版 App 啟動後就結束了")
            if evidence.is_file():
                return time.monotonic() - started
            time.sleep(0.2)
        raise BoardError(f"新版 App 在 {seconds:.0f} 秒內沒有讀到資料")
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        _wait_for_read(home)


def _point_to(app: Path, board: Path) -> None:
    file = app / "Contents" / "Info.plist"
    info = plistlib.loads(file.read_bytes())
    info.update(DeskPreviewHome=str(board), CFBundleName="任務看板",
                CFBundleIdentifier="local.agentdashboard.Board")
    file.write_bytes(plistlib.dumps(info))
    _sign(app)


def _refresh_prs(python: str, release: Path, home: Path) -> str | None:
    """Refresh PR rows in the copy. On any failure keep the old rows and return the reason."""
    if not (home / PR_SOURCES).exists():
        return None
    target = home / PR_ROWS
    before = target.read_bytes() if target.exists() else None
    try:
        _run([python, "-B", "-m", "tools.desk_pr_rows", "--private-dir", str(home)], "更新 PR 列", cwd=release)
        _private(target)
        return None
    except BoardError as exc:
        if before is None:
            target.unlink(missing_ok=True)
        else:
            _write(target, before)
        return str(exc)


def _command(python: str, board: Path) -> bytes:
    tool = shlex.join([python, "-IB", str(board / TOOL), "update", "--board", str(board)])
    return ("#!/bin/zsh\n" + tool + "\nresult=$?\necho\n"
            "[[ -t 0 ]] && read -k1 '?按任意鍵關閉這個視窗。'\nexit $result\n").encode()


def _state(board: Path) -> dict[str, Any]:
    state = json.loads(_private(board / STATE))
    needed = ("repo", "releases", "ref", "python", "current")
    if (not isinstance(state, dict) or state.get("format") != 1
            or any(not isinstance(state.get(key), str) or not state[key] for key in needed)
            or not isinstance(state.get("created"), list)):
        raise BoardError(f"{STATE}：安裝紀錄格式不符")
    return state


def _dump(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()


def _folder(path: Path, label: str) -> Path:
    path = path.expanduser().absolute()
    if not path.is_dir() or path.is_symlink():
        raise BoardError(f"{label}不存在或是符號連結")
    return path.resolve()


@contextlib.contextmanager
def _work(parent: Path) -> Iterator[Path]:
    work = Path(tempfile.mkdtemp(prefix=".board-work-", dir=parent))
    try:
        yield work
    finally:
        shutil.rmtree(work, ignore_errors=True)


@contextlib.contextmanager
def _locked(board: Path) -> Iterator[None]:
    descriptor = os.open(board / LOCK, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(descriptor, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BoardError("另一個更新正在執行") from None
        yield


def _target(repo: Path, ref: str) -> str:
    _git(repo, "fetch", "--quiet", "origin", step="抓取最新版本")
    commit = _git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}", step="讀取版本")
    if not re.fullmatch(r"[0-9a-f]{40,64}", commit):
        raise BoardError("版本格式不符")
    return commit


def install(board: Path, repo: Path, releases: Path, source: Path, extras: list[Path],
            ref: str = "origin/main", python: str = sys.executable) -> dict[str, Any]:
    board = board.expanduser().absolute()
    if board.exists() or board.is_symlink():
        raise BoardError("看板資料夾已存在，請改用 update")
    parent = _folder(board.parent, "看板上層資料夾")
    board = parent / board.name
    repo, releases, source = _folder(repo, "repo"), _folder(releases, "版本資料夾"), _folder(source, "匯入來源")
    commit = _target(repo, ref)
    with _work(parent) as work:
        fresh = work / "board"
        _copy_data(source, fresh)
        for extra in extras:
            if extra.name not in ADDABLE:
                raise BoardError(f"{extra.name}：不是可加入的檔案")
            _write(fresh / extra.name, _private(extra.expanduser().absolute()))
        release, created = _release(repo, releases, commit)
        try:
            reason = _refresh_prs(python, release, fresh)
            check = work / "check"
            _check_copy(fresh, check)
            result = read_board(python, release, check)
            app = _build(python, release, work, check)
            result["launch_seconds"] = round(check_launch(app, check), 1)
            _point_to(app, board)
            os.rename(app, fresh / APP)
            _write(fresh / TOOL, Path(__file__).read_bytes())
            launcher = release / "tools" / LAUNCHER
            if launcher.is_file():
                _write(fresh / HOOK, launcher.read_bytes())
            _write(fresh / COMMAND, _command(python, board), 0o700)
            _write(fresh / STATE, _dump({
                "format": 1, "repo": str(repo), "releases": str(releases), "ref": ref, "python": python,
                "current": commit, "previous": None, "created": [commit] if created else []}))
            if board.exists() or board.is_symlink():
                raise BoardError("看板資料夾在安裝期間出現，沒有覆蓋")
            os.rename(fresh, board)
        except BaseException:
            if created:
                with contextlib.suppress(BoardError):
                    _remove_release(repo, releases, commit)
            raise
    result.update(commit=commit, changed=True, pr_failure=reason, app=str(board / APP))
    return result


def _swap(board: Path, work: Path, app: Path | None, files: dict[str, bytes]) -> None:
    """Apply a verified version. Put everything back if any step fails."""
    undo: list[tuple[Path, Path]] = []
    old = {name: (board / name).read_bytes() if (board / name).exists() else None for name in files}
    try:
        if app is not None:
            moves = [(app, board / APP)]
            if (board / APP).exists():
                moves.insert(0, (board / APP, board / PREVIOUS_APP))
                if (board / PREVIOUS_APP).exists():
                    moves.insert(0, (board / PREVIOUS_APP, work / "older.app"))
            for source, target in moves:
                os.rename(source, target)
                undo.append((target, source))
        for name, raw in files.items():
            _write(board / name, raw, 0o700 if name == COMMAND else 0o600)
    except BaseException:
        for name, previous in old.items():
            if previous is None:
                (board / name).unlink(missing_ok=True)
            elif (board / name).read_bytes() != previous:
                _write(board / name, previous, 0o700 if name == COMMAND else 0o600)
        for target, source in reversed(undo):
            os.rename(target, source)
        raise


def update(board: Path) -> dict[str, Any]:
    board = _folder(board, "看板資料夾")
    with _locked(board):
        state = _state(board)
        repo, releases = _folder(Path(state["repo"]), "repo"), _folder(Path(state["releases"]), "版本資料夾")
        python = state["python"]
        commit = _target(repo, state["ref"])
        changed = commit != state["current"] or not (board / APP).is_dir()
        release, created = _release(repo, releases, commit)
        notes: list[str] = []
        try:
            with _work(board.parent) as work:
                check = work / "check"
                _check_copy(board, check)
                reason = _refresh_prs(python, release, check)
                result = read_board(python, release, check)
                app = None
                files: dict[str, bytes] = {}
                rows = check / PR_ROWS
                if rows.exists() and (not (board / PR_ROWS).exists()
                                      or rows.read_bytes() != (board / PR_ROWS).read_bytes()):
                    files[PR_ROWS] = rows.read_bytes()
                if changed:
                    app = _build(python, release, work, check)
                    result["launch_seconds"] = round(check_launch(app, check), 1)
                    _point_to(app, board)
                    if commit != state["current"] and (board / APP).is_dir():
                        state["previous"] = state["current"]
                    state["current"] = commit
                    if created:
                        state["created"] = [*state["created"], commit]
                    for source, name in ((TOOL, TOOL), (LAUNCHER, HOOK)):
                        newer = release / "tools" / source
                        if newer.is_file():
                            files[name] = newer.read_bytes()
                    files[COMMAND] = _command(python, board)
                    files[STATE] = _dump(state)
                _swap(board, work, app, files)
        except BaseException:
            if created:
                with contextlib.suppress(BoardError):
                    _remove_release(repo, releases, commit)
            raise
        if changed:
            kept = {state["current"], state["previous"]}
            for old in [value for value in state["created"] if value not in kept]:
                try:
                    if _remove_release(repo, releases, old):
                        state["created"].remove(old)
                    else:
                        notes.append(f"舊版本 board-{old[:12]} 有變更或不存在，沒有移除")
                except BoardError as exc:
                    notes.append(str(exc))
            _write(board / STATE, _dump(state))
    result.update(commit=commit, changed=changed, pr_failure=reason, notes=notes, app=str(board / APP))
    return result


def add_private(board: Path, file: Path) -> dict[str, Any]:
    board = _folder(board, "看板資料夾")
    raw = _private(file.expanduser().absolute())
    if file.name not in ADDABLE:
        raise BoardError(f"{file.name}：只能加入 {'、'.join(ADDABLE)}")
    with _locked(board):
        state = _state(board)
        pinned = json.loads(_private(board / MANIFEST)).get("sources", {}) if (board / MANIFEST).exists() else {}
        if file.name in pinned:
            raise BoardError(f"{file.name}：已固定指紋，不可替換")
        release = Path(state["releases"]) / f"board-{state['current'][:12]}"
        with _work(board.parent) as work:
            check = work / "check"
            _check_copy(board, check)
            before = read_board(state["python"], release, check)
            _write(check / file.name, raw)
            result = read_board(state["python"], release, check)
        target = board / file.name
        backup = None
        if target.exists() and target.read_bytes() != raw:
            folder = board / BACKUPS
            folder.mkdir(mode=0o700, exist_ok=True)
            backup = folder / f"{file.name}.{datetime.now():%Y%m%d-%H%M%S-%f}"
            _write(backup, target.read_bytes())
        _write(target, raw)
    result.update(before=before, backup=str(backup) if backup else None,
                  new_warnings=[text for text in result["warnings"] if text not in before["warnings"]])
    return result


def _report(action: str, result: dict[str, Any]) -> None:
    states = "、".join(f"{name} {count}" for name, count in result["states"].items())
    if action == "add-private":
        print(f"已加入。任務列 {result['before']['rows']} → {result['rows']}")
        for text in result["new_warnings"]:
            print("注意：" + text)
        if result["backup"]:
            print("舊檔備份：" + result["backup"])
    else:
        print(("看板已安裝" if action == "install" else "看板已更新" if result["changed"] else "程式已是最新版")
              + f"，版本 {result['commit'][:12]}")
        if result.get("launch_seconds") is not None:
            print(f"新 App 啟動後 {result['launch_seconds']} 秒讀到資料")
        if result.get("pr_failure"):
            print("PR 列保留舊資料：" + result["pr_failure"])
        for text in result.get("notes", []):
            print("注意：" + text)
        print("App：" + result["app"])
        if action == "update" and result["changed"]:
            print("看板若正開著，請關閉後重新開啟。")
    print(f"目前 {result['rows']} 列、{result['repos']} 個 Repo（{states}）")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    first = actions.add_parser("install", help="create the board folder and its first App")
    first.add_argument("--board", type=Path, required=True)
    first.add_argument("--repo", type=Path, required=True)
    first.add_argument("--releases", type=Path, required=True, help="parent folder for the board-* checkouts")
    first.add_argument("--source", type=Path, required=True, help="private folder to import, read only")
    first.add_argument("--extra", type=Path, action="append", default=[], help="optional private file to import")
    first.add_argument("--ref", default="origin/main")
    again = actions.add_parser("update", help="fetch, check and switch to the newest version")
    again.add_argument("--board", type=Path, required=True)
    add = actions.add_parser("add-private", help="check and add one optional private file")
    add.add_argument("--board", type=Path, required=True)
    add.add_argument("file", type=Path)
    args = parser.parse_args(argv)
    if sys.version_info < (3, 11):
        print("需要 Python 3.11 以上。", file=sys.stderr)
        return 1
    try:
        if args.action == "install":
            result = install(args.board, args.repo, args.releases, args.source, args.extra, args.ref)
        elif args.action == "update":
            result = update(args.board)
        else:
            result = add_private(args.board, args.file)
    except (BoardError, OSError, ValueError, KeyError) as exc:
        reason = str(exc) if isinstance(exc, BoardError) else type(exc).__name__
        print(f"沒有完成，原本的看板和資料都沒有變更。\n原因：{reason}", file=sys.stderr)
        return 1
    _report(args.action, result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
