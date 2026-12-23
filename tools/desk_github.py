"""Bounded read-only GitHub queries for the private Mac desk. No checkout or PR writes."""
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

from .desk_rounds import ERRORS, check_id
from .desk_snapshot import digest, package
from .generate import RETIRED, ROOT, derive, restore_projection
from .task_events import validate_event
from .task_status import canonical, unpack
from .validate import _finite, _stamp, _unique

OWNER = "kelvinhuang0327"
DASH = "agent-dashboard-data"
OID = re.compile("[0-9a-f]{40}")
NUMBER = re.compile(r"#([1-9][0-9]{0,8})\b")


def decode(text):
    return json.loads(text, object_pairs_hook=_unique, parse_float=_finite, parse_constant=_finite)


def query(fields):
    """Only fixed GraphQL queries. Do not pass tokens, files or arbitrary query text from a feed."""
    binary = next((p for p in ("/opt/homebrew/bin/gh", "/usr/local/bin/gh") if Path(p).is_file()), None)
    if not binary:
        raise ValueError("missing local gh")
    env = {k: os.environ[k] for k in ("HOME", "TMPDIR", "LANG", "USER") if k in os.environ}
    env.update(PATH="/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin", GH_PROMPT_DISABLED="1",
               GH_NO_UPDATE_NOTIFIER="1", GH_NO_EXTENSION_UPDATE_NOTIFIER="1")
    result = subprocess.run([binary, "api", "--hostname", "github.com", "graphql",
                             "-f", "query=query{" + " ".join(fields) + "}"],
                            env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=22, check=True)
    if len(result.stdout) > 8_000_000:
        raise ValueError("response too large")
    obj = decode(result.stdout)
    if obj.get("errors") or not isinstance(obj.get("data"), dict):
        raise ValueError("incomplete response")
    return obj["data"]


def field(i, name, selection):
    if not re.fullmatch("[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", name):
        raise ValueError("invalid repo")
    return f'r{i}:repository(owner:"{OWNER}",name:"{name}")' + "{nameWithOwner " + selection + "}"


def repo(data, i, name):
    result = data["r" + str(i)]
    if result["nameWithOwner"] != OWNER + "/" + name:
        raise ValueError("repository mismatch")
    return result


def blob(key, sha, file):
    if not OID.fullmatch(sha):
        raise ValueError("invalid commit")
    return f'{key}:object(expression:"{sha}:{file}")' + "{...on Blob{oid byteSize isTruncated text}}"


def blob_bytes(obj):
    raw = obj["text"].encode()
    oid = hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest()
    if obj["isTruncated"] or len(raw) > 1_000_000 or len(raw) != obj["byteSize"] or obj["oid"] != oid:
        raise ValueError("invalid blob")
    return raw


def content(obj):
    return decode(blob_bytes(obj))


def decisions(root, files, previous=None):
    source = content(files["board"])
    ledger = content(files["ledger"])
    if source.get("owner") != OWNER or source.get("schema_revision") != "2.2":
        raise ValueError("unexpected ledger")
    overlay = bool(RETIRED.intersection(source))
    raw = derive(source)
    if overlay:
        legacy = content(files["legacy"])
        if not isinstance(legacy, dict):
            raise ValueError("missing original projection")
        raw = restore_projection(root, raw, previous=legacy)
    # Rebuild all compatibility fields. A legacy write or poll cannot extend the original hour.
    current = package(root, raw=raw, ledger=ledger)
    baseline = package(root)
    for prior in (baseline, previous):
        if prior is None:
            continue
        old, new = prior["snapshot"], current["snapshot"]
        if _stamp(new["updated_at"]) < _stamp(old["updated_at"]):
            raise ValueError("older source")
        if (_stamp(new["updated_at"]) == _stamp(old["updated_at"])
                and _stamp(new["stale_at"]) > _stamp(old["stale_at"])):
            raise ValueError("changed deadline without observation")
    return raw, ledger, overlay


