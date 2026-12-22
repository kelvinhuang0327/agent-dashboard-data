"""Bounded, read-only evidence for the private desk. Only a verified e2e series can unlock review here."""
import hashlib
import os
import re
import subprocess
from datetime import datetime, timezone

from . import desk_chain, desk_github as gh
from .desk_rounds import ERRORS, read
from .desk_snapshot import digest
from .validate import _stamp

MSA = "MathStatisticalAnalysis"
LINEAGE_REGISTER = "lineage-141-verification.json"
NOVELS = "InnovativeNovels"
SPS = "Stock-Prediction-System"
RUNS = "in-workers2-stability"
PATCH = "ci-patch-branch-protection"
WORKFLOW = "workflow-patches"
DRILLS = {
    "mac-fp-keychain": ("FamilyPlatform", 42, (
        "docs/adr/0021-encrypted-backup-dual-key-custody.md",
        "packages/inventory-shopping/src/encrypted-backup.ts",
        "packages/inventory-shopping/test/encrypted-backup.test.ts")),
    "mac-healthy-keychain": ("Healthy", 90, (
        "docs/architecture/adr-0005-encrypted-backup-dual-key-custody.md", "docs/backup-restore-runbook.md",
        "apps/api/healthy/local_data.py", "tests/api/test_local_data.py")),
}
PRECHECK = "mac-readonly-precheck"
CHAIN = "mac-chain-execute"
RANK = "mac-ranking-recalc"
V2 = "mac-lotto-v2-write"
INVENTORY = "mac-p2-inventory"
COPY = "mac-p2-copy-view"
REPLAY = "mac-p2-execute"
NEXT = {
    PRECHECK: "指定預檢來源、預覽範圍和備份檢查方式。",
    CHAIN: "逐一對應原 85 組與既有收據，確認缺口並補同範圍預檢通過紀錄。確認前不重跑。",
    RANK: "補同版串接結果、最新排名預覽、備份核對與預檢通過紀錄。",
    V2: "核對原題批次與暫存庫對應，補排名、v2 預覽及預檢通過紀錄。",
    INVENTORY: "先核定清單欄位、來源和資料最小化範圍。",
    COPY: "補清單驗收紀錄，指定複本範圍、讀取者及期限。",
    REPLAY: "補唯讀複本驗收紀錄，核對指紋、環境及 Batch1 逐項缺口。",
}
# Pin the reviewed rules (allow ledger row updates), CI workflow and Playwright config.
RULES = "19e8148d9b581599cf5fb2927e6ba7ba8cc9e8bc197913fb38bf3215a9d9af06"
CONFIG = "cf3dba0fa8712bf72b206ff7497259a99375d5fd"
CI = "8860362d90a4ae42c29fbb17d2ec01b606575f09"
WORKFLOW_FILE = ".github/workflows/ci.yml"
SEED = "0018e176ee7fae5777f6c59b5fae097e3c6e9db4"
CHECKS = ("commits(last:1){nodes{commit{oid checkSuites(first:10){totalCount nodes{"
          "workflowRun{databaseId runAttempt event workflow{name}} "
          "checkRuns(first:20){totalCount nodes{name conclusion databaseId startedAt completedAt}}}}}}}")
FAILURES = (*ERRORS, subprocess.SubprocessError)


def pinned(name, sha, selection, branch_fields=""):
    query = "defaultBranchRef{name target{oid} " + branch_fields + "} " + selection
    obj = gh.repo(gh.query([gh.field(0, name, query)]), 0, name)
    branch = obj["defaultBranchRef"]
    if branch["name"] != "main" or branch["target"]["oid"] != sha or not gh.OID.fullmatch(sha):
        raise ValueError("default branch changed")
    return obj


def nodes(group):
    if group["totalCount"] != len(group["nodes"]):
        raise ValueError("partial connection")
    return group["nodes"]


def blob_id(blob):
    gh.blob_bytes(blob)
    return blob["oid"]


