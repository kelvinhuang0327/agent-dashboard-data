"""Local, read-only repo feeds for DecisionDesk. Never added to the shared snapshot."""
import hashlib
import json
import os
import re
import stat
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from .desk_acceptance import REPORT
from .desk_recheck import recheck
from .desk_rounds import ERRORS, check_id, clean, dated, explicit, item, prose, read, round_list
from .desk_snapshot import digest
from .task_events import validate_event
from .task_status import canonical, expiry, snapshot, unpack
from .validate import _stamp, _unique

MSA = "MathStatisticalAnalysis"
GROUPS = {"MSA": MSA, "MA": "MatchAnalysis", "MMS": "MoneyMarketStrategies",
          "NPR": "number-pattern-research", "Novels": "InnovativeNovels",
          "Healthy": "Healthy", "FamilyPlatform": "FamilyPlatform"}
CONFIG = "repo-sources.json"
PRIVATE_PR_ROWS_MAX_BYTES = 20_000_000


def section(repo, label, note, ref):
    return {"repo": repo, "name": label, "note": clean(note, 340), "ref": ref}


def report_error_warning(private_dir, warnings):
    """Summarize automatic report failures without showing their details."""
    file = Path(private_dir) / "report-errors.log"
    if not file.exists() and not file.is_symlink():
        return
    try:
        info = file.stat()
        if (file.is_symlink() or not file.is_file() or info.st_uid != os.getuid()
                or info.st_mode & 0o077):
            raise ValueError("untrusted report error log")
        text, _ = read(file)
        entries = []
        for line in text.splitlines():
            match = re.fullmatch(r"(\S+) slot=[A-Za-z0-9_-]+ field=.+", line)
            if not match:
                continue
            observed = datetime.fromisoformat(match[1].replace("Z", "+00:00"))
            if observed.tzinfo is not None and observed.utcoffset() is not None:
                entries.append(observed.astimezone(timezone.utc))
        if entries:
            latest = max(entries).isoformat()
            warnings.append(f"自動回報失敗 {len(entries)} 筆，最近一次 {latest}")
        elif text.strip():
            warnings.append("自動回報錯誤紀錄無法核對。")
    except ERRORS:
        warnings.append("自動回報錯誤紀錄無法核對。")


def unlisted_report_exports(private_dir, allowed_repos):
    """Count validly named repos in auto-import exports before their allowlist filter."""
    skipped = Counter()
    for slot in ("codex", "claude1", "claude2", "gemini"):
        directory = Path(private_dir) / (slot + "-exports")
        if not directory.exists() and not directory.is_symlink():
            continue
        try:
            info = directory.stat()
            if (directory.is_symlink() or not stat.S_ISDIR(info.st_mode)
                    or directory.resolve() != directory.absolute()
                    or info.st_uid != os.getuid() or info.st_mode & 0o077):
                continue
            files = sorted(directory.glob("*.json"))
        except ERRORS:
            continue
        for file in files:
            try:
                document = json.loads(read(file)[0], object_pairs_hook=_unique)
                repo = check_id(document.get("repo")) if isinstance(document, dict) else None
            except ERRORS:
                continue
            if repo is not None and repo not in allowed_repos:
                skipped[repo] += 1
    return skipped


def overview(file):
    """Project-level context is never counted as a task or a gate."""
    text, ref = read(file)
    found = []
    for i, line in enumerate(prose(text).splitlines(), 1):
        if line.startswith("## 目標完成率"):
            break
        parts = [s.strip() for s in line.strip("|").split("|")]
        if line.startswith("| ") and len(parts) == 3 and parts[0] != "Repo":
            repo = check_id(parts[0].split("／")[0])
            found.append(section(repo, "專案盤點 · 下一步", parts[2], dict(ref, line=i)))
    return found


