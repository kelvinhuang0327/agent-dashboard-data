import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tools.desk_rounds import inline_rows  # noqa: E402


def ref():
    return {"file": "README.md", "sha": "a" * 64}


def test_explicit_inline_status_is_read_and_checkbox_does_not_promote():
    rows = list(inline_rows("Repo", "- [x] `TASK-1` finished | STATUS: REPORTED", ref()))
    assert len(rows) == 1
    assert rows[0]["code"] == "TASK-1"
    assert rows[0]["state"] == "reported"
    rows = list(inline_rows("Repo", "- [x] `TASK-2` | STATUS: ACCEPTED", ref()))
    assert rows[0]["state"] == "reported"
    assert "獨立驗收" in rows[0]["note"]


def test_checkbox_without_explicit_id_and_status_is_ignored():
    source = "- [x] finished the task\n- [ ] `TASK-2` waiting on reviewer"
    assert list(inline_rows("Repo", source, ref())) == []


def test_only_one_known_status_is_accepted():
    source = "- `TASK-3` | STATUS: BLOCKED | STATE: REPORTED\n- `TASK-4` | STATUS: MADE_UP"
    assert list(inline_rows("Repo", source, ref())) == []


def test_code_fences_and_unsafe_title_are_ignored():
    source = "```md\n- `TASK-5` | STATUS: REPORTED\n```\n- `TASK-6` /Users/private | STATUS: REPORTED"
    rows = list(inline_rows("Repo", source, ref()))
    assert [row["code"] for row in rows] == ["TASK-6"]
    assert rows[0]["title"] == "TASK-6"


def test_metadata_requires_explicit_delimited_labels():
    source = "- [ ] `TASK-7` implement | STATUS: BLOCKED; blocker: waiting; next_step: obtain data; provider: codex; actor: Worker1; observed_at: 2026-12-20T10:00:00Z; attempt: 1; version: " + "a" * 40
    rows = list(inline_rows("Repo", source, ref()))
    assert rows[0]["state"] == "blocked"
    assert rows[0]["blocker"] == "waiting"
    assert rows[0]["next"] == "obtain data"
    assert rows[0]["provider"] == "codex"
    assert rows[0]["actor"] == "Worker1"
    assert rows[0]["observed"] == "2026-12-20T10:00:00+00:00"


def test_round_list_includes_an_explicit_inline_task(tmp_path):
    from tools.desk_rounds import round_list

    folder = tmp_path / "next-round-20261220"
    folder.mkdir()
    (folder / "README.md").write_text(
        "- [ ] `DASH15-P3` parse ledger row | STATUS: NOT_STARTED\n",
        encoding="utf-8",
    )
    rows, warnings, source = round_list("ExampleRepo", tmp_path)
    assert [row["code"] for row in rows] == ["DASH15-P3"]
    assert rows[0]["state"] == "pending"
    assert rows[0]["refs"][0]["line"] == 1