def workflow_changes(repos) -> dict:
    """An unassigned patch cannot be matched just because a PR edits a workflow."""
    names = [name for name, repo in repos.items() if repo["open"]]
    selection = ("defaultBranchRef{name target{oid}} prs:pullRequests(states:OPEN,first:15){totalCount "
                 "nodes{number headRefOid baseRefName files(first:100){totalCount nodes{path}}}}")
    fields = [gh.field(i, name, selection) for i, name in enumerate(names)]
    data = gh.query(fields) if fields else {}
    changes = []
    for i, name in enumerate(names):
        obj = gh.repo(data, i, name)
        ref, repo = obj["defaultBranchRef"], repos[name]
        prs = nodes(obj["prs"])
        if ref["target"]["oid"] != repo["sha"] or ref["name"] != repo["branch"] or len(prs) != repo["open"]:
            raise ValueError("repository changed")
        for pr in prs:
            if any(f["path"].startswith(".github/workflows/") for f in nodes(pr["files"])):
                changes.append(dict(repo=name, number=pr["number"], head=pr["headRefOid"]))
    return dict(repos=len(repos), opened=sum(r["open"] for r in repos.values()), candidates=changes)


def protections(name, sha):
    files = [WORKFLOW_FILE] + ([".github/workflows/test-gate.yml"] if name == SPS else [])
    selection = ("prs:pullRequests(states:OPEN,first:15){totalCount nodes{number headRefOid baseRefName "
                 "files(first:70){totalCount nodes{path}}}} ")
    obj = pinned(name, sha, selection + " ".join(gh.blob(f"f{i}", sha, p) for i, p in enumerate(files)),
                 "branchProtectionRule{pattern requiresStatusChecks requiredStatusCheckContexts} "
                 "rules(first:30){totalCount nodes{type}}")
    branch = obj["defaultBranchRef"]
    rule = branch["branchProtectionRule"]
    contexts = sorted(rule["requiredStatusCheckContexts"]) if rule and rule["requiresStatusChecks"] else []
    prs = nodes(obj["prs"])
    edits = [p["number"] for p in prs if any(f["path"].startswith(".github/workflows/")
                                              for f in nodes(p["files"]))]
    return dict(main=sha, protected=bool(rule), rules=len(nodes(branch["rules"])),
                checks=len(contexts), contexts_sha256=digest(contexts), open_prs=len(prs), workflow_prs=edits,
                files=[blob_id(obj[f"f{i}"]) for i in range(len(files))])


def series_job(pr, head):
    commit, = pr["commits"]["nodes"]
    if commit["commit"]["oid"] != head:
        raise ValueError("changed PR head")
    hits = [(s["workflowRun"], job) for s in nodes(commit["commit"]["checkSuites"])
            for job in nodes(s["checkRuns"]) if job["name"] == "e2e"]
    if len(hits) != 1:
        return {"clean": False}
    run, job = hits[0]
    if (not run or run["event"] != "pull_request" or run["workflow"]["name"] != "CI"
            or not all(type(i) is int and i > 0 for i in (run["databaseId"], job["databaseId"], run["runAttempt"]))
            or not job["startedAt"] or not job["completedAt"]
            or not _stamp(pr["createdAt"]) <= _stamp(job["startedAt"]) <= _stamp(job["completedAt"])
            <= _stamp(pr["mergedAt"])):
        return {"clean": False}
    return dict(run=run["databaseId"], job=job["databaseId"], attempt=run["runAttempt"],
                success=job["conclusion"] == "SUCCESS", completed=job["completedAt"],
                clean=run["runAttempt"] == 1 and job["conclusion"] == "SUCCESS")