def seven(base, tasks, cards, warnings):
    reports = dated(base, re.compile(r"(\d{4}-\d\d-\d\d)-seven-repo-handoff"))
    if not reports:
        raise ValueError("missing seven-repo source")
    day, folder = reports[-1]
    text, source = read(folder / ("Kelvin-seven-repo-handoff-" + day.replace("-", "") + ".md"))
    project = group = None
    queue = False
    found = 0
    for n, raw in enumerate(prose(text).splitlines(), 1):
        line = raw.strip()
        ref = dict(source, line=n)
        if line.startswith("## "):
            queue = line.startswith("## 下一輪")
            project = group = None
        if line.startswith("### "):
            project = line[4:].split("｜")[0].split(" / ")[0].strip()
            if project not in GROUPS.values():
                project = None
        if project and re.match(r"^- \*\*(未完成|可進下一步|最快下一步)", line):
            note = line.partition("：**")[2]
            cards.append(section(project, "七案交接 · 下一步", note, ref))
            if project == "MatchAnalysis" and "MatchAnalysis / Betting-pool" in text:
                cards.append(section("Betting-pool", "與 MatchAnalysis 共用交接", note, ref))
        # Keep reported work separate from the proposed next step. Never use a
        # project fraction, CI result or isolated check as acceptance evidence.
        if project and project != MSA and re.match(r"^- \*\*(本輪實作|已找到根因並實作|RCA／修正)：\*\*", line):
            body = clean(line.partition("：**")[2], 340)
            if body:
                key = "delivery-" + day + "-" + digest(body)[:12]
                tasks[project, key] = item(project, key, body, ref, "reported", kind="summary",
                                           note="本輪實作回報，可能僅含隔離或合成測試。驗收範圍以原交接為準。")
        if not queue:
            continue
        if line.startswith("**"):
            group = MSA if re.match(r"\*\*[A-Z]\. MSA\b", line) else None
        match = re.match(r"^(\d+)\.\s+(.+)$", line)
        if not match:
            continue
        task = match[2]
        repo = GROUPS.get(task.split()[0], group)
        if task.startswith("磁碟"):
            repo = "跨專案"
        if not repo:
            warnings.append("七案交接有未辨識的專案列，未猜測其歸屬。")
            continue
        found += 1
        # An ordinal is not a durable task ID. Match only an unambiguous leading code.
        title, _, state = task.partition("｜狀態=")
        lead = title.split()[0]
        candidates = [r for (p, c), r in tasks.items()
                      if p == repo and c.split("-")[0].upper() == lead and re.fullmatch(r"[A-Z]+\d+\w*", lead)]
        if len(candidates) == 1:
            row = candidates[0]
            row["refs"].append(ref)
            row["plan"] = clean(title)
            if state and row["state"] in ("unknown", "registered"):
                explicit(row, state, ref)
            continue
        key = "plan-" + hashlib.sha256(" ".join(title.split()).encode()).hexdigest()[:16]
        row = item(repo, key, title, ref, plan_no=match[1])
        if state:
            explicit(row, state, ref)
        tasks[repo, key] = row
    if not found:
        warnings.append("七案交接未辨識出下一輪逐項清單。")


def report_files(base, repos, rounds, cfg):
    for repo in repos:
        directory = base / repo
        for folder in (directory, rounds.get(repo)):
            if folder is not None and (folder / "handoff.json").exists():
                yield repo, folder / "handoff.json", None
    if cfg.get("inbox"):
        for provider in ("claude", "codex", "gemini"):
            folder = base / "agent-dashboard-local" / "inbox" / provider
            if not folder.is_symlink() and folder.is_dir():
                for file in sorted(folder.glob("*.json")):
                    yield None, file, provider
    for record in cfg.get("exports", []):
        yield check_id(record["repo"]), Path(record["file"]), None


def _selected_fields(repo, code, attempt, version, payload, source_sha, offline=False, proof=None):
    """Extract fields only from the selected exact-version observation."""
    from .desk_event_fields import normalize_event, to_feed_fields

    if (payload.get("repo"), payload.get("task_id"), payload.get("attempt"), payload.get("revision")) != (
            repo, code, attempt, version):
        raise ValueError("event identity mismatch")
    if proof:
        payload = dict(payload, model=proof["model"], model_ref=proof["model_ref"])
    normalized = normalize_event(payload, reviewed_model=proof)
    fields = to_feed_fields(normalized)
    fields["observed_at"] = fields.pop("observed")
    fields["gaps"] = [{"field": "identity", "reason": gap["reason"], "next_step": gap["next"]}
                      for gap in fields["metadata_gaps"] if gap["field"] == "來源身分"]
    fields["source_values"] = {name: item["source_value"] for name, item in normalized["fields"].items()}
    if offline:
        for name in ("provider", "actor", "executor", "coordinator", "verifier", "model"):
            fields[name] = None
    return fields


