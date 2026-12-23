#!/usr/bin/env python3
"""Safely import legacy Muse decision snapshots into decisions[]."""
import argparse
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

if __package__:
    from . import desk_snapshot, generate
    from .validate import load_data, validate
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from tools import desk_snapshot, generate
    from tools.validate import load_data, validate

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DASHBOARD = ROOT / "data/dashboard.json"
DEFAULT_MAP = ROOT / "data/legacy-key-map.json"

NO_CHANGE = "沒有變化"
SAFE_UPDATE = "可安全更新"
CONFLICT = "與現有裁定衝突"
SPLIT = "一對多需人工拆分"
UNKNOWN = "未知 key"
CATEGORIES = (NO_CHANGE, SAFE_UPDATE, CONFLICT, SPLIT, UNKNOWN)


def stamp(value):
    if not isinstance(value, str):
        raise ValueError("timestamp must be a string")
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    result = datetime.fromisoformat(text)
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("timestamp must include a timezone")
    return result


def _nonempty_text(value):
    return isinstance(value, str) and bool(value.strip())


def _legacy_items(legacy):
    if not isinstance(legacy, dict):
        raise ValueError("legacy input must be a JSON object")
    stamp(legacy.get("updated_at"))
    result = []
    seen = set()
    for collection, expected_status in (("pending_decisions", "pending"),
                                        ("decided_decisions", "decided")):
        rows = legacy.get(collection)
        if not isinstance(rows, list):
            raise ValueError(f"{collection} must be an array")
        for index, row in enumerate(rows):
            if not isinstance(row, dict):
                raise ValueError(f"{collection}[{index}] must be an object")
            key = row.get("key")
            if not _nonempty_text(key):
                raise ValueError(f"{collection}[{index}].key is missing")
            if key in seen:
                raise ValueError(f"duplicate legacy key: {key}")
            seen.add(key)
            if row.get("status") != expected_status:
                raise ValueError(f"{key}: wrong status in {collection}")
            if expected_status == "pending":
                for field in ("title", "detail", "recommendation", "options"):
                    if field not in row:
                        raise ValueError(f"{key}: missing legacy field {field}")
                stamp(row.get("updated_at"))
            else:
                for field in ("title", "choice"):
                    if field not in row:
                        raise ValueError(f"{key}: missing legacy field {field}")
                stamp(row.get("decided_at"))
            result.append((key, expected_status, row))
    return result


def _targets(key, explicit, current_ids):
    value = explicit.get(key, [key] if key in current_ids else [])
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not all(_nonempty_text(x) for x in value):
        raise ValueError(f"invalid key map entry for {key}")
    if len(value) != len(set(value)):
        raise ValueError(f"duplicate target id in key map for {key}")
    return value


def _choice_id(choice, decision):
    if not isinstance(choice, str):
        return None, "choice is not text"
    matches = set()
    for option in decision["options"]:
        if choice == option["id"] or choice == option["label"]:
            matches.add(option["id"])
    if len(matches) != 1:
        if not matches:
            return None, "choice does not match an option id or label"
        return None, "choice matches multiple option ids"
    return next(iter(matches)), ""


def _manual_fields(row):
    missing = []
    for field in ("decided_by", "authorization_scope"):
        if not _nonempty_text(row.get(field)):
            missing.append(field)
    evidence = row.get("evidence")
    if not isinstance(evidence, list) or not evidence or any(not _nonempty_text(x) for x in evidence):
        missing.append("evidence")
    if row.get("owner_action_required") is not False:
        missing.append("owner_action_required=false")
    return missing


