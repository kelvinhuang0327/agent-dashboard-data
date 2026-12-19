#!/usr/bin/env python3
"""Offline, read-only dashboard contract. Valid data is NOT approval or live evidence."""
import argparse
import json
import math
import re
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/dashboard.json"
SCHEMA = ROOT / "schema/dashboard.schema.json"
OPEN = {"pending", "pending_acceptance", "blocked"}
PRIORITIES = ("high", "medium", "low")


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _finite(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("nonfinite number")
    return number


def load_data(path):
    return json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=_unique,
                      parse_constant=_finite, parse_float=_finite)


def _stamp(value):
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
                        r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])", value):
        raise ValueError("expected timestamp with timezone")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _shape(value, rule, path, defs, errors):
    """Check the structural subset used here; conditional/cross-field rules below.

    Only this repository's schema is read; no network or document-provided refs.
    This is deliberately not a general-purpose JSON Schema implementation.
    """
    if "$ref" in rule:
        rule = defs[rule["$ref"].split("/")[-1]]
    if "const" in rule and (type(value) is not type(rule["const"]) or value != rule["const"]):
        errors.append(f"{path}: wrong constant")
    if "enum" in rule and value not in rule["enum"]:
        errors.append(f"{path}: invalid choice")
    kinds = rule.get("type", [])
    if isinstance(kinds, str):
        kinds = [kinds]
    kind = {str: "string", int: "integer", float: "number", bool: "boolean",
            dict: "object", list: "array", type(None): "null"}.get(type(value))
    if kinds and kind not in kinds and not (kind == "integer" and "number" in kinds):
        errors.append(f"{path}: expected {' or '.join(kinds)}")
        return
    if isinstance(value, dict):
        for key in rule.get("required", []):
            if key not in value:
                errors.append(f"{path}.{key}: missing")
        for key, item in value.items():
            field = rule.get("properties", {}).get(key, rule.get("additionalProperties"))
            if field is False:
                errors.append(f"{path}.{key}: unexpected")
            elif field:
                _shape(item, field, f"{path}.{key}", defs, errors)
    elif isinstance(value, list):
        if len(value) < rule.get("minItems", 0):
            errors.append(f"{path}: too few items")
        if rule.get("uniqueItems") and len({json.dumps(x, sort_keys=True) for x in value}) != len(value):
            errors.append(f"{path}: duplicate items")
        if "items" in rule:
            for i, item in enumerate(value):
                _shape(item, rule["items"], f"{path}[{i}]", defs, errors)
    elif isinstance(value, str):
        if "pattern" in rule:
            pattern = rule["pattern"]
            match = re.fullmatch if pattern.startswith("^") else re.search
            if not match(pattern, value):
                errors.append(f"{path}: malformed or blank")
        try:
            if rule.get("format") == "date-time":
                _stamp(value)
            if rule.get("format") == "date" and date.fromisoformat(value).isoformat() != value:
                raise ValueError()
        except ValueError:
            errors.append(f"{path}: invalid {rule['format']}")
    elif kind in ("integer", "number"):
        if ((kind == "number" and not math.isfinite(value)) or
                value < rule.get("minimum", value) or value > rule.get("maximum", value)):
            errors.append(f"{path}: out of range")


def _duplicates(items, label, errors):
    for key, count in Counter(items).items():
        if count > 1:
            errors.append(f"{label}: duplicate {key}")


def _progress(metrics, updated, errors):
    _duplicates((m["id"] for m in metrics), "progress.metrics.id", errors)
    for m in metrics:
        here = "progress." + m["id"]
        if date.fromisoformat(m["as_of"]) > updated.date():
            errors.append(f"{here}.as_of: after snapshot")
        done, total = m["done"], m["total"]
        percent = Decimal(str(m["percent"]))
        if total is not None:
            if done is None or done > total:
                errors.append(f"{here}.done: missing or greater than total")
            elif (Decimal(done) * 100 / total).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP) != percent:
                errors.append(f"{here}.percent: expected done/total rounded to 0.1%")
        elif done == 0 and percent != 0:
            errors.append(f"{here}.percent: not zero with zero completed")
        elif m["confidence"] == "confirmed" and percent != 0:
            errors.append(f"{here}.total: cannot confirm nonzero percent without a denominator")


