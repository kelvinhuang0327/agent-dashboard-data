"""Create a private, read-only projection of GitHub pull requests as task rows."""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tools.desk_github import OWNER, OID

SOURCES_FILE = "pr-sources.json"
OUTPUT_FILE = "pr-rows.json"
# A repository with 1,100 pull requests already needs about 40 seconds on its own.
FETCH_SECONDS = 300


def _pull_row(name, value):
    if not isinstance(value, dict):
        raise ValueError("invalid pull request")
    number = value.get("number")
    title = value.get("title")
    state = value.get("state")
    head_info = value.get("head")
    head = head_info.get("sha") if isinstance(head_info, dict) else None
    updated = value.get("updated_at")
    merged = value.get("merged_at")
    if (type(number) is not int or number < 1 or not isinstance(title, str)
            or state not in ("open", "closed") or not isinstance(head, str)
            or OID.fullmatch(head) is None or not isinstance(updated, str) or not updated):
        raise ValueError("invalid pull request fields")
    if merged is not None and (not isinstance(merged, str) or not merged):
        raise ValueError("invalid merge time")

    is_merged = state == "closed" and merged is not None
    return {
        "repo": name,
        "code": f"pr-{number}",
        "title": title,
        "state": "reported" if state == "open" or is_merged else "unknown",
        "kind": "pr",
        "origin_kind": "github_pr",
        "source": "GitHub PR",
        "head_commit": head,
        "updated_at": updated,
        "merged_at": merged,
        "observed": merged if is_merged else updated,
        "provider": None,
        "platform": None,
        "executor": None,
        "model": None,
        "acceptance_eligible": False,
    }


def _fetch_repo(name, run=subprocess.run, gh_binary=None):
    if not isinstance(name, str) or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", name) is None:
        raise ValueError("invalid repo")
    binary = gh_binary or next((path for path in ("/opt/homebrew/bin/gh", "/usr/local/bin/gh")
                                if Path(path).is_file()), None)
    if binary is None:
        raise ValueError("missing local gh")
    env = {key: os.environ[key] for key in ("HOME", "TMPDIR", "LANG", "USER") if key in os.environ}
    env.update(PATH="/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin", GH_PROMPT_DISABLED="1",
               GH_NO_UPDATE_NOTIFIER="1", GH_NO_EXTENSION_UPDATE_NOTIFIER="1")
    endpoint = f"repos/{OWNER}/{name}/pulls?state=all&per_page=100"
    projection = "[.[] | {number: .number, title: .title, state: .state, " \
        "updated_at: .updated_at, merged_at: .merged_at, head: {sha: .head.sha}}]"
    result = run([binary, "api", "--hostname", "github.com", "--paginate", "--method", "GET",
                  "--jq", projection, endpoint], env=env, stdin=subprocess.DEVNULL,
                 capture_output=True, timeout=FETCH_SECONDS, check=True)
    raw = result.stdout
    if isinstance(raw, bytes):
        if len(raw) > 8_000_000:
            raise ValueError("response too large")
        raw = raw.decode("utf-8")
    elif not isinstance(raw, str) or len(raw.encode("utf-8")) > 8_000_000:
        raise ValueError("invalid response")
    pages = []
    decoder = json.JSONDecoder()
    offset = 0
    while offset < len(raw):
        while offset < len(raw) and raw[offset].isspace():
            offset += 1
        if offset == len(raw):
            break
        page, offset = decoder.raw_decode(raw, offset)
        if not isinstance(page, list):
            raise ValueError("invalid pull request page")
        pages.append(page)
    pulls = {}
    for page in pages:
        for item in page:
            row = _pull_row(name, item)
            number = int(row["code"][3:])
            previous = pulls.get(number)
            if previous is not None and previous != row:
                raise ValueError("conflicting duplicate pull request")
            pulls[number] = row
    return [pulls[number] for number in sorted(pulls)]


def collect(repos, fetch_fn=_fetch_repo):
    """Fetch every configured repo, keeping an explicit failure for any failed read."""
    names = tuple(dict.fromkeys(repos))
    if not names:
        return {"format": 1, "source": "GitHub PR", "repos": [], "rows": []}

    with ThreadPoolExecutor(max_workers=min(7, len(names))) as executor:
        futures = {name: executor.submit(fetch_fn, name) for name in names}
        statuses = []
        rows = []
        for name in names:
            try:
                repo_rows = futures[name].result()
            except Exception:
                statuses.append({"repo": name, "status": "failed", "count": None,
                                 "error": "read_failed"})
                continue
            statuses.append({"repo": name, "status": "ok", "count": len(repo_rows)})
            rows.extend(repo_rows)

    return {"format": 1, "source": "GitHub PR", "repos": statuses, "rows": rows}


def serialize(document):
    """Return deterministic UTF-8 JSON bytes with stable key and row ordering."""
    return (json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private-dir", required=True, type=Path)
    args = parser.parse_args(argv)
    started = time.monotonic()
    repos = load_repos(args.private_dir)
    document = collect(repos)
    output = args.private_dir / OUTPUT_FILE
    write_private(document, output)
    elapsed = time.monotonic() - started
    counts = ", ".join(f"{item['repo']}={item['count']}" for item in document["repos"])
    failures = [item["repo"] for item in document["repos"] if item["status"] != "ok"]
    print(f"output={output} {counts} elapsed_seconds={elapsed:.2f}")
    if failures:
        print("failed=" + ",".join(failures))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
