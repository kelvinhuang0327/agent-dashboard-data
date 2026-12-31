from __future__ import annotations

import hashlib
import json
import re
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tools import desk_handoffs, desk_task_projection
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


# The shared task-status record from the fable-method reporting reference, field for field.
SLOTS = {"codex": "codex", "claude1": "claude", "claude2": "claude", "gemini": "gemini"}


def standard(slot: str, **changes: str) -> str:
    values = {
        "task_id": f"d22a-{slot}",
        "REPO": "ExampleRepo",
        "ATTEMPT": "1",
        "REVISION": "a" * 40,
        "SCOPE": "forwarding",
        "SOURCE_PROVIDER": SLOTS[slot],
        "ACTOR": "null",
        "MODEL": "null",
        "MODEL_REF": "null",
        "OBSERVED_AT": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "STATE": "REPORTED",
        "SUMMARY": "Synthetic standard-format report.",
        "BLOCKER": "null",
        "NEXT_STEP": "null",
        "EVIDENCE": "none",
        "NOT_RUN": "none",
        "VERIFICATION": "null",
        **changes,
    }
    return "```text\n" + "".join(f"{key}: {value}\n" for key, value in values.items()) + "```"


def send(root: Path, slot: str, message: str) -> tuple[int, str | None]:
    """Run the real desk_report_entry.py subprocess against a private export directory."""
    directory = root / f"{slot}-exports"
    directory.mkdir(mode=0o700, exist_ok=True)
    env = {"DESK_SLOT": slot, "DESK_REPO_OWNER": "owner", "DESK_EXPORT_DIR": str(directory)}
    return forward(message, env, timeout=60)


def exports(root: Path, slot: str) -> list[dict]:
    return [json.loads(path.read_text(encoding="utf-8")) for path in (root / f"{slot}-exports").glob("*.json")]


def board(root: Path) -> tuple[dict, dict]:
    sources = {name: {"offline": False, "ttl_seconds": 86400} for name in ("codex", "claude", "gemini", "dot", "muse")}
    cfg = {"workspace": str(root), "repos": ["ExampleRepo"], "inbox": True, "auto_reports": True, "report_owner": "owner"}
    feed = desk_handoffs.collect(cfg, {"sources": sources, "tasks": {}}, private_dir=root)
    return feed, {row["code"]: row for row in desk_task_projection.project(feed)["rows"]}


@pytest.mark.parametrize(
    ("state", "shown", "changes"),
    [
        ("REPORTED", "reported", {}),
        ("IN_PROGRESS", "running", {}),
        ("BLOCKED", "blocked", {"BLOCKER": "Waiting for input.", "NEXT_STEP": "Provide the input."}),
    ],
)
def test_standard_format_reaches_the_board_from_all_four_slots(tmp_path: Path, state: str, shown: str, changes: dict) -> None:
    root = tmp_path.resolve()
    for slot in SLOTS:
        message = standard(slot, STATE=state, **changes)
        assert send(root, slot, message) == (0, None), slot
        assert send(root, slot, message) == (0, None), slot
        assert len(exports(root, slot)) == 1, slot
    feed, rows = board(root)
    assert {slot: feed["intake"][slot]["loaded"] for slot in SLOTS} == dict.fromkeys(SLOTS, 1)
    assert {code: (row["state"], row["provider"]) for code, row in rows.items()} == {
        f"d22a-{slot}": (shown, provider) for slot, provider in SLOTS.items()
    }
    assert rows["d22a-claude1"]["executor"] == "Claude1"
    assert rows["d22a-claude2"]["executor"] == "Claude2"


@pytest.mark.parametrize("placeholder", ["null", "None", "UNKNOWN"])
def test_placeholders_are_never_sent_as_text(placeholder: str) -> None:
    optional = ("ACTOR", "EXECUTOR", "BLOCKER", "NEXT_STEP", "SOURCE_REF")
    fields, found = parse_message(standard("codex", **dict.fromkeys(optional, placeholder)))
    assert found and fields is not None
    assert not set(fields) & {name.lower() for name in optional}


