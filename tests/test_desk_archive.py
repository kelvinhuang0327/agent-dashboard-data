"""Archive identity and time semantics, with no live checkout dependency."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from tools.desk_archive import historical_rows


class ArchiveTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.uid = "20260425090000"
        self.base = "runtime/agent_orchestrator/tasks/20260425/" + self.uid + "-test"
        self.meta = {"task_uid": self.uid, "worker_provider": "codex"}
        self.result = {"task_id": 7, "status": "COMPLETED"}
        self.spec = {"repo": "PersonalHealthOS", "commit": "a"*40, "index": "list", "root": "copy", "count": 1}

    def write(self, name, body):
        dest = self.root / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        raw = json.dumps(body).encode()
        dest.write_bytes(raw)
        return hashlib.sha256(raw).hexdigest()

    def pin(self):
        m, r = self.base + "-meta.json", self.base + "-result.json"
        row = dict(repo=self.spec["repo"], repo_sha=self.spec["commit"], task_id=7,
                   meta_ref=m, meta_sha256=self.write("copy/" + m, self.meta),
                   source_ref="PersonalHealthOS@aaaaaaaaaaaa:" + r,
                   sha256=self.write("copy/" + r, self.result), source_provider="codex",
                   state="COMPLETED", observed_at="2026-12-19T00:00:00Z")
        self.spec["sha256"] = self.write("list", row)

    def test_missing_meta_id_never_promotes_worker_or_scan_date(self):
        self.pin()
        row, = historical_rows(self.root, self.spec)
        self.assertEqual((row["provider"], row["observed"], row["state"], row["last_state"]),
                         (None, None, "last", "reported"))

    def test_identity_and_manifest_must_match(self):
        self.meta["task_id"] = 8
        self.pin()
        with self.assertRaisesRegex(ValueError, "invalid historical result"):
            historical_rows(self.root, self.spec)
        self.meta["task_id"] = 7
        self.pin()
        self.assertEqual(historical_rows(self.root, self.spec)[0]["provider"], "codex")
        self.spec["count"] = 2
        with self.assertRaisesRegex(ValueError, "incomplete"):
            historical_rows(self.root, self.spec)

    def test_replaced_result_rejected(self):
        self.pin()
        self.write("copy/" + self.base + "-result.json", {})
        with self.assertRaisesRegex(ValueError, "source changed"):
            historical_rows(self.root, self.spec)
