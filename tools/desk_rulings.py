"""Issue private review snapshots from new observations. Never issue execution approvals."""
import re
import subprocess
from datetime import timedelta

from . import desk_evidence as evidence
from . import desk_github as gh
from .desk_rounds import ERRORS
from .desk_snapshot import digest
from .validate import _stamp

MMS = "MoneyMarketStrategies"
MSA = evidence.MSA
NOVELS = evidence.NOVELS
FILES = ("PROJECT_CONTEXT.md", "PROJECT_PROFILE.md", "RUNBOOK.md")
PATH = re.compile(r"(?:/(?:Users|home)/[^\s/]+/|[A-Za-z]:\\Users\\[^\s\\]+\\)")
GROUPS = {"msa-844-845-merge": (844, 845), "msa-842-843-update": (842, 843)}
DOC_ID = "moneymarket-ai-path"
RUNS_ID = evidence.RUNS


def context(repo):
    """Use fixed paths only. Raw files, excerpts and account or path strings never leave this function."""
    pin = repo["sha"]
    fields = [gh.blob("f%d" % i, pin, ".ai/ai-context/" + name) for i, name in enumerate(FILES)]
    fields.append('tree:object(expression:"' + pin + ':.ai/ai-context"){...on Tree{oid entries{name oid type}}}')
    data = gh.repo(gh.query([gh.field(0, MMS, " ".join(fields))]), 0, MMS)
    tree = data["tree"]
    entries = {e["name"]: e["oid"] for e in tree["entries"] if e["type"] == "blob"}
    if set(entries) != set(FILES) or len(tree["entries"]) != len(FILES) or not gh.OID.fullmatch(tree["oid"]):
        raise ValueError("document scope changed")
    counts = []
    for i, name in enumerate(FILES):
        doc = data["f%d" % i]
        if doc["oid"] != entries[name]:
            raise ValueError("document pin mismatch")
        counts.append(len(PATH.findall(gh.blob_bytes(doc).decode("utf-8"))))
    return dict(tree=tree["oid"], files=len(counts), affected=sum(i > 0 for i in counts), hits=sum(counts))


def observe(result, workspace=None):
    """An unavailable optional probe holds that subject only."""
    pending = {d["id"]: d for d in result["raw"]["decisions"] if d["status"] == "pending"}
    probes = {"pending_v1": evidence.collect(result, pending, workspace)}
    target = result["repos"].get(MMS)
    if target and pending.get(DOC_ID, {}).get("repo") == MMS and target["branch"] == "main":
        try:
            probes[DOC_ID] = context(target)
        except (*ERRORS, subprocess.SubprocessError):
            result["warnings"].append(MMS + " 的裁定證據未能重查，暫停此題。")
    return probes


def terminal(repo, numbers, at):
    pins = []
    for number in numbers:
        r = repo["pulls"].get(str(number))
        if (not r or r.get("number") != number or r.get("base") != "main"
                or not all(gh.OID.fullmatch(r.get(k) or "") for k in ("head", "base_sha"))
                or not r.get("closed_at") or _stamp(r["closed_at"]) > at):
            return None
        if r["state"] == "MERGED" and r.get("merged") is True:
            if (not gh.OID.fullmatch(r.get("merge_sha") or "") or not r.get("merged_at")
                    or _stamp(r["merged_at"]) > _stamp(r["closed_at"])):
                return None
        elif (r["state"] != "CLOSED" or r.get("merged") is not False
              or r.get("merged_at") is not None or r.get("merge_sha") is not None):
            return None
        pins.append(r)
    return pins