def _decision(d, rev, updated, owner, repos, errors):
    key = d["id"]
    opts = [o["id"] for o in d["options"]]
    _duplicates(opts, key + ".options.id", errors)
    if d["recommendation"] not in opts:
        errors.append(f"{key}.recommendation: not an option")
    if d["decision_file"] != f"decisions/{key}.md":
        errors.append(f"{key}.decision_file: not canonical")
    if d["repo"] is not None and d["repo"] not in repos:
        errors.append(f"{key}.repo: unknown repository")
    if d["status"] == "decided":
        if d["result"] not in opts:
            errors.append(f"{key}.result: not an option")
        for field in ("decided_by", "decided_at", "authorization_scope", "evidence"):
            if not d[field]:
                errors.append(f"{key}.{field}: required for decided")
    elif d["status"] in OPEN:
        for field in ("result", "decided_by", "decided_at"):
            if d[field] is not None:
                errors.append(f"{key}.{field}: open decision cannot assert a ruling")
    elif d["result"] is not None and d["result"] not in opts:
        # v2.1 recorded this transition as a result, not an executable choice.
        if not (rev == "2.1" and key == "mac-batch" and d["result"] == "split-into-4"):
            errors.append(f"{key}.result: unknown superseded result")
    if d["decided_at"] and _stamp(d["decided_at"]) > updated:
        errors.append(f"{key}.decided_at: after snapshot")
    if d["owner_action_required"] and d["status"] not in OPEN:
        errors.append(f"{key}.owner_action_required: terminal record")
    if (d["claimed_by"] is None) != (d["claim_expires_at"] is None):
        errors.append(f"{key}.claimed_by/claim_expires_at: incomplete pair")
    if d["status"] == "superseded" and d["claimed_by"]:
        errors.append(f"{key}.claimed_by: superseded record")
    if rev == "2.2":
        required = ["approval"]
        if d.get("approval") is not None:
            required.extend(["target_repos", "option_actions"])
        for field in required:
            if field not in d:
                errors.append(f"{key}.{field}: missing for v2.2")
        if d["status"] == "superseded" and any(d[k] is not None for k in
                                               ("result", "decided_at", "decided_by", "authorization_scope")):
            errors.append(f"{key}: superseded ruling must be archived outside active fields")
    if d["decided_by"] is None and d.get("decider_model") not in (None, "unknown"):
        errors.append(f"{key}.decider_model: no decider")
    if d.get("live_checks") and not d["must_recheck_live"]:
        errors.append(f"{key}.live_checks: conflicts with must_recheck_live")
    if "target_repos" in d:
        targets = [x if "/" in x else owner + "/" + x for x in d["target_repos"]]
        _duplicates(targets, key + ".target_repos", errors)
        if set(targets) - {f"{owner}/{r}" for r in repos}:
            errors.append(f"{key}.target_repos: outside snapshot scope")
        if d["repo"] and f"{owner}/{d['repo']}" not in targets:
            errors.append(f"{key}.target_repos: missing primary repo")
    if "option_actions" in d and set(d["option_actions"]) != set(opts):
        errors.append(f"{key}.option_actions: must map exactly the option IDs")
    a = d.get("approval")
    if a is not None:
        if (rev != "2.2" or not d.get("target_repos") or d["status"] != "decided" or a["decision_id"] != key or
                a["result"] != d["result"] or a["action"] != d.get("option_actions", {}).get(d["result"])):
            errors.append(f"{key}.approval: not bound to a decided option and action")
        approved = _stamp(a["approved_at"])
        if (not d["decided_at"] or not _stamp(d["decided_at"]) <= approved <= updated
                or approved >= _stamp(a["expires_at"])):
            errors.append(f"{key}.approval: inconsistent timestamps")