def series(sha) -> dict:
    query = ('recent:pullRequests(last:50,states:MERGED,baseRefName:"main",'
             'orderBy:{field:CREATED_AT,direction:ASC}){totalCount nodes{number mergedAt headRefOid}} ')
    index = pinned(NOVELS, sha, query + gh.blob("ledger", sha, "docs/e2e-workers2-observation.md")
                   + gh.blob("cfg", sha, "playwright.config.ts") + gh.blob("ci", sha, WORKFLOW_FILE))
    rules = gh.blob_bytes(index["ledger"]).split("## 紀錄".encode())[0]
    if (hashlib.sha256(rules).hexdigest() != RULES or blob_id(index["cfg"]) != CONFIG
            or blob_id(index["ci"]) != CI):
        raise ValueError("observation protocol changed")
    # Never skip an ambiguous PR or silently replace an earlier failed sample with a later green one.
    ordered = sorted(nodes(index["recent"]), key=lambda p: (_stamp(p["mergedAt"]), p["number"]))
    start, = [i for i, p in enumerate(ordered) if p["number"] == 37 and p["headRefOid"] == SEED]
    sample = ordered[start:start + 5]
    fields = []
    for i, p in enumerate(sample):
        number, head = p["number"], p["headRefOid"]
        if type(number) is not int or number <= 0:
            raise ValueError("invalid PR")
        fields += [f'p{i}:pullRequest(number:{number})' + '{number state baseRefName createdAt mergedAt headRefOid '
                   + CHECKS + '}', gh.blob(f'c{i}', head, "playwright.config.ts"), gh.blob(f'w{i}', head, WORKFLOW_FILE)]
    data = pinned(NOVELS, sha, " ".join(fields))
    jobs = []
    for i, p in enumerate(sample):
        full = data[f"p{i}"]
        if (any(full[k] != p[k] for k in p) or full["state"] != "MERGED" or full["baseRefName"] != "main"
                or blob_id(data[f"c{i}"]) != CONFIG or blob_id(data[f"w{i}"]) != CI):
            raise ValueError("sample changed")
        jobs.append(dict(number=p["number"], head=p["headRefOid"], merged=p["mergedAt"],
                         **series_job(full, p["headRefOid"])))
    return dict(main=sha, rules=RULES, config=CONFIG, workflow=CI, jobs=jobs)


def drill(name, sha, number, files, root):
    obj = pinned(name, sha, f"pr:pullRequest(number:{number})" + "{number state baseRefName mergeCommit{oid}} "
                 + " ".join(gh.blob(f"f{i}", sha, f) for i, f in enumerate(files)))
    pr = obj["pr"]
    if pr["number"] != number or pr["baseRefName"] != "main" or pr["state"] != "MERGED":
        raise ValueError("wrong drill PR")
    pins, matches = [], 0
    for i, f in enumerate(files):
        raw = gh.blob_bytes(obj[f"f{i}"])
        pins.append(obj[f"f{i}"]["oid"])
        try:
            if root is not None and read(root / f)[1]["sha"] == hashlib.sha256(raw).hexdigest():
                matches += 1
        except ERRORS:
            pass
    return dict(main=sha, pr=number, merge=pr["mergeCommit"]["oid"], files=pins, local_matches=matches)


def bounded_directory(root):
    return root.is_absolute() and root.resolve() == root and root.is_dir()


def disk(root, at):
    if not bounded_directory(root):
        return {}
    volume = os.statvfs(root)
    info = dict(free_bytes=volume.f_bavail * volume.f_frsize)
    folder = root / ".task-data/_scratch/space-leases"
    if bounded_directory(folder):
        files = list(folder.glob("*.json"))
        if len(files) <= 100:
            ends = [_stamp(gh.decode(read(f)[0])["expires_at"]) for f in files]
            info.update(expired=sum(t <= at for t in ends), unexpired=sum(t > at for t in ends))
    return info


def count(value):
    if type(value) is not int or value < 0:
        raise ValueError("invalid counter")
    return value


def history(root):
    text, ref = read(root / "data/databases/MERGE_CHANGELOG.jsonl")
    rows = [gh.decode(line) for line in text.splitlines() if line.strip()]
    facts: dict = dict(log=ref["sha"], records=len(rows),
                       inventory_merges=sum(r.get("task_id") == "p2-539-power-stage-all" for r in rows),
                       batch_merges=sum(r.get("task_id") == "B1-539-power-cloud-replay" for r in rows))
    for i, row in enumerate(rows):
        if row.get("operation") == "chain_multi_version_cohorts_terminal_evidence":
            facts.update(chained=count(row["chained_cohorts"]), activated=count(row["activated_terminals"]),
                         retired=count(row["retired_versions"]), skipped=count(row["skipped_cohorts"]),
                         chain_time=_stamp(row["time_utc"]).isoformat(), later=len(rows) - i - 1)
    return facts


