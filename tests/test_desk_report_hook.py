from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tools import desk_report_hook as hook
from datetime import UTC, datetime


def standard(provider: str, summary: str) -> str:
    return f"""```text
task_id: d23e-test
REPO: ExampleRepo
ATTEMPT: 1
REVISION: {'a' * 40}
SCOPE: forwarding
SOURCE_PROVIDER: {provider}
OBSERVED_AT: {datetime.now(UTC).replace(microsecond=0).isoformat()}
STATE: REPORTED
SUMMARY: {summary}
BLOCKER: null
NEXT_STEP: null
EVIDENCE: none
NOT_RUN: none
VERIFICATION: null
```"""


def test_codex_public_text_is_sanitized_after_private_check(tmp_path: Path) -> None:
    message = standard("codex", summary="Added tests/unit coverage, PR <https://github.com/owner/repo/pull/12> `ok`")
    export_dir = tmp_path / "codex-exports"
    export_dir.mkdir(mode=0o700)
    env = {"DESK_SLOT": "codex", "DESK_REPO_OWNER": "owner", "DESK_EXPORT_DIR": str(export_dir)}
    from tools.desk_report_forward import forward

    assert forward(message, env) == (0, None)
    [row] = [json.loads(path.read_text()) for path in export_dir.glob("*.json")]
    assert row["summary"] == "Added tests∕unit coverage, PR 'https:∕∕github⋅com∕owner∕repo∕pull∕12' 'ok'"


@pytest.mark.parametrize("bad", ["Added /Users/private", "email me person@example.com", "fake token=not-a-secret-value"])
def test_codex_private_text_is_rejected_before_sanitizing(tmp_path: Path, bad: str) -> None:
    from tools.desk_report_forward import forward

    env = {"DESK_SLOT": "codex", "DESK_REPO_OWNER": "owner", "DESK_EXPORT_DIR": str(tmp_path)}
    assert forward(standard("codex", summary=bad), env)[0] == 2
    assert not list(tmp_path.glob("*.json"))


@pytest.mark.parametrize("slot", ["codex", "claude1", "claude2", "gemini"])
@pytest.mark.parametrize("bad", ["/Users/private/path", "person@example.com", "token=not-a-secret-value"])
def test_private_report_remains_rejected_in_every_slot(tmp_path: Path, slot: str, bad: str) -> None:
    from tools.desk_report_forward import forward

    env = {"DESK_SLOT": slot, "DESK_REPO_OWNER": "owner", "DESK_EXPORT_DIR": str(tmp_path)}
    assert forward(standard({"claude1": "claude", "claude2": "claude"}.get(slot, slot), bad), env)[0] == 2
    assert not list(tmp_path.glob("*.json"))


def test_claude_install_is_previewed_idempotent_and_exactly_reversible(tmp_path: Path) -> None:
    config = tmp_path / "settings.json"
    original = b'{\n  "other": 1,\n  "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "keep"}]}]}\n}\n'
    config.write_bytes(original)
    assert "would update" in hook.install("claude", config, tmp_path / "board", "claude1", "owner", False)
    assert config.read_bytes() == original
    hook.install("claude", config, tmp_path / "board", "claude1", "owner", True)
    installed = config.read_bytes()
    assert b'"keep"' in installed
    assert hook.install("claude", config, tmp_path / "board", "claude1", "owner", True) == "already installed; no changes"
    assert config.read_bytes() == installed
    hook.uninstall("claude", config, True)
    assert config.read_bytes() == original


