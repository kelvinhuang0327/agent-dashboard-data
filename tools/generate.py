#!/usr/bin/env python3
"""Generate local read-only views. --check compares bytes, never live status."""
import argparse
import hashlib
import html
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

if __package__:
    from .validate import load_data, validate
else:
    from validate import load_data, validate

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data/dashboard.json"
# A pre-generator receipt already tracked by the base commit. Preserve its
# exact bytes; every other unrecognized page still fails consistency checks.
ARCHIVED_DECISION_SHA256 = {
    "decisions/2026-12-17-merge-gate-a-and-key-custody-a.md":
        "85659b8826c844c0c607cbba9f21cba0de3977cb9bd7fbe8c4a268912a90de33",
}
PRIO = {"high": 0, "medium": 1, "low": 2}
ACTIVE = ("pending", "pending_acceptance", "blocked")
LEGACY = ("id", "question", "recommendation", "priority", "owner_action_required",
          "status", "repo", "options", "detail", "updated_at")
VIEW = ("id", "question", "status", "priority", "live_checks", "owner_action_required", "repo",
        "target_repos", "options", "recommendation", "decision_file", "next_step",
        "depends_on", "blocks", "claimed_by", "claim_expires_at", "review_after",
        "must_recheck_live", "confidence", "requires", "option_actions")
FILTERS = {
    "owner": lambda d: d["owner_action_required"],
    "coordinator": lambda d: True,
    "acceptance": lambda d: d["status"] == "pending_acceptance",
}


def summary(ds):
    counts = {k: 0 for k in ("decided", *ACTIVE, "superseded")}
    for row in ds:
        counts[row["status"]] += 1
    return dict(counts, total=len(ds), owner_action_required=sum(
        row["owner_action_required"] is True for row in ds))


def active(ds):
    return sorted((x for x in ds if x["status"] in ACTIVE),
                  key=lambda x: PRIO[x["priority"]])


def pending(ds):
    return [dict({k: x[k] for k in LEGACY if k in x}, key=x["id"],
                 item=x["question"], title=x["question"]) for x in active(ds)]


def derive(data):
    """Rebuild every decision projection, never update a timestamp or grant."""
    ds = data["decisions"]
    by_id = {}
    for row in ds:
        key = row["id"]
        if (not re.fullmatch("[a-z0-9-]+", key) or key in by_id
                or row["decision_file"] != f"decisions/{key}.md"):
            raise ValueError("duplicate/invalid id or decision_file")
        by_id[key] = row
        row["blocks"] = []
    for row in ds:
        for dep in row["depends_on"]:
            if dep not in by_id:
                raise ValueError("unknown dependency")
            by_id[dep]["blocks"].append(row["id"])
    data["decisions_summary"] = summary(ds)
    data["pending_decisions"] = pending(ds)
    return data


def encode(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, indent=1) + "\n"


def md(value):
    """Escape all dynamic Markdown table cells and free text."""
    if value is None or value == [] or value == "":
        return "—"
    if isinstance(value, list):
        return ", ".join(map(md, value))
    if isinstance(value, dict):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True)
    text = html.escape(" ".join(str(value).split()), quote=False)
    return re.sub(r"[\\|\[\]`*_~@]", lambda m: f"&#{ord(m[0])};", text)


def stamp(data, digest):
    return (f"v{md(data['schema_revision'])} · {md(data['updated_at'])} "
            f"· 自 **{md(data['stale_at'])}** 起過期（含）\n\n"
            f"`data/dashboard.json` SHA-256: `{digest}`")


def decision_md(row, header):
    lines = [f"# {row['id']}", "", header, "",
             "唯讀快照。建議、認領及歷史結果皆不構成本次執行授權。", ""]
    for k in ("status", "priority", "repo", "target_repos", "question", "options",
              "recommendation", "option_actions", "result", "owner_action_required",
              "decided_by", "decider_model", "recorded_by", "recorder_model", "model", "decided_at",
              "authorization_scope", "confidence", "requires", "depends_on",
              "blocks", "supersedes", "superseded_by", "claimed_by",
              "claim_expires_at", "review_after", "must_recheck_live", "live_checks", "next_step"):
        if k in row:
            value = row[k]
            if k == "options":
                value = [f"{o['id']}: {o['label']}" for o in value]
            lines.append(f"- `{k}`: {md(value)}")
    lines += ["", "## Evidence", ""]
    lines.extend(f"- {md(x)}" for x in row["evidence"])
    if not row["evidence"]:
        lines.append("尚未提供。")
    return "\n".join(lines) + "\n"


