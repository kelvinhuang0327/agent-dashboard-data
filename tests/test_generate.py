"""Offline golden relationships and failure modes; never mutate the checkout."""
import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from tools import generate as g


class GenerationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.src = self.root / "data/dashboard.json"
        self.src.parent.mkdir()
        self.src.write_bytes(g.DATA.read_bytes())
        self.data = g.load_data(self.src)

    def sync(self, check=False):
        with redirect_stdout(io.StringIO()):
            return g.sync(self.root, check)

    def save(self):
        self.src.write_bytes(g.encode(self.data).encode())

    def test_roundtrip_checks_without_writes(self):
        before = self.src.read_bytes()
        self.assertEqual(self.sync(True), 1)
        self.assertFalse((self.root / "README.md").exists())
        self.assertEqual(self.src.read_bytes(), before)
        self.assertEqual(self.sync(), 0)
        paths = g.build(self.root)
        times = {p: p.stat().st_mtime_ns for p in paths}
        self.assertEqual(self.sync(True), 0)
        self.assertEqual(self.sync(), 0)
        self.assertEqual({p: p.stat().st_mtime_ns for p in paths}, times)
        self.assertEqual(self.data["updated_at"], g.load_data(self.src)["updated_at"])

    def test_views_are_filtered_and_hash_the_exact_same_source(self):
        files = g.build(self.root)
        digest = hashlib.sha256(files[self.src].encode()).hexdigest()
        ds = [x for x in self.data["decisions"] if x["status"] not in ("decided", "superseded")]
        ids = {
            "owner": {x["id"] for x in ds if x["owner_action_required"]},
            "coordinator": {x["id"] for x in ds},
            "acceptance": {x["id"] for x in ds if x["status"] == "pending_acceptance"},
        }
        self.assertEqual(len(files), 7 + len(self.data["decisions"]))
        for name, expected in ids.items():
            payload = json.loads(files[self.root / f"views/{name}.json"])
            self.assertIs(payload["read_only"], True)
            self.assertEqual(payload["data_sha256"], digest)
            for k in ("schema_revision", "updated_at", "stale_at", "must_recheck_live"):
                self.assertEqual(payload[k], self.data[k])
            self.assertEqual(payload["count"], len(expected))
            self.assertEqual({x["id"] for x in payload["decisions"]}, expected)
            for row in payload["decisions"]:
                self.assertFalse({"evidence", "approval", "result"} & row.keys())
        for path, content in files.items():
            if path.suffix == ".md":
                self.assertIn(digest, content)
                self.assertIn(self.data["stale_at"], content)

    def test_legacy_adapter_uses_only_current_ids_and_no_invented_times(self):
        files = g.build(self.root)
        legacy = json.loads(files[self.root / "views/legacy.json"])
        self.assertFalse({"decisions_updated_at", "decision_counts", "decided_decisions",
                          "superseded_keys"} & self.data.keys())
        self.assertIsNone(legacy["decisions_updated_at"])
        self.assertIs(legacy["read_only"], True)
        self.assertEqual(legacy["data_sha256"], hashlib.sha256(files[self.src].encode()).hexdigest())
        self.assertEqual(legacy["progress"]["metrics"], self.data["progress"]["metrics"])
        self.assertEqual(legacy["superseded_keys"],
                         [x["id"] for x in self.data["decisions"] if x["status"] == "superseded"])
        for x in legacy["decided_decisions"]:
            self.assertEqual(x["key"], x["id"])
            self.assertEqual(x["status"], "decided")

    def test_pending_aliases_and_reverse_edges_rebuild(self):
        ds = self.data["decisions"]
        by_id = {x["id"]: x for x in ds}
        for x in ds:
            x["blocks"] = ["obsolete"]
        self.data["pending_decisions"] = [{"question": "wrong"}]
        self.data["decisions_summary"] = {}
        self.save()
        result = json.loads(g.build(self.root)[self.src])
        for row in result["pending_decisions"]:
            src = by_id[row["id"]]
            self.assertEqual(row["key"], src["id"])
            for key in ("title", "item", "question"):
                self.assertEqual(row[key], src["question"])
            self.assertEqual(row.get("updated_at"), src.get("updated_at"))
            self.assertEqual(row["options"], src["options"])
        for row in result["decisions"]:
            self.assertEqual(row["blocks"], [x["id"] for x in ds if row["id"] in x["depends_on"]])
        self.assertEqual(result["decisions_summary"]["total"], len(ds))

    def test_stale_derived_alias_fails_check(self):
        self.sync()
        self.data = g.load_data(self.src)
        self.data["pending_decisions"][0]["title"] += "!"
        self.save()
        self.assertEqual(self.sync(True), 1)
        self.assertTrue(g.load_data(self.src)["pending_decisions"][0]["title"].endswith("!"))

    def test_sync_overlay_rebuilds_brief_and_legacy_without_refreshing(self):
        self.sync()
        before = self.src.read_bytes()
        brief = self.root / "DECISIONS.md"
        expected = brief.read_bytes()
        brief.write_text("12/7")
        self.assertEqual(self.sync(True), 1)
        self.data.update(updated_at="2026-12-17T14:42:56.876+08:00", pending_decisions=[{"key": "old"}],
                         decided_decisions=[{"key": "old"}], decision_counts={"pending": 12, "decided": 7},
                         decisions_updated_at="2026-12-17T06:42:29Z", superseded_keys=["old"])
        self.save()
        self.assertEqual(self.sync(True), 1)
        self.assertEqual(brief.read_text(), "12/7")
        self.assertEqual(self.sync(), 0)
        self.assertEqual(self.src.read_bytes(), before)
        self.assertEqual(brief.read_bytes(), expected)
        self.assertEqual(self.sync(True), 0)
        self.assertFalse(g.RETIRED.intersection(g.load_data(self.src)))
        legacy = g.load_data(self.root / "views/legacy.json")
        self.assertEqual(legacy["decision_counts"], self.data["decisions_summary"])
        self.assertEqual(len(legacy["pending_decisions"]), len(g.active(self.data["decisions"])))
        for row in self.data["decisions"]:
            self.assertIn(g.link(row), brief.read_text())

    def test_old_writer_cannot_hide_changed_source_or_rollback(self):
        self.sync()
        for key, value in (("source", "different"), ("schema_revision", "2.1"),
                           ("stale_at", "2026-12-17T15:00:00+08:00")):
            with self.subTest(key=key):
                edited = dict(self.data, decision_counts={"pending": 12}, **{key: value})
                raw = g.encode(edited).encode()
                self.src.write_bytes(raw)
                with self.assertRaisesRegex(ValueError, "reconcile manually"):
                    self.sync()
                self.assertEqual(self.src.read_bytes(), raw)

    def test_drift_and_orphans_block_without_deletion(self):
        self.sync()
        target = self.root / "views/owner.json"
        target.write_bytes(target.read_bytes().replace(b"\n", b"\r\n"))
        self.assertEqual(self.sync(True), 1)
        self.assertEqual(self.sync(), 0)
        orphan = self.root / "decisions/obsolete.md"
        orphan.write_bytes(b"local WIP")
        self.assertEqual(self.sync(True), 1)
        self.assertEqual(self.sync(), 1)
        self.assertEqual(orphan.read_bytes(), b"local WIP")

    def test_archived_evidence_only_allows_unchanged_bytes(self):
        self.assertEqual(self.sync(), 0)
        relative = "decisions/historical-receipt.md"
        archived = self.root / relative
        original = b"already-tracked historical evidence\n"
        archived.write_bytes(original)
        with patch.dict(g.ARCHIVED_DECISION_SHA256, {relative: hashlib.sha256(original).hexdigest()}):
            self.assertEqual(self.sync(True), 0)
            archived.write_bytes(b"modified")
            self.assertEqual(self.sync(True), 1)
            self.assertEqual(self.sync(), 1)
            self.assertEqual(archived.read_bytes(), b"modified")

    def test_invalid_paths_and_duplicate_id_refused(self):
        row = self.data["decisions"][0]
        original = row["decision_file"]
        row["decision_file"] = "../escape.md"
        self.save()
        with self.assertRaises(ValueError):
            self.sync()
        row["decision_file"] = original
        self.data["decisions"].append(row)
        self.save()
        with self.assertRaises(ValueError):
            self.sync()
        self.assertFalse((self.root / "README.md").exists())

    def test_symlink_refused_before_writing(self):
        (self.root / "views").symlink_to(self.root / "data", target_is_directory=True)
        with self.assertRaises(ValueError):
            self.sync()
        self.assertFalse((self.root / "README.md").exists())
        self.assertFalse((self.root / "data/owner.json").exists())

    def test_semantic_errors_do_not_overwrite(self):
        self.data["decisions"][0]["recommendation"] = "bad-choice"
        self.save()
        before = self.src.read_bytes()
        with self.assertRaises(ValueError):
            self.sync()
        self.assertEqual(before, self.src.read_bytes())

    def test_public_guard_rejects_private_material(self):
        for reference in ("file:///tmp/test", "/Users/example/localfile", "a@example.org",
                          "token: bearer syntheticValue", "https://example.org/private",
                          self.data["repos"][0]["url"] + "?key=demo"):
            with self.subTest(reference=reference):
                self.data["decisions"][0]["evidence"] = [reference]
                self.save()
                with self.assertRaises(ValueError):
                    self.sync()
                self.assertFalse((self.root / "README.md").exists())

    def test_markdown_table_is_not_broken_by_text(self):
        cell = g.md("A|B\n<script>[x](file:) ` @user")
        for token in ("|", "\n", "<", "[", "`", "@"):
            self.assertNotIn(token, cell)

    def test_ttl_is_exclusive_and_not_a_consistency_gate(self):
        start, stop = (datetime.fromisoformat(self.data[k].replace("Z", "+00:00"))
                       for k in ("updated_at", "stale_at"))
        self.assertEqual(g.freshness(self.data, start - timedelta(seconds=1)), "NOT_YET_VALID")
        self.assertEqual(g.freshness(self.data, start), "WITHIN_TTL")
        self.assertEqual(g.freshness(self.data, stop), "STALE")
        self.assertEqual(g.freshness(self.data, stop + timedelta(days=5)), "STALE")


if __name__ == "__main__":
    unittest.main()
