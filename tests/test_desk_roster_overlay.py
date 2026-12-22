import pytest

from tools.desk_roster_overlay import merge


def row(code, state, **fields):
    return {"repo": "repo", "code": code, "title": code, "state": state, **fields}


def test_overlay_keeps_missing_historical_rows_as_last_known_and_current_plan_rows():
    history = [row("old", "accepted"), row("same", "reported")]
    feed = {"rows": [row("same", "last"), row("new", "blocked", blocker="proof")],
            "repos": ["repo"]}

    result = merge(feed, history)
    tasks = {(item["repo"], item["code"]): item for item in result["rows"]
             if item.get("kind", "task") == "task"}

    assert set(tasks) == {("repo", "old"), ("repo", "same"), ("repo", "new")}
    assert tasks[("repo", "old")]["state"] == "last"
    assert tasks[("repo", "old")]["last_state"] == "accepted"
    assert tasks[("repo", "same")]["state"] == "last"
    assert tasks[("repo", "same")]["last_state"] == "reported"
    assert tasks[("repo", "new")]["state"] == "blocked"


def test_overlay_preserves_withdrawn_identity_and_does_not_duplicate_rows():
    history = [row("gone", "withdrawn")]
    result = merge({"rows": [], "repos": []}, history)

    assert len(result["rows"]) == 1
    assert result["rows"][0]["state"] == "withdrawn"
    assert result["rows"][0]["last_state"] == "withdrawn"


def test_overlay_rejects_duplicate_current_identity():
    feed = {"rows": [row("same", "reported"), row("same", "blocked")], "repos": ["repo"]}
    with pytest.raises(ValueError, match="ambiguous current task identity"):
        merge(feed, [])


def test_overlay_keeps_latest_non_task_rows_separate():
    plan = {"repo": "repo", "code": "plan-1", "kind": "plan", "state": "registered"}
    result = merge({"rows": [plan], "repos": ["repo"]}, [row("old", "unknown")])

    assert result["rows"][0] == row("old", "last", last_state="unknown",
                                  note="650 筆釘定歷史底冊中有此任務；目前來源沒有較新的逐項回報。")
    assert result["rows"][1] == plan
