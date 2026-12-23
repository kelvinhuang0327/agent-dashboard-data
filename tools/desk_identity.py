"""Resolve five DASH9-A1 task identities from pinned, read-only source material.

The caller supplies JSON-safe base64 file contents from explicitly allowlisted
direct-child filenames. This module never opens a path or executes source text.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
from typing import Any


TARGETS = {
    "dx3r2-live-recheck-after-dh1": "dx3r2-live-recheck-after-dh1-1218.txt",
    "gx4p-publish": "gx4p-publish-1218.txt",
    "rs2p-publish": "rs2p-publish-1218.txt",
    "wg6p-publish": "wg6p-publish-1218.txt",
    "ws10p-publish": "ws10p-publish-1218.txt",
}
SUPPLEMENT_NAMES = (
    "b153-followup-skip-slow.txt",
    "m2l-followup-evo-excluded.txt",
    "continuation-workspace-authorization.txt",
    "b154-layout-strategies.txt",
    "wg1r2-followup-manifest-restored.txt",
    "r713r6-b153m-paste-in-fix-1217.txt",
    "publish-and-restart-1218.txt",
)
CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}\Z")
SHA = re.compile(r"[a-fA-F0-9]{64}\Z")
START_LINE = re.compile(r"\bmsa_start[ \t]+([A-Za-z0-9][A-Za-z0-9_.-]{0,119})(?=[ \t])([^\n]*)")
ARG = {
    "continue_of": re.compile(r"(?:^|[ \t])--continue-of[= \t]+([^\s;&）]+)"),
    "goal": re.compile(r"(?:^|[ \t])--goal[= \t]+([^\s;&）]+)"),
}
PREFIX = re.compile(r"(?i)(?<![0-9a-f])[0-9a-f]{8,64}(?![0-9a-f])")


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _decode(record: Any, expected_name: str) -> tuple[bytes, str] | None:
    if not isinstance(record, dict) or record.get("name") != expected_name:
        return None
    name = record.get("name")
    if (not isinstance(name, str) or name != name.rsplit("/", 1)[-1]
            or name != name.rsplit("\\", 1)[-1] or name in (".", "..")
            or record.get("is_symlink") is True or record.get("regular_file") is False):
        return None
    encoded = record.get("content_b64")
    if not isinstance(encoded, str):
        return None
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError):
        return None
    actual = hashlib.sha256(raw).hexdigest()
    supplied = record.get("sha256")
    if not isinstance(supplied, str) or not SHA.fullmatch(supplied) or supplied.lower() != actual:
        return None
    return raw, actual


def _json_file(record: Any, expected_name: str) -> tuple[dict[str, Any], str] | None:
    decoded = _decode(record, expected_name)
    if not decoded:
        return None
    raw, pin = decoded
    try:
        value = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique)
    except (UnicodeDecodeError, ValueError, TypeError):
        return None
    return (value, pin) if isinstance(value, dict) else None


def _all_unique(records: Any, names: tuple[str, ...]) -> dict[str, dict[str, Any]] | None:
    if not isinstance(records, list):
        return None
    result: dict[str, dict[str, Any]] = {}
    allowed = set(names)
    for record in records:
        if not isinstance(record, dict) or record.get("name") not in allowed:
            continue
        name = record["name"]
        if name in result:
            return None
        result[name] = record
    return result


def _start(text: str) -> tuple[str, str, str] | None:
    calls: list[tuple[str, str, str]] = []
    for line in text.splitlines():
        match = START_LINE.search(line)
        if not match:
            continue
        code, args = match.groups()
        continued = ARG["continue_of"].search(args)
        goal = ARG["goal"].search(args)
        if continued and goal:
            calls.append((code, continued[1], goal[1]))
    return calls[0] if len(calls) == 1 and CODE.fullmatch(calls[0][0]) else None


def _reference_lines(readme: str, name: str, sha: str) -> list[int]:
    found = []
    for line_no, line in enumerate(readme.splitlines(), 1):
        if name not in line:
            continue
        if any(sha.startswith(token.lower()) for token in PREFIX.findall(line)):
            found.append(line_no)
    return found


def _alias(code: str) -> str:
    return code.partition("-")[0].upper()


def _status(report: dict[str, Any]) -> str | None:
    token = report.get("status")
    if token == "COMPLETED_PUBLISHED_CI_PASS":
        return "reported"
    if token is None:
        delivery = report.get("pull_request") or report.get("pr")
        if isinstance(delivery, dict):
            number = delivery.get("number")
            state = delivery.get("state") or delivery.get("final_state")
            if isinstance(number, int) and not isinstance(number, bool) and number > 0:
                if state in (None, "OPEN", "MERGED", "CLOSED"):
                    return "reported"
    return None


def _supplements(records: Any, evidence: Any) -> tuple[list[dict[str, Any]], list[str]]:
    supplied = _all_unique(records, SUPPLEMENT_NAMES)
    if supplied is None:
        return [], ["supplement source list is duplicate or malformed"]
    evidence_rows = {}
    if isinstance(evidence, dict) and isinstance(evidence.get("supplements"), list):
        evidence_rows = {r.get("name"): r for r in evidence["supplements"] if isinstance(r, dict)}
    results = []
    for name in SUPPLEMENT_NAMES:
        record = supplied.get(name)
        decoded = _decode(record, name) if record else None
        pin = decoded[1] if decoded else None
        pinned = evidence_rows.get(name, {}).get("sha256")
        if not pin or pin != pinned:
            results.append({"name": name, "classification": "unverified", "task_code_count": None,
                            "sha256": None, "executed": False})
            continue
        text = decoded[0].decode("utf-8-sig", errors="replace")
        start_codes = sorted({m[0] for line in text.splitlines() if (m := START_LINE.search(line))})
        withdrawn = name == "publish-and-restart-1218.txt" or bool(
            re.match(r"^\s*[（(【]?\s*(?:已)?(?:撤回|作廢|停用|SUPERSEDED)", text[:500], re.I)
        )
        evidence_row = evidence_rows.get(name, {})
        classification = "withdrawn" if withdrawn else "supplement-only"
        results.append({"name": name, "classification": classification,
                        "msa_start_count": len(start_codes),
                        "referenced_id_count": evidence_row.get("ids") if type(evidence_row.get("ids")) is int else None,
                        "reference_mentions": evidence_row.get("mentions") if type(evidence_row.get("mentions")) is int else None,
                        "sha256": pin, "executed": False})
    return results, []


def resolve(context: dict[str, Any]) -> dict[str, Any]:
    """Resolve only A1's five MSA rows. Missing/ambiguous evidence remains unknown."""
    warnings: list[str] = []
    if not isinstance(context, dict):
        return {"items": [], "warnings": ["context must be an object"], "supplements": []}

    rows = context.get("rows")
    if not isinstance(rows, list):
        rows = []
    all_codes = [r.get("code") for r in rows if isinstance(r, dict) and isinstance(r.get("code"), str)]
    alias_counts: dict[str, int] = {}
    for code in all_codes:
        alias_counts[_alias(code)] = alias_counts.get(_alias(code), 0) + 1

    readme_record = context.get("readme")
    readme_decoded = _decode(readme_record, "README.md")
    readme_text = readme_decoded[0].decode("utf-8-sig", errors="replace") if readme_decoded else ""
    if not readme_decoded:
        warnings.append("清冊原稿未通過固定點或一般檔案檢查。")

    prompt_records = _all_unique(context.get("prompts"), tuple(TARGETS.values()))
    report_records = context.get("reports") if isinstance(context.get("reports"), list) else []
    evidence = context.get("evidence") if isinstance(context.get("evidence"), dict) else {}
    evidence_rows: dict[str, list[dict[str, Any]]] = {}
    for record in evidence.get("identity", []) if isinstance(evidence.get("identity"), list) else []:
        if isinstance(record, dict) and isinstance(record.get("code"), str):
            evidence_rows.setdefault(record["code"], []).append(record)

    items: list[dict[str, Any]] = []
    for code, prompt_name in TARGETS.items():
        matching_rows = [r for r in rows if isinstance(r, dict) and r.get("repo") == "MathStatisticalAnalysis"
                         and r.get("code") == code]
        base = {"repo": "MathStatisticalAnalysis", "code": code, "state": "unknown",
                "observed_at": None, "source_refs": [], "blocker": "無法唯一核對任務來源身分。",
                "next_step": "補足唯一清冊引用、完整稿件固定點或對應回報。"}
        if len(matching_rows) != 1:
            base["blocker"] = "清冊中任務列缺漏或重複。"
            items.append(base)
            continue
        row = matching_rows[0]
        prompt_record = prompt_records.get(prompt_name) if prompt_records else None
        prompt_decoded = _decode(prompt_record, prompt_name) if prompt_record else None
        evidence_matches = evidence_rows.get(code, [])
        report_matches = [r for r in report_records if isinstance(r, dict) and r.get("code") == code]
        if not prompt_decoded or not readme_decoded or len(evidence_matches) != 1 or len(report_matches) != 1:
            base["blocker"] = "稿件、證據摘要或來源回報缺漏／重複／固定點不符。"
            items.append(base)
            continue

        prompt_raw, prompt_sha = prompt_decoded
        prompt_text = prompt_raw.decode("utf-8-sig", errors="replace")
        parsed = _start(prompt_text)
        refs = _reference_lines(readme_text, prompt_name, prompt_sha)
        evidence_row = evidence_matches[0]
        report_record = report_matches[0]
        owner = _json_file(report_record.get("owner"), "owner.json")
        verification = _json_file(report_record.get("verification"), "verification.json")
        if not parsed or parsed[0] != code or not refs or not owner or not verification:
            base["blocker"] = "完整啟動代號、純文字引用或 JSON 回報固定點未能核對。"
            items.append(base)
            continue

        owner_obj, owner_sha = owner
        verify_obj, verify_sha = verification
        receipt_code = verify_obj.get("task_code")
        unique_alias = alias_counts.get(_alias(code), 0) == 1
        identity_ok = (
            owner_obj.get("code") == code
            and owner_obj.get("continued_from") == parsed[1]
            and (verify_obj.get("continue_of") in (None, parsed[1]))
            and verify_obj.get("prompt_sha256") == prompt_sha
            and receipt_code in (code, _alias(code) if unique_alias else "__ambiguous__")
            and (receipt_code == code or unique_alias)
            and re.fullmatch(re.escape(code) + r"-\d{8}", str(report_record.get("output_leaf", "")))
            and report_record.get("output_is_symlink") is not True
        )
        evidence_ok = (
            evidence_row.get("sha256") == prompt_sha
            and evidence_row.get("verification_sha256") == verify_sha
            and evidence_row.get("owner_sha256") == owner_sha
            and evidence_row.get("receipt_code") == receipt_code
            and evidence_row.get("match") is True
        )
        if not identity_ok or not evidence_ok:
            base["blocker"] = "登記、續作、全文 SHA、輸出目錄或來源摘要相互矛盾。"
            items.append(base)
            continue

        state = _status(verify_obj)
        base.update(
            state=state or "unknown",
            observed_at=None,
            source_refs=[
                {"kind": "prompt", "name": prompt_name, "sha256": prompt_sha,
                 "readme_lines": refs},
                {"kind": "owner", "name": "owner.json", "sha256": owner_sha},
                {"kind": "verification", "name": "verification.json", "sha256": verify_sha},
            ],
            blocker="" if state else "來源有身份相符的交付檔，未提供可確認的交付狀態。",
            next_step="獨立驗收需對應本任務與版本的明確通過證據。" if state else "補上明確狀態回報。",
            verification="reported-only" if state else "unknown",
            alias=(_alias(code) if receipt_code != code else None),
            verification_continuation_missing=("continue_of" not in verify_obj),
            as_of_ignored=bool(verify_obj.get("as_of")),
            scope_deviation=bool(verify_obj.get("tooling_scope_deviation")),
            not_run_count=(len(verify_obj.get("not_run", []))
                           if isinstance(verify_obj.get("not_run"), list) else 0),
        )
        items.append(base)

    supplements, supplement_warnings = _supplements(context.get("supplements"), evidence)
    warnings.extend(supplement_warnings)
    if any(item.get("state") == "unknown" for item in items):
        warnings.append("部分 A1 任務仍保留未知／最後已知狀態。")
    if any(item.get("as_of_ignored") for item in items):
        warnings.append("報告的 as_of 未證明是狀態觀測時間，未填 observed_at。")
    if any(item.get("verification_continuation_missing") for item in items):
        warnings.append("有一筆回報未重述續作代號；只在完整稿件與登記續作一致時綁定。")
    return {"items": items, "warnings": warnings, "supplements": supplements}
