"""Create a private, read-only projection of GitHub pull requests as task rows."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from tools.desk_github import OWNER, OID

SOURCES_FILE = "pr-sources.json"
OUTPUT_FILE = "pr-rows.json"
FETCH_SECONDS = 22
PAGE_SIZE = 25
FULL_PAGE_SIZE = 100
STATES = "[OPEN,CLOSED,MERGED]"
LIVE_FIELDS = "mergeable statusCheckRollup{state contexts(first:1){totalCount}}"


def _checks(value):
    rollup = value.get("statusCheckRollup")
    if rollup is None:
        return "none"
    if not isinstance(rollup, dict):
        return "unknown"
    contexts = rollup.get("contexts")
    if isinstance(contexts, dict) and contexts.get("totalCount") == 0:
        return "none"
    return {"SUCCESS": "pass", "FAILURE": "fail", "ERROR": "fail",
            "PENDING": "pending", "EXPECTED": "pending"}.get(rollup.get("state"), "unknown")


def _pull_row(name, value):
    if not isinstance(value, dict):
        raise ValueError("invalid pull request")
    number = value.get("number")
    title = value.get("title")
    raw_state = value.get("state")
    head_info = value.get("head")
    head = value.get("headRefOid") or (head_info.get("sha") if isinstance(head_info, dict) else None)
    updated = value.get("updatedAt", value.get("updated_at"))
    merged = value.get("mergedAt", value.get("merged_at"))
    draft = value.get("isDraft", False)
    if (type(number) is not int or number < 1 or not isinstance(title, str)
            or raw_state not in ("OPEN", "CLOSED", "MERGED", "open", "closed")
            or not isinstance(head, str) or OID.fullmatch(head) is None
            or not isinstance(updated, str) or not updated or type(draft) is not bool):
        raise ValueError("invalid pull request fields")
    if merged is not None and (not isinstance(merged, str) or not merged):
        raise ValueError("invalid merge time")

    state = raw_state.upper()
    is_merged = state == "MERGED" or (state == "CLOSED" and merged is not None)
    if is_merged:
        pr_state = "merged"
    elif state == "CLOSED":
        pr_state = "closed"
    elif draft:
        pr_state = "draft"
    else:
        pr_state = "open"

    mergeable_raw = value.get("mergeable")
    mergeable = {"MERGEABLE": "yes", "CONFLICTING": "conflict"}.get(mergeable_raw, "unknown")
    checks = _checks(value) if "statusCheckRollup" in value else "none"
    owner_action_required = (pr_state == "open" and mergeable == "yes"
                             and checks in ("pass", "none"))
    return {
        "repo": name,
        "code": f"pr-{number}",
        "title": title,
        # The generic handoff feed must never call a merged PR accepted or awaiting verification.
        "state": "reported" if pr_state in ("open", "draft") else "unknown",
        "kind": "pr",
        "origin_kind": "github_pr",
        "source": "GitHub PR",
        "head_commit": head,
        "updated_at": updated,
        "merged_at": merged,
        "observed": merged if is_merged and merged else updated,
        "pr_state": pr_state,
        "checks": checks,
        "mergeable": mergeable,
        "owner_action_required": owner_action_required,
        "provider": None,
        "platform": None,
        "executor": None,
        "model": None,
        "acceptance_eligible": False,
    }


def _graphql(fields, run=subprocess.run, gh_binary=None):
    binary = gh_binary or next((path for path in ("/opt/homebrew/bin/gh", "/usr/local/bin/gh")
                                if Path(path).is_file()), None)
    if binary is None:
        raise ValueError("missing local gh")
    env = {key: os.environ[key] for key in ("HOME", "TMPDIR", "LANG", "USER") if key in os.environ}
    env.update(PATH="/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin", GH_PROMPT_DISABLED="1",
               GH_NO_UPDATE_NOTIFIER="1", GH_NO_EXTENSION_UPDATE_NOTIFIER="1")
    query = "query{" + " ".join(fields) + "}"
    result = run([binary, "api", "--hostname", "github.com", "graphql", "-f", "query=" + query],
                 env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=FETCH_SECONDS, check=True)
    raw = result.stdout
    if isinstance(raw, bytes):
        if len(raw) > 8_000_000:
            raise ValueError("response too large")
        raw = raw.decode("utf-8")
    elif not isinstance(raw, str) or len(raw.encode("utf-8")) > 8_000_000:
        raise ValueError("invalid response")
    document = json.loads(raw)
    data = document.get("data")
    errors = document.get("errors", [])
    if not isinstance(data, dict):
        return {}, {"*"}
    failed = set()
    for error in errors if isinstance(errors, list) else [None]:
        path = error.get("path") if isinstance(error, dict) else None
        alias = path[0] if isinstance(path, list) and path else None
        failed.add(alias if isinstance(alias, str) else "*")
    return data, failed


def _fetch_page_batch(names, cursors, firsts, mode):
    if mode not in ("all", "open"):
        raise ValueError("invalid query mode")
    state_arg = STATES if mode == "all" else "[OPEN]"
    fields = []
    aliases = {}
    for index, name in enumerate(names):
        if not isinstance(name, str) or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", name) is None:
            raise ValueError("invalid repo")
        alias = "r" + str(index)
        aliases[alias] = name
        first = firsts[name]
        cursor = cursors.get(name)
        after = " after:" + json.dumps(cursor) if cursor is not None else ""
        detail = "number title state isDraft headRefOid updatedAt mergedAt"
        if mode == "open":
            detail += " " + LIVE_FIELDS
        fields.append(f'{alias}:repository(owner:"{OWNER}",name:{json.dumps(name)})' +
                      "{nameWithOwner pullRequests(first:" + str(first) + ",states:" + state_arg +
                      ",orderBy:{field:UPDATED_AT,direction:DESC}" + after +
                      "){totalCount nodes{" + detail + "} pageInfo{hasNextPage endCursor}}}")
    data, failed_aliases = _graphql(fields)
    results = {}
    for alias, name in aliases.items():
        raw = data.get(alias)
        if alias in failed_aliases or "*" in failed_aliases or not isinstance(raw, dict):
            results[name] = None
            continue
        if raw.get("nameWithOwner") != OWNER + "/" + name:
            results[name] = None
            continue
        connection = raw.get("pullRequests")
        info = connection.get("pageInfo") if isinstance(connection, dict) else None
        items = connection.get("nodes") if isinstance(connection, dict) else None
        total_count = connection.get("totalCount") if isinstance(connection, dict) else None
        if (type(total_count) is not int or total_count < 0
                or not isinstance(items, list) or not isinstance(info, dict)
                or type(info.get("hasNextPage")) is not bool
                or (info["hasNextPage"] and not isinstance(info.get("endCursor"), str))):
            results[name] = None
            continue
        results[name] = {"rows": items, "has_next": info["hasNextPage"], "cursor": info.get("endCursor"),
                         "total_count": total_count}
    return results


def _old_by_repo(previous):
    grouped = {}
    if isinstance(previous, dict) and isinstance(previous.get("rows"), list):
        for row in previous["rows"]:
            if isinstance(row, dict) and isinstance(row.get("repo"), str) and isinstance(row.get("code"), str):
                grouped.setdefault(row["repo"], {})[row["code"]] = dict(row)
    return grouped


def _old_statuses(previous):
    if not isinstance(previous, dict) or not isinstance(previous.get("repos"), list):
        return {}
    return {row.get("repo"): row for row in previous["repos"]
            if isinstance(row, dict) and isinstance(row.get("repo"), str)}


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _read_repositories(names, candidate, old_rows, full_names, page_fetch):
    """Read the requested repos and report any count or live-open-set mismatch."""
    failed = set()
    total_counts = {}
    active = list(names)
    cursors = {name: None for name in names}
    while active:
        firsts = {name: FULL_PAGE_SIZE if name in full_names else PAGE_SIZE for name in active}
        try:
            pages = page_fetch(tuple(active), cursors, firsts, "all")
        except Exception:
            failed.update(active)
            break
        next_active = []
        for name in active:
            page = pages.get(name) if isinstance(pages, dict) else None
            if (not isinstance(page, dict) or not isinstance(page.get("rows"), list)
                    or type(page.get("has_next")) is not bool
                    or type(page.get("total_count")) is not int or page["total_count"] < 0):
                failed.add(name)
                continue
            count = page["total_count"]
            if name in total_counts and total_counts[name] != count:
                failed.add(name)
                continue
            total_counts[name] = count
            try:
                normalized = [_pull_row(name, item) for item in page["rows"]]
            except (TypeError, ValueError):
                failed.add(name)
                continue
            old_codes = old_rows.get(name, {})
            has_exact_overlap = (name not in full_names and any(
                row["code"] in old_codes and row["updated_at"] == old_codes[row["code"]].get("updated_at")
                for row in normalized))
            for row in normalized:
                candidate[name][row["code"]] = row
            if has_exact_overlap or not page["has_next"]:
                continue
            cursor = page.get("cursor")
            if not isinstance(cursor, str) or cursor == cursors[name]:
                failed.add(name)
                continue
            cursors[name] = cursor
            next_active.append(name)
        active = next_active

    open_counts = {}
    open_codes = {name: set() for name in names}
    active = [name for name in names if name not in failed]
    cursors = {name: None for name in active}
    while active:
        firsts = {name: PAGE_SIZE for name in active}
        try:
            pages = page_fetch(tuple(active), cursors, firsts, "open")
        except Exception:
            failed.update(active)
            break
        next_active = []
        for name in active:
            page = pages.get(name) if isinstance(pages, dict) else None
            if (not isinstance(page, dict) or not isinstance(page.get("rows"), list)
                    or type(page.get("has_next")) is not bool
                    or type(page.get("total_count")) is not int or page["total_count"] < 0):
                failed.add(name)
                continue
            count = page["total_count"]
            if name in open_counts and open_counts[name] != count:
                failed.add(name)
                continue
            open_counts[name] = count
            try:
                normalized = [_pull_row(name, item) for item in page["rows"]]
            except (TypeError, ValueError):
                failed.add(name)
                continue
            if any(row["pr_state"] not in ("open", "draft") for row in normalized):
                failed.add(name)
                continue
            for row in normalized:
                candidate[name][row["code"]] = row
                open_codes[name].add(row["code"])
            if not page["has_next"]:
                continue
            cursor = page.get("cursor")
            if not isinstance(cursor, str) or cursor == cursors[name]:
                failed.add(name)
                continue
            cursors[name] = cursor
            next_active.append(name)
        active = next_active

    inconsistent = set()
    for name in names:
        if name in failed:
            continue
        if (len(candidate[name]) != total_counts.get(name)
                or len(open_codes[name]) != open_counts.get(name)
                or any(row.get("pr_state") in ("open", "draft") and code not in open_codes[name]
                       for code, row in candidate[name].items())):
            inconsistent.add(name)
    return failed, inconsistent


def collect(repos, previous=None, *, full=False, page_fetch_fn=None, now_fn=_now):
    """Incrementally fetch changed PRs, refresh every open PR, and retain failed repos verbatim."""
    names = tuple(dict.fromkeys(repos))
    if not names:
        return {"format": 1, "source": "GitHub PR", "repos": [], "rows": []}
    page_fetch = page_fetch_fn or _fetch_page_batch
    old_rows = _old_by_repo(previous)
    old_statuses = _old_statuses(previous)
    candidate = {}
    needs_full = {}
    for name in names:
        status = old_statuses.get(name, {})
        cached = old_rows.get(name, {})
        read_at = status.get("read_at")
        consistent = type(status.get("count")) is int and status.get("count") == len(cached)
        needs_full[name] = full or not isinstance(read_at, str) or not read_at or not consistent
        candidate[name] = {} if needs_full[name] else {code: dict(row) for code, row in cached.items()}

    failed, inconsistent = _read_repositories(
        names, candidate, old_rows, {name for name, required in needs_full.items() if required}, page_fetch)
    retry_names = tuple(name for name in names if name in inconsistent and not needs_full[name])
    if retry_names:
        retry_candidates = {name: {} for name in retry_names}
        retry_failed, retry_inconsistent = _read_repositories(
            retry_names, retry_candidates, old_rows, set(retry_names), page_fetch)
        failed.update(retry_failed | retry_inconsistent)
        for name in retry_names:
            if name not in failed:
                candidate[name] = retry_candidates[name]
    failed.update(name for name in inconsistent if needs_full[name])

    statuses = []
    rows = []
    for name in names:
        if name in failed:
            cached = old_rows.get(name, {})
            old_status = old_statuses.get(name, {})
            read_at = old_status.get("read_at")
            statuses.append({"repo": name, "status": "failed", "count": len(cached),
                             "read_at": read_at if isinstance(read_at, str) else None,
                             "error": "read_failed"})
            rows.extend(cached.values())
            continue
        read_at = now_fn()
        repo_rows = sorted(candidate[name].values(), key=lambda row: int(row["code"][3:]))
        statuses.append({"repo": name, "status": "ok", "count": len(repo_rows), "read_at": read_at})
        rows.extend(repo_rows)
    return {"format": 1, "source": "GitHub PR", "repos": statuses, "rows": rows}


def serialize(document):
    """Return deterministic UTF-8 JSON bytes with stable key and row ordering."""
    return (json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def write_private(document, target):
    target = Path(target)
    parent = target.parent
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if parent.is_symlink() or parent.resolve() != parent.absolute():
        raise ValueError("unsafe output directory")
    os.chmod(parent, 0o700)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(target, flags, 0o600)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb", closefd=False) as stream:
            stream.write(serialize(document))
    finally:
        os.close(descriptor)


def load_repos(private_dir):
    source = Path(private_dir) / SOURCES_FILE
    if source.is_symlink() or not source.is_file():
        raise ValueError("missing private PR sources")
    info = source.stat()
    if info.st_mode & 0o077:
        raise ValueError("private PR sources permissions are too broad")
    config = json.loads(source.read_text(encoding="utf-8"))
    if (not isinstance(config, dict) or set(config) != {"format", "repos"}
            or config.get("format") != 1 or not isinstance(config.get("repos"), list)
            or not config["repos"]):
        raise ValueError("invalid private PR sources")
    repos = tuple(config["repos"])
    if any(not isinstance(name, str) or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", name) is None
           for name in repos) or len(set(repos)) != len(repos):
        raise ValueError("invalid private PR repository list")
    return repos


def load_previous(private_dir):
    source = Path(private_dir) / OUTPUT_FILE
    if not source.exists() and not source.is_symlink():
        return None
    if source.is_symlink() or source.stat().st_mode & 0o077:
        raise ValueError("private PR rows required")
    document = json.loads(source.read_text(encoding="utf-8"))
    if (not isinstance(document, dict) or document.get("format") != 1
            or document.get("source") != "GitHub PR" or not isinstance(document.get("repos"), list)
            or not isinstance(document.get("rows"), list)):
        raise ValueError("invalid private PR rows")
    return document


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private-dir", required=True, type=Path)
    parser.add_argument("--full", action="store_true", help="re-read every PR in every repo")
    args = parser.parse_args(argv)
    started = time.monotonic()
    repos = load_repos(args.private_dir)
    previous = load_previous(args.private_dir)
    document = collect(repos, previous, full=args.full)
    output = args.private_dir / OUTPUT_FILE
    write_private(document, output)
    failures = [item["repo"] for item in document["repos"] if item["status"] != "ok"]
    print(f"repos={len(document['repos'])} rows={len(document['rows'])} failed={len(failures)} "
          f"elapsed_seconds={time.monotonic() - started:.2f}")
    if failures:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