def checked_lineage(workspace, record, log):
    """Recheck a private historical receipt using fixed paths and current file metadata."""
    body = record["body"]
    if record["sha256"] != digest(body) or body["format"] != 1:
        raise ValueError("invalid historical receipt")
    db = workspace / MSA / "data/databases/replay-backfill.sqlite3"
    if not db.is_absolute() or db.resolve() != db or not db.is_file():
        raise ValueError("unknown database")
    stat = db.stat()
    if ([stat.st_size, stat.st_mtime_ns, stat.st_ino] != body["db_stat"]
            or body["lottery"] != "BIG_LOTTO" or type(body["rows"]) is not int or body["rows"] <= 0
            or body["log_sha256"] != log["log"] or body["latest"] != log["chain_time"]
            or body["cohorts"] != log["chained"] or body["new"] != log["activated"]
            or body["retired"] != log["retired"] or body["new"] + body["extended"] != body["cohorts"]
            or not re.fullmatch("[0-9a-f]{64}", body["sha256"])):
        raise ValueError("historical receipt no longer matches")
    return {k: body[k] for k in ("latest", "sha256", "cohorts", "new", "extended", "retired", "rows")}


def lineage(scratch):
    """Match evidence files from two lotteries. Never open the production DB on a refresh."""
    folder = scratch / "replay-lineage-terminal-evidence"
    if not bounded_directory(folder):
        raise ValueError("lineage unavailable")
    files = list(folder.glob("*.json"))
    if len(files) > 500:
        raise ValueError("large evidence folder")
    manifests = {read(f)[1]["sha"] for f in files if f.name.startswith("run-manifest-")}
    pairs, identities = [], set()
    for f in files:
        if not f.name.startswith("prior-identity-"):
            continue
        raw, ref = read(f)
        row = gh.decode(raw)
        lot = row["lottery_type"]
        if lot not in ("DAILY_539", "POWER_LOTTO"):
            continue
        identity = digest([lot, row["strategy_id"], row["strategy_version"]])
        manifest = row["terminal_run_manifest_sha256"]
        if identity in identities or manifest not in manifests or row["execution_version"] == row["terminal_execution_version"]:
            raise ValueError("duplicate or unmatched evidence")
        identities.add(identity)
        pairs.append([lot, identity, ref["sha"], manifest])
    return dict(fingerprint=digest(sorted(pairs)), daily=sum(p[0] == "DAILY_539" for p in pairs),
                power=sum(p[0] == "POWER_LOTTO" for p in pairs))


def stage(scratch):
    folder = scratch / "bl77-cloud-v2"
    raw, ref = read(folder / "MERGE_PENDING.json")
    doc = gh.decode(raw)
    if (doc["task_id"] != "BL77-biglotto-structural-cloud-replay" or doc["lottery_types"] != ["BIG_LOTTO"]
            or not re.fullmatch("[0-9a-f]{64}", doc["db_sha256"])):
        raise ValueError("different stage")
    strategies = {r["strategy_id"] for r in doc["strategies"]}
    db = folder / "replay.sqlite3"
    if db.resolve() != db or not db.is_file():
        raise ValueError("unknown stage")
    st = db.stat()
    # A metadata observation cannot certify the file's contents. Never re-hash a multi-GB DB on a timer.
    return dict(manifest=ref["sha"], declared_sha256=doc["db_sha256"], size=st.st_size, mtime_ns=st.st_mtime_ns,
                strategies=len(strategies), layout=sum(s.endswith("_layout") for s in strategies),
                pairs=sum(s + "_layout" in strategies for s in strategies))