def views(data, digest):
    rows = active(data["decisions"])
    for name, pick in FILTERS.items():
        decisions = [{k: row[k] for k in VIEW if k in row} for row in rows if pick(row)]
        yield name, {
            "view": name, "read_only": True, "data_sha256": digest,
            "schema_revision": data["schema_revision"], "updated_at": data["updated_at"],
            "stale_at": data["stale_at"], "must_recheck_live": data["must_recheck_live"],
            "count": len(decisions), "decisions": decisions,
        }

    yield "legacy", {
        "view": "legacy", "read_only": True, "data_sha256": digest,
        "schema_revision": data["schema_revision"], "updated_at": data["updated_at"],
        "stale_at": data["stale_at"], "must_recheck_live": data["must_recheck_live"],
        "key_namespace": "current_decision_id_not_historical_key",
        "decisions_updated_at": None,
        "decision_counts": data["decisions_summary"],
        "pending_decisions": data["pending_decisions"],
        "decided_decisions": [dict({k: row[k] for k in (
            "id", "question", "repo", "status", "result", "decided_at", "decided_by",
            "recorded_by", "model", "decider_model", "recorder_model") if k in row},
            key=row["id"], title=row["question"], item=row["question"])
            for row in data["decisions"] if row["status"] == "decided"],
        "superseded_keys": [r["id"] for r in data["decisions"] if r["status"] == "superseded"],
        "progress": legacy_progress(data["progress"]["metrics"]),
    }


def legacy_progress(metrics):
    by_id = {m["id"]: m for m in metrics}
    result = {"metrics": metrics}
    if "seven-repo-88" in by_id:
        m = by_id["seven-repo-88"]
        result["seven_repo_88_items"] = dict(
            {k: m[k] for k in ("done", "total", "percent")}, note=m["definition"])
    for key, metric in (("msa_success_plan_percent_approx", "msa-success-plan"),
                        ("p2_replay_percent", "p2-replay")):
        if metric in by_id:
            result[key] = by_id[metric]["percent"]
    return result


def link(row):
    return f"[{row['id']}]({row['decision_file']})"


