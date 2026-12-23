"""Read task lists and narrowly scoped evidence. No command or link in a source is executed."""
import base64
import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .validate import _stamp, _unique

CODE = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}"
START = re.compile(r"\bmsa_start[ \t]+(" + CODE + r")(?=[ \t])([^\n]*?--goal[ \t]+[^\s;&）]+[^\n]*)")
LINK = re.compile(r"\[([^\]\n]*)\]\((?:\./)?(" + CODE + r"\.txt)\)")
PLAIN_LINK = re.compile(r"(?<![\w/])([A-Za-z0-9][A-Za-z0-9_.-]{0,119}\.txt)\s*\(([a-fA-F0-9]{8,64})\)")
SUMMARY = re.compile(r"(?im)^(?:[ \t*\x60-]*STATUS[ \t]*[:：]|#{1,5} +STATUS[ \t]*\n(?:[ \t]*\n)?)"
                     r"[ \t*\x60]*([A-Z][A-Z0-9_-]*)\b(.*)$")
NOT_RUN = re.compile(r"(?im)^[ \t*\x60-]*NOT RUN[ \t]*[:：][ \t]*(.+)$")
NEXT = re.compile(r"(?im)^[ \t*\x60-]*(?:NEXT(?: STEP)?|下一步|解鎖條件)[ \t]*[:：][ \t]*(.+)$")
STATUS = {
    "NOT_STARTED": "pending", "待開工": "pending", "未開工": "pending", "尚未開工": "pending",
    "IN_PROGRESS": "running", "RUNNING": "running", "執行中": "running", "進行中": "running",
    "BLOCKED": "blocked", "阻塞": "blocked", "受阻": "blocked", "HOLD_PARTIAL": "blocked",
    "FAILED": "failed", "FAIL": "failed", "失敗": "failed", "撤回": "withdrawn", "作廢": "withdrawn",
    "SUPERSEDED": "withdrawn", "已取代": "withdrawn", "SKIPPED": "skipped", "已略過": "skipped",
    "PASS": "reported", "REPORTED": "reported", "已回報待驗": "reported", "已交付": "reported",
    "完成": "reported", "已完成": "reported", "DONE": "reported", "LOCAL_ARTIFACTS_COMPLETE": "reported",
    "COMPLETED": "reported", "COMPLETED_WITH_LIMITS": "reported", "COMPLETED_WITH_DATA_LIMITATIONS": "reported",
    "COMPLETED_WITH_LIMITATIONS": "reported",
    "COMPLETED_PREVIEW_ONLY_HOLD_CLEANUP": "reported",
    "COMPLETED_WITH_HOLD_ITEMS": "reported", "COMPLETED_LOCAL_CANDIDATE": "reported",
    "LOCAL_CANDIDATE_VERIFIED_NOT_PUBLISHED": "reported", "READ_ONLY_ANALYSIS_COMPLETE": "reported",
    "LOCAL_IMPLEMENTATION_AND_FOCUSED_VERIFICATION": "reported",
    "LOCAL_IMPLEMENTATION_AND_FOCUSED_VERIFICATION_PASS": "reported",
    "COMPLETED_PUBLISHED_CI_PASS": "reported",
    "IMPLEMENTED_PUSHED_PR_OPEN_CI_PENDING": "reported",
    "PASS_OFFLINE_PACKAGE_IDENTITY_AND_HISTORY_RECONCILIATION": "reported",
    "ACCEPTED": "reported", "已驗收": "reported", "NOT RUN": "not_run", "NOT_RUN": "not_run",
    "未執行": "not_run", "CLAIMED": "registered", "已認領": "registered",
}
SECRETS = re.compile(
    r"(?:https?://|file:|~/|/Users/|/private/|/tmp/|[a-z]:\\|local_[0-9a-f]{6}|[\w.+-]+@[\w.-]+|"
    r"(?:password|token|account|api.?key|secret|金鑰|帳號)\s*[:=]|gh[pousr]_|(?<![A-Za-z0-9])sk-[\w-]{12}|Bearer\s+|"
    r"[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12})", re.I)
ERRORS = (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError, RecursionError)


def clean(s, limit=200):
    if not isinstance(s, str):
        return ""
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)
    s = " ".join(s.replace("**", "").replace("\x60", "").split())
    if SECRETS.search(s) or "<" in s or ">" in s:
        return ""
    return s if len(s) <= limit else s[:limit] + "…"


def check_id(value):
    if not isinstance(value, str) or not re.fullmatch(CODE, value) or not clean(value):
        raise ValueError("invalid identifier")
    return value


def read(file):
    if file.is_symlink() or not file.is_file() or file.resolve() != file.absolute():
        raise ValueError("not a regular local source")
    before = file.stat()
    if before.st_size > 2_000_000:
        raise ValueError("source too large")
    raw = file.read_bytes()
    after = file.stat()
    if (before.st_ino, before.st_mtime_ns, before.st_size) != (after.st_ino, after.st_mtime_ns, len(raw)):
        raise ValueError("source changed while reading")
    return raw.decode("utf-8-sig"), {
        "file": file.name, "sha": hashlib.sha256(raw).hexdigest(),
        "modified": datetime.fromtimestamp(before.st_mtime, timezone.utc).isoformat(timespec="seconds"),
    }


