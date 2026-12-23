from __future__ import annotations

import base64
import hashlib
import json
import unittest

from tools.desk_identity import SUPPLEMENT_NAMES, TARGETS, resolve


def encoded(name: str, raw: bytes, **extra):
    return {"name": name, "content_b64": base64.b64encode(raw).decode("ascii"),
            "sha256": hashlib.sha256(raw).hexdigest(), "is_symlink": False, **extra}


def fixture():
    rows = [{"repo": "MathStatisticalAnalysis", "code": code} for code in TARGETS]
    prompt_records = []
    report_records = []
    evidence_rows = []
    readme_lines = []
    supplements = []
    for code, name in TARGETS.items():
        parent = "old-" + code
        body = (f"/fable-method\n2. 執行 msa_start {code} --continue-of {parent} "
                f"--branch codex/example --goal publish-verified-candidate\n")
        raw = body.encode()
        prompt_records.append(encoded(name, raw))
        prompt_sha = hashlib.sha256(raw).hexdigest()
        readme_lines.append(f"- {name} ({prompt_sha[:8]})")
        alias = code.partition("-")[0].upper()
        task_code = alias if code.startswith("dx3r2-") else code
        owner_obj = {"code": code, "continued_from": parent}
        verify_obj = {"task_code": task_code, "prompt_sha256": prompt_sha,
                      "continue_of": None if task_code != code else parent,
                      "status": "COMPLETED_PUBLISHED_CI_PASS" if task_code != code else None,
                      "as_of": "2026-12-18 15:34:55 +0800" if task_code != code else None,
                      "pr": {"number": 12, "state": "OPEN"}}
        if task_code != code:
            verify_obj.pop("continue_of")
        owner_raw = json.dumps(owner_obj, separators=(",", ":")).encode()
        verify_raw = json.dumps(verify_obj, separators=(",", ":")).encode()
        owner_sha = hashlib.sha256(owner_raw).hexdigest()
        verify_sha = hashlib.sha256(verify_raw).hexdigest()
        report_records.append({"code": code, "output_leaf": code + "-20261218",
                               "owner": encoded("owner.json", owner_raw),
                               "verification": encoded("verification.json", verify_raw)})
        evidence_rows.append({"code": code, "sha256": prompt_sha, "owner_sha256": owner_sha,
                              "verification_sha256": verify_sha, "receipt_code": task_code, "match": True})
    for name in SUPPLEMENT_NAMES:
        body = ("已撤回，不可使用。" if name == "publish-and-restart-1218.txt" else "補充背景，非獨立任務。")
        supplements.append(encoded(name, body.encode()))
    # Pin the supplement content as evidence without exposing it in output.
    supplement_evidence = [{"name": r["name"], "sha256": r["sha256"]} for r in supplements]
    readme_raw = ("\n".join(readme_lines) + "\n").encode()
    return {"rows": rows, "readme": encoded("README.md", readme_raw),
            "prompts": prompt_records, "reports": report_records,
            "evidence": {"identity": evidence_rows, "supplements": supplement_evidence},
            "supplements": supplements}


class IdentityTests(unittest.TestCase):
    def test_full_prompt_bind_and_short_alias_are_reported_without_acceptance_or_time(self):
        result = resolve(fixture())
        self.assertEqual(len(result["items"]), 5)
        self.assertEqual([row["state"] for row in result["items"]], ["reported"] * 5)
        self.assertEqual(sum(row["observed_at"] is not None for row in result["items"]), 0)
        self.assertEqual(sum(row["verification"] == "reported-only" for row in result["items"]), 5)
        alias_row = next(row for row in result["items"] if row["code"].startswith("dx3r2-"))
        self.assertEqual(alias_row["alias"], "DX3R2")
        self.assertTrue(alias_row["verification_continuation_missing"])
        self.assertTrue(alias_row["as_of_ignored"])
        self.assertEqual(alias_row["not_run_count"], 0)

    def test_conflicting_full_hash_is_not_bound(self):
        context = fixture()
        context["evidence"]["identity"][0]["sha256"] = "0" * 64
        result = resolve(context)
        self.assertEqual(result["items"][0]["state"], "unknown")
        self.assertIn("全文 SHA", result["items"][0]["blocker"])

    def test_duplicate_short_alias_blocks_dx3r2(self):
        context = fixture()
        context["rows"].append({"repo": "MathStatisticalAnalysis", "code": "dx3r2-other-task"})
        result = resolve(context)
        row = next(row for row in result["items"] if row["code"].startswith("dx3r2-"))
        self.assertEqual(row["state"], "unknown")

    def test_path_traversal_and_symlink_are_rejected(self):
        context = fixture()
        context["prompts"][0]["name"] = "../" + context["prompts"][0]["name"]
        context["prompts"][0]["is_symlink"] = True
        row = resolve(context)["items"][0]
        self.assertEqual(row["state"], "unknown")

    def test_seven_supplements_are_classified_without_execution(self):
        supplements = resolve(fixture())["supplements"]
        self.assertEqual(len(supplements), 7)
        self.assertTrue(all(record["executed"] is False for record in supplements))
        withdrawn = [record for record in supplements if record["classification"] == "withdrawn"]
        self.assertEqual([record["name"] for record in withdrawn], ["publish-and-restart-1218.txt"])


if __name__ == "__main__":
    unittest.main()