def tracked(items, feed, allowed):
    """Only explicit PR references in the matching repo. Never infer tasks from a PR."""
    numbers = {r: set() for r in allowed}
    refs = {}
    for row in items:
        name = row["repo"]
        if name in numbers and row["status"] in ("pending", "pending_acceptance", "blocked"):
            found = sorted(set(map(int, NUMBER.findall(row["question"]))))
            if found:
                numbers[name].update(found)
                refs[row["id"]] = [[name, n] for n in found]
    for row in (feed or {}).get("rows", []):
        for change in row.get("changes", []):
            match = re.match(r"^([A-Za-z0-9_.-]+) #([1-9]\d{0,8}) · ", change)
            if match and match[1] in numbers:
                numbers[match[1]].add(int(match[2]))
    return numbers, refs


def pull(row, number):
    if (row["number"] != number or row["state"] not in ("OPEN", "MERGED", "CLOSED")
            or not OID.fullmatch(row["headRefOid"]) or type(row["isDraft"]) is not bool):
        raise ValueError("pull request mismatch")
    info = {"number": number, "state": row["state"], "draft": row["isDraft"], "head": row["headRefOid"]}
    if "closedAt" in row:
        info.update(base=row["baseRefName"], base_sha=row["baseRefOid"], merged=row["merged"],
                    closed_at=row["closedAt"], merged_at=row["mergedAt"],
                    merge_sha=(row["mergeCommit"] or {}).get("oid"))
    return info


def fetch(names, feed, previous=None, root=ROOT):
    names = sorted(set(names) | {DASH})
    if len(names) > 60:
        raise ValueError("unexpected repository count")
    heads = query([field(i, name, 'defaultBranchRef{name target{oid}} pullRequests(states:OPEN){totalCount}')
                   for i, name in enumerate(names)])
    repos = {}
    for i, name in enumerate(names):
        row = repo(heads, i, name)
        ref = row["defaultBranchRef"]
        sha, count = ref["target"]["oid"], row["pullRequests"]["totalCount"]
        if not OID.fullmatch(sha) or type(count) is not int or count < 0:
            raise ValueError("invalid repository metadata")
        repos[name] = dict(sha=sha, branch=check_id(ref["name"]), open=count, pulls={})
    pin = repos[DASH]["sha"]
    if repos[DASH]["branch"] != "main":
        raise ValueError("wrong dashboard branch")
    sources = []
    for i, name in enumerate(names):
        selection = blob("handoff", repos[name]["sha"], "handoff.json")
        if name == DASH:
            selection += " " + " ".join([blob("board", pin, "data/dashboard.json"),
                                         blob("ledger", pin, "data/progress-evidence.json"),
                                         blob("legacy", pin, "views/legacy.json")])
        sources.append(field(i, name, selection))
    files = query(sources)
    dashboard = repo(files, names.index(DASH), DASH)
    raw, ledger, overlay = decisions(root, dashboard, previous)
    exports = {}
    warnings = []
    for i, name in enumerate(names):
        entry = repo(files, i, name)["handoff"]
        if entry is None:
            continue
        try:
            events = [canonical(e) for e in unpack(content(entry))]
            for e in events:
                validate_event(e)
                if e["repo"] != name:
                    raise ValueError("cross-repo handoff")
            exports[name] = {"events": events, "sha": repos[name]["sha"], "blob": entry["oid"]}
        except ERRORS:
            warnings.append(name + " 的 handoff.json 無法核對，未採用。")
    numbers, refs = tracked(raw["decisions"], feed, names)
    pairs = [(name, n) for name, values in numbers.items() for n in sorted(values)]
    if len(pairs) > 240:
        raise ValueError("too many pull requests")
    for start in range(0, len(pairs), 40):
        group = pairs[start:start + 40]
        result = query([field(i, name, ("pr:pullRequest(number:%d){number state isDraft headRefOid "
                                        "baseRefName baseRefOid merged closedAt mergedAt mergeCommit{oid}}") % n)
                        for i, (name, n) in enumerate(group)])
        for i, (name, n) in enumerate(group):
            row = repo(result, i, name)["pr"]
            if row is None:
                warnings.append(f"{name} #{n} 無法核對。")
            else:
                repos[name]["pulls"][str(n)] = pull(row, n)
    return dict(raw=raw, ledger=ledger, exports=exports, source=pin, repos=repos, refs=refs,
                overlay=overlay, decisions_sha=digest(raw["decisions"]), warnings=warnings)
