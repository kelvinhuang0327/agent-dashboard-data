"""Offline checks for the legacy Muse importer."""
import contextlib
import io
import json
import shutil
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from tools import desk_snapshot, generate
from tools import import_sync as importer
from tools.validate import load_data, validate


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/legacy-dashboard.json"


def snapshot_input(dashboard, key, choice="nightly", **metadata):
    decision_time = importer.stamp(dashboard["updated_at"]) + timedelta(minutes=1)
    updated_time = decision_time + timedelta(minutes=1)
    return {
        "updated_at": updated_time.isoformat(timespec="seconds"),
        "pending_decisions": [],
        "decided_decisions": [{
            "key": key,
            "title": "Synthetic test ruling",
            "choice": choice,
            "decided_at": decision_time.isoformat(timespec="seconds"),
            "status": "decided",
            **metadata,
        }],
    }


class ImportSyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "repo"
        self.root.mkdir()
        for name in ("data", "decisions", "schema", "views"):
            shutil.copytree(ROOT / name, self.root / name)
        for name in ("README.md", "DECISIONS.md"):
            shutil.copy2(ROOT / name, self.root / name)
        self.dashboard_path = self.root / "data/dashboard.json"
        self.map = load_data(ROOT / "data/legacy-key-map.json")
        # These tests need an open row as their sample. Reopen it in the temporary
        # copy so a real ruling on the live board does not change what they cover.
        data = load_data(self.dashboard_path)
        sample = next(row for row in data["decisions"] if row["id"] == "in-journeys-in-ci")
        sample.update(status="pending", owner_action_required=True)
        self.dashboard_path.write_text(generate.encode(generate.derive(data)), encoding="utf-8")

    def dashboard(self):
        return load_data(self.dashboard_path)

    def assert_shared_snapshot_is_current(self):
        expected = desk_snapshot.shared_files(desk_snapshot.package(self.root))
        for name, content in expected.items():
            self.assertEqual((self.root / "views/shared" / name).read_text(encoding="utf-8"), content, name)

    def test_report_only_classifies_all_26_historical_items(self):
        legacy = load_data(FIXTURE)
        reports, _ = importer.classify(legacy, self.dashboard(), self.map)
        self.assertEqual(len(reports), 26)
        self.assertEqual({row["key"] for row in reports},
                         {row["key"] for group in (legacy["pending_decisions"],
                                                    legacy["decided_decisions"]) for row in group})
        counts = {name: sum(row["classification"] == name for row in reports)
                  for name in importer.CATEGORIES}
        self.assertEqual(counts, {
            importer.NO_CHANGE: 3,
            importer.SAFE_UPDATE: 0,
            importer.CONFLICT: 22,
            importer.SPLIT: 1,
            importer.UNKNOWN: 0,
        })

    def test_historical_write_is_rejected_without_changing_dashboard_bytes(self):
        before = self.dashboard_path.read_bytes()
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = importer.main(["--write", str(FIXTURE), "--dashboard", str(self.dashboard_path),
                                  "--key-map", str(ROOT / "data/legacy-key-map.json")])
        self.assertEqual(code, 2)
        self.assertIn("is older than dashboard", output.getvalue())
        self.assertEqual(self.dashboard_path.read_bytes(), before)

    def test_new_unambiguous_ruling_updates_only_its_pending_decision(self):
        original = self.dashboard()
        old_by_id = {row["id"]: json.loads(json.dumps(row)) for row in original["decisions"]}
        source = snapshot_input(
            original, "in-journeys-in-ci", "nightly", decided_by="Owner (Kelvin)",
            authorization_scope="Only the CI scheduling choice.",
            evidence=["Owner ruling supplied in synthetic test."],
            owner_action_required=False,
        )
        reports, candidate = importer.classify(source, original, self.map)
        self.assertEqual(reports[0]["classification"], importer.SAFE_UPDATE)
        del candidate
        source_path = self.root / "data/new-ruling.json"
        source_path.write_text(json.dumps(source), encoding="utf-8")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = importer.main(["--write", str(source_path), "--dashboard", str(self.dashboard_path),
                                  "--key-map", str(ROOT / "data/legacy-key-map.json")])
        self.assertEqual(code, 0, output.getvalue())
        updated = self.dashboard()
        result = {row["id"]: row for row in updated["decisions"]}
        self.assertEqual(result["in-journeys-in-ci"]["status"], "decided")
        self.assertEqual(result["in-journeys-in-ci"]["result"], "nightly")
        self.assertEqual(validate(updated), [])
        self.assertEqual(generate.sync(self.root.resolve(), True), 0)
        self.assert_shared_snapshot_is_current()
        for key, before in old_by_id.items():
            if key != "in-journeys-in-ci":
                self.assertEqual(result[key], before)

        dashboard_bytes = self.dashboard_path.read_bytes()
        second_output = io.StringIO()
        with contextlib.redirect_stdout(second_output):
            second_code = importer.main(["--write", str(source_path), "--dashboard", str(self.dashboard_path),
                                         "--key-map", str(ROOT / "data/legacy-key-map.json")])
        self.assertEqual(second_code, 0, second_output.getvalue())
        self.assertIn("No safe updates", second_output.getvalue())
        self.assertEqual(self.dashboard_path.read_bytes(), dashboard_bytes)

    def test_pending_import_cannot_reopen_an_existing_ruling(self):
        dashboard = self.dashboard()
        legacy = {
            "updated_at": "2026-12-22T15:01:00+08:00",
            "pending_decisions": [{
                "key": "fp-non-loopback-tls", "title": "old pending", "detail": "",
                "recommendation": "keep", "options": [], "status": "pending",
                "updated_at": "2026-12-22T15:00:00+08:00",
            }],
            "decided_decisions": [],
        }
        reports, candidate = importer.classify(legacy, dashboard, self.map)
        self.assertEqual(reports[0]["classification"], importer.CONFLICT)
        self.assertEqual(candidate, dashboard)

    def test_unmatched_option_is_not_imported(self):
        dashboard = self.dashboard()
        source = snapshot_input(
            dashboard, "in-journeys-in-ci", "not-an-option", decided_by="Owner",
            authorization_scope="Synthetic only", evidence=["Synthetic evidence"],
            owner_action_required=False,
        )
        reports, candidate = importer.classify(source, dashboard, self.map)
        self.assertEqual(reports[0]["classification"], importer.CONFLICT)
        self.assertIn("does not match", reports[0]["reason"])
        self.assertEqual(candidate, dashboard)

    def test_unknown_key_and_one_to_many_are_manual_categories(self):
        dashboard = self.dashboard()
        base = snapshot_input(
            dashboard, "missing-key", "nightly", decided_by="Owner",
            authorization_scope="Synthetic only", evidence=["Synthetic evidence"],
            owner_action_required=False,
        )
        split = snapshot_input(
            dashboard, "msa-ranking-recalc-and-biglotto-v2-write", "write",
            decided_by="Owner", authorization_scope="Synthetic only",
            evidence=["Synthetic evidence"], owner_action_required=False,
        )["decided_decisions"][0]
        base["decided_decisions"].append(split)
        reports, candidate = importer.classify(base, dashboard, self.map)
        self.assertEqual([row["classification"] for row in reports],
                         [importer.UNKNOWN, importer.SPLIT])
        self.assertEqual(candidate, dashboard)

    def test_missing_v22_metadata_is_reported_for_manual_handling(self):
        dashboard = self.dashboard()
        source = snapshot_input(dashboard, "in-journeys-in-ci")
        reports, candidate = importer.classify(source, dashboard, self.map)
        self.assertEqual(reports[0]["classification"], importer.CONFLICT)
        self.assertEqual(set(reports[0]["manual_fields"]), {
            "decided_by", "authorization_scope", "evidence", "owner_action_required=false",
        })
        self.assertEqual(candidate, dashboard)

    def test_stale_input_is_rejected_as_a_whole(self):
        dashboard = self.dashboard()
        source = snapshot_input(dashboard, "in-journeys-in-ci", decided_by="Owner",
                                authorization_scope="Synthetic only",
                                evidence=["Synthetic evidence"], owner_action_required=False)
        source["updated_at"] = (importer.stamp(dashboard["updated_at"])
                                - timedelta(seconds=1)).isoformat(timespec="seconds")
        stale_path = self.root / "data/stale-input.json"
        stale_path.write_text(json.dumps(source), encoding="utf-8")
        before = self.dashboard_path.read_bytes()
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = importer.main(["--write", str(stale_path), "--dashboard", str(self.dashboard_path),
                                  "--key-map", str(ROOT / "data/legacy-key-map.json")])
        self.assertEqual(code, 2)
        self.assertIn("is older than dashboard", output.getvalue())
        self.assertEqual(self.dashboard_path.read_bytes(), before)

    def test_mid_publish_failure_rolls_back_generated_files_and_dashboard(self):
        dashboard = self.dashboard()
        source = snapshot_input(
            dashboard, "in-journeys-in-ci", "nightly", decided_by="Owner (Kelvin)",
            authorization_scope="Only the CI scheduling choice.",
            evidence=["Owner ruling supplied in synthetic test."],
            owner_action_required=False,
        )
        _, candidate = importer.classify(source, dashboard, self.map)
        importer._advance_snapshot_time(candidate, source["updated_at"])
        before = {path: path.read_bytes() for path in generate.build(self.root)}
        shared = self.root.resolve() / "views/shared"
        before.update({path: path.read_bytes() for path in shared.iterdir()})
        attempted = []
        original_replace = importer._atomic_replace
        failed = False

        def fail_dashboard_once(path, content):
            nonlocal failed
            attempted.append(path)
            if path == self.dashboard_path.resolve() and not failed:
                failed = True
                raise OSError("synthetic mid-publish failure")
            return original_replace(path, content)

        with patch.object(importer, "_atomic_replace", fail_dashboard_once):
            with self.assertRaisesRegex(OSError, "synthetic mid-publish failure"):
                importer.write_candidate(self.root, candidate)
        self.assertTrue(failed)
        self.assertIn(shared / "snapshot.json", attempted)
        self.assertEqual({path: path.read_bytes() for path in before}, before)


if __name__ == "__main__":
    unittest.main()