def event_rows(reports, files, warnings, exports=None, online=True, local_events=(), proofs=None):
    history = {key: list(records) for key, records in reports["tasks"].items()}
    origins = {}
    additional = {}
    status_codes = {}
    for event in local_events:
        if event["state"] == "UNKNOWN":
            for marker in ("failed", "not_run"):
                if event["event_id"].startswith("inbox-" + marker + "-"):
                    status_codes[digest(event)] = marker
        origins[digest(event)] = {"file": "task-reports.jsonl", "sha": event["source_ref"][7:]}
        additional.setdefault(event["task_id"], []).append(event)
    for name, export in (exports or {}).items():
        try:
            for event in export["events"]:
                validate_event(event)
                if event["repo"] != name:
                    raise ValueError("wrong remote source")
            for event in export["events"]:
                origins[digest(event)] = {"file": name + "@" + export["sha"][:12] + "/handoff.json",
                                          "sha": digest(event), "remote": True}
                additional.setdefault(event["task_id"], []).append(event)
        except ERRORS:
            warnings.append("遠端交接無法核對，已略過。")
    for expected, file, provider in files:
        try:
            raw, ref = read(file)
            events = [canonical(r) for r in unpack(json.loads(raw, object_pairs_hook=_unique))]
            if not clean(file.name):
                raise ValueError("unsafe name")
            for event in events:
                validate_event(event)
                check_id(event["repo"])
                if expected and expected != event["repo"] or provider and provider != event["source_provider"]:
                    raise ValueError("wrong source")
            for event in events:
                origins[digest(event)] = ref
                additional.setdefault(event["task_id"], []).append(event)
        except ERRORS:
            warnings.append((expected or provider or "交接") + " 有無法核對的匯出，未採用。")
    for key, incoming in additional.items():
        previous = history.get(key, [])
        if len({e["repo"] for e in previous + incoming}) != 1:
            warnings.append("跨 Repo 重複使用事件任務代號，未合併衝突的匯入。")
            continue
        def slot(e):
            return e["attempt"], _stamp(e["observed_at"])

        latest = max(map(slot, previous + incoming))
        simultaneous = [e for e in previous + incoming if slot(e) == latest]
        observed_states = {status_codes.get(digest(e), e["state"]) for e in simultaneous}
        if len(observed_states - {"UNKNOWN"}) > 1:
            # Older collisions cannot replace a later attempt. Leave UNKNOWN
            # replays to the canonical importer, which knows the stale format.
            conflict = dict(min(simultaneous, key=digest))
            conflict["_conflict_refs"] = [origins.get(digest(e), {"file": "本機回報清單", "sha": digest(e)})
                                          for e in sorted(simultaneous, key=digest)]
            alternatives = {digest(e): e for e in previous + incoming}
            alternatives.pop(digest(min(simultaneous, key=digest)))
            history[key] = [conflict, *sorted(alternatives.values(),
                                              key=lambda e: (slot(e), digest(e)), reverse=True)]
            warnings.append("同一任務最新觀測同時出現不同狀態，需核對。")
            continue
        try:
            # Independent verification is carried only by the dashboard's reviewed source.
            plain = [e for e in previous if not e.get("verification")]
            combined = snapshot(reports["sources"], plain + incoming, [])["tasks"][key]
            if previous and previous[0]["repo"] != combined[0]["repo"]:
                raise ValueError("cross-repo task")
            if previous and previous[0].get("verification"):
                prior = previous[0]
                if (combined[0]["attempt"], _stamp(combined[0]["observed_at"])) <= (
                        prior["attempt"], _stamp(prior["observed_at"])):
                    continue
            history[key] = combined
        except ERRORS:
            warnings.append("事件身分或版本衝突，保留已核實的回報。")
    for key, records in history.items():
        event = records[0]
        policy = reports["sources"][event["source_provider"]]
        conflict_refs = event.pop("_conflict_refs", [])
        pin = digest(event)
        ref = origins.get(pin, {"file": "本機回報清單", "sha": pin})
        ref = dict(ref, event=event["event_id"])
        offline = policy["offline"] or (bool(ref.get("remote")) and not online)
        selected = _selected_fields(event["repo"], key, event["attempt"],
                                    event.get("revision"), event, pin, offline=offline, proof=(proofs or {}).get(pin))
        row = item(event["repo"], key, event["summary"], ref,
                   attempt=event["attempt"], provider=selected["provider"],
                   actor=selected["actor"], executor=selected["executor"],
                   coordinator=selected["coordinator"], verifier=selected["verifier"],
                   model=selected["model"], version=event.get("revision"),
                   offline=offline,
                   published=event["published_at"])
        row["source_values"] = selected["source_values"]
        row["scope"] = event.get("scope")
        explicit(row, event["state"], ref, event["blocker"], event["next_step"],
                 selected["observed_at"], expiry(event, policy).isoformat())
        identity_gaps = [gap for gap in selected["gaps"] if gap.get("field") == "identity"]
        if identity_gaps:
            row["_metadata_identity_gap"] = identity_gaps[0]
        if event["state"] == "ACCEPTED":
            row.update(state="accepted", note="已核對獨立驗收證據與版本。")
        elif event["state"] == "UNKNOWN":
            row.update(state="last", last_state=status_codes.get(pin, event.get("last_known_state", "UNKNOWN")))
        row["not_run"] = [clean(v) for v in event["not_run"] if clean(v)]
        if any(e["event_id"].startswith("inbox-") for e in records):
            row["timeline"] = [
                dict(attempt=e["attempt"], observed=e["observed_at"], provider=e["source_provider"],
                     actor=e.get("actor"), executor=e.get("executor"),
                     state=status_codes.get(digest(e), e["state"]), revision=e.get("revision"),
                     pin=digest(e)) for e in records
            ]
        if conflict_refs:
            row.update(state="conflict", note="同一 attempt 與觀測時間有不同狀態，需核對原始回報。",
                       next="核對各來源的事件與版本後再保留唯一狀態。", blocker="", title=key)
            for field in ("provider", "actor", "executor", "coordinator", "verifier", "model", "version"):
                row[field] = None
            row["refs"].extend(ref for ref in conflict_refs if ref)
        yield row