def classify(legacy, dashboard, key_map):
    """Return one classification per old row and an in-memory candidate dashboard."""
    items = _legacy_items(legacy)
    explicit = key_map
    if not isinstance(explicit, dict):
        raise ValueError("legacy key map must be an object")
    rows = dashboard.get("decisions")
    if not isinstance(rows, list):
        raise ValueError("dashboard decisions must be an array")
    by_id = {row.get("id"): row for row in rows if isinstance(row, dict)}
    if len(by_id) != len(rows):
        raise ValueError("dashboard has invalid or duplicate decision ids")
    dashboard_time = stamp(dashboard["updated_at"])
    candidate = json.loads(json.dumps(dashboard, ensure_ascii=False))
    candidate_by_id = {row["id"]: row for row in candidate["decisions"]}
    reports = []

    for key, source_status, source in items:
        target_ids = _targets(key, explicit, set(by_id))
        item = {"key": key, "targets": target_ids, "classification": None,
                "reason": "", "manual_fields": [], "changed": False}
        if not target_ids:
            item["classification"] = UNKNOWN
            item["reason"] = "no explicit mapping or same-name v2.2 decision"
            reports.append(item)
            continue
        if len(target_ids) > 1:
            item["classification"] = SPLIT
            item["reason"] = "one legacy item maps to multiple current decisions"
            reports.append(item)
            continue
        target_id = target_ids[0]
        target = by_id.get(target_id)
        if target is None:
            item["classification"] = UNKNOWN
            item["reason"] = f"mapped decision id does not exist: {target_id}"
            reports.append(item)
            continue

        if source_status == "pending":
            if target["status"] == "pending":
                item["classification"] = NO_CHANGE
                item["reason"] = "legacy row is still pending; it carries no ruling to import"
            else:
                item["classification"] = CONFLICT
                item["reason"] = f"current decision is already {target['status']}"
            reports.append(item)
            continue

        result, choice_reason = _choice_id(source.get("choice"), target)
        if target["status"] == "decided":
            if result is not None and result == target["result"]:
                item["classification"] = NO_CHANGE
                item["reason"] = "the same option is already recorded as decided"
            else:
                item["classification"] = CONFLICT
                item["reason"] = choice_reason or "legacy choice differs from existing result"
            reports.append(item)
            continue
        if target["status"] != "pending":
            item["classification"] = CONFLICT
            item["reason"] = f"current decision is {target['status']} and cannot be reopened or replaced"
            reports.append(item)
            continue
        if result is None:
            item["classification"] = CONFLICT
            item["reason"] = choice_reason
            reports.append(item)
            continue
        if stamp(source["decided_at"]) <= dashboard_time:
            item["classification"] = CONFLICT
            item["reason"] = "ruling timestamp is not newer than the current dashboard"
            reports.append(item)
            continue
        missing = _manual_fields(source)
        if missing:
            item["classification"] = CONFLICT
            item["manual_fields"] = missing
            item["reason"] = "manual handling required; source omits required v2.2 ruling fields"
            reports.append(item)
            continue

        updated = candidate_by_id[target_id]
        updated["status"] = "decided"
        updated["result"] = result
        updated["decided_at"] = source["decided_at"]
        updated["decided_by"] = source["decided_by"]
        updated["authorization_scope"] = source["authorization_scope"]
        updated["evidence"] = source["evidence"]
        updated["owner_action_required"] = False
        item["classification"] = SAFE_UPDATE
        item["reason"] = "new, unique choice with required ruling metadata"
        item["changed"] = True
        reports.append(item)

    return reports, candidate


def _advance_snapshot_time(candidate, input_time):
    candidate["updated_at"] = input_time
    old_stale = stamp(candidate["stale_at"])
    new_updated = stamp(input_time)
    if not timedelta(0) < old_stale - new_updated <= timedelta(hours=1):
        candidate["stale_at"] = (new_updated + timedelta(hours=1)).isoformat(timespec="seconds")