def prior(scratch, filename, fields):
    raw, ref = read(scratch / filename)
    obj = gh.decode(raw)
    return dict(pin=ref["sha"], **{field: count(obj[field]) for field in fields})


def readback(scratch):
    raw, ref = read(scratch / "n16-p2-readback-proof/readback.json")
    complete = gh.decode(raw)["complete_and_comparable"]
    if type(complete) is not bool:
        raise ValueError("unknown readback")
    return dict(pin=ref["sha"], complete=complete)


def page_comparison(scratch):
    raw, ref = read(scratch / "ui1-official-ranking-page-parity-20261216/comparison-summary.json")
    rows = gh.decode(raw)
    if len(rows) != 4 or {(r["lottery"], r["window"]) for r in rows} != {
            (lot, period) for lot in ("DAILY_539", "POWER_LOTTO") for period in ("FULL", "RECENT_50")}:
        raise ValueError("different page scope")
    for r in rows:
        if not (count(r["acceptance_matches"]) <= count(r["acceptance_rows"])
                and r["acceptance_rows"] == r["page_rows"]):
            raise ValueError("inconsistent comparison")
    return dict(pin=ref["sha"], matches=sum(r["acceptance_matches"] for r in rows),
                rows=sum(r["acceptance_rows"] for r in rows))


def stage_history(root):
    raw, ref = read(root / ".task-data/_scratch/l4-big-activation-preview-20261217/b153-check-accept-holds.txt")
    stage_pin, = re.findall(r"^PASS manifest: version 2; stage SHA-256 ([0-9a-f]{64})$", raw, re.M)
    log = [gh.decode(s) for s in read(root / "data/databases/MERGE_CHANGELOG.jsonl")[0].splitlines()]
    imported, = [r for r in log if r.get("task_id") == "b153-biglotto-nonlayout-stage-20261216"
                 and r.get("stage_sha256") == stage_pin]
    layouts, = [r for r in log if r.get("task_id") == "b154-biglotto-layout-stage"]
    return dict(preview=ref["sha"], stage=stage_pin, b153=len(imported["run_ids"]), b154=len(layouts["run_ids"]))


def collect(result, pending, workspace):
    """Use only configured repositories and fixed filenames. No remote command or supplied path."""
    evidence = {}
    at = datetime.now(timezone.utc)

    def probe(key, fn, *args):
        try:
            evidence[key] = fn(*args)
        except FAILURES:
            result["warnings"].append("裁定證據未能核對，保留缺件狀態（" + key + "）。")

    def target(name):
        repo = result["repos"].get(name, {})
        return repo.get("sha") if repo.get("branch") == "main" else None

    local = workspace and workspace.is_absolute() and workspace.resolve() == workspace
    if WORKFLOW in pending:
        probe(WORKFLOW, workflow_changes, result["repos"])
    if PATCH in pending:
        for name in (SPS, NOVELS):
            if sha := target(name):
                probe(name, protections, name, sha)
    if RUNS in pending and (sha := target(NOVELS)):
        probe(RUNS, series, sha)
    for key, (name, number, files) in DRILLS.items():
        if key in pending and (sha := target(name)):
            root = workspace / name if local else None
            probe(key, drill, name, sha, number, files, root)
            if root:
                probe(name + "-disk", disk, root, at)
    if local and target(MSA) and pending.keys() & NEXT.keys():
        root = workspace / MSA
        scratch = root / ".task-data/_scratch"
        probe(MSA + "-disk", disk, root, at)
        probe("history", history, root)
        if CHAIN in pending or RANK in pending:
            reader = desk_chain.receipt_files if (scratch / desk_chain.PLAN).is_file() else lineage
            probe("lineage", reader, scratch)
        if V2 in pending:
            probe("stage", stage, scratch)
        if (V2 in pending or PRECHECK in pending) and (scratch / "l4-big-activation-preview-20261217").is_dir():
            probe("stage_history", stage_history, root)
        if RANK in pending:
            if (scratch / "ui1-official-ranking-page-parity-20261216").is_dir():
                probe("page_comparison", page_comparison, scratch)
            probe("ranking", prior, scratch, "l1r-chain-terminal-evidence-takeover/ranking-summary.json",
                  ("baseline_valued_total", "baseline_valued_present_unchanged"))
        if COPY in pending or REPLAY in pending:
            probe("readback", readback, scratch)
    return evidence


