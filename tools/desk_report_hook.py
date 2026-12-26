"""Install safe Fable report hooks in an explicitly selected local config."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import tomllib
from datetime import datetime, timezone
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

TOOL = Path(__file__).resolve()
MARKER = "desk_report_hook.py run"
MAX_LOG = 32 * 1024
MAX_EVENT = 1_000_000


def _tool(board: Path) -> Path:
    """Prefer the copy in the board folder: version folders are removed by later updates."""
    launcher = board / TOOL.name
    return launcher if launcher.is_file() else TOOL


def _state(config: Path) -> Path:
    return config.with_name(config.name + ".desk-report-hook.json")


def _atomic(path: Path, data: bytes, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        try:
            os.unlink(name)
        except FileNotFoundError:
            pass


def _backup(config: Path, before: bytes | None) -> Path:
    backup = config.with_name(config.name + ".desk-report-hook.bak")
    _atomic(backup, b"D23E-ABSENT\n" if before is None else before, 0o600)
    return backup


def _claude_update(before: bytes, slot: str, owner: str, board: Path) -> bytes:
    obj = json.loads(before.decode("utf-8"))
    if not isinstance(obj, dict):
        raise ValueError("Claude settings root must be an object")
    hooks = obj.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError("Claude hooks must be an object")
    stops = hooks.setdefault("Stop", [])
    if not isinstance(stops, list):
        raise ValueError("Claude Stop hooks must be an array")
    if any(MARKER in str(h.get("command", "")) for group in stops if isinstance(group, dict) for h in group.get("hooks", []) if isinstance(h, dict)):
        return before
    command = [sys.executable, str(_tool(board)), "run", "claude", "--slot", slot, "--owner", owner, "--board", str(board)]
    stops.append({"hooks": [{"type": "command", "command": shlex.join(command), "timeout": 30}]})
    return (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode()


def _is_hook(value: object) -> bool:
    return isinstance(value, str) and Path(value).name == TOOL.name


def _set_notify(text: str, value: list[str] | None) -> str:
    """Replace only the top-level notify array; every other line stays as it was."""
    expected = {k: v for k, v in tomllib.loads(text).items() if k != "notify"}
    line = None if value is None else "notify = " + json.dumps(value, ensure_ascii=False)
    output: list[str] = []
    found = in_table = inside = quoted = escaped = False
    depth = 0
    for row in text.splitlines(keepends=True):
        if not inside:
            in_table = in_table or bool(re.match(r"\s*\[", row))
            if found or in_table or not re.match(r"\s*notify\s*=", row):
                output.append(row)
                continue
            found = inside = True
            if line is not None:
                output.append(line + ("\n" if row.endswith("\n") else ""))
        for char in row:
            if escaped:
                escaped = False
            elif quoted and char == "\\":
                escaped = True
            elif char == '"':
                quoted = not quoted
            elif not quoted and char == "[":
                depth += 1
            elif not quoted and char == "]":
                depth -= 1
        inside = depth > 0 or quoted
    if not found and line is not None:
        output.insert(0, line + "\n")
    result = "".join(output)
    if tomllib.loads(result) != (expected if value is None else {**expected, "notify": value}):
        raise ValueError("notify could not be changed on its own; refusing to change config")
    return result


def _codex_update(before: bytes, slot: str, owner: str, board: Path) -> bytes:
    text = before.decode("utf-8")
    existing = tomllib.loads(text).get("notify")
    if existing is not None and (not isinstance(existing, list) or not existing or any(not isinstance(x, str) for x in existing)):
        raise ValueError("Codex notify must be a non-empty string array")
    if existing and TOOL.name in " ".join(existing):
        return before
    previous = json.dumps(existing or [], separators=(",", ":"))
    command = [sys.executable, str(_tool(board)), "run", "codex", "--slot", slot, "--owner", owner, "--board", str(board), "--previous-notify", previous]
    return _set_notify(text, command).encode()


def install(provider: str, config: Path, board: Path, slot: str, owner: str, apply: bool) -> str:
    if not config.is_absolute() or not board.is_absolute():
        raise ValueError("config and board paths must be absolute")
    if slot not in ({"codex"} if provider == "codex" else {"claude1", "claude2"}):
        raise ValueError("slot does not match provider")
    if not re.fullmatch(r"[A-Za-z0-9-]{1,39}", owner):
        raise ValueError("Repo owner is required and must be public-safe")
    old = config.read_bytes() if config.exists() else (b"" if provider == "claude" else b"")
    mode = config.stat().st_mode & 0o777 if config.exists() else 0o600
    new = _claude_update(old or b"{}", slot, owner, board) if provider == "claude" else _codex_update(old, slot, owner, board)
    if new == old:
        return "already installed; no changes"
    if not apply:
        return f"would update {config} and create a backup"
    backup = _backup(config, old if config.exists() else None)
    if (config.read_bytes() if config.exists() else b"") != old:
        raise ValueError("config changed during installation; nothing was written, run it again")
    _atomic(config, new, mode)
    state = {
        "provider": provider,
        "slot": slot,
        "owner": owner,
        "board": str(board),
        "backup": str(backup),
        "installed_sha256": hashlib.sha256(new).hexdigest(),
        "was_absent": backup.read_bytes() == b"D23E-ABSENT\n",
    }
    try:
        _atomic(_state(config), json.dumps(state).encode(), 0o600)
    except OSError:
        if state["was_absent"]:
            config.unlink(missing_ok=True)
        else:
            _atomic(config, old, mode)
        raise
    return f"installed with backup {backup}"


def uninstall(provider: str, config: Path, apply: bool) -> str:
    state_path = _state(config)
    if not state_path.exists():
        return "not installed; no changes"
    state = json.loads(state_path.read_text())
    if state.get("provider") != provider:
        raise ValueError("installed provider does not match")
    current = config.read_bytes()
    backup = Path(state["backup"])
    original = backup.read_bytes()
    exact = hashlib.sha256(current).hexdigest() == state.get("installed_sha256")
    if not apply:
        return f"would restore backup {backup}" if exact else f"would remove only the installed hook from {config}"
    if state.get("was_absent") and exact:
        config.unlink()
    elif exact:
        _atomic(config, original, config.stat().st_mode & 0o777)
    else:
        mode = config.stat().st_mode & 0o777
        if provider == "claude":
            obj = json.loads(current.decode("utf-8"))
            hooks = obj.get("hooks", {})
            stops = hooks.get("Stop", []) if isinstance(hooks, dict) else []
            cleaned = []
            for group in stops if isinstance(stops, list) else []:
                if not isinstance(group, dict):
                    cleaned.append(group)
                    continue
                kept = [item for item in group.get("hooks", []) if not isinstance(item, dict) or MARKER not in str(item.get("command", ""))]
                if kept:
                    copy = dict(group)
                    copy["hooks"] = kept
                    cleaned.append(copy)
            if isinstance(hooks, dict):
                if cleaned:
                    hooks["Stop"] = cleaned
                else:
                    hooks.pop("Stop", None)
                if not hooks:
                    obj.pop("hooks", None)
            _atomic(config, (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode(), mode)
        else:
            text = current.decode("utf-8")
            live = tomllib.loads(text).get("notify") or []
            if not any(_is_hook(item) for item in live):
                if TOOL.name in json.dumps(live):
                    raise ValueError("another notify command wraps the hook; refusing to change config")
                state_path.unlink()
                return "hook was already gone; config unchanged"
            previous = json.loads(live[live.index("--previous-notify") + 1]) if "--previous-notify" in live else []
            _atomic(config, _set_notify(text, previous or None).encode(), mode)
    state_path.unlink()
    return f"restored {backup}"


def _log(board: Path, slot: str, field: str) -> None:
    board.mkdir(parents=True, exist_ok=True)
    path = board / "report-errors.log"
    existing = path.read_bytes()[-MAX_LOG:] if path.exists() else b""
    line = f"{datetime.now(timezone.utc).isoformat()} slot={slot} field={field}\n".encode()
    _atomic(path, (existing + line)[-MAX_LOG:], 0o600)
    os.chmod(path, 0o600)


def _safe_log(board: Path, slot: str, field: str) -> None:
    try:
        _log(board, slot, field)
    except OSError:
        pass


def run(provider: str, slot: str, owner: str, board: Path, event_arg: str | None, previous: list[str]) -> int:
    try:
        if provider == "codex" and previous:
            try:
                subprocess.run(previous + [event_arg or "{}"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            except Exception:
                pass
        if provider == "codex":
            event = json.loads(event_arg or "{}")
            message = event.get("last-assistant-message") if isinstance(event, dict) and event.get("type") == "agent-turn-complete" else None
        else:
            event = json.loads(sys.stdin.read(MAX_EVENT))
            message = event.get("last_assistant_message") if isinstance(event, dict) else None
        if not isinstance(message, str):
            return 0
        from tools.desk_report_forward import parse_message

        _, found = parse_message(message)
        if not found:
            return 0
        export_dir = board / f"{slot}-exports"
        export_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(export_dir, 0o700)
        env = dict(os.environ, DESK_SLOT=slot, DESK_REPO_OWNER=owner, DESK_EXPORT_DIR=str(export_dir))
        message_path = _message_file(message)
        try:
            proc = subprocess.run([sys.executable, str(TOOL.with_name("desk_report_forward.py")), "--message-file", message_path], capture_output=True, text=True, env=env, check=False)
        finally:
            Path(message_path).unlink(missing_ok=True)
        if proc.returncode:
            field = (proc.stderr.split(":", 1)[0] or "UNKNOWN").replace("\n", "")
            _safe_log(board, slot, field)
    except Exception:
        _safe_log(board, slot, "HOOK")
    return 0


def _message_file(message: str) -> str:
    fd, path = tempfile.mkstemp(prefix="desk-report-")
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(message)
    return path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("status", "install", "uninstall", "run"))
    parser.add_argument("provider", choices=("claude", "codex"))
    parser.add_argument("--config", type=Path)
    parser.add_argument("--board", type=Path)
    parser.add_argument("--slot")
    parser.add_argument("--owner")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--previous-notify", default="[]")
    parser.add_argument("--event")
    parser.add_argument("event_arg", nargs="?")
    args = parser.parse_args()
    if args.action == "run":
        return run(args.provider, args.slot, args.owner, args.board, args.event or args.event_arg, json.loads(args.previous_notify))
    if args.config is None:
        parser.error("--config is required")
    if not args.config.is_absolute():
        parser.error("--config must be absolute")
    if args.action == "status":
        if args.board is None or args.slot is None or args.owner is None:
            parser.error("status requires --board, --slot, and --owner")
        valid_slot = args.slot == "codex" if args.provider == "codex" else args.slot in {"claude1", "claude2"}
        if not args.board.is_absolute() or not valid_slot or not re.fullmatch(r"[A-Za-z0-9-]{1,39}", args.owner):
            parser.error("status requires an absolute board and a matching slot")
        state_path = _state(args.config)
        if not state_path.exists() or not args.config.exists():
            print("not installed")
        else:
            state = json.loads(state_path.read_text())
            matches = state.get("provider") == args.provider and state.get("slot") == args.slot and state.get("owner") == args.owner and state.get("board") == str(args.board)
            contains = str(_tool(args.board)) in args.config.read_text(encoding="utf-8")
            print("installed" if matches and contains else "changed or mismatched")
        return 0
    if args.action == "install":
        if args.board is None or args.slot is None or args.owner is None:
            parser.error("install requires --board, --slot, and --owner")
        print(install(args.provider, args.config, args.board, args.slot, args.owner, args.apply))
    else:
        if args.board is None or args.slot is None or args.owner is None:
            parser.error("uninstall requires --board, --slot, and --owner")
        valid_slot = args.slot == "codex" if args.provider == "codex" else args.slot in {"claude1", "claude2"}
        if not args.board.is_absolute() or not valid_slot or not re.fullmatch(r"[A-Za-z0-9-]{1,39}", args.owner):
            parser.error("uninstall requires an absolute board and a matching slot")
        print(uninstall(args.provider, args.config, args.apply))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