def _atomic_replace(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as tmp:
            temp_path = Path(tmp.name)
            tmp.write(content)
            tmp.flush()
            os.fsync(tmp.fileno())
        temp_path.chmod(0o644)
        os.replace(str(temp_path), str(path))
    except BaseException:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
        raise


def write_candidate(root, candidate):
    """Generate and validate in a private stage, then publish with rollback."""
    root = Path(root).resolve()
    generate.derive(candidate)
    errors = validate(candidate)
    if errors:
        raise ValueError("candidate invalid: " + "; ".join(errors))
    with tempfile.TemporaryDirectory(prefix=".import-sync-stage-", dir=str(root)) as temp:
        stage = Path(temp)
        # TemporaryDirectory already creates the destination directory.
        # Copy only inputs consumed by the offline generator.
        for name in ("data", "decisions", "schema", "tools", "views"):
            source = root / name
            if source.exists():
                shutil.copytree(source, stage / name)
        readme = root / "README.md"
        if readme.exists():
            shutil.copy2(readme, stage / "README.md")
        staged_dashboard = stage / "data/dashboard.json"
        staged_dashboard.write_text(generate.encode(candidate), encoding="utf-8")
        if generate.sync(stage, False) != 0:
            raise ValueError("staged generator rejected candidate")
        generated = generate.build(stage)

        outputs = {}
        for staged_path, content in generated.items():
            rel = staged_path.relative_to(stage)
            destination = root / rel
            generate.safe(destination)
            outputs[destination] = content.encode("utf-8")
        # The shared snapshot embeds the decisions, so it is published or rolled back with them.
        for name, content in desk_snapshot.shared_files(desk_snapshot.package(stage)).items():
            destination = root / "views/shared" / name
            if destination.parent.is_symlink():
                raise ValueError("unexpected output path")
            outputs[generate.safe(destination)] = content.encode("utf-8")
        dashboard_path = root / "data/dashboard.json"
        if dashboard_path not in outputs:
            raise ValueError("generator did not produce data/dashboard.json")
        changed = {path: payload for path, payload in outputs.items()
                   if not path.exists() or path.read_bytes() != payload}
        originals = {path: path.read_bytes() if path.exists() else None for path in changed}
        order = sorted((path for path in changed if path != dashboard_path), key=str)
        if dashboard_path in changed:
            order.append(dashboard_path)
        replaced = []
        try:
            for path in order:
                _atomic_replace(path, changed[path])
                replaced.append(path)
        except BaseException:
            for path in reversed(replaced):
                previous = originals[path]
                if previous is None:
                    path.unlink(missing_ok=True)
                else:
                    _atomic_replace(path, previous)
            raise
        return len(changed)


def report_text(reports):
    counts = {category: 0 for category in CATEGORIES}
    lines = []
    for row in reports:
        counts[row["classification"]] += 1
        targets = ", ".join(row["targets"]) or "—"
        extra = f"; manual fields: {', '.join(row['manual_fields'])}" if row["manual_fields"] else ""
        lines.append(f"{row['key']} → {targets}: {row['classification']} — {row['reason']}{extra}")
    lines.append("分類統計：" + "；".join(f"{name} {counts[name]}" for name in CATEGORIES))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("legacy", type=Path, help="legacy Muse dashboard JSON")
    parser.add_argument("--dashboard", type=Path, default=DEFAULT_DASHBOARD)
    parser.add_argument("--key-map", type=Path, default=DEFAULT_MAP)
    parser.add_argument("--write", action="store_true", help="publish safe decisions and regenerate views")
    parser.add_argument("--report-only", action="store_true", help="classify historical input without freshness rejection")
    args = parser.parse_args(argv)
    if args.write and args.report_only:
        parser.error("--write and --report-only cannot be combined")
    try:
        legacy = load_data(args.legacy)
        dashboard = load_data(args.dashboard)
        key_map = load_data(args.key_map)
        input_time = stamp(legacy["updated_at"])
        dashboard_time = stamp(dashboard["updated_at"])
        if input_time < dashboard_time and not args.report_only:
            print(f"REJECTED: input updated_at {legacy['updated_at']} is older than dashboard {dashboard['updated_at']}; no files changed")
            return 2
        reports, candidate = classify(legacy, dashboard, key_map)
        print(report_text(reports))
        if args.write:
            if not any(row["changed"] for row in reports):
                print("No safe updates; no files changed")
                return 0
            _advance_snapshot_time(candidate, legacy["updated_at"])
            written = write_candidate(args.dashboard.resolve().parent.parent, candidate)
            print(f"Generated {written} changed files")
        elif not args.report_only:
            print("Dry run only; pass --write to publish safe updates")
        return 0
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
        print(f"REJECTED: {exc}; no files changed", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