def missing(facts, note, step):
    return dict(state="missing", observations=facts, note=note + "下一步請" + step, next_step=step)


def workers(d, repo, evidence, at):
    if not evidence or evidence["main"] != repo["sha"]:
        return missing({}, "無法核對觀察規則、設定或完整的測試紀錄。", "重查 #37 起的連續 PR 和 e2e 首跑。")
    jobs = evidence["jobs"]
    clean = sum(j["clean"] is True for j in jobs)
    note = f"由 #37 起核對 {len(jobs)} 張 PR，e2e 首跑通過且無重跑 {clean}/5。"
    if clean != len(jobs):
        return missing(evidence, note, "查清缺失、失敗或重跑原因，保留原樣本。")
    if clean < 5:
        return missing(evidence, note, f"等候其餘 {5-clean} 張 PR，合併後將自動核對。")
    if (len(jobs) != 5 or jobs[0]["head"] != SEED or jobs[0]["number"] != 37
            or any(len({j[field] for j in jobs}) != 5 for field in ("head", "number", "run", "job"))
            or not all(j["attempt"] == 1 and j["success"] is True and gh.OID.fullmatch(j["head"])
                       and _stamp(j["completed"]) <= _stamp(j["merged"]) <= at for j in jobs)
            or (evidence["rules"], evidence["config"], evidence["workflow"]) != (RULES, CONFIG, CI)
            or not re.fullmatch(r"IN e2e workers:2 驗證 [0-5]/5 無 flake，滿 5 後結案或退回？", d["question"])
            or d["options"] != [dict(id="keep-if-clean", label="滿5無flake結案"), dict(id="rollback", label="退回 workers:1")]
            or d.get("option_actions") != {"keep-if-clean": "needs_review", "rollback": "needs_review"}
            or d.get("owner_action_required") is not False or d.get("superseded_by")):
        return missing(evidence, note, "重新核對樣本、選項與題目版本。")
    proof = {k: evidence[k] for k in ("rules", "config", "workflow", "jobs")}
    return dict(state="ready", note="以本輪查證的進度為準。" + note, proof=proof, repo_sha=repo["sha"])


def patches(key, info):
    if key == WORKFLOW:
        scan = info.get(key, {})
        note = (f"核對 {scan['repos']} 個 Repo 的 {scan['opened']} 張開放 PR，"
                f"其中 {len(scan['candidates'])} 張變更工作流程。" if scan else "開放 PR 未能完整核對。")
        return missing(scan, note + "原題未指定 Repo，不能借用其他題目的補丁或推定 App 權限。",
                       "補目標 Repo、工作流程檔、版本和差異，核對現有可用的手動途徑。")
    facts, notes = {}, []
    for name, label in ((SPS, "SPS"), (NOVELS, "IN")):
        if name not in info:
            notes.append(label + " 未能核對。")
            continue
        row = facts[name] = info[name]
        classic = f"傳統保護有 {row['checks']} 個必要檢查" if row["protected"] else "未見傳統保護"
        notes.append(f"{label} {classic}，套用規則 {row['rules']} 條，變更工作流程的開放 PR {len(row['workflow_prs'])} 張。")
    return missing(facts, "".join(notes), "分別綁定補丁版本、目標分支及差異，確認保留所有必要檢查。")


