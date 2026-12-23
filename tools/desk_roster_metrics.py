"""Build roster-scoped metrics without treating plans as task rows."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any

_NON_TASK_KINDS = {"plan", "summary"}
_EXCLUDED_STATES = {"withdrawn"}
_UNKNOWN = {"", "unknown", "未知", "n/a", "tbd"}
_ACTIVE_LEGACY = {"done", "pending", "not_started", "blocked", "failed"}
_EXCLUDED_LEGACY = {"skipped", "superseded"}


def _valid_name(value: Any) -> bool:
    return (
        isinstance(value, str)
        and value.strip() == value
        and bool(value)
        and value.casefold() != "跨專案"
    )


def _pct(numerator: int, denominator: int) -> float | None:
    if denominator == 0:
        return None
    return round(numerator * 100 / denominator, 1)


def _row_key(row: Mapping[str, Any]) -> tuple[str, str]:
    repo, code = row.get("repo"), row.get("code")
    if (
        not isinstance(repo, str)
        or not _valid_name(repo)
        or not isinstance(code, str)
        or not code.strip()
        or code != code.strip()
    ):
        raise ValueError("task rows need a stable repo and code")
    return repo, code


def _rows_by_key(rows: Iterable[Mapping[str, Any]]) -> dict[tuple[str, str], Mapping[str, Any]]:
    result: dict[tuple[str, str], Mapping[str, Any]] = {}
    for row in rows:
        if row.get("kind", "task") in _NON_TASK_KINDS:
            continue
        key = _row_key(row)
        if key in result:
            raise ValueError("duplicate repo/task identity")
        result[key] = row
    return result


def _source_category(name: str, coverage: Mapping[str, Any]) -> str:
    row = coverage.get(name)
    source = row.get("source") if isinstance(row, Mapping) else None
    return (
        source
        if source in {"task_ledger", "individual_report", "plan_only", "summary_only"}
        else "missing"
    )


def _legacy_rollup(metric: Mapping[str, Any]) -> dict[str, Any]:
    """Only recalculate a historical metric from an explicitly complete member list."""
    reported = metric.get("reported")
    if not isinstance(reported, Mapping):
        raise ValueError("legacy metric needs reported counts")
    done, total = reported.get("done"), reported.get("total")
    if type(done) is not int or type(total) is not int or total < 0 or done < 0 or done > total:
        raise ValueError("invalid historical reported counts")
    inventory = metric.get("inventory")
    base = {
        "id": metric.get("id"),
        "reported": {"done": done, "total": total, "percent": _pct(done, total)},
        "recomputed": None,
        "status": "incomplete",
    }
    if not isinstance(inventory, Mapping) or inventory.get("complete") is not True:
        base["gap"] = "原始成員清單不存在或未標明完整; 沿用歷史回報值。"
        return base
    members = inventory.get("members")
    if not isinstance(members, list):
        raise ValueError("complete inventory needs a members list")
    indexed: set[str] = set()
    states: Counter[str] = Counter()
    for member in members:
        if not isinstance(member, Mapping):
            raise ValueError("invalid inventory member")
        member_id, state = member.get("id"), member.get("state")
        if not isinstance(member_id, str) or not member_id.strip() or member_id in indexed:
            raise ValueError("inventory member IDs must be unique")
        if state not in _ACTIVE_LEGACY | _EXCLUDED_LEGACY | {"unknown"}:
            raise ValueError("invalid inventory state")
        indexed.add(member_id)
        states[state] += 1
    if states["unknown"]:
        base["gap"] = "完整清單仍含未知狀態; 無法重算。"
        return base
    counted = sum(states[state] for state in _ACTIVE_LEGACY)
    if counted != total or states["done"] != done:
        raise ValueError("complete inventory does not reconcile to the historical report")
    base["recomputed"] = {
        "done": states["done"],
        "total": counted,
        "percent": _pct(states["done"], counted),
        "excluded": sum(states[state] for state in _EXCLUDED_LEGACY),
    }
    base["status"] = "reconciled"
    base["gap"] = None
    return base


def build_roster_metrics(
    configured_repos: Iterable[str],
    rows: Iterable[Mapping[str, Any]],
    *,
    coverage: Mapping[str, Any] | None = None,
    previous_rows: Iterable[Mapping[str, Any]] = (),
    legacy_metrics: Iterable[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Recount tasks by direct Repo and keep plans/legacy inventories separate.

    A cross-project plan may list members for grouping, but it never increments
    a Repo's task denominator. Withdrawn tasks remain visible as exclusions.
    """
    configured = list(configured_repos)
    repos = sorted({name for name in configured if _valid_name(name)})
    if len(repos) != sum(1 for name in configured if _valid_name(name)):
        raise ValueError("configured Repo roster has duplicates")
    if not repos:
        raise ValueError("configured Repo roster is empty")
    all_rows = list(rows)
    current_by_key = _rows_by_key(all_rows)
    previous_by_key = _rows_by_key(previous_rows)
    unknown_repos = {repo for repo, _ in current_by_key if repo not in repos}
    if unknown_repos:
        raise ValueError("task rows contain Repo outside configured roster")
    coverage_map = coverage if isinstance(coverage, Mapping) else {}
    grouped_plans: Counter[str] = Counter()
    grouped_plan_keys: set[tuple[str, str]] = set()
    for row in all_rows:
        if row.get("kind") != "plan" or not isinstance(row.get("members"), list):
            continue
        plan_repo, plan_code = row.get("repo"), row.get("code")
        if not isinstance(plan_repo, str) or not isinstance(plan_code, str):
            continue
        plan_key = (plan_repo, plan_code)
        members = {name for name in row["members"] if isinstance(name, str) and name in repos}
        if not members:
            continue
        grouped_plan_keys.add(plan_key)
        for name in members:
            grouped_plans[name] += 1
    per_repo: dict[str, dict[str, Any]] = {}
    for name in repos:
        current = {code: row for (repo, code), row in current_by_key.items() if repo == name}
        prior = {code: row for (repo, code), row in previous_by_key.items() if repo == name}
        states = Counter(str(row.get("state", "unknown")) for row in current.values())
        denominator = sum(1 for row in current.values() if row.get("state") not in _EXCLUDED_STATES)
        withdrawn = states["withdrawn"]
        delta: Counter[str] = Counter()
        for code in current.keys() & prior.keys():
            before, after = (
                str(prior[code].get("state", "unknown")),
                str(current[code].get("state", "unknown")),
            )
            if before != after:
                delta[f"{before}->{after}"] += 1
        archived = sum(1 for row in current.values() if row.get("archived") is True)
        accepted = states["accepted"]
        blocked = states["blocked"]
        per_repo[name] = {
            "source": _source_category(name, coverage_map),
            "grouped_plan_rows": grouped_plans[name],
            "task_rows": len(current),
            "denominator": denominator,
            "withdrawn_excluded": withdrawn,
            "states": dict(sorted(states.items())),
            "accepted": accepted,
            "accepted_percent": _pct(accepted, denominator),
            "blocked": blocked,
            "blocked_percent": _pct(blocked, denominator),
            "archived_history": archived,
            "state_changes": dict(sorted(delta.items())),
        }
    task_rows = list(current_by_key.values())
    non_task_counts = Counter(
        str(row.get("kind")) for row in all_rows if row.get("kind") in _NON_TASK_KINDS
    )
    categories = Counter(item["source"] for item in per_repo.values())
    task_count = len(task_rows)
    withdrawn_count = sum(row.get("state") in _EXCLUDED_STATES for row in task_rows)
    denominator = task_count - withdrawn_count
    return {
        "repos": per_repo,
        "coverage": {
            key: categories[key]
            for key in ("task_ledger", "individual_report", "plan_only", "summary_only", "missing")
        },
        "totals": {
            "task_rows": task_count,
            "denominator": denominator,
            "withdrawn_excluded": withdrawn_count,
            "non_task_excluded": dict(sorted(non_task_counts.items())),
            "grouped_plan_rows": len(grouped_plan_keys),
            "states": dict(
                sorted(Counter(str(row.get("state", "unknown")) for row in task_rows).items())
            ),
            "accepted": sum(row.get("state") == "accepted" for row in task_rows),
            "accepted_percent": _pct(
                sum(row.get("state") == "accepted" for row in task_rows), denominator
            ),
            "blocked": sum(row.get("state") == "blocked" for row in task_rows),
            "blocked_percent": _pct(
                sum(row.get("state") == "blocked" for row in task_rows), denominator
            ),
            "archived_history": sum(row.get("archived") is True for row in task_rows),
        },
        "legacy": [_legacy_rollup(metric) for metric in legacy_metrics],
    }
