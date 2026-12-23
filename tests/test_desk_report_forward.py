from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

from tools.desk_report_forward import forward, parse_message


ROOT = Path(__file__).resolve().parents[1]
BLOCK = """```text
task_id: task-start-D20C
REPO: MathStatisticalAnalysis
ATTEMPT: 1
REVISION: {rev}
SCOPE: forwarding
SOURCE_PROVIDER: codex
OBSERVED_AT: 2026-12-23T10:00:00Z
STATE: REPORTED
SUMMARY: completed
BLOCKER: null
NEXT_STEP: null
EVIDENCE: none
NOT_RUN: none
VERIFICATION: null
```""".format(rev="a" * 40)


def test_complete_block_and_task_start_is_not_treated_as_secret() -> None:
    fields, found = parse_message(BLOCK)
    assert found and fields is not None
    assert fields["task_id"] == "task-start-D20C"
    assert fields["source_ref"] if "source_ref" in fields else True


def test_no_block_and_multiple_blocks() -> None:
    assert parse_message("just a note") == (None, False)
    assert parse_message(BLOCK + "\n" + BLOCK) == (None, True)


def test_missing_required_fields_remain_missing_and_private_content_is_not_scrubbed() -> None:
    partial = "```text\ntask_id: task-start-demo\nSUMMARY: /Users/example fake-token=abc\n```"
    fields, found = parse_message(partial)
    assert found and fields is not None
    assert "revision" not in fields and "observed_at" not in fields
    assert "/Users/example" in fields["summary"]


def test_forward_uses_whole_message_sha256_and_reports_duplicate(monkeypatch) -> None:
    seen = []

    class Result:
        returncode = 0
        stdout = '{"result":"duplicate"}'

    def run(*args, **kwargs):
        seen.append(json.loads(kwargs["input"]))
        return Result()

    monkeypatch.setattr(subprocess, "run", run)
    env = {"DESK_SLOT": "codex", "DESK_REPO_OWNER": "owner", "DESK_EXPORT_DIR": "/tmp/codex-exports"}
    assert forward(BLOCK, env) == (0, None)
    assert forward(BLOCK, env) == (0, None)
    assert seen[0]["fields"]["source_ref"] == "sha256:" + hashlib.sha256(BLOCK.encode()).hexdigest()
    assert seen[0] == seen[1]


def test_timeout_rejected_and_private_data_left_for_entry_validation(monkeypatch) -> None:
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("entry", kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", timeout)
    env = {"DESK_SLOT": "codex", "DESK_REPO_OWNER": "owner", "DESK_EXPORT_DIR": "/tmp/codex-exports"}
    assert forward(BLOCK, env) == (2, "desk entry timed out")


def test_hook_suppresses_transcript_access_and_always_exits_zero(tmp_path: Path) -> None:
    script = ROOT / "tools" / "desk_report_forward.py"
    event = {"last_assistant_message": BLOCK, "transcript_path": str(tmp_path / "never-open"), "stop_hook_active": True, "background_tasks": []}
    result = subprocess.run([sys.executable, str(script), "--hook"], input=json.dumps(event), text=True, capture_output=True, check=False)
    assert result.returncode == 0 and result.stdout == ""
    assert not (tmp_path / "never-open").exists()


def test_hook_skips_background_tasks() -> None:
    script = ROOT / "tools" / "desk_report_forward.py"
    event = {"last_assistant_message": BLOCK, "background_tasks": [{"id": "running"}]}
    result = subprocess.run([sys.executable, str(script), "--hook"], input=json.dumps(event), text=True, capture_output=True, check=False)
    assert result.returncode == 0 and result.stdout == "" and result.stderr == ""


def test_bad_hook_json_is_silent_and_zero() -> None:
    script = ROOT / "tools" / "desk_report_forward.py"
    result = subprocess.run([sys.executable, str(script), "--hook"], input="{", text=True, capture_output=True, check=False)
    assert result.returncode == 0 and result.stdout == "" and result.stderr
