"""Synthetic only; no access to a repository, a device, or an Owner identity."""
import copy
import json
import io
import hashlib
from contextlib import redirect_stdout
from unittest.mock import patch
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone

from tools import readiness as gate

NOW = datetime(2030, 1, 1, 10, 5, tzinfo=timezone.utc)
START = "2030-01-01T10:00:00Z"
OBSERVED = "2030-01-01T10:04:00Z"
END = "2030-01-01T11:00:00Z"
REPO = "fictional/project"


def ruling(key, action, result, scope, reqs=()):
    return dict(id=key, status="decided", decided_at=START, result=result,
                owner_action_required=False, superseded_by=[], target_repos=[REPO],
                options=[{"id": result}, {"id": "defer"}],
                option_actions={result: action, "defer": "defer"}, requires=list(reqs),
                depends_on=[r["decision_id"] for r in reqs],
                approval=dict(authority="owner", status="approved", decision_id=key,
                              result=result, action=action, scope_sha256=gate.digest(scope),
                              approved_at=START, expires_at=END))


def fixture(pr=False):
    if pr:
        scope = dict(repo=REPO, number=1, head_sha="1"*40, base_sha="2"*40,
                     base_ref="main", required_checks=["ci"], required_reviews=1)
        rows = [ruling("demo", "pr_merge", "merge", scope)]
        receipts = {}
        live = dict(copy.deepcopy(scope), main_sha=scope["base_sha"], state="OPEN",
                    draft=False, mergeable=True, behind=0, ahead=1, serial_ready=True, checks_base_sha="2"*40,
                    pair_conflict=False, checks={"ci": "SUCCESS"}, checks_head_sha="1"*40,
                    reviews={"A": dict(state="APPROVED", head_sha="1"*40)},
                    review_decision="APPROVED")
    else:
        scope = dict(repo=REPO, source_sha256="3"*64, destination_id="sandbox",
                     min_free_bytes=100, lease_id="lease01", lease_bytes=50)
        live = dict(scope, free_bytes=150, lease_active=True, lease_expires_at=END,
                    destination_safe=True)
        req = dict(decision_id="pre", result="precheck", receipt_kind="precheck_passed")
        pre = ruling("pre", "mac_precheck", "precheck", dict(scope, destination_id="preview"))
        rows = [ruling("demo", "mac_write", "write", scope, [req]), pre]
        receipts = {"pre": dict(req, status="PASS", observed_at=OBSERVED,
                                scope_sha256=pre["approval"]["scope_sha256"],
                                target_scope_sha256=gate.digest(scope))}
    live["previous_outcome"] = "NONE"
    data = dict(schema_revision="2.2", source="synthetic", owner="fictional", decisions=rows,
                updated_at=START, stale_at=END)
    obs = dict(decision_id="demo", dashboard_sha256=gate.digest(data), observed_at=OBSERVED,
               source="github" if pr else "mac", scope=scope, live=live, receipts=receipts)
    return data, obs