def mac(key, repo, info, decision):
    name = DRILLS[key][0] if key in DRILLS else MSA
    space = info.get(name + "-disk", {})
    facts = dict(main=repo["sha"], disk=space)
    notes = []
    if key in DRILLS:
        item = info.get(key)
        if item:
            facts["code"] = item
            notes.append(f"#{item['pr']} 已合併，本機比對 main 相符 {item['local_matches']}/{len(item['files'])} 檔。")
        else:
            notes.append("無法核對合併版本及本機實作。")
        step = "確認同版程式、合成資料、隔離測試金鑰與復原比對方案。"
    else:
        step = NEXT[key]
        log = info.get("history", {})
        checked = info.get("verified_chain")
        if key == CHAIN and checked and checked["scope"] == digest(decision):
            return dict(state="ended", proof=checked,
                        note="已執行，不重跑。原版清單、正式收據及 750 期驗收列相符 85/85"
                             "（今彩 539 共 62 組、威力彩 23 組）。當批另含大樂透 31 組。未新增核准。")
        if log:
            facts["history"] = log
            if checked and key in (PRECHECK, RANK):
                facts["prior_chain"] = checked
                notes.append("原 85 組已逐一核對完成，不重跑。")
                if ("chain_time" in log and
                        _stamp(log["chain_time"]) > _stamp(checked["executed_at"])):
                    newer = info.get("verified_later_lineage")
                    if newer and newer["latest"] == log["chain_time"]:
                        facts["later_lineage"] = newer
                        notes.append(f"後續 {newer['cohorts']} 組大樂透串接，逐項核對 {newer['rows']} 筆證據，"
                                     f"新接 {newer['new']} 組、延長 {newer['extended']} 組。最新排名尚未驗證。")
                    else:
                        notes.append(f"之後另有 {log['chained']} 組串接紀錄，尚需核對其範圍及最新排名。")
                if key == RANK:
                    step = "核對後續變更後的排名預覽、備份和本次預檢通過紀錄。"
            elif key in (PRECHECK, CHAIN, RANK) and "chained" in log:
                notes.append(f"曾串接 {log['chained']} 組，其後另有 {log['later']} 筆變更。總數無法證明原 85 組範圍。")
            if key in (INVENTORY, COPY, REPLAY):
                notes.append(f"舊 P2 入庫紀錄 {log['inventory_merges']} 筆、B1 {log['batch_merges']} 筆，未對應本批。")
        if key in (CHAIN, RANK) and "lineage" in info and not checked:
            pairs = facts["lineage"] = info["lineage"]
            notes.append(f"本機退場和終端憑據配對有今彩 539 {pairs['daily']} 組、威力彩 {pairs['power']} 組。")
        if key == RANK and "ranking" in info:
            rank = facts["historical"] = info["ranking"]
            notes.append(f"歷史副本基準保持 {rank['baseline_valued_present_unchanged']}/{rank['baseline_valued_total']}，缺目前預覽。")
        if key == RANK and "page_comparison" in info:
            page = facts["historical_page"] = info["page_comparison"]
            notes.append(f"兩彩種歷史頁面比對 {page['matches']}/{page['rows']} 列相符。")
        if key in (V2, PRECHECK) and "stage_history" in info:
            logged = facts["stage_history"] = info["stage_history"]
            notes.append(f"B153 預檢指紋與入庫一致。B153、B154 各已匯入 {logged['b153']}、{logged['b154']} 個 run，"
                         "未證實為原題 v2，不重複匯入。")
        if key == V2 and "stage" in info:
            stage_info = facts["candidate"] = info["stage"]
            notes.append(f"BL77 候選清單有 {stage_info['strategies']} 個策略，其中 {stage_info['layout']} 個 layout，"
                         f"原版與 layout 可配對 {stage_info['pairs']} 組。尚未綁定本題。")
        if key in (COPY, REPLAY) and "readback" in info:
            facts["historical"] = info["readback"]
            if not info["readback"]["complete"]:
                notes.append("既有讀回紀錄標為不完整。")
    if "free_bytes" in space:
        notes.append(f"目前可用 {space['free_bytes'] / 2**30:.1f} GiB。")
    if "expired" in space:
        notes.append(f"租約已過期 {space['expired']} 筆、未過期 {space['unexpired']} 筆。")
    notes.append("尚缺本題來源指紋、安全目的地及足額有效租約的完整對應。")
    return missing(facts, "".join(notes), step)