def test_plain_text_scope_becomes_a_stable_code_and_is_not_sent(tmp_path: Path) -> None:
    text = "Forward the standard report format"
    message = standard("codex", SCOPE=text)
    assert send(tmp_path, "codex", message) == (0, None)
    assert send(tmp_path, "codex", message) == (0, None)
    [raw] = exports(tmp_path, "codex")
    assert raw["scope"] == "scope-" + hashlib.sha256(text.encode()).hexdigest()[:16]
    assert text not in json.dumps(raw)


@pytest.mark.parametrize("slot", SLOTS)
def test_only_sha256_evidence_is_sent_and_skips_are_counted(tmp_path: Path, capsys, slot: str) -> None:
    pin = "sha256:" + "c" * 64
    message = standard(slot, EVIDENCE=f"PR #12, {pin}, https://example.invalid/pull/12")
    assert send(tmp_path, slot, message) == (0, None)
    assert capsys.readouterr().err == "EVIDENCE: skipped 2 item(s) without a sha256 pin\n"
    [raw] = exports(tmp_path, slot)
    assert "PR #12" not in json.dumps(raw) and "example.invalid" not in json.dumps(raw)
    if not slot.startswith("claude"):
        assert raw["evidence"] == [pin]
    feed, rows = board(tmp_path.resolve())
    assert feed["intake"][slot]["loaded"] == 1 and set(rows) == {f"d22a-{slot}"}


@pytest.mark.parametrize(("slot", "other"), [("claude1", "Claude2"), ("claude2", "Claude1")])
@pytest.mark.parametrize("field", ["ACTOR", "EXECUTOR"])
def test_claude_slot_refuses_the_other_alias(tmp_path: Path, slot: str, other: str, field: str) -> None:
    code, reason = send(tmp_path, slot, standard(slot, **{field: other}))
    assert code == 2 and reason and reason.startswith("ACTOR/EXECUTOR:")
    assert exports(tmp_path, slot) == []


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"STATE": "BLOCKED"}, "BLOCKER, NEXT_STEP"),
        ({"STATE": "BLOCKED", "NEXT_STEP": "Provide the input."}, "BLOCKER"),
        ({"REVISION": "null"}, "REVISION"),
        ({"REVISION": "abc123"}, "REVISION"),
        ({"ATTEMPT": "first"}, "ATTEMPT"),
        ({"STATE": "DONE"}, "STATE"),
        ({"OBSERVED_AT": "2026-12-01T10:00:00"}, "OBSERVED_AT"),
        ({"REPO": "owner/ExampleRepo"}, "REPO"),
        ({"SOURCE_REF": "PR #12"}, "SOURCE_REF"),
        ({"SCOPE": "none"}, "SCOPE"),
        ({"task_id": "unknown"}, "task_id"),
    ],
)
def test_refusal_names_the_field_without_report_content(tmp_path: Path, changes: dict, field: str) -> None:
    code, reason = send(tmp_path, "codex", standard("codex", **changes))
    assert code == 2 and reason and reason.startswith(field + ":")
    assert "Synthetic" not in reason and "PR #12" not in reason
    assert exports(tmp_path, "codex") == []


def test_uppercase_task_id_keeps_its_case_in_all_four_slots(tmp_path: Path) -> None:
    root = tmp_path.resolve()
    for slot in SLOTS:
        assert send(root, slot, standard(slot, task_id=f"D22A-{slot.upper()}")) == (0, None), slot
    _, rows = board(root)
    assert set(rows) == {f"D22A-{slot.upper()}" for slot in SLOTS}


@pytest.mark.parametrize("task_id", ["D22A:retry", "A"])
def test_task_id_outside_the_claude_rule_is_still_named(tmp_path: Path, task_id: str) -> None:
    code, reason = send(tmp_path, "claude1", standard("claude1", task_id=task_id))
    assert (code, reason) == (2, "task_id: Claude slots need 2-80 letters, digits, '.', '_' or '-'")
    assert exports(tmp_path, "claude1") == []