def continuations(tasks):
    """Collapse a linear retry chain only when both records bind the same goal."""
    children = {}
    for key, row in tasks.items():
        parent = row["repo"], row.get("_parent")
        if (parent in tasks and row.get("_goal") and row["_goal"] == tasks[parent].get("_goal")
                and parent != key and row.get("registered") and tasks[parent].get("registered")
                and _stamp(row["registered"]) > _stamp(tasks[parent]["registered"])):
            children.setdefault(parent, []).append(key)
    for row in tasks.values():
        row.pop("_goal", None)
        row.pop("_parent", None)
    # Keep divergent follow-ups distinct. The later attempt inherits no outcome.
    edges = {p: links[0] for p, links in children.items() if len(links) == 1}
    tails = set(edges.values())
    for root in set(edges) - tails:
        key = root
        previous = []
        while key in edges:
            earlier = tasks.pop(key)
            previous.append(earlier)
            key = edges[key]
        tasks[key]["previous"] = previous
        tasks[key]["root"] = root[1]


def collect(cfg, reports, *, private_dir=None, exports=None, online=True):
    base = Path(cfg["workspace"])
    if not base.is_absolute() or not base.is_dir() or base.is_symlink():
        raise ValueError("workspace unavailable")
    repos = {check_id(r) for r in cfg["repos"]}
    cards, warnings, tasks, rounds = [], [], {}, {}
    if private_dir is not None:
        report_error_warning(private_dir, warnings)
    bindings = {}
    if private_dir is not None and (private_dir / "reviewed-task-bindings.json").exists():
        try:
            file = private_dir / "reviewed-task-bindings.json"
            if file.stat().st_uid != os.getuid() or file.stat().st_mode & 0o077:
                raise ValueError("private file required")
            reviewed = json.loads(read(file)[0], object_pairs_hook=_unique)
            if reviewed["format"] != 1 or not all(isinstance(v, dict) for v in reviewed["repos"].values()):
                raise ValueError("invalid binding format")
            bindings = reviewed["repos"]
        except ERRORS:
            warnings.append("交付代號核對檔不符，未採用別名。")
    if cfg.get("overview"):
        try:
            cards.extend(overview(Path(cfg["overview"])))
        except ERRORS:
            warnings.append("專案盤點無法讀取。")
    for repo in sorted(repos):
        scratch = base / repo / ".task-data/_scratch"
        try:
            result = round_list(repo, scratch, reports.get("sources", {}), bindings.get(repo))
            if result is None:
                continue
            rows, notes, ref = result
            rounds[repo] = scratch / ref["file"].split("/")[0]
            cards.append(section(repo, "現行逐項清單", "", ref))
            warnings.extend(repo + " · " + text for text in notes)
            tasks.update({(repo, row["code"]): row for row in rows})
        except ERRORS:
            warnings.append(repo + " 的現行清單無法核對，未使用舊版推測。")
    if cfg.get("seven"):
        try:
            seven(base, tasks, cards, warnings)
        except ERRORS:
            warnings.append("七案交接無法完整核對。")
    if private_dir is not None:
        recheck(private_dir, base, repos, tasks, warnings)
    local_events = []
    proofs = {}
    intake = {}
    diagnostics = []
    skipped_reports = Counter()
    if private_dir is not None and cfg.get("inbox") is True:
        from .desk_inbox_bridge import inbox_events
        try:
            if cfg.get("auto_reports") is True:
                from .desk_auto_reports import refresh_exports
                skipped_reports.update(unlisted_report_exports(private_dir, repos))
                intake = refresh_exports(private_dir, repos, cfg.get("report_owner"), diagnostics=diagnostics)
            try:
                local_events = inbox_events(private_dir, repos, model_pins=cfg.get("model_pins"),
                                            proofs=proofs, skipped_repos=skipped_reports)
            except ERRORS:
                proofs.clear()
                local_events = inbox_events(private_dir, repos, skipped_repos=skipped_reports)
                warnings.append("模型證據無法核對，模型保留未知。")
        except ERRORS:
            warnings.append("本機任務回報檔無法核對，未採用。")
        for repo, count in sorted(skipped_reports.items()):
            warnings.append(f"{count} 筆回報未顯示：{repo} 不在 repo 清單")
    for row in event_rows(reports, report_files(base, repos, rounds, cfg), warnings, exports, online, local_events, proofs):
        key = row["repo"], row["code"]
        prior = tasks.get(key)
        shared = ("跨專案", row["code"])
        if not prior and row["repo"] in tasks.get(shared, {}).get("members", []):
            prior = tasks.pop(shared)
        if prior:
            if prior["state"] == "withdrawn":
                continue
            prior_attempt, incoming_attempt = prior.get("attempt"), row.get("attempt")
            # A later explicit attempt invalidates a task-level review that has
            # no attempt identity. It cannot carry the old verdict forward.
            new_attempt_replaces_unbound_result = (
                prior.get("state") == "accepted"
                and not (type(prior_attempt) is int and prior_attempt > 0)
                and type(incoming_attempt) is int
                and incoming_attempt > 1
            )
            if prior.get("state") == "conflict" and not (
                    type(prior_attempt) is int and type(incoming_attempt) is int
                    and (incoming_attempt > prior_attempt or (
                        incoming_attempt == prior_attempt and prior.get("observed") and row.get("observed")
                        and _stamp(row["observed"]) > _stamp(prior["observed"]) ))):
                prior["refs"].extend(row["refs"])
                continue
            if (not new_attempt_replaces_unbound_result
                    and type(prior_attempt) is int and prior_attempt > 0
                    and type(incoming_attempt) is int and incoming_attempt > 0
                    and prior.get("state") not in ("registered", "unknown")):
                from .desk_observation_order import choose

                selection = choose({"prior": [prior], "evidence": [row]})["items"][0]
                if selection.get("state") == "conflict":
                    row.update(state="conflict", note="兩份來源無法建立先後順序或同時刻狀態不一致，需核對。",
                               next="核對來源版本、attempt 與原始觀測時間。")
                    for field in ("provider", "actor", "executor", "coordinator", "verifier", "model"):
                        row[field] = None
                    row.pop("acceptance", None)
                    row["refs"] = [*prior["refs"], *row["refs"]]
                    tasks[key] = row
                    continue
            if (not new_attempt_replaces_unbound_result
                    and isinstance(prior_attempt, int) and isinstance(incoming_attempt, int)
                    and prior_attempt != incoming_attempt):
                if incoming_attempt < prior_attempt:
                    continue
            prior_at = _stamp(prior["observed"]) if prior.get("observed") else None
            incoming_at = _stamp(row["observed"]) if row.get("observed") else None
            if prior.get("state") in ("registered", "unknown") and prior.get("registered") and (
                    not incoming_at or incoming_at < _stamp(prior["registered"])):
                warnings.append("交接缺有效時間或早於本次登記，未採用。")
                continue
            if not new_attempt_replaces_unbound_result and not (
                    isinstance(prior_attempt, int) and isinstance(incoming_attempt, int)
                    and incoming_attempt > prior_attempt):
                if prior_at and incoming_at and prior_at > incoming_at:
                    continue
                if (prior.get("state") != row.get("state")
                        and prior.get("state") not in ("conflict", "registered", "unknown")
                        and row.get("state") != "conflict"
                        and (not prior_at or not incoming_at or prior_at == incoming_at)):
                    row.update(state="conflict", note="兩份來源無法建立先後順序或同時刻狀態不一致，需核對。",
                               next="核對來源版本、attempt 與原始觀測時間後再保留唯一狀態。")
                    row["refs"] = [*prior["refs"], *row["refs"]]
                    tasks[key] = row
                    continue
            row["refs"] = [r for r in prior["refs"] if r["file"] != REPORT] + row["refs"]
            for field in ("registered", "_parent", "_goal", "versions", "plan", "members",
                          "plan_no", "list_name", "group"):
                if field in prior:
                    row[field] = prior[field]
        tasks[key] = row
    if private_dir is not None:
        try:
            from .desk_task_sources import rows as pinned_task_rows

            for row in pinned_task_rows(private_dir, base, repos):
                key = row["repo"], row["code"]
                prior = tasks.get(key)
                if prior and digest({k: v for k, v in prior.items() if k != "refs"}) != digest(
                        {k: v for k, v in row.items() if k != "refs"}):
                    prior.update(state="conflict", note="任務清單與固定結果身分不一致。",
                                 next="核對逐項任務稿與結果版本後再採用。")
                    warnings.append("固定任務結果與現有任務代號衝突，保留需核對狀態。")
                elif not prior:
                    tasks[key] = row
        except ERRORS:
            warnings.append("固定逐項任務來源無法核對，未採用。")
    if cfg.get("result_archive"):
        from .desk_archive import historical_rows
        archive = cfg["result_archive"]
        if archive["repo"] not in repos:
            raise ValueError("unlisted archive repository")
        try:
            historical = historical_rows(base, archive)
        except ERRORS:
            historical = []
            warnings.append("歷史帳本來源無法核對，未採用。")
        for row in historical:
            # Never let archival observations replace a live or newer task.
            tasks.setdefault((row["repo"], row["code"]), row)
    if private_dir and cfg.get("acceptance_pins"):
        from .desk_acceptance_index import acceptance_for
        from datetime import datetime, timezone
        try:
            registry = json.loads(read(private_dir / "reviewed-acceptance.json")[0], object_pairs_hook=_unique)
            for row in tasks.values():
                if row["state"] != "reported" or row.get("offline") or not row.get("observed"):
                    continue
                key = dict(row, revision=row.get("version"))
                verdict = acceptance_for(key, registry, cfg["acceptance_pins"])["registration"]
                if not verdict:
                    continue
                verifier = verdict["verifier"]
                peers = {str(row.get(k)).casefold() for k in ("actor", "executor", "coordinator", "provider")}
                if (verifier.casefold() in peers | {"self", "worker", "bot", "ci", "actions", "unknown", "github-actions"}
                        or not _stamp(row["observed"]) <= _stamp(verdict["verified_at"]) <= datetime.now(timezone.utc)):
                    warnings.append("驗收身分或時序不符。")
                    continue
                row.update(state="accepted" if verdict["result"] == "PASS" else "refuted",
                           verifier=verifier, verdict_ref="sha256:" + verdict["evidence_ref"][-64:], verdict_at=verdict["verified_at"])
        except ERRORS:
            warnings.append("驗收索引無法核對，未推認通過。")
    continuations(tasks)
    status_files = {"handoff.json", "result.json", "summary.json", "verification.json", "progress.json",
                    "summary.md", "report.md", "decision.md", "acceptance-status.md"}
    for row in tasks.values():
        # Plans with an actual execution observation become individual tasks.
        if row.get("plan_no") and row["state"] == "unknown" and not row.get("attempt"):
            row["kind"] = "plan"
        report_found = row.get("archived") or any(ref.get("event") or ref.get("file", "").split("/")[-1] in status_files
                           for ref in row.get("refs", []))
        gaps = []
        fields = (
            ("平台", "provider", "相符回報未明示來源平台。",
             "由原回報端補 source_provider，附可追溯的來源識別。"),
            ("執行者", "executor", "相符回報未記錄實際執行者代稱。",
             "由原回報端補 executor，使用不含帳號資訊的穩定代稱。"),
            ("回報者", "actor", "相符回報未記錄實際回報者代稱。",
             "由原回報端補 actor，使用不含帳號資訊的穩定代稱。"),
            ("模型", "model", "未同時找到已核實的精確模型與 model_ref。",
             "只有原來源能核實時才補 model 和 model_ref，否則保留未知。"),
            ("回報時間", "observed", "缺少帶時區的原始狀態觀測時間，或時間格式不能唯一判讀。",
             "由原回報端補 observed_at 和時區，不使用檔案修改或本次讀取時間。"),
        )
        for label, key, reason, next_step in fields:
            if not row.get(key):
                if not report_found:
                    reason = "尚無可唯一對應此任務的狀態回報。" if key != "observed" else reason
                gaps.append({"field": label, "reason": reason, "next": next_step})
        row["metadata_gaps"] = gaps
        if row.get("state") == "conflict" and row.get("note"):
            row.setdefault("metadata_gaps", []).append({
                "field": "來源版本或狀態衝突", "reason": clean(row["note"]),
                "next": clean(row.get("next") or "核對同一任務的原始來源與時間後再更新。"),
            })
        if isinstance(row.get("_metadata_identity_gap"), dict):
            gap = row.pop("_metadata_identity_gap")
            row["metadata_gaps"].append({"field": "來源身分", "reason": clean(gap.get("reason")),
                                          "next": clean(gap.get("next_step"))})
        row.pop("_verified_alias", None)
        row.pop("_identity_verified", None)
    if private_dir is not None:
        try:
            for row in private_pr_rows(private_dir, repos):
                key = row["repo"], row["code"]
                if key in tasks:
                    continue
                tasks[key] = row
        except ERRORS:
            warnings.append("PR 列無法核對，已略過。")
    return {"rows": list(tasks.values()), "cards": cards, "intake": intake, "warnings": sorted(set(warnings)),
            "import_details": diagnostics,
            "repos": sorted(repos | {r["repo"] for r in cards} | {key[0] for key in tasks})}