class Readiness(unittest.TestCase):
    def expect(self, data, obs, status="BLOCKED"):
        before = copy.deepcopy((data, obs))
        verdict = gate.evaluate(data, "demo", obs, now=NOW)
        self.assertEqual(verdict["status"], status, verdict)
        self.assertIs(verdict["execution_allowed"], False)
        self.assertEqual(bool(verdict["reasons"]), status == "BLOCKED")
        self.assertEqual((data, obs), before)

    def variants(self, pr, section, edits):
        for field, value in edits.items():
            with self.subTest(section=section, field=field, value=value):
                data, obs = fixture(pr)
                target = {"data": data, "row": data["decisions"][0], "evidence": obs,
                          "live": obs["live"], "approval": data["decisions"][0]["approval"],
                          "receipt": obs["receipts"].get("pre"), "pre": data["decisions"][-1],
                          "preapproval": data["decisions"][-1]["approval"]}[section]
                target[field] = value
                if section not in ("live", "receipt", "evidence"):
                    obs["dashboard_sha256"] = gate.digest(data)
                self.expect(data, obs)

    def test_simulated_inputs_only_reach_review(self):
        for pr in (False, True):
            self.expect(*fixture(pr), status="REVIEW_ONLY")

    def test_no_snapshot_grants_permission(self):
        self.variants(True, "data", dict(schema_revision="2.1", source="unknown", owner="another", stale_at=OBSERVED))
        self.variants(True, "row", dict(status="pending", owner_action_required=True,
                      approval=None, superseded_by=["next"], result="defer", review_after=OBSERVED,
                      target_repos=["somebody/project"]))
        self.variants(True, "approval", dict(scope_sha256="0"*64, authority="agent", status="revoked",
                      decision_id="another", expires_at=OBSERVED, approved_at=END,
                      result="wrong", action="pr_close"))
        self.expect(fixture(True)[0], {})

    def test_no_stale_replay_even_if_generated_now(self):
        self.variants(True, "evidence", dict(dashboard_sha256="0"*64, decision_id="unrelated",
                                            observed_at="2030-01-01T09:59:59Z", source="unknown"))
        self.variants(True, "evidence", {"observed_at": END})
        self.variants(True, "evidence", {"observed_at": "2030-01-01T10:04:00"})
        self.variants(True, "live", {"previous_outcome": "UNKNOWN"})
        self.variants(True, "live", {"previous_outcome": "PASS"})

    def test_pr_reconciliation(self):
        self.variants(True, "live", dict(repo="fictional/elsewhere", number=True, base_ref="next",
                      head_sha="4"*40, base_sha="4"*40, main_sha="4"*40, mergeable=None,
                      state="CLOSED", behind=1, ahead=0, draft=True, pair_conflict=True,
                      serial_ready=False, required_checks=["new"], required_reviews=0,
                      checks={"different":"SUCCESS"}, checks_head_sha="9"*40, checks_base_sha="9"*40,
                      reviews={"B":dict(state="APPROVED", head_sha="9"*40)},
                      review_decision="CHANGES_REQUESTED"))
        self.variants(True, "live", {"checks": {"ci":"SUCCESS", "extra":"PENDING"}})

    def test_mac_reconciliation(self):
        self.variants(False, "live", dict(free_bytes=149, lease_active=False, lease_id="wrong",
                      lease_bytes=30, lease_expires_at=OBSERVED, source_sha256="5"*64,
                      destination_id="production", destination_safe=False))

    def test_prerequisites_require_positive_result_and_bound_receipt(self):
        self.variants(False, "receipt", dict(status="UNKNOWN", result="defer", decision_id="another",
                      receipt_kind="approved", observed_at="2030-01-01T09:59:59Z",
                      scope_sha256="a"*64, target_scope_sha256="b"*64))
        self.variants(False, "evidence", {"receipts": {}})
        self.variants(False, "pre", dict(result="defer", review_after=OBSERVED, status="superseded"))
        self.variants(False, "preapproval", dict(status="revoked", expires_at=OBSERVED))
        self.variants(False, "row", dict(requires=[], depends_on=[]))
        data, obs = fixture()
        pre = data["decisions"][1]
        pre.update(depends_on=["demo"], requires=[dict(decision_id="demo", result="write",
                                                      receipt_kind="precheck_passed")])
        obs["dashboard_sha256"] = gate.digest(data)
        self.expect(data, obs)

    def test_self_consistent_defer_is_still_not_success(self):
        data, obs = fixture()
        write, pre = data["decisions"]
        pre["result"] = pre["approval"]["result"] = "defer"
        pre["option_actions"]["defer"] = "mac_precheck"
        write["requires"][0]["result"] = obs["receipts"]["pre"]["result"] = "defer"
        obs["dashboard_sha256"] = gate.digest(data)
        self.expect(data, obs)

    def test_two_agent_handoff_and_reconciliation(self):
        from tools.claims import ClaimError, Coordinator
        data, obs = fixture(True)
        clock = [NOW.timestamp()]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "synthetic.sqlite"
            a, b = [Coordinator(path, clock=lambda: clock[0]) for _ in range(2)]
            old = a.claim("demo", "agent-a", 10)
            with self.assertRaises(ClaimError):
                b.claim("demo", "agent-b", 10, old["generation"])
            clock[0] += 10
            lease = b.claim("demo", "agent-b", 30, old["generation"])
            verdict = gate.evaluate(data, "demo", obs, now=NOW)
            with self.assertRaises(ClaimError):
                a.complete(old, "review1", verdict)
            self.assertEqual(verdict["status"], "REVIEW_ONLY")
            receipt = b.complete(lease, "review1", verdict)
            self.assertEqual(a.receipt("demo", "review1"), receipt)
            self.assertEqual(b.complete(lease, "review1", verdict), receipt)
            obs["live"]["previous_outcome"] = "UNKNOWN"
            self.expect(data, obs)
            obs["live"].update(previous_outcome="NONE", main_sha="f"*40)
            self.expect(data, obs)

    def test_cli_observation_pins_exact_snapshot_bytes(self):
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return NOW

        data, obs = fixture()
        del data["decisions"][1]["requires"]  # Optional for a leaf with no dependencies.
        raw = json.dumps(data, indent=2).encode()
        obs["dashboard_sha256"] = hashlib.sha256(raw).hexdigest()
        with tempfile.TemporaryDirectory() as temp, patch.object(gate, "datetime", Clock):
            dashboard, observation = Path(temp) / "d.json", Path(temp) / "o.json"
            observation.write_text(json.dumps(obs))
            args = ["demo", "--dashboard", str(dashboard), "--observations", str(observation)]
            for content, expected in ((raw, 0), (raw + b" ", 2)):
                dashboard.write_bytes(content)
                buffer = io.StringIO()
                with redirect_stdout(buffer):
                    self.assertEqual(gate.main(args), expected)
                self.assertIs(json.loads(buffer.getvalue())["execution_allowed"], False)
                self.assertEqual(dashboard.read_bytes(), content)

    def test_duplicate_keys_and_bad_inputs(self):
        with self.assertRaises(gate.Blocked):
            json.loads('{"x":0,"x":1}', object_pairs_hook=gate.unique)
        for bad in (None, [], {}, {"schema_revision":"2.2"}):
            self.expect(bad, {})


if __name__ == "__main__":
    unittest.main()