def decision_tables(data):
    ds, s = data["decisions"], data["decisions_summary"]
    rows = active(ds)
    lines = [
        f"共 **{s['total']}** 筆，其中已裁定 {s['decided']}、待裁定 {s['pending']}、"
        f"待驗收 {s['pending_acceptance']}、受阻 {s['blocked']}、被取代 {s['superseded']}。", "",
        f"[需 Owner 處理 {s['owner_action_required']}](views/owner.json) · "
        f"[協調者：全部未結 {len(rows)}](views/coordinator.json) · "
        f"[待驗收 {s['pending_acceptance']}](views/acceptance.json)（視圖有重疊，不可相加）", "",
        "唯讀快照。建議不等於核准，認領不等於授權；到期後只能參考歷史。"
        f"行動前必須重查：{md(data['must_recheck_live'])}。", "",
        "## 未結事項", "",
        "| 優先 | ID | 狀態 | 問題 | 建議（非核准） | 選項 | 需 Owner | 依賴 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for x in rows:
        options = md([o["id"] for o in x["options"]])
        lines.append(f"| {md(x['priority'])} | {link(x)} | {x['status']} | "
                     f"{md(x['question'])} | {md(x['recommendation'])} | {options} | "
                     f"{'是' if x['owner_action_required'] else '否'} | {md(x['depends_on'])} |")
    lines += ["", "## 裁定紀錄", "",
              "| ID | 狀態 | 結果 | 裁定者 | 裁定模型 | 登錄者 | 登錄模型 | 裁定時間 | 取代者 |",
              "|---|---|---|---|---|---|---|---|---|"]
    for x in ds:
        if x["status"] not in ACTIVE:
            cells = (x.get(k, "unknown") for k in ("status", "result", "decided_by", "decider_model",
                                                "recorded_by", "recorder_model", "decided_at", "superseded_by"))
            lines.append(f"| {link(x)} | " + " | ".join(map(md, cells)) + " |")
    return lines


def readme(data, header):
    lines = [
        "# agent-dashboard-data", "", header, "",
        "[任務與裁定總覽](views/shared/index.html) · [Mac 私人操作與共讀](docs/decision-desk.md)", "",
        "[裁定簡報](DECISIONS.md) · [任務回報紀錄](views/task-status.md) · [五來源唯讀看板](views/task-status.html)"
        "（下載後開啟） · [匯入與時效說明](docs/task-status.md)", "",
        *decision_tables(data),
    ]
    lines += ["", "## 進度（不同口徑不可合計）", "",
              "以下為來源所報數字，不代表獨立逐筆核帳通過。參見 [核帳工具](tools/progress.py) 與 [原始清單](data/progress-evidence.json)。", "",
              "| 指標 | 數值 | 定義 | 來源 | 截至 | 信心 |", "|---|---|---|---|---|---|"]
    for m in data["progress"]["metrics"]:
        value = f"{m['percent']}%"
        if m.get("total"):
            value = f"{m['done']}/{m['total']} ({value})"
        lines.append("| " + " | ".join(map(md, [m["label"], value, m["definition"],
                                                  m["source"], m["as_of"], m["confidence"]])) + " |")
    lines += ["", "## 儲存庫快照", ""]
    for repo in data["repos"]:
        nums = [f"#{p['number']}" for p in repo["open_prs"]]
        lines.append(f"- {md(repo['name'])}：{len(nums)} 筆開啟中 PR（{md(nums)}）")
    lines += ["", "## 核對說明", "", md(data["reconciliation"]), "",
              f"合併規則（快照）：{md(data.get('merge_gate'))}", "",
              "## 維護", "",
              "- 只由協調者編輯 [dashboard.json](data/dashboard.json) 的 `decisions[]` 和快照來源欄位。"
              "裁定者與登錄者分開記錄，模型無法確認時填 `unknown`。",
              "- `claimed_by` 僅是快照；[實驗租約](docs/local-coordination.md) 不代表執行授權。",
              "- `python3 tools/generate.py` 重建本頁、裁定簡報、個案、視圖及衍生欄位。"
              "`--check` 只比對本機產物，不會更新時間或查詢遠端狀態。",
              "- [讀取契約](docs/reader-compatibility.md) · [轉接檔](views/legacy.json) · [Schema](schema/dashboard.schema.json)"
              " · [CI 範本](docs/workflow-template-consistency.yml.txt)", ""]
    return "\n".join(lines)


def safe(path):
    if path.is_symlink() or path.parent.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(f"refusing unsafe path: {path.name}")
    return path


PRIVATE = re.compile(
    r"(?i)(?:/(?:Users|home|Volumes|private|tmp|var/folders)/|~[/\\]|[a-z]:\\Users\\"
    r"|(?:file|ssh|smb)://|[\w.+-]+@[\w.-]+\.[a-z]{2,}"
    r"|\b(?:gh[pousr]_|github_pat_|sk-)[\w-]{12,}|-----BEGIN [A-Z ]*PRIVATE KEY"
    r"|\b(?:password|access_token|api[_-]?key|secret|authorization)\s*[:=]\s*\S+"
    r"|\bbearer\s+[\w.-]{6,})"
)


def public_guard(data):
    """Reject obvious leaks before projecting. This is not a privacy audit."""
    def scan(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if re.fullmatch(r"(?i)(?:password|access_token|api[_-]?key|secret|token)", key):
                    raise ValueError("private field rejected")
                scan(key)
                scan(item)
        elif isinstance(value, list):
            for item in value:
                scan(item)
        elif isinstance(value, str) and PRIVATE.search(value):
            raise ValueError("possible private data rejected")
    scan(data)
    repos = {repo["name"] for repo in data["repos"]}
    repos.add("agent-dashboard-data")
    url = re.compile(r"https://github\.com/" + re.escape(data["owner"])
                     + r"/([A-Za-z0-9_.-]+)(?:/[A-Za-z0-9_.-]+)*(?:#[A-Za-z0-9_.-]+)?")
    for row in data["decisions"]:
        for ref in (word for line in row["evidence"] for word in line.split()):
            if re.search(r"(?i)(?://|(?:data|mailto|javascript):)", ref):
                match = url.fullmatch(ref)
                if not match or match[1] not in repos or "/../" in ref or "/./" in ref:
                    raise ValueError(f"{row['id']}: noncanonical evidence link")


def freshness(data, now):
    """Computed for readers, never persisted in an artifact or treated as approval."""
    start, stop = (datetime.fromisoformat(data[k].replace("Z", "+00:00"))
                   for k in ("updated_at", "stale_at"))
    if now < start:
        return "NOT_YET_VALID"
    return "STALE" if now >= stop else "WITHIN_TTL"


RETIRED = {"decided_decisions", "decision_counts", "decisions_updated_at", "superseded_keys"}


def restore_projection(root, data, *, previous=None):
    """Recover only an exact known snapshot with a legacy overlay, never merge rulings."""
    if not RETIRED.intersection(data):
        return data
    if previous is None:
        previous = load_data(safe(root / "views/legacy.json"))
    if (previous.get("view") != "legacy" or previous.get("read_only") is not True
            or previous.get("schema_revision") != data.get("schema_revision")
            or previous.get("stale_at") != data.get("stale_at")):
        raise ValueError("legacy overwrite: incompatible snapshot; reconcile manually")
    for field in RETIRED:
        data.pop(field, None)
    # The external write time is not a fresh observation. The previous clock
    # is admissible only if the *entire* regenerated source has its prior hash.
    data["updated_at"] = previous["updated_at"]
    if hashlib.sha256(encode(data).encode()).hexdigest() != previous["data_sha256"]:
        raise ValueError("legacy overwrite with source changes; reconcile manually")
    return data


def build(root=ROOT):
    root = Path(root).resolve()
    source = safe(root / "data/dashboard.json")
    data = restore_projection(root, derive(load_data(source)))
    public_guard(data)
    errors = validate(data)
    if errors:
        raise ValueError("; ".join(errors))
    body = encode(data)
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    header = stamp(data, digest)
    brief = ["# 裁定簡報", "", header, "",
             "本頁由 [decisions 陣列](data/dashboard.json) 產生。請勿將外部簡報或相容欄位寫回主檔。",
             "", *decision_tables(data), ""]
    files = {source: body, root / "README.md": readme(data, header),
             root / "DECISIONS.md": "\n".join(brief)}
    for x in data["decisions"]:
        if x["decision_file"] in ARCHIVED_DECISION_SHA256:
            raise ValueError("generated decision cannot replace archived evidence")
        files[root / x["decision_file"]] = decision_md(x, header)
    for name, payload in views(data, digest):
        files[root / "views" / f"{name}.json"] = encode(payload)
    for path in files:
        safe(path)
    return files


def sync(root, check):
    """Compare all outputs first. Never remove unrecognized pages."""
    files = build(root)
    extra = {p for pattern in ("decisions/*.md", "views/*.json")
             for p in root.glob(pattern) if p not in files}
    for path in tuple(extra):
        expected = ARCHIVED_DECISION_SHA256.get(path.relative_to(root).as_posix())
        if expected and hashlib.sha256(safe(path).read_bytes()).hexdigest() == expected:
            extra.remove(path)
    dirty = [p for p, content in files.items()
             if not p.exists() or p.read_bytes() != content.encode("utf-8")]
    if extra or (check and dirty):
        print("INCONSISTENT:", sorted(str(p.relative_to(root)) for p in set(dirty) | extra))
        return 1
    if not check:
        for path in dirty:
            path.parent.mkdir(exist_ok=True)
            with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
                tmp.write(files[path].encode("utf-8"))
            temp = Path(tmp.name)
            temp.chmod(0o644)
            temp.replace(path)
    data = json.loads(files[root / "data/dashboard.json"])
    print("consistent" if check else f"generated {len(files)} files ({len(dirty)} changed)")
    print(f"local only; {freshness(data, datetime.now(timezone.utc))}; stale_at={data['stale_at']}; remote state NOT checked")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="read-only local comparison")
    args = parser.parse_args()
    try:
        return sync(ROOT, args.check)
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
        print(f"INVALID: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