def private_sources(folder, reports, *, exports=None, online=True):
    file = folder / CONFIG
    if not file.exists():
        return None
    try:
        if file.stat().st_uid != os.getuid() or file.stat().st_mode & 0o077:
            raise ValueError("untrusted configuration")
        cfg = json.loads(read(file)[0], object_pairs_hook=_unique)
        return collect(cfg, reports, private_dir=folder, exports=exports, online=online)
    except ERRORS:
        return {"rows": [], "cards": [], "repos": [], "warnings": ["本機交接來源無法核對，請檢查設定與工作區。"]}


def _read_private_pr_rows(file):
    """Read the larger private PR projection while retaining the normal file guards."""
    if file.is_symlink() or not file.is_file() or file.resolve() != file.absolute():
        raise ValueError("not a regular local source")
    before = file.stat()
    if before.st_uid != os.getuid() or before.st_mode & 0o077:
        raise ValueError("private PR rows required")
    if before.st_size > PRIVATE_PR_ROWS_MAX_BYTES:
        raise ValueError("source too large")
    raw = file.read_bytes()
    after = file.stat()
    if (file.is_symlink() or not file.is_file() or file.resolve() != file.absolute()
            or before.st_ino != after.st_ino or before.st_mtime_ns != after.st_mtime_ns
            or before.st_size != after.st_size or after.st_size != len(raw)
            or after.st_uid != os.getuid() or after.st_mode & 0o077):
        raise ValueError("source changed while reading")
    return raw.decode("utf-8-sig")