def _graph(rows, blocked, errors):
    for entry in blocked:
        for ref in entry.get("decision_ids", []):
            if ref not in rows or rows[ref]["status"] == "superseded":
                errors.append(f"blocked.decision_ids: missing or superseded {ref}")
    for key, d in rows.items():
        for field, reverse in (("depends_on", "blocks"), ("blocks", "depends_on"),
                               ("supersedes", "superseded_by"), ("superseded_by", "supersedes")):
            for other in d[field]:
                if other == key or other not in rows:
                    errors.append(f"{key}.{field}: invalid reference {other}")
                elif key not in rows[other][reverse]:
                    errors.append(f"{key}.{field}: missing reciprocal {other}.{reverse}")
        if d["superseded_by"] and d["status"] != "superseded":
            errors.append(f"{key}.superseded_by: record is not superseded")
        if d["status"] != "superseded" and any(rows.get(x, {}).get("status") == "superseded"
                                               for x in d["depends_on"]):
            errors.append(f"{key}.depends_on: superseded prerequisite")
        seen = {}
        for req in d.get("requires", []):
            other = req["decision_id"]
            options = rows.get(other, {}).get("options", [])
            if other not in d["depends_on"] or req["result"] not in {o["id"] for o in options}:
                errors.append(f"{key}.requires: invalid prerequisite or option {other}")
            if seen.setdefault(other, req["result"]) != req["result"]:
                errors.append(f"{key}.requires: conflicting results for {other}")
    for field in ("depends_on", "supersedes"):
        try:
            tuple(TopologicalSorter({k: d[field] for k, d in rows.items()}).static_order())
        except CycleError as exc:
            errors.append(f"{field}: cycle {exc.args[1]}")


def _derived(data, defs, errors):
    ds = data["decisions"]
    counts = Counter(d["status"] for d in ds)
    counts.update(total=len(ds), owner_action_required=sum(d["owner_action_required"] for d in ds))
    for k in defs["summary"]["required"]:
        if data["decisions_summary"][k] != counts[k]:
            errors.append(f"decisions_summary.{k}: incorrect count")
    fields = defs["pending"]["required"]
    expected = [d for d in sorted(ds, key=lambda d: PRIORITIES.index(d["priority"])) if d["status"] in OPEN]
    def project(rows):
        return [{k: d[k] for k in fields} for d in rows]
    if project(data["pending_decisions"]) != project(expected):
        errors.append("pending_decisions: projection does not match decisions")


def validate(data, check_derived=True):
    """Return errors, never mutate input. False skips generated fields during rebuilding."""
    schema = load_data(SCHEMA)
    defs = schema["$defs"]
    retired = {"decisions_updated_at", "decision_counts", "decided_decisions", "superseded_keys"}
    present = retired & data.keys() if isinstance(data, dict) else set()
    errors = [f"$.{key}: retired root field; decisions[] is canonical"
              for key in sorted(present)]
    if not check_derived:
        for k in ("pending_decisions", "decisions_summary"):
            schema["required"].remove(k)
            del schema["properties"][k]
    _shape(data, schema, "$", defs, errors)
    if errors:
        return errors
    updated = _stamp(data["updated_at"])
    if not timedelta(0) < _stamp(data["stale_at"]) - updated <= timedelta(hours=1):
        errors.append("stale_at: must be within one hour after updated_at")
    _progress(data["progress"]["metrics"], updated, errors)
    repos = {r["name"] for r in data["repos"]}
    _duplicates((r["name"].lower() for r in data["repos"]), "repos.name", errors)
    owner = data["owner"]
    for r in data["repos"]:
        url = f"https://github.com/{owner}/{r['name']}"
        if r["url"] != url:
            errors.append(f"{r['name']}.url: repository mismatch")
        _duplicates((p["number"] for p in r["open_prs"]), r["name"] + ".number", errors)
        for p in r["open_prs"]:
            if p["url"] != f"{url}/pull/{p['number']}":
                errors.append(f"{r['name']}.open_prs.url: PR mismatch")
    _duplicates((d["id"] for d in data["decisions"]), "decisions.id", errors)
    for d in data["decisions"]:
        _decision(d, data["schema_revision"], updated, owner, repos, errors)
    _graph({d["id"]: d for d in data["decisions"]}, data["blocked"], errors)
    if check_derived:
        _derived(data, defs, errors)
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATA)
    args = parser.parse_args()
    try:
        data = load_data(args.data)
        errors = validate(data)
    except (OSError, ValueError, RecursionError) as exc:
        print(f"invalid dashboard: {exc}", file=sys.stderr)
        return 2
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print(f"valid v{data['schema_revision']}: {len(data['decisions'])} decisions (offline only)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
