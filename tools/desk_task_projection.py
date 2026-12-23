"""Produce a deliberately limited local shareable view of verified task observations."""
import re

from .desk_rounds import clean
from .task_events import public_text


def text(value, fallback=""):
    if not isinstance(value, str):
        return fallback
    if value == "gemini-task-status-adapter":
        return value
    value = clean(value, 200)
    try:
        public_text(value)
        return value
    except ValueError:
        return fallback


def _revision(value):
    """Accept only a complete git object ID suitable for the public projection."""
    if not isinstance(value, str):
        return None
    candidate = value.lower()
    return candidate if re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", candidate) else None


def project(feed):
    """Project both displays from identical rows without exposing source files or URLs."""
    rows = []
    identities = set()
    allowed = {name for raw in feed.get("repos", []) if isinstance(raw, str)
               and (name := text(raw)) == raw and name}
    for r in feed["rows"]:
        # GitHub rows belong only to the Mac's private view. Never copy them
        # into the locally shareable task projection.
        if r.get("kind") == "pr" or r.get("_run_guard_omit_shared"):
            continue
        row = {
            "repo": text(r.get("repo"), "跨專案"),
            "code": text(r.get("code"), "未知"),
            "title": text(r.get("title"), "任務摘要未開放"),
            "state": r["state"],
            "provider": text(r.get("provider"), "未知"),
            "actor": text(r.get("actor"), "未知"),
            "executor": text(r.get("executor"), "未知"),
            "coordinator": text(r.get("coordinator"), "未知"),
            "verifier": text(r.get("verifier"), "未知"),
            "model": text(r.get("model"), "未知"),
            "observed": r.get("observed"),
            "until": r.get("until"),
            "published": r.get("published"),
            "offline": r.get("offline", False),
            "blocker": text(r.get("blocker")),
            "next": text(r.get("next")),
            "attempt": r.get("attempt"),
            "refs": [],
            "metadata_gaps": [{
                "field": text(g.get("field"), "待補資訊"),
                "reason": text(g.get("reason"), "來源未提供可核對資訊。"),
                "next": text(g.get("next"), "由原回報來源補上可追溯資訊。"),
            } for g in r.get("metadata_gaps", []) if isinstance(g, dict)],
            **({"note": text(r.get("note"))} if r.get("note") else {}),
        }
        if r.get("_run_guard_private"):
            row.update(title="任務摘要僅在本機顯示", blocker="", next="")
            if "note" in row:
                row["note"] = "本機收尾紀錄已更新。"
        key = row["repo"], row["code"]
        if key in identities:
            raise ValueError("共讀任務識別碼重複，請核對來源。")
        identities.add(key)
        source_revision = _revision(r.get("revision"))
        legacy_version = _revision(r.get("version"))
        if source_revision and legacy_version and source_revision != legacy_version:
            row["metadata_gaps"].append({
                "field": "revision",
                "reason": "來源的 revision 與 version 不一致，未選擇任何一方。",  # noqa: RUF001
                "next": "由原來源核對此任務版本固定點。",
            })
        elif source_revision or legacy_version:
            row["revision"] = source_revision or legacy_version
        if r.get("verdict_ref"):
            row.update(verdict_ref=text(r["verdict_ref"]), verdict_at=text(r["verdict_at"]))
        if r.get("timeline"):
            row["timeline"] = [
                {"attempt": e["attempt"], "observed": e["observed"], "provider": text(e["provider"]),
                 "actor": text(e.get("actor")), "executor": text(e.get("executor")),
                 "state": text(e["state"]), "revision": text(e["revision"]), "pin": e["pin"]}
                for e in r["timeline"] if re.fullmatch("[a-f0-9]{64}", e["pin"])
            ]
        if r.get("kind") in ("plan", "summary"):
            row["kind"] = r["kind"]
        if r.get("origin_kind") in ("task_ledger", "individual_report"):
            row["origin_kind"] = r["origin_kind"]
        if r.get("date_precision") == "day" and r.get("observed_date"):
            row.update(observed_date=text(r["observed_date"]), date_precision="day")
            # The preflight description and the operator's instructions stay local.
            row["blocker"] = "歷史預檢未通過，原因見本機紀錄。"
            row["next"] = "核對該日的來源與後續回報。"
        if r.get("completed_at"):
            row["completed_at"] = text(r.get("completed_at")) or None
        # Only the verified membership of indexed plans is shared. Neither
        # source paths nor private registration/review objects are needed.
        if r.get("group") == "plan" and r.get("members"):
            row["members"] = sorted({name for name in r["members"]
                                     if isinstance(name, str) and name in allowed and text(name) == name and name})
        if r.get("previous"):
            row["previous_codes"] = [code for p in r["previous"] if (code := text(p.get("code")))]
        if r.get("archived") is True and r["state"] == "last":
            row["archived"] = True
        if r.get("last_state"):
            row["last_state"] = r["last_state"]
        if r.get("owner_action_required") is True:
            row["owner_action_required"] = True
        rows.append(row)
    repos = allowed | {r["repo"] for r in rows} | {name for r in rows for name in r.get("members", [])}
    coverage = {}
    for name in sorted(repos):
        associated = [r for r in rows if r["repo"] == name or name in r.get("members", [])]
        direct = [r for r in rows if r["repo"] == name]
        counts = {kind: sum(1 for r in associated if r.get("kind", "task") == kind)
                  for kind in ("task", "plan", "summary")}
        direct_counts = {kind: sum(1 for r in direct if r.get("kind", "task") == kind)
                         for kind in ("task", "plan", "summary")}
        task_origins = {r.get("origin_kind", "task_ledger") for r in direct
                        if r.get("kind", "task") == "task"}
        task_source = ("task_ledger" if task_origins == {"task_ledger"} else
                       "individual_report" if task_origins == {"individual_report"} else
                       "mixed_task_sources" if task_origins else None)
        source = (task_source or
                  ("plan_only" if direct_counts["plan"] or (not any(direct_counts.values()) and counts["plan"])
                   else "summary_only" if direct_counts["summary"] or
                   (not any(direct_counts.values()) and counts["summary"]) else "missing"))
        coverage[name] = {"counts": counts, "direct_counts": direct_counts, "source": source}
    issues = sorted({f"{slot} · {reason}" for slot, _, reason in feed.get("import_details", [])
                     if slot in ("codex", "claude1", "claude2", "gemini") and reason in (
                         "匯出目錄無法核對", "檔案或 JSON 無法核對", "Repo 不在清單",
                         "回報欄位或來源身分不符", "收件檔無法寫入或事件內容衝突")})
    return {"rows": rows, "repos": sorted(repos), "coverage": coverage,
            **({"intake": feed["intake"]} if feed.get("intake") else {}),
            "warnings": (["部分來源或內容待核對"] if feed.get("warnings") else []) + issues, "cards": []}