def stamp(value):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            return _stamp(parsed.isoformat()).isoformat()
    except ERRORS:
        pass
    return None


def calendar(value):
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return None


def dated(root, pattern):
    """Only direct children. Never descend into a worktree, archive or linked folder."""
    found = []
    if not root.is_dir() or root.is_symlink():
        return found
    for sub in root.iterdir():
        m = pattern.fullmatch(sub.name)
        if m and calendar(m[1]) and sub.is_dir() and not sub.is_symlink():
            found.append((calendar(m[1]), sub))
    return sorted(found)


def item(repo, code, title, source, state="unknown", **fields) -> dict[str, Any]:
    return dict(repo=repo, code=code, title=clean(title) or code, state=state, refs=[source], **fields)


def report_metadata(row, provider=None, actor=None, model=None, model_ref=None):
    """Use only explicit metadata belonging to the selected report."""
    for key in ("provider", "actor", "model"):
        row.pop(key, None)
    if isinstance(provider, str) and provider.lower() in ("codex", "claude", "gemini", "dot", "muse"):
        row["provider"] = provider.lower()
    if isinstance(actor, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}", actor) and clean(actor):
        if actor.lower() not in ("unknown", "none", "null"):
            row["actor"] = actor
    if (isinstance(model, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", model)
            and model.lower() not in ("unknown", "none", "null") and isinstance(model_ref, str)
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", model_ref) and clean(model_ref)):
        row["model"] = model


def report_field(body, *names):
    """Read a single explicitly labelled line, never a prose or code example."""
    hits = re.findall(r"(?im)^[ \t]*(?:" + "|".join(map(re.escape, names)) +
                      r")[ \t]*[:：][ \t]*([^\n]+?)\s*$", body)
    return hits[0].strip() if len(hits) == 1 else None


def apply_field_contract(row, obj, ref, payload):
    """Replace report metadata only when the same selected observation pins its identity."""
    from .desk_fields import extract

    attempt = obj.get("attempt")
    if isinstance(attempt, str) and attempt.isdecimal():
        attempt = int(attempt)
    if type(attempt) is not int or attempt < 1:
        attempt = None
    version = obj.get("revision") or obj.get("version")
    identity = {"repo": row["repo"], "task_id": row["code"],
                "attempt": attempt, "version": version}
    selected = {**identity, "selected": True, "source_sha256": ref.get("sha"), "payload": payload}
    result = extract({"rows": [identity], "evidence": [selected]})["items"][0]
    row.pop("offline", None)
    for field in ("provider", "actor", "executor", "coordinator", "verifier", "model"):
        row[field] = result[field]
    # A report's own boolean and reference do not constitute an independent
    # model verification. This source has no trusted model-proof register.
    row["model"] = None
    row["observed"] = result["observed_at"]
    if result["version"]:
        row["version"] = result["version"]
    if row.get("state") == "running" and not row.get("observed"):
        row.update(state="last", last_state="IN_PROGRESS")
    identity_gap = next((gap for gap in result["gaps"] if gap.get("field") == "identity"), None)
    if identity_gap:
        row["_metadata_identity_gap"] = identity_gap


def source_expiry(observed: str | None, until: str | None, provider: Any,
                  source_policies: dict[str, Any]) -> str | None:
    at = stamp(observed) if observed else None
    if not at:
        return None
    policy = source_policies.get(provider) if isinstance(provider, str) else None
    ttls: list[int] = [value["ttl_seconds"] for value in source_policies.values()
                       if isinstance(value, dict) and type(value.get("ttl_seconds")) is int
                       and value["ttl_seconds"] > 0]
    ttl = policy.get("ttl_seconds") if isinstance(policy, dict) else min(ttls, default=3600)
    if type(ttl) is not int or ttl <= 0:
        ttl = min(ttls, default=3600)
    cap = _stamp(at) + timedelta(seconds=ttl)
    explicit_until = stamp(until) if until else None
    if explicit_until:
        cap = min(cap, _stamp(explicit_until))
    return cap.isoformat()


def explicit(row, label, ref, reason=None, next_step=None, observed=None, until=None):
    """A list or worker can report delivery but cannot grant acceptance."""
    token = label.strip().upper()
    state = STATUS.get(token, "unknown")
    row.update(state=state, observed=stamp(observed), until=stamp(until),
               blocker=clean(reason) if state in ("blocked", "failed") else "", next=clean(next_step))
    if state == "blocked" and (not row["blocker"] or not row["next"]):
        row["state"] = "incomplete"
        row["note"] = "阻塞回報缺少原因或解除條件。"
    if state == "running" and not (row["observed"] and row["until"]):
        row.update(state="last", last_state="IN_PROGRESS")
    else:
        row.pop("last_state", None)
    if token == "COMPLETED_PREVIEW_ONLY_HOLD_CLEANUP":
        row["note"] = "預覽已完成，清理仍暫停。"
    if token == "PASS_OFFLINE_PACKAGE_IDENTITY_AND_HISTORY_RECONCILIATION":
        row["note"] = "僅離線核對套件身分及歷史。"
    if token in ("ACCEPTED", "已驗收"):
        row["note"] = "底冊標示驗收，尚缺本機獨立驗收證據。"
    if ref != row["refs"][-1]:
        row["refs"].append(ref)


def prose(text):
    """Ignore examples and shell blocks while retaining actual source line numbers."""
    fence = ""
    lines = []
    for line in text.splitlines():
        if fence:
            if re.fullmatch(re.escape(fence[0]) + "{%d,}" % len(fence), line.strip()):
                fence = ""
        elif match := re.match(r"^[ \t]*(\x60{3,}|~{3,})", line):
            fence = match[1]
        else:
            lines.append(line)
            continue
        lines.append("")
    return "\n".join(lines)


def table_rows(repo, text, ref, source_policies=None):
    """Require an explicit identity and status. A checkbox alone carries neither."""
    headers = {}
    for n, raw in enumerate(text.splitlines(), 1):
        if not raw.strip().startswith("|"):
            headers = {}
            continue
        cells = [v.strip().strip("*\x60 ") for v in raw.strip().strip("|").split("|")]
        if "狀態" in cells or "state" in cells or "status" in cells or "Status" in cells:
            headers = {key.lower(): index for index, key in enumerate(cells)}
            continue
        if not headers or len(cells) != len(headers) or re.fullmatch(r"[- :]+", cells[0]):
            continue

        def field(*names):
            return next((cells[headers[k]] for k in names if k in headers), "")

        code = field("task_id", "代號", "任務代號", "id")
        if not re.fullmatch(CODE, code) or not clean(code):
            continue
        src = dict(ref, line=n)
        row = item(repo, code, field("任務", "工作", "內容", "標題", "summary", "title"), src)
        provider = field("source_provider", "provider", "平台")
        actor = field("actor", "回報者")
        executor = field("executor", "執行者")
        model = field("model", "模型")
        model_ref = field("model_ref", "模型來源")
        observed = field("回報時間", "observed_at")
        attempt = field("attempt", "嘗試")
        version = field("version", "revision", "版本", "提交版本")
        until = field("有效至", "stale_at")
        if field("狀態", "state", "status").strip().upper() in ("IN_PROGRESS", "RUNNING", "進行中", "執行中"):
            until = source_expiry(observed, until, provider.lower() if provider else None, source_policies or {})
        explicit(row, field("狀態", "state", "status"), src, field("阻塞原因", "原因", "blocker"),
                 field("下一步", "解鎖條件", "next_step"), observed, until)
        if attempt.isdecimal() and int(attempt) > 0:
            row["attempt"] = int(attempt)
        report_metadata(row, provider, actor, model, model_ref)
        apply_field_contract(row, {"attempt": attempt, "revision": version}, src, {
            "repo": repo, "task_id": code, "attempt": attempt, "revision": version,
            "status": field("狀態", "state", "status"), "source_provider": provider,
            "actor": actor, "executor": executor, "model": model, "model_ref": model_ref,
            "model_verified": field("model_verified", "model_verified").lower() == "true",
            "observed_at": observed, "stale_at": until,
        })
        if row.get("provider") and source_policies and row["provider"] in source_policies:
            row["offline"] = source_policies[row["provider"]].get("offline", False)
        yield row


_INLINE_TASK = re.compile(
    r"^[ \t]*(?:[-*+][ \t]+|\d+[.)][ \t]+)(?:\[[ xX]\][ \t]+)?"
    r"`(?P<code>[A-Za-z0-9][A-Za-z0-9_.-]{0,119})`(?P<tail>.*)$"
)
_INLINE_STATUS = re.compile(r"(?i)(?:^|[|;,])\s*(?:status|state|狀態)\s*[:：]\s*([A-Z][A-Z0-9_-]*)\b")
_INLINE_FIELD = re.compile(
    r"(?i)(?:^|[|;,])\s*(?P<key>source_provider|provider|平台|actor|回報者|executor|執行者|"
    r"model|模型|model_ref|模型來源|observed_at|回報時間|attempt|嘗試|version|revision|版本|"
    r"blocker|阻塞原因|原因|next_step|下一步|解鎖條件|stale_at|有效至)\s*[:：=]\s*"
    r"(?P<value>[^|;,]+)"
)


def inline_rows(repo, text, ref, source_policies=None):
    """Parse only explicit, code-styled task bullets with an explicit status label.

    Checkbox state is preserved as source text only; it never implies task state
    or acceptance. Missing/duplicate/unknown STATUS labels produce no row.
    """
    body = prose(text)
    for number, line in enumerate(body.splitlines(), 1):
        match = _INLINE_TASK.fullmatch(line)
        if not match:
            continue
        tail = match["tail"]
        statuses = list(_INLINE_STATUS.finditer(tail))
        if len(statuses) != 1:
            continue
        token = statuses[0][1].upper()
        if token not in STATUS:
            continue
        title = tail[:statuses[0].start()].strip(" \t|;,—–:-*")
        src = dict(ref, line=number)
        row = item(repo, match["code"], title or match["code"], src)
        values = {}
        for field_match in _INLINE_FIELD.finditer(tail):
            key = re.sub(r"[^a-z0-9]+", "_", field_match["key"].lower()).strip("_")
            value = clean(field_match["value"].strip().strip("`"))
            if value:
                values.setdefault(key, []).append(value)
        # Do not resolve repeated values by arrival order.
        if any(len(found) != 1 for found in values.values()):
            continue
        def field(*names):
            for name in names:
                key = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
                if key in values:
                    return values[key][0]
            return ""
        observed = field("observed_at", "回報時間")
        until = field("有效至", "stale_at")
        if STATUS[token] == "running":
            until = source_expiry(observed, until, field("source_provider", "provider", "平台"),
                                  source_policies or {})
        explicit(row, token, src, field("阻塞原因", "blocker"),
                 field("下一步", "解鎖條件", "next_step"), observed, until)
        provider = field("source_provider", "provider", "平台")
        actor = field("actor", "回報者")
        executor = field("executor", "執行者")
        model = field("model", "模型")
        report_metadata(row, provider, actor, model, field("model_ref", "模型來源"))
        attempt = field("attempt", "嘗試")
        if attempt.isdecimal() and int(attempt) > 0:
            row["attempt"] = int(attempt)
        apply_field_contract(row, {
            "attempt": attempt, "revision": field("version", "revision", "版本"),
        }, src, {
            "repo": repo, "task_id": row["code"], "attempt": attempt,
            "revision": field("version", "revision", "版本"), "status": token,
            "source_provider": provider, "actor": actor, "executor": executor,
            "model": model, "model_ref": field("model_ref", "模型來源"),
            "model_verified": False, "observed_at": observed, "stale_at": until,
        })
        if row.get("provider") and source_policies and row["provider"] in source_policies:
            row["offline"] = source_policies[row["provider"]].get("offline", False)
        yield row


def _merge_inline_row(rows, row):
    """Keep task identities unique and mark conflicting explicit states."""
    prior = rows.get(row["code"])
    if prior is None:
        rows[row["code"]] = row
        return
    prior_state, new_state = prior.get("state"), row.get("state")
    if prior_state in (None, "unknown", "registered", "pending") and new_state not in (
            None, "unknown", "registered", "pending"):
        row["refs"].extend(prior.get("refs", []))
        if prior.get("title") and prior["title"] != row.get("title"):
            row["title"] = prior["title"]
        rows[row["code"]] = row
        return
    if new_state in (None, "unknown", "registered", "pending"):
        prior.setdefault("refs", []).extend(row.get("refs", []))
        return
    prior.setdefault("refs", []).extend(row.get("refs", []))
    if prior_state != new_state:
        prior.update(state="conflict", note="同一逐項任務在同一清單有不同明示狀態，需核對。",
                     next="核對原清單中的重複任務列，保留唯一且有來源固定點的狀態。")


def prompt_title(line, label, code):
    short = code.split("-")[0].upper()
    cells = [clean(v) for v in line.strip("|").split("|")] if line.startswith("|") else []
    for v in cells:
        if (len(v) >= 8 and not v.endswith(".txt") and not re.fullmatch(r"[\da-f]{12,64}", v)
                and not re.search(r"SHA|(?:[MG]iB)|check-only|msa_start", v) and re.search(r"[\u4e00-\u9fff]", v)):
            return short + " · " + v
    return label if len(label) > 5 and not label.endswith(".txt") else short + " · " + code.partition("-")[2].replace("-", " ")


def prompts(repo, file, text, ref, warnings):
    """Only linked or SHA-pinned plain-text siblings with one task code are tasks."""
    versions = {}
    for n, line in enumerate(text.splitlines(), 1):
        references = [(label, name, None) for label, name in LINK.findall(line)]
        references.extend((name, name, prefix.lower()) for name, prefix in PLAIN_LINK.findall(line))
        seen = set()
        for label, name, prefix in references:
            if name in seen:
                continue
            seen.add(name)
            if not clean(name):
                continue
            try:
                body, pin = read(file.parent / name)
            except ERRORS:
                warnings.add("任務檔缺漏或無法讀取")
                continue
            if prefix and not pin["sha"].startswith(prefix):
                warnings.add("任務稿摘要與全文固定點不符，未採用")
                continue
            calls = {c for c, _ in START.findall(body)}
            if len(calls) != 1:
                warnings.add("部分連結為補充稿或無唯一代號，未另計任務")
                continue
            try:
                code = check_id(calls.pop())
            except ValueError:
                # Never echo the rejected text: it may be a credential.
                warnings.add("部分任務代號不合規則，已略過該筆")
                continue
            old = versions.setdefault(code, {})
            withdrawn = bool(re.match(r"^[（( ]*(?:已)?(?:撤回|作廢|停用)", body)) or "~~[" + label + "]" in line
            record = item(repo, code, prompt_title(line, label, code), dict(ref, line=n),
                          "withdrawn" if withdrawn else "unknown")
            record["refs"].append(pin)
            old[name] = record
    for code, variants in versions.items():
        active = [r for r in variants.values() if r["state"] != "withdrawn"]
        row = (active or list(variants.values()))[-1]
        row["versions"] = len(variants)
        yield row


def _source_record(path, name):
    """Make a path-free JSON envelope after the normal safe, stable file read."""
    _, ref = read(path)
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != ref["sha"]:
        raise ValueError("source changed while preparing identity check")
    return {"name": name, "content_b64": base64.b64encode(raw).decode("ascii"),
            "sha256": ref["sha"], "is_symlink": False, "regular_file": True}


def resolve_a1(repo, file, text, rows, guards, outputs, start, warnings):
    """Bind the five pinned MSA task reports without trusting aliases or file dates."""
    if repo != "MathStatisticalAnalysis":
        return
    from .desk_identity import TARGETS, resolve

    context = {"rows": [{"repo": repo, "code": row["code"]} for row in rows.values()],
               "readme": _source_record(file, "README.md"), "prompts": [], "reports": [],
               "evidence": {"identity": []}}
    for code, prompt_name in TARGETS.items():
        prompt_path = file.parent / prompt_name
        prompt_record = _source_record(prompt_path, prompt_name)
        context["prompts"].append(prompt_record)
        owners = []
        for day, guard in guards:
            if day < start:
                continue
            owner_path = guard / code / "owner.json"
            if owner_path.exists() or owner_path.is_symlink():
                owners.append((guard, owner_path))
        destinations = [(day, folder) for day, folder in outputs.get(code, []) if day >= start]
        if len(owners) != 1 or len(destinations) != 1:
            continue
        guard, owner_path = owners[0]
        _, folder = destinations[0]
        verification_path = folder / "verification.json"
        owner_record = _source_record(owner_path, "owner.json")
        verification_record = _source_record(verification_path, "verification.json")
        report_record = {"code": code, "output_leaf": folder.name,
                         "output_is_symlink": folder.is_symlink(), "owner": owner_record,
                         "verification": verification_record}
        context["reports"].append(report_record)
        try:
            verification = json.loads(base64.b64decode(
                verification_record["content_b64"], validate=True).decode("utf-8-sig"))
        except (ValueError, TypeError, UnicodeDecodeError):
            continue
        evidence_row = {"code": code, "sha256": prompt_record["sha256"],
                        "owner_sha256": owner_record["sha256"],
                        "verification_sha256": verification_record["sha256"],
                        "receipt_code": verification.get("task_code"), "match": True}
        context["evidence"]["identity"].append(evidence_row)

    result = resolve(context)
    for identity in result["items"]:
        code = identity["code"]
        row = rows.get(code)
        if not row or not identity.get("source_refs"):
            continue
        row["_identity_verified"] = True
        prompt_ref = next((ref for ref in identity["source_refs"] if ref.get("kind") == "prompt"), None)
        if prompt_ref:
            for line_no in prompt_ref.get("readme_lines", [])[:1]:
                row["refs"].append({"file": prompt_ref["name"], "sha": prompt_ref["sha256"],
                                    "line": line_no})
        if identity.get("alias"):
            row["_verified_alias"] = identity["alias"]
    if any(not item.get("source_refs") for item in result["items"]):
        warnings.add("部分任務來源稿、登記或回報未能唯一綁定，保留未知／最後已知狀態。")
    if result.get("warnings"):
        warnings.add("A1 任務身份核對有保守保留項。")


def referenced_codes(repo, text, ref, rows, guards, start):
    """Include explicitly referenced follow-ups even if no new prompt was issued."""
    known = set()
    for day, guard in guards:
        if day >= start:
            known.update(d.name for d in guard.iterdir() if not d.is_symlink()
                         and not d.name.startswith(("branch-", "goal-", "pr-"))
                         and d.is_dir() and (d / "owner.json").is_file())
    for n, line in enumerate(text.splitlines(), 1):
        for token in re.findall(r"(?<![\w-])[a-z][a-z0-9]*-[a-z0-9-]{3,100}(?![\w-])", line, re.ASCII):
            code = token if token in known else re.sub(r"-\d{8}$", "", token)
            if code in rows or code not in known or not clean(code):
                continue
            referenced = ("../" + token + "/" in line or "`" + code + "`" in line or
                          re.search(r"由\s*" + re.escape(code) + r"\s*取代", line))
            if referenced:
                rows[code] = item(repo, code, code.replace("-", " "), dict(ref, line=n))


def reviewed_delivery(row, owners, folder, obj, ref, binding):
    """Allow a reviewed short/datetime ID only for its exact local delivery.

    A binding supplies no state, metadata, or acceptance. A changed prompt,
    registration or report invalidates it even if the alias is unchanged.
    """
    if not binding or len(owners) != 1 or row.get("versions") != 1:
        return False
    owner, owner_ref = owners[0]
    pins = [r["sha"] for r in row["refs"] if r["file"].endswith(".txt")]
    code = row["code"]
    if (len(pins) != 1 or owner.get("output_root_normalized") != folder.name
            or obj.get("repo", row["repo"]) != row["repo"]):
        return False
    revision = obj.get("commit") if ref["file"].endswith("/verification.json") else obj.get("pinned_commit")
    if (not isinstance(revision, str) or not re.fullmatch("[a-f0-9]{40}", revision)
            or binding != {"prompt": pins[0], "registration": owner_ref["sha"], "report": ref["sha"],
                           "file": ref["file"], "revision": revision}):
        return False
    if ref["file"].endswith("/verification.json"):
        checks = obj.get("acceptance", {}).get("focused_pytest_final", {})
        # A PR or CI state alone is never evidence of a delivered result.
        if (obj.get("task_code") != code.partition("-")[0].upper() or "task_id" in obj
                or obj.get("guard_exit") != 0 or checks.get("exit") != 0
                or checks.get("failed") != 0 or not checks.get("passed")
                or obj.get("status") not in ("CI_PENDING", "MERGED_AFTER_CI_SUCCESS_ON_UPDATED_HEAD")):
            return False
    elif ref["file"].endswith("/result.json"):
        if (obj.get("task_id") != folder.name.replace("-", "_").upper() or "task_code" in obj
                or obj.get("task_lifecycle_state") != "COMPLETED"
                or obj.get("overall_status") != "COMPLETED_WITH_FINDINGS"
                or not obj.get("cases") or not obj.get("files")):
            return False
        for proof in obj["files"].values():
            relative = Path(proof["path"])
            if relative.is_absolute() or ".." in relative.parts:
                return False
            if read(folder / relative)[1]["sha"] != proof["sha256"]:
                return False
    else:
        return False
    return True


def local_evidence(row, guards, outputs, start, warnings, source_policies=None, binding=None):
    code = row["code"]
    from .desk_identity import TARGETS
    if code in TARGETS and row.get("_identity_verified") is not True:
        return
    owners = []
    for day, guard in guards:
        if day < start:
            continue
        f = guard / code / "owner.json"
        if not f.exists():
            continue
        raw, ref = read(f)
        obj = json.loads(raw, object_pairs_hook=_unique)
        if obj.get("code") != code or not stamp(obj.get("created_at")):
            raise ValueError("owner identity")
        owners.append((obj, dict(ref, file=guard.name + "/" + code + "/owner.json")))
    if len(owners) > 1:
        raise ValueError("ambiguous reservation")
    if owners:
        owner, ref = owners[0]
        row["refs"].append(ref)
        row["registered"] = stamp(owner["created_at"])
        if owner.get("goal_normalized"):
            row["_goal"] = hashlib.sha256(owner["goal_normalized"].encode()).hexdigest()
            row["_parent"] = owner.get("continued_from")
        if row["state"] == "unknown":
            row["state"] = "registered"
    candidates = [(day, d) for day, d in outputs.get(code, []) if day >= start]
    if len(candidates) > 1:
        raise ValueError("ambiguous outputs")
    for _, folder in candidates:
        found = False
        for name in ("result.json", "summary.json", "verification.json", "summary.md", "report.md", "decision.md",
                     "acceptance-status.md", "progress.json"):
            reviewed = False
            file = folder / name
            if not file.exists():
                continue
            raw, ref = read(file)
            ref["file"] = folder.name + "/" + name
            if name.endswith(".md"):
                body = prose(raw)
                hit = SUMMARY.search(body)
                if not hit:
                    continue
                obj = {"status": hit[1], "blocker": hit[2].strip("。； *\x60")}
                obj.update(source_provider=report_field(body, "source_provider", "provider", "平台"),
                           actor=report_field(body, "actor", "執行者"), model=report_field(body, "model", "模型"),
                           model_ref=report_field(body, "model_ref", "模型來源"),
                           observed_at=report_field(body, "observed_at", "回報時間"),
                           stale_at=report_field(body, "stale_at", "有效至"))
                obj["attempt"] = report_field(body, "attempt")
                obj["revision"] = report_field(body, "revision", "version", "commit")
                if name == "decision.md":
                    lead = code.split("-")[0]
                    if not re.search(r"(?im)^#\s+" + re.escape(lead) + r"(?=\b|[｜：])", body):
                        continue
                    observed = re.search(r"(?im)^Generated:\s*(\S+)", body)
                    if observed:
                        obj["observed_at"] = observed[1]
                ref["line"] = body.count("\n", 0, hit.start()) + 1
                obj["not_run"] = NOT_RUN.findall(body)
                metadata_payload = body
                if step := NEXT.search(body):
                    obj["next_step"] = step[1]
                elif hit[1].upper() == "BLOCKED" and (space := re.search(
                        r"only after available disk headroom is at least (\d+(?:\.\d+)? GiB)\.", body)):
                    obj["next_step"] = "原回報要求可用磁碟空間至少達 " + space[1] + " 才能續行。"
                    if obj["blocker"].startswith("on workspace disk headroom"):
                        obj["blocker"] = "原回報指出工作區磁碟空間不足，已中斷。"
            else:
                obj = json.loads(raw, object_pairs_hook=_unique)
                if not isinstance(obj, dict):
                    continue
                metadata_payload = obj
                prompt = obj.get("prompt")
                pin = obj.get("prompt_sha256") or (prompt.get("sha256") if isinstance(prompt, dict) else None)
                if pin and not any(r["sha"] == pin for r in row["refs"] if r["file"].endswith(".txt")):
                    warnings.add("部分回報版本不同，未套用")
                    continue
                if ((isinstance(obj.get("task_code"), str) and obj["task_code"] != code
                     and obj["task_code"] != row.get("_verified_alias"))
                        or (obj.get("task_id") and obj["task_id"] != code and not pin)):
                    if not reviewed_delivery(row, owners, folder, obj, ref, binding):
                        raise ValueError("wrong task")
                    reviewed = True
            token = obj.get("status") or obj.get("state")
            receipt = not token and name == "verification.json" and obj.get("prompt_sha256") and obj.get("task_code") == code
            if receipt or reviewed:
                token = "REPORTED"
            if not isinstance(token, str) or token.upper() not in STATUS:
                continue
            observed = stamp(obj.get("observed_at") or obj.get("observed_at_utc") or
                             (obj.get("updated_at_utc") if name == "progress.json" else None))
            attempt = obj.get("attempt")
            if isinstance(attempt, str) and attempt.isdecimal():
                attempt = int(attempt)
            prior_attempt = row.get("attempt")
            newer = False
            if type(prior_attempt) is int and type(attempt) is int and attempt > 0:
                if attempt < prior_attempt:
                    continue
                newer = attempt > prior_attempt
            if not newer and found and not observed:
                continue
            if not newer and row.get("observed") and (not observed or _stamp(observed) < _stamp(row["observed"])):
                continue
            if (not newer and observed and row.get("observed") and _stamp(observed) == _stamp(row["observed"])
                    and row["state"] != STATUS[token.upper()]):
                row["refs"].append(ref)
                raise ValueError("conflicting status")
            row.pop("note", None)
            row.pop("not_run", None)
            row.pop("version", None)
            row.pop("_metadata_identity_gap", None)
            if receipt:
                row["note"] = "有對應任務與版本的交付檔，未推定測試或驗收通過。"
            if reviewed:
                row["note"] = ("隔離測試已有結果及發現，未驗收正式介面。" if name == "result.json"
                               else "已核對原任務、登記及自測交付版本。PR 狀態不作為驗收。")
            provider = obj.get("source_provider") or obj.get("provider")
            until = obj.get("stale_at")
            if STATUS[token.upper()] == "running":
                until = source_expiry(observed, until, provider, source_policies or {})
            explicit(row, token, ref, obj.get("blocker") or obj.get("current_blocker") or obj.get("reason"),
                     obj.get("next_step"), observed, until)
            report_metadata(row, obj.get("source_provider") or obj.get("provider"), obj.get("actor"),
                            obj.get("model"), obj.get("model_ref"))
            if isinstance(attempt, int) and not isinstance(attempt, bool) and attempt > 0:
                row["attempt"] = attempt
            else:
                row.pop("attempt", None)
            if isinstance(obj.get("not_run"), list):
                row["not_run"] = [clean(s) for s in obj["not_run"] if clean(s)][:12]
            if isinstance(obj.get("tooling_scope_deviation"), dict):
                row["note"] = "回報記錄工具範圍偏差；需對照原任務範圍獨立驗收。"
            apply_field_contract(row, obj, ref, metadata_payload)
            if reviewed and binding:
                row["version"] = binding["revision"]
            if (isinstance(row.get("provider"), str) and source_policies
                    and row["provider"] in source_policies):
                row["offline"] = source_policies[row["provider"]].get("offline", False)
            found = True


def deliveries(line):
    """Read only named, explicitly completed items, never counts or a list of PRs."""
    group = re.search(r"：完成 (\d+) 份，([^。]+)。", line)
    if group:
        names = [re.fullmatch(r"([A-Z]+\d+[A-Z0-9]*)（[^（）]+）", s) for s in group[2].split("、")]
        if len(names) == int(group[1]) and all(names):
            yield from (m[1] for m in names if m)
    for match in re.finditer(r"(?:^|。)([A-Z]+\d+[A-Z0-9]*) 的補充指示完成[，：]", line):
        yield match[1]


def round_list(repo, scratch, source_policies=None, bindings=None):
    rounds = dated(scratch, re.compile(r"next-round-(\d{8}|\d{4}-\d{2}-\d{2})"))
    if not rounds:
        return None
    start, folder = rounds[-1]
    if len(rounds) > 1 and rounds[-2][0] == start:
        raise ValueError("ambiguous current round")
    file = folder / "README.md"
    text, ref = read(file)
    text = prose(text)
    ref["file"] = folder.name + "/" + file.name
    warnings = set()
    rows = {r["code"]: r for r in prompts(repo, file, text, ref, warnings)}
    for row in table_rows(repo, text, ref, source_policies):
        prior = rows.get(row["code"])
        if prior:
            if (type(prior.get("attempt")) is int and type(row.get("attempt")) is int
                    and prior.get("state") not in ("registered", "unknown")):
                from .desk_observation_order import choose

                selection = choose({"prior": [prior], "evidence": [row]})["items"][0]
                if selection.get("state") == "conflict":
                    row.update(state="conflict", note="同一次任務回報的時間、狀態或欄位有衝突，需核對。",
                               next="核對原始回報及相符版本後再保留唯一狀態。")
                    for field in ("provider", "actor", "executor", "coordinator", "verifier", "model"):
                        row[field] = None
                    row["refs"].extend(prior["refs"])
                    rows[row["code"]] = row
                    continue
                if row["attempt"] != prior["attempt"]:
                    if row["attempt"] < prior["attempt"]:
                        prior["refs"].extend(row["refs"])
                        rows[row["code"]] = prior
                    else:
                        row["refs"].extend(prior["refs"])
                        rows[row["code"]] = row
                    continue
            old_state, new_state = prior.get("state"), row.get("state")
            old_observed, new_observed = prior.get("observed"), row.get("observed")
            if old_state not in (None, "unknown") and new_state not in (None, "unknown"):
                old_time = _stamp(old_observed) if old_observed else None
                new_time = _stamp(new_observed) if new_observed else None
                if old_state != new_state and (old_time is None or new_time is None):
                    row.update(state="conflict", note="同一任務的狀態沒有可比觀測時間，需核對。",
                               next="由來源補含時區的狀態觀測時間，再核對唯一狀態。")
                elif old_time and new_time and old_time == new_time and old_state != new_state:
                    row.update(state="conflict", note="同一回報時間有不同狀態。",
                               next="核對同一任務的原始回報與版本後再保留唯一狀態。")
                elif old_time and new_time and new_time < old_time:
                    prior["refs"].extend(row["refs"])
                    rows[row["code"]] = prior
                    continue
                elif old_time is None and new_time is not None and old_state == new_state:
                    pass
                elif old_time is not None and new_time is None and old_state == new_state:
                    for field in ("state", "last_state", "observed", "until", "blocker", "next", "note",
                                  "attempt", "version", "provider", "actor", "executor", "coordinator",
                                  "verifier", "model", "offline"):
                        if field in prior:
                            row[field] = prior[field]
            row["refs"].extend(prior["refs"])
        rows[row["code"]] = row
    for inline_row in inline_rows(repo, text, ref, source_policies):
        _merge_inline_row(rows, inline_row)
    guards = dated(scratch, re.compile(r"run-guard-(\d{8}|\d{4}-\d{2}-\d{2})"))
    if repo == "MathStatisticalAnalysis":
        referenced_codes(repo, text, ref, rows, guards, start)
    outputs = {}
    for d in scratch.iterdir():
        key, _, suffix = d.name.rpartition("-")
        if key in rows and calendar(suffix) and not d.is_symlink() and d.is_dir():
            outputs.setdefault(key, []).append((calendar(suffix), d))
    if repo == "MathStatisticalAnalysis":
        try:
            resolve_a1(repo, file, text, rows, guards, outputs, start, warnings)
        except ERRORS:
            warnings.add("A1 原始任務稿或回報無法安全讀取，未做別名綁定。")
    for row in rows.values():
        if row["state"] not in ("withdrawn", "conflict"):
            try:
                local_evidence(row, guards, outputs, start, warnings, source_policies,
                               (bindings or {}).get(row["code"]))
            except ERRORS:
                row.update(state="conflict", note="識別碼、版本或輸出無法唯一核對。")
        row.pop("_verified_alias", None)
        row.pop("_identity_verified", None)
    # Apply only explicit corrections naming one exact short code. Do not ingest prose as a task.
    aliases = {}
    for code in rows:
        aliases.setdefault(code.partition("-")[0].upper(), []).append(code)
    for n, line in enumerate(text.splitlines(), 1):
        plain = line.replace("**", "").strip("- ")
        for alias in deliveries(plain):
            if len(aliases.get(alias, [])) != 1:
                continue
            prior = rows[aliases[alias][0]]
            if n > prior["refs"][0]["line"] and prior["state"] in ("registered", "unknown"):
                explicit(prior, "REPORTED", dict(ref, line=n))
                prior["note"] = "交接文列出本輪或補充指示完成，僅限所述範圍。"
        strike = re.match(r"^\|\s*~~([A-Z]+\d+[A-Z0-9]*)~~\s*\|.*撤回", plain)
        if strike:
            plain = strike[1] + " 撤回"
        plain = plain.removeprefix("取代關係：")
        # A named result table is a worker report, even when it says tests passed.
        cells = [clean(c) for c in plain.strip("|").split("|")]
        if plain.startswith("|") and len(cells) == 3:
            short = re.match(r"^([A-Z]+\d+[A-Z0-9]*)(?:｜| |$)", cells[0])
            if short and len(aliases.get(short[1], [])) == 1:
                prior = rows[aliases[short[1]][0]]
                if (n > prior["refs"][0]["line"] and prior["state"] in ("registered", "unknown")
                        and (re.search(r"\d+ passed\b|交叉差集 0\b", cells[0]) or re.search(r"原驗收 \d+/\d+", cells[1]))):
                    explicit(prior, "REPORTED", dict(ref, line=n))
                    prior["note"] = (cells[2] or "交接表有測試紀錄，尚無正式驗收證據。")
        failed = re.match(r"^([A-Z]+\d+[A-Z0-9]*) 未完成：([^。]*FAILED)\b", plain)
        if failed and len(aliases.get(failed[1], [])) == 1:
            prior = rows[aliases[failed[1]][0]]
            if n > prior["refs"][0]["line"] and prior["state"] in ("registered", "unknown"):
                explicit(prior, "FAILED", dict(ref, line=n), failed[2])
        hit = re.match(r"^([A-Z]+\d+[A-Z0-9]*)[ ：:]+(?:\d{1,2}:\d\d )?(撤回|作廢|BLOCKED)(?:[。 ，：:（]|$)(.*)", plain)
        if not hit or len(aliases.get(hit[1], [])) != 1:
            continue
        row = rows[aliases[hit[1]][0]]
        if n <= row["refs"][0]["line"] or row["state"] not in ("unknown", "registered", "withdrawn"):
            continue
        explicit(row, hit[2], dict(ref, line=n), hit[3].split("；")[0])
    if not rows:
        warnings.add("清單缺可識別的逐項代號或格式未支援")
    return list(rows.values()), sorted(warnings), ref