@pytest.mark.parametrize("private", ["/Users/example/report.txt", "token=not-a-real-value"])
@pytest.mark.parametrize("field", ["SUMMARY", "SCOPE", "EVIDENCE", "NOT_RUN", "MODEL_REF", "ACTOR"])
def test_local_paths_and_fake_secrets_are_still_refused(tmp_path: Path, field: str, private: str) -> None:
    code, reason = send(tmp_path, "codex", standard("codex", **{field: f"see {private}"}))
    assert code == 2 and reason and reason.startswith(field + ":")
    assert private not in reason
    assert exports(tmp_path, "codex") == []


@pytest.mark.parametrize("field", ["SUMMARY", "NOT_RUN"])
def test_codex_converter_allows_relative_paths_in_public_text(tmp_path: Path, field: str) -> None:
    code, reason = send(tmp_path, "codex", standard("codex", **{field: "checked tools/example.py"}))
    assert (code, reason) == (0, None)
    assert len(exports(tmp_path, "codex")) == 1


@pytest.mark.parametrize("field", ["SUMMARY", "NOT_RUN"])
def test_full_width_marks_do_not_lose_a_codex_report(tmp_path: Path, field: str) -> None:
    text = "Mac／共用頁、甲＼乙、＠審查者、＜代號＞、｀指令｀、a\\b"
    assert send(tmp_path, "codex", standard("codex", **{field: text})) == (0, None)
    assert len(exports(tmp_path, "codex")) == 1


@pytest.mark.parametrize("private", ["／Users／example／report.txt", "token＝not-a-real-value"])
def test_full_width_private_text_is_still_refused(tmp_path: Path, private: str) -> None:
    code, reason = send(tmp_path, "codex", standard("codex", SUMMARY=f"see {private}"))
    assert code == 2 and reason and private not in reason
    assert exports(tmp_path, "codex") == []


@pytest.mark.parametrize("mode", ["--hook", "--message-file"])
def test_script_entry_point_forwards_a_standard_report(tmp_path: Path, mode: str) -> None:
    destination = tmp_path.resolve() / "claude1-exports"
    destination.mkdir(mode=0o700)
    env = dict(os.environ, DESK_SLOT="claude1", DESK_REPO_OWNER="owner", DESK_EXPORT_DIR=str(destination))
    message = standard("claude1", SCOPE="Two words")
    report = tmp_path / "message.txt"
    report.write_text(message, encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "desk_report_forward.py"), mode, *([str(report)] if mode == "--message-file" else [])],
        input=json.dumps({"last_assistant_message": message}), text=True, capture_output=True, env=env, cwd=tmp_path, check=False,
    )
    assert (result.returncode, result.stderr) == (0, "")
    assert len(exports(tmp_path, "claude1")) == 1


def test_repeated_field_is_named(tmp_path: Path) -> None:
    message = standard("codex").replace("ATTEMPT: 1\n", "ATTEMPT: 1\nATTEMPT: 2\n")
    assert send(tmp_path, "codex", message) == (2, "ATTEMPT: field repeated")


def bare(message: str) -> str:
    return "Done.\n\n" + message.removeprefix("```text\n").removesuffix("\n```")


@pytest.mark.parametrize("slot", list(SLOTS))
def test_report_without_a_fence_still_reaches_the_entry(tmp_path: Path, slot: str) -> None:
    root = tmp_path.resolve()
    assert send(root, slot, bare(standard(slot))) == (0, None)
    assert len(exports(root, slot)) == 1
    assert parse_message(bare(standard(slot)) + "\n\n" + standard(slot)) == (None, True)


