"""The only invented members live in the synthetic fixture below."""
import io
import json
import unittest
from contextlib import redirect_stdout
from copy import deepcopy

from tools import progress


class ProgressTests(unittest.TestCase):
    def setUp(self):
        self.ledger = json.loads((progress.DATA / "progress-evidence.json").read_text())
        self.dashboard = json.loads((progress.DATA / "dashboard.json").read_text())
        self.tasks, self.gates = (progress.index(self.ledger["metrics"])[key]
                                  for key in progress.UNITS)

    def calculate(self):
        return progress.report(self.ledger, self.dashboard)

    def synthetic(self):
        for metric in self.ledger["metrics"]:
            members = []
            for repo, row in metric.get("rollup", {"fixture": metric["reported"]}).items():
                for i in range(row["total"]):
                    mid = f"synthetic-{repo}-{i}"
                    members.append({"id": mid, "repo": repo, "evidence": f"test:{mid}",
                                    "state": "done" if i < row["done"] else "pending"})
            metric["inventory"] = {
                "metric_id": metric["id"], "as_of": metric["as_of"], "complete": True,
                "source": "synthetic only", "members": members}
        return self.tasks["inventory"]["members"], self.gates["inventory"]["members"]

    def test_snapshot_is_not_a_roster(self):
        rows = self.calculate()
        self.assertEqual([r["status"] for r in rows], ["incomplete", "incomplete"])
        self.assertEqual([r["known_counts"] for r in rows], [None, None])
        self.assertEqual([r["reported"]["percent"] for r in rows], [65.9, 53.6])
        self.assertIsNone(rows[0]["rollup"])
        self.assertEqual(len(rows[1]["rollup"]), 7)
        self.assertEqual(rows[1]["rollup"]["FamilyPlatform"], {"done": 3, "total": 4})
        with redirect_stdout(io.StringIO()):
            self.assertEqual(progress.main([]), 0)
            self.assertEqual(progress.main(["--require-complete"]), 2)

    def test_synthetic_complete_with_excluded_and_failed(self):
        tasks, _ = self.synthetic()
        tasks[-1]["state"] = "failed"
        tasks[-2]["state"] = "blocked"
        tasks += [dict(tasks[0], id="test-old", state="superseded", replaced_by=tasks[0]["id"]),
                  dict(tasks[0], id="test-skip", state="skipped", evidence="test:owner-ruling")]
        task, gate = self.calculate()
        self.assertEqual([task["status"], gate["status"]], ["reconciled", "reconciled"])
        self.assertEqual(task["known_counts"], {"done": 58, "active": 88, "excluded": 2})
        self.assertEqual(task["listed"], 90)
        self.assertEqual(gate["known_counts"], {"done": 15, "active": 28, "excluded": 0})

    def test_unknown_is_not_a_skip_or_completion(self):
        tasks, _ = self.synthetic()
        tasks[0]["state"] = "unknown"
        row = self.calculate()[0]
        self.assertEqual(row["status"], "incomplete")
        self.assertEqual(row["known_counts"], {"done": 57, "active": 87, "excluded": 0})
        self.assertEqual(row["by_state"]["unknown"], 1)
        self.assertEqual(row["reported"]["done"], 58)

    def test_partial_inventory_cannot_claim_reconciled(self):
        items, _ = self.synthetic()
        self.tasks["inventory"]["complete"] = False
        self.assertEqual(self.calculate()[0]["status"], "incomplete")
        items.pop()
        self.assertEqual(self.calculate()[0]["status"], "incomplete")
        self.tasks["inventory"]["complete"] = True
        with self.assertRaises(ValueError):
            self.calculate()

    def test_member_drift_and_missing_receipts(self):
        tasks, _ = self.synthetic()
        original = tasks[0]
        for delta in ({"id": tasks[1]["id"]}, {"state": "passed"}, {"state": "failed"},
                      {"evidence": " "}, {"state": "skipped", "evidence": ""},
                      {"state": "superseded", "replaced_by": "missing"}):
            with self.subTest(delta=delta), self.assertRaises(ValueError):
                tasks[0] = dict(original, **delta)
                self.calculate()

    def test_gate_project_distribution_cannot_be_swapped(self):
        _, gates = self.synthetic()
        passed = next(g for g in gates if g["repo"] == "FamilyPlatform" and g["state"] == "done")
        pending = next(g for g in gates if g["repo"] == "Healthy" and g["state"] == "pending")
        passed["state"], pending["state"] = "pending", "done"
        with self.assertRaises(ValueError):
            self.calculate()

    def test_reject_scope_and_date_mixing(self):
        self.synthetic()
        inv = self.tasks["inventory"]
        original = deepcopy(inv)
        for delta in ({"metric_id": self.gates["id"]}, {"as_of": "1999-01-01"},
                      {"source": "unknown"}, {"complete": 1}):
            with self.subTest(delta=delta), self.assertRaises(ValueError):
                self.tasks["inventory"] = dict(original, **delta)
                self.calculate()

    def test_reject_bad_rollup(self):
        self.gates["rollup"]["Healthy"]["done"] += 1
        with self.assertRaises(ValueError):
            self.calculate()

    def test_reject_invalid_dashboard(self):
        row = progress.index(self.dashboard["progress"]["metrics"])[self.tasks["id"]]
        original = row.copy()
        for delta in ({"percent": 66}, {"done": True}, {"done": 59}, {"total": 0},
                      {"as_of": "2026-12-16"}, {"definition": ""}, {"source": ""}):
            with self.subTest(delta=delta), self.assertRaises(ValueError):
                row.update(original)
                row.update(delta)
                self.calculate()

    def test_reject_duplicate_keys_and_scopes(self):
        with self.assertRaises(ValueError):
            json.loads('{"done":0,"done":1}', object_pairs_hook=progress.unique)
        self.ledger["metrics"].append(self.tasks)
        with self.assertRaises(ValueError):
            self.calculate()


if __name__ == "__main__":
    unittest.main()