def private_pr_rows(folder, repos):
    """Read an already collected private PR projection without contacting GitHub."""
    file = folder / "pr-rows.json"
    if not file.exists() and not file.is_symlink():
        return []
    try:
        document = json.loads(_read_private_pr_rows(file), object_pairs_hook=_unique)
        if (not isinstance(document, dict) or document.get("format") != 1
                or document.get("source") != "GitHub PR" or not isinstance(document.get("rows"), list)
                or not isinstance(document.get("repos"), list)):
            raise ValueError("invalid PR rows document")
        allowed = set(repos)
        repo_times = {}
        for status in document["repos"]:
            if not isinstance(status, dict) or status.get("repo") not in allowed:
                continue
            read_at = status.get("read_at")
            if isinstance(read_at, str) and read_at:
                repo_times[status["repo"]] = (read_at, status.get("status"))
        seen = set()
        rows = []
        for row in document["rows"]:
            if (not isinstance(row, dict) or row.get("kind") != "pr"
                    or row.get("origin_kind") != "github_pr" or row.get("repo") not in allowed
                    or not isinstance(row.get("code"), str)
                    or re.fullmatch(r"pr-[1-9][0-9]*", row["code"]) is None
                    or not isinstance(row.get("title"), str)
                    or row.get("source") != "GitHub PR"
                    or not isinstance(row.get("head_commit"), str)
                    or re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", row["head_commit"]) is None
                    or not isinstance(row.get("updated_at"), str) or not row["updated_at"]
                    or not isinstance(row.get("observed"), str) or not row["observed"]
                    or (row.get("merged_at") is not None and not isinstance(row.get("merged_at"), str))
                    or row.get("state") not in ("reported", "unknown")
                    or row.get("provider") is not None or row.get("platform") is not None
                    or row.get("executor") is not None or row.get("model") is not None
                    or row.get("acceptance_eligible") is not False):
                raise ValueError("invalid PR row")
            # Format 1 before the live-state fields remains readable. In that format
            # merged PRs were reported, so derive a safe terminal state from merged_at.
            pr_state = row.get("pr_state")
            if pr_state is None:
                pr_state = "merged" if row.get("merged_at") else (
                    "open" if row["state"] == "reported" else "closed")
            if pr_state not in ("open", "draft", "merged", "closed"):
                raise ValueError("invalid PR state")
            checks = row.get("checks", "unknown")
            mergeable = row.get("mergeable", "unknown")
            owner_action = row.get("owner_action_required", False)
            if (checks not in ("pass", "fail", "pending", "none", "unknown")
                    or mergeable not in ("yes", "conflict", "unknown") or type(owner_action) is not bool):
                raise ValueError("invalid PR live state")
            owner_action = (owner_action and pr_state == "open" and mergeable == "yes"
                            and checks in ("pass", "none"))
            key = row["repo"], row["code"]
            if key in seen:
                raise ValueError("duplicate PR row")
            seen.add(key)
            rows.append(dict(row, state=("unknown" if pr_state in ("merged", "closed") else row["state"]),
                             pr_state=pr_state, checks=checks, mergeable=mergeable,
                             owner_action_required=owner_action,
                             repo_read_at=repo_times.get(row["repo"], (None, None))[0],
                             repo_read_status=repo_times.get(row["repo"], (None, None))[1],
                             refs=[{"file": "pr-rows.json", "source": "GitHub PR"}], metadata_gaps=[]))
        return rows
    except ERRORS:
        raise ValueError("invalid private PR rows") from None