def test_bare_report_without_verification_and_with_trailing_spaces_reaches_the_entry(tmp_path: Path) -> None:
    report = bare(standard("codex").replace("VERIFICATION: null\n", ""))
    message = "\n".join(line.rstrip() + "  " for line in report.splitlines())
    assert message.rstrip().splitlines()[-1].startswith("NOT_RUN:")
    assert send(tmp_path.resolve(), "codex", message) == (0, None)
    assert len(exports(tmp_path, "codex")) == 1


def test_bare_report_missing_revision_is_rejected_with_field_name(tmp_path: Path) -> None:
    message = bare(standard("codex").replace("REVISION: " + "a" * 40 + "\n", ""))
    code, reason = send(tmp_path.resolve(), "codex", message)
    assert code == 2 and reason == "REVISION: required field missing"
    assert exports(tmp_path, "codex") == []


TEMPLATE = "task_id: <task code>\nREPO: <repo>\nATTEMPT: <n>\nREVISION: <commit>\nSCOPE: <scope>\nOBSERVED_AT: <time>\n"


@pytest.mark.parametrize("intro", [
    "Result below.\ntask_id: d22a-codex\n\n",
    "task_id: d22a-codex\nSTATE: PASS\nSUMMARY: short note\n\n",
    TEMPLATE + "\n",
])
def test_partial_labels_before_a_fenced_report_do_not_block_it(tmp_path: Path, intro: str) -> None:
    root = tmp_path.resolve()
    assert send(root, "codex", intro + standard("codex")) == (0, None)
    assert [row["task_id"] for row in exports(root, "codex")] == ["d22a-codex"]


@pytest.mark.parametrize("message", [
    "Finished this one:\ntask_id: d22a-codex\nAll good.",
    "Fields:\ntask_id: the code\nREPO: the name\n",
    TEMPLATE,
])
def test_partial_labels_alone_are_not_a_report(message: str) -> None:
    assert parse_message(message) == (None, False)


@pytest.mark.parametrize("field", ["REPO", "OBSERVED_AT", "STATE"])
def test_bare_report_missing_one_field_is_still_named(tmp_path: Path, field: str) -> None:
    lines = bare(standard("codex")).splitlines(keepends=True)
    message = "".join(line for line in lines if not line.startswith(field + ":"))
    code, reason = send(tmp_path.resolve(), "codex", message)
    assert code == 2 and reason.startswith(field + ": ")


@pytest.mark.parametrize("fence", ["```markdown\n", "```json\n", "  ```\n"])
def test_quoted_example_is_not_a_report(fence: str) -> None:
    quoted = "Example:\n\n" + fence + standard("codex").removeprefix("```text\n").removesuffix("```") + "```\n"
    assert parse_message(quoted) == (None, False)


def test_started_report_that_cannot_be_read_is_named() -> None:
    env = {"DESK_SLOT": "codex", "DESK_REPO_OWNER": "owner", "DESK_EXPORT_DIR": "/tmp/codex-exports"}
    broken = bare(standard("codex")).replace("\nSUMMARY:", "\n\nSUMMARY:")
    assert forward(broken, env) == (2, "report block: unreadable")
    assert parse_message(broken.replace("task_id: d22a-codex", "task_id: <task code>")) == (None, False)


@pytest.mark.parametrize("slot", ["codex", "claude1"])
def test_guessed_future_time_becomes_the_receive_time(tmp_path: Path, slot: str) -> None:
    root = tmp_path.resolve()
    before = datetime.now(UTC).replace(microsecond=0)
    future = (before + timedelta(minutes=40)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert send(root, slot, standard(slot, OBSERVED_AT=future)) == (0, None)
    text = json.dumps(exports(root, slot))
    times = [datetime.fromisoformat(t.replace("Z", "+00:00")) for t in re.findall(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", text)]
    assert future not in text and times and all(before <= t <= datetime.now(UTC) for t in times)
    past = "2026-12-01T10:00:00Z"
    assert send(root, slot, standard(slot, task_id="earlier", OBSERVED_AT=past)) == (0, None)
    assert past in json.dumps(exports(root, slot))