def check(d, source, probes, at):
    key, name = d["id"], d["repo"]
    targets = d.get("target_repos", [])
    repos = source["repos"]
    proof = probes.get(key)

    def hold(note):
        return {"state": "missing", "note": note}

    if d["status"] != "pending":
        return {"state": "record", "note": "保留底冊狀態，無新派送。"}
    info = probes.get("pending_v1")
    if info is not None:
        if ((key == evidence.WORKFLOW and not targets)
                or (key == evidence.PATCH and targets == [gh.OWNER + "/" + n for n in (evidence.SPS, NOVELS)])):
            return evidence.patches(key, info)
    if not targets:
        return hold("未指定目標 Repo 和待核對版本。")
    if any(t.split("/")[-1] not in repos for t in targets):
        return hold("目標 Repo 未能核對。")
    if not name or [t.split("/")[-1] for t in targets] != [name]:
        return hold("需逐一指定各 Repo 的 PR、分支保護規則與補丁版本。")
    repo = repos[name]
    if key in GROUPS and name == MSA:
        nums = GROUPS[key]
        if source["refs"].get(key) == [[name, n] for n in nums]:
            pins = terminal(repo, nums, at)
            if pins:
                note = "、".join("#%d %s" % (r["number"], "已合併" if r["merged"] else "已關閉未合併")
                                for r in pins)
                return dict(state="ended", note=note + "。原題已失效，未推定裁定或核准。", proof=pins)
        return hold("需核對每張 PR 的目標、結束狀態及合併提交。")
    if (info is not None and targets == [gh.OWNER + "/" + name] and repo["branch"] == "main"
            and ((key in evidence.NEXT and name == MSA)
                 or (key in evidence.DRILLS and name == evidence.DRILLS[key][0]))):
        return evidence.mac(key, repo, info, d)
    if d.get("depends_on") or d.get("requires"):
        return hold("缺少本次範圍的前置裁定與通過收據。")
    if d.get("claimed_by") or d.get("approval") or d.get("review_after"):
        return hold("需重查原認領、核准或重審條件。")
    if set(d.get("live_checks", [])) == {"capacity", "lease", "source_fingerprint", "destination"}:
        return hold("缺少本次來源指紋、目的地、可用容量及有效租約。")
    if (set(d.get("live_checks", [])) != {"target", "scope", "source_fingerprint"}
            or repo["branch"] != "main" or not d.get("must_recheck_live")):
        return hold("尚無可核對此題範圍的即時證據。")
    if key == RUNS_ID and name == NOVELS and info is not None and targets == [gh.OWNER + "/" + name]:
        return evidence.workers(d, repo, info.get(key), at)
    if key == RUNS_ID and name == NOVELS and proof is not None:  # prior cache, never dispatchable
        return hold(f"已核對 #37 後的合併紀錄，查到 {len(proof)} 張。仍缺五次完整的穩定性證據。")
    if (key == DOC_ID and name == MMS and proof and proof["files"] == len(FILES)
            and d["question"] == "MoneyMarket .ai context 文件本機路徑如何處置？"
            and {o["id"]: o["label"] for o in d["options"]} == {"redact": "移除/遮蔽路徑", "keep": "保留"}
            and d.get("option_actions") == {"redact": "needs_review", "keep": "needs_review"}):
        if not proof["hits"]:
            return dict(hold("目前未再檢出本機路徑，請確認是否已處理。"), proof=proof)
        note = ("預設分支的 %d 份文件中，有 %d 份含本機使用者路徑，共 %d 處。"
                % (proof["files"], proof["affected"], proof["hits"]))
        return dict(state="ready", note=note, proof=proof, repo_sha=repo["sha"])
    return hold("題目版本、目標或證據不足，請重新核對。")


def issue(source, packet, probes, interval):
    """Bind each ruling to its material scope. Heartbeats change validity, not the question."""
    start, end = _stamp(source["observed_at"]), _stamp(source["completed_at"])
    limit = start + timedelta(seconds=min(300, interval * 2))
    if not start <= end < limit:
        raise ValueError("observations out of window")
    versions = {d["id"]: d["version"] for d in packet["snapshot"]["decisions"]}
    entries = {}
    for d in source["raw"]["decisions"]:
        key = d["id"]
        row = check(d, source, probes, end)
        row["version"] = versions[key]
        row["scope"] = digest([key, row["version"], row["state"], row.get("proof")])
        entries[key] = row
    body = dict(format=1, mode="review_only", execution_allowed=False, source=source["source"],
                decisions_sha=source["decisions_sha"], updated_at=source["observed_at"],
                completed_at=source["completed_at"], stale_at=limit.isoformat(), items=entries)
    return {**body, "sha256": digest(body)}