def test_codex_existing_notify_is_chained_and_restored_exactly(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    original = b'# keep order\nmodel = "gpt-x"\nnotify = ["/bin/echo", "ok"]\n'
    config.write_bytes(original)
    hook.install("codex", config, tmp_path / "board", "codex", "owner", True)
    installed = tomllib_load(config.read_text())
    argv = installed["notify"]
    assert "/bin/echo" in argv[-1]
    assert hook.install("codex", config, tmp_path / "board", "codex", "owner", True) == "already installed; no changes"
    hook.uninstall("codex", config, True)
    assert config.read_bytes() == original


def test_codex_multiline_notify_is_preserved_as_one_command(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    original = b'model = "gpt-x"\nnotify = [\n  "/bin/echo",\n  "ok",\n]\n'
    config.write_bytes(original)
    hook.install("codex", config, tmp_path / "board", "codex", "owner", True)
    assert "/bin/echo" in tomllib_load(config.read_text())["notify"][-1]
    hook.uninstall("codex", config, True)
    assert config.read_bytes() == original


def test_uninstall_removes_only_our_hook_after_unrelated_setting_changes(tmp_path: Path) -> None:
    config = tmp_path / "settings.json"
    config.write_text('{"other": 1}\n')
    hook.install("claude", config, tmp_path / "board", "claude1", "owner", True)
    changed = json.loads(config.read_text())
    changed["user_added_later"] = True
    config.write_text(json.dumps(changed))
    hook.uninstall("claude", config, True)
    restored = json.loads(config.read_text())
    assert restored["other"] == 1 and restored["user_added_later"] is True
    assert not restored.get("hooks")


def tomllib_load(value: str) -> dict:
    import tomllib

    return tomllib.loads(value)


def test_invalid_settings_are_not_written(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text("notify = [\n")
    before = config.read_bytes()
    with pytest.raises(Exception):
        hook.install("codex", config, tmp_path / "board", "codex", "owner", True)
    assert config.read_bytes() == before


def test_interrupted_atomic_replace_keeps_original_config(tmp_path: Path, monkeypatch) -> None:
    config = tmp_path / "settings.json"
    original = b'{"other":true}\n'
    config.write_bytes(original)
    monkeypatch.setattr(hook.os, "replace", lambda *args: (_ for _ in ()).throw(OSError("injected interruption")))
    with pytest.raises(OSError):
        hook.install("claude", config, tmp_path / "board", "claude1", "owner", True)
    assert config.read_bytes() == original


def test_error_log_is_bounded_private_and_contains_no_report_text(tmp_path: Path) -> None:
    for _ in range(1000):
        hook._log(tmp_path, "codex", "SUMMARY")
    path = tmp_path / "report-errors.log"
    assert path.stat().st_size <= hook.MAX_LOG
    assert path.stat().st_mode & 0o777 == 0o600
    assert b"secret" not in path.read_bytes()


def test_claude_runtime_event_exports_once_and_ignores_missing_block(tmp_path: Path) -> None:
    board = tmp_path / "board"
    script = Path(hook.__file__)
    cmd = [sys.executable, str(script), "run", "claude", "--slot", "claude1", "--owner", "owner", "--board", str(board)]
    message = standard("claude", "Claude runtime hook passed.")
    event = json.dumps({"last_assistant_message": message})
    for _ in range(2):
        result = subprocess.run(cmd, input=event, text=True, capture_output=True, check=False)
        assert result.returncode == 0 and result.stderr == ""
    assert len(list((board / "claude1-exports").glob("*.json"))) == 1
    result = subprocess.run(cmd, input=json.dumps({"last_assistant_message": "ordinary chat"}), text=True, capture_output=True, check=False)
    assert result.returncode == 0 and result.stderr == ""
    assert len(list((board / "claude1-exports").glob("*.json"))) == 1


def test_codex_runtime_calls_existing_notify_before_forward(tmp_path: Path, monkeypatch) -> None:
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(argv)
        class Result:
            returncode = 0
            stderr = ""
        return Result()

    monkeypatch.setattr(hook.subprocess, "run", fake_run)
    message = standard("codex", "Codex report.")
    event_arg = json.dumps({"type": "agent-turn-complete", "last-assistant-message": message})
    assert hook.run("codex", "codex", "owner", tmp_path, event_arg, ["/bin/echo", "existing"]) == 0
    assert calls[0] == ["/bin/echo", "existing", event_arg]
    assert str(Path(hook.__file__).with_name("desk_report_forward.py")) in calls[1]


def test_runtime_failure_logs_only_time_slot_and_field(tmp_path: Path) -> None:
    board = tmp_path / "board"
    script = Path(hook.__file__)
    cmd = [sys.executable, str(script), "run", "claude", "--slot", "claude1", "--owner", "owner", "--board", str(board)]
    event = json.dumps({"last_assistant_message": standard("claude", "private /Users/example/secret.txt")})
    result = subprocess.run(cmd, input=event, text=True, capture_output=True, check=False)
    assert result.returncode == 0 and result.stderr == ""
    log = (board / "report-errors.log").read_text()
    assert "slot=claude1 field=SUMMARY" in log
    assert "/Users" not in log and "secret.txt" not in log
    assert (board / "report-errors.log").stat().st_mode & 0o777 == 0o600


def codex_config(tmp_path: Path) -> Path:
    config = tmp_path / "config.toml"
    config.write_text('model = "gpt-x"\nnotify = ["/bin/echo", "ok"]\n\n[tool]\nnotify = ["not", "ours"]\n')
    hook.install("codex", config, tmp_path / "board", "codex", "owner", True)
    return config


def test_codex_uninstall_after_other_setting_changes_restores_only_notify(tmp_path: Path) -> None:
    config = codex_config(tmp_path)
    changed = config.read_text().replace('"gpt-x"', '"gpt-y"') + 'later = 1\n'
    live = tomllib_load(changed)["notify"]
    # The Codex app may rewrite the array over several lines.
    line = next(row for row in changed.splitlines() if row.startswith("notify"))
    config.write_text(changed.replace(line, "notify = [\n" + "".join(f"  {json.dumps(x)},\n" for x in live) + "]", 1))
    hook.uninstall("codex", config, True)
    assert config.read_text() == 'model = "gpt-y"\nnotify = ["/bin/echo", "ok"]\n\n[tool]\nnotify = ["not", "ours"]\nlater = 1\n'
    assert not hook._state(config).exists()


def test_codex_uninstall_leaves_a_replaced_or_wrapped_notify_alone(tmp_path: Path) -> None:
    config = codex_config(tmp_path)
    ours = tomllib_load(config.read_text())["notify"]
    config.write_text("notify = " + json.dumps(["/bin/other", "--previous-notify", json.dumps(ours)]) + "\n")
    before = config.read_bytes()
    with pytest.raises(ValueError, match="wraps"):
        hook.uninstall("codex", config, True)
    assert hook.install("codex", config, tmp_path / "board", "codex", "owner", True) == "already installed; no changes"
    assert config.read_bytes() == before
    config.write_text('notify = ["/bin/other"]\n')
    assert "already gone" in hook.uninstall("codex", config, True)
    assert config.read_text() == 'notify = ["/bin/other"]\n'


def test_settings_changed_during_installation_are_not_overwritten(tmp_path: Path, monkeypatch) -> None:
    config = tmp_path / "settings.json"
    config.write_text("{}\n")
    backup = hook._backup

    def change(path, before):
        path.write_text('{"new": 1}\n')
        return backup(path, before)

    monkeypatch.setattr(hook, "_backup", change)
    with pytest.raises(ValueError, match="changed during"):
        hook.install("claude", config, tmp_path / "board", "claude1", "owner", True)
    assert config.read_text() == '{"new": 1}\n'


def launcher_board(tmp_path: Path) -> Path:
    board = tmp_path / "board"
    board.mkdir(mode=0o700)
    source = Path(hook.__file__).with_name("desk_report_launcher.py")
    (board / "desk_report_hook.py").write_bytes(source.read_bytes())
    return board


def test_settings_use_the_board_copy_which_follows_the_current_version(tmp_path: Path) -> None:
    board = launcher_board(tmp_path)
    config = tmp_path / "settings.json"
    hook.install("claude", config, board, "claude1", "owner", True)
    command = json.loads(config.read_text())["hooks"]["Stop"][0]["hooks"][0]["command"]
    assert str(board / "desk_report_hook.py") in command and str(Path(hook.__file__)) not in command
    releases = tmp_path / "releases"
    releases.mkdir()
    event = json.dumps({"last_assistant_message": standard("claude", "Report through the board copy.")})
    for commit in ("a" * 40, "b" * 40):
        for old in releases.iterdir():
            old.unlink()
        (releases / f"board-{commit[:12]}").symlink_to(Path(hook.__file__).resolve().parents[1])
        (board / "board-install.json").write_text(json.dumps({"releases": str(releases), "current": commit}))
        for file in (board / "claude1-exports").glob("*.json"):
            file.unlink()
        result = subprocess.run(command, shell=True, input=event, text=True, capture_output=True, check=False)
        assert (result.returncode, result.stderr) == (0, "")
        assert len(list((board / "claude1-exports").glob("*.json"))) == 1


def test_existing_codex_notify_still_runs_when_the_board_is_missing(tmp_path: Path) -> None:
    board = launcher_board(tmp_path)
    seen = tmp_path / "seen"
    previous = json.dumps(["/bin/sh", "-c", f'printf %s "$1" > {seen}', "x"])
    event = '{"type": "agent-turn-complete"}'
    result = subprocess.run([sys.executable, str(board / "desk_report_hook.py"), "run", "codex", "--slot", "codex", "--owner",
                             "owner", "--board", str(board), "--previous-notify", previous, event],
                            text=True, capture_output=True, check=False)
    assert (result.returncode, result.stderr, seen.read_text()) == (0, "", event)
