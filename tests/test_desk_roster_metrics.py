from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

MODULE = Path(__file__).resolve().parents[1] / "tools/desk_roster_metrics.py"
SPEC = importlib.util.spec_from_file_location("isolated_desk_roster_metrics", MODULE)
assert SPEC and SPEC.loader
metrics = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(metrics)


def roster_fixture():
    repos = (
        [f"ledger-{n}" for n in range(3)]
        + [f"report-{n}" for n in range(4)]
        + [f"plan-{n}" for n in range(15)]
    )
    coverage = {
        **{name: {"source": "task_ledger"} for name in repos[:3]},
        **{name: {"source": "individual_report"} for name in repos[3:7]},
        **{name: {"source": "plan_only"} for name in repos[7:]},
    }
    return repos, coverage


def test_twenty_two_repos_are_classified_and_cross_project_plan_is_group_only():
    repos, coverage = roster_fixture()
    rows = [
        {"repo": "ledger-0", "code": "A", "state": "accepted"},
        {"repo": "ledger-0", "code": "B", "state": "blocked"},
        {"repo": "跨專案", "code": "P", "kind": "plan", "members": ["ledger-0", "plan-0"]},
        {"repo": "ledger-0", "code": "S", "kind": "summary"},
    ]
    result = metrics.build_roster_metrics(repos, rows, coverage=coverage)
    assert result["coverage"] == {
        "task_ledger": 3,
        "individual_report": 4,
        "plan_only": 15,
        "summary_only": 0,
        "missing": 0,
    }
    assert result["totals"]["task_rows"] == 2
    assert result["totals"]["denominator"] == 2
    assert result["totals"]["accepted_percent"] == 50.0
    assert result["totals"]["blocked_percent"] == 50.0
    assert result["totals"]["non_task_excluded"] == {"plan": 1, "summary": 1}
    assert result["repos"]["plan-0"]["task_rows"] == 0
    assert result["totals"]["grouped_plan_rows"] == 1
    assert result["repos"]["ledger-0"]["grouped_plan_rows"] == 1
    assert result["repos"]["plan-0"]["grouped_plan_rows"] == 1


def test_650_rows_exclude_ten_withdrawn_and_keep_395_archived_history():
    rows = []
    for index in range(650):
        state = (
            "withdrawn"
            if index < 10
            else "last"
            if index < 405
            else "accepted"
            if index < 439
            else "registered"
        )
        rows.append({"repo": "R", "code": f"T{index}", "state": state, "archived": state == "last"})
    result = metrics.build_roster_metrics(["R"], rows)
    assert result["totals"]["task_rows"] == 650
    assert result["totals"]["withdrawn_excluded"] == 10
    assert result["totals"]["denominator"] == 640
    assert result["totals"]["archived_history"] == 395
    assert result["totals"]["accepted"] == 34
    assert result["totals"]["accepted_percent"] == 5.3


def test_changes_are_counted_by_stable_repo_and_task_identity():
    current = [{"repo": "R", "code": "T", "state": "blocked"}]
    previous = [{"repo": "R", "code": "T", "state": "reported"}]
    result = metrics.build_roster_metrics(["R"], current, previous_rows=previous)
    assert result["repos"]["R"]["state_changes"] == {"reported->blocked": 1}


def test_legacy_metrics_keep_reported_values_until_members_are_complete():
    legacy = [
        {"id": "seven-repo-88", "reported": {"done": 58, "total": 88}, "inventory": None},
        {
            "id": "formal-acceptance-gates",
            "reported": {"done": 15, "total": 28},
            "inventory": {"complete": False, "members": []},
        },
    ]
    result = metrics.build_roster_metrics(["R"], [], legacy_metrics=legacy)
    assert result["legacy"][0]["reported"] == {"done": 58, "total": 88, "percent": 65.9}
    assert result["legacy"][0]["recomputed"] is None
    assert result["legacy"][1]["reported"] == {"done": 15, "total": 28, "percent": 53.6}
    assert all(row["status"] == "incomplete" for row in result["legacy"])


def test_complete_legacy_inventory_reconciles_and_zero_denominator_has_no_percent():
    members = [
        {"id": f"m{index}", "state": "done" if index < 58 else "pending"} for index in range(88)
    ]
    result = metrics.build_roster_metrics(
        ["R"],
        [],
        legacy_metrics=[
            {
                "id": "seven-repo-88",
                "reported": {"done": 58, "total": 88},
                "inventory": {"complete": True, "members": members},
            }
        ],
    )
    assert result["legacy"][0]["status"] == "reconciled"
    assert result["legacy"][0]["recomputed"] == {
        "done": 58,
        "total": 88,
        "percent": 65.9,
        "excluded": 0,
    }
    zero = metrics.build_roster_metrics(["R"], [{"repo": "R", "code": "W", "state": "withdrawn"}])
    assert zero["totals"]["denominator"] == 0
    assert zero["totals"]["blocked_percent"] is None


def test_duplicate_repo_task_id_is_rejected():
    rows = [{"repo": "R", "code": "T", "state": "reported"}] * 2
    with pytest.raises(ValueError, match="duplicate repo/task identity"):
        metrics.build_roster_metrics(["R"], rows)
