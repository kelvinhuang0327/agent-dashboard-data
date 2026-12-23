import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from tools.desk_task_sources import rows


class PinnedTaskSourceTests(TestCase):
    def test_exact_completed_packet_projects_only_supported_fields(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            workspace = root / "workspace"
            private = root / "private"
            source = workspace / "Sample/.task-data/run-one"
            source.mkdir(parents=True)
            private.mkdir(mode=0o700)
            task_id = "SAMPLE_ONE_R1"
            packet = f"TASK_ID: {task_id}\nGoal: build and inspect one isolated candidate.\n"
            packet_file = source / "packet.md"
            result_file = source / "result.json"
            packet_file.write_text(packet)
            packet_sha = hashlib.sha256(packet.encode()).hexdigest()
            result_file.write_text(json.dumps({
                "task_id": task_id, "packet_sha256": packet_sha, "status": "COMPLETED",
                "model_fallback": {"worker": "Codex fallback"},
                "completed_at": "2026-11-24T14:48:46.978095+00:00",
                "acceptance": [{"status": "PASS"}, {"status": "PASS"}],
                "exact_remaining_work": "Code review remains. Full CI was not run.",
            }))
            result_sha = hashlib.sha256(result_file.read_bytes()).hexdigest()
            index = {"format": 1, "tasks": [{
                "repo": "Sample", "task_id": task_id,
                "packet": "Sample/.task-data/run-one/packet.md", "packet_sha256": packet_sha,
                "result": "Sample/.task-data/run-one/result.json", "result_sha256": result_sha,
            }]}
            index_file = private / "extra-task-sources.json"
            index_file.write_text(json.dumps(index))
            index_file.chmod(0o600)

            row = rows(private, workspace, {"Sample"})[0]
            self.assertEqual((row["state"], row.get("last_state"), row["observed"], row["completed_at"]),
                             ("last", "reported", None, "2026-11-24T14:48:46.978095+00:00"))
            self.assertEqual(row["attempt"], None)
            self.assertEqual(row["model"], None)
            self.assertEqual(row["executor"], "Codex fallback")
            self.assertEqual(row["origin_kind"], "individual_report")
            self.assertEqual(row["not_run"], ["code review", "full CI suite"])

    def test_fable_method_result_keeps_unknown_fields_and_original_observation(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            workspace = root / "workspace"
            private = root / "private"
            source = workspace / "skill/.task-data/run-one"
            source.mkdir(parents=True)
            private.mkdir(mode=0o700)
            task_id = "SKILL_TASK_R1"
            packet = f"TASK_ID: {task_id}\n/fable-method\n"
            result = json.dumps({
                "task_id": task_id,
                "task_lifecycle_state": "COMPLETED",
                "observed_at": "2026-11-19T16:47:23.292Z",
                "model_tier": "GPT-6 xhigh",
            })
            (source / "packet.md").write_text(packet)
            (source / "result.json").write_text(result)
            packet_sha = hashlib.sha256(packet.encode()).hexdigest()
            result_sha = hashlib.sha256(result.encode()).hexdigest()
            index = {"format": 1, "tasks": [{
                "source_format": "fable-method-result-v2",
                "repo": "skill", "task_id": task_id,
                "packet": "skill/.task-data/run-one/packet.md", "packet_sha256": packet_sha,
                "result": "skill/.task-data/run-one/result.json", "result_sha256": result_sha,
            }]}
            index_file = private / "extra-task-sources.json"
            index_file.write_text(json.dumps(index))
            index_file.chmod(0o600)

            row = rows(private, workspace, {"skill"})[0]

            self.assertEqual(row["state"], "reported")
            self.assertEqual(row["until"], "2026-11-19T17:47:23+00:00")
            self.assertEqual(row["observed"], "2026-11-19T16:47:23.292Z")
            self.assertIsNone(row["provider"])
            self.assertIsNone(row["actor"])
            self.assertIsNone(row["executor"])
            self.assertIsNone(row["model"])
            self.assertIsNone(row["attempt"])
            self.assertIn("獨立驗收證據", {gap["field"] for gap in row["metadata_gaps"]})

    def test_fable_execution_history_collapses_retries_without_claiming_observation(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            workspace = root / "workspace"
            private = root / "private"
            source = workspace / "InnovativeNovels/.fable/checkpoints/TASK/executions"
            source.mkdir(parents=True)
            private.mkdir(mode=0o700)
            task_id = "TASK"
            entries = []
            for execution_id, ended_at in (
                ("first", "2026-09-29T12:01:00Z"),
                ("retry", "2026-09-29T12:02:00Z"),
            ):
                data = json.dumps({
                    "task_id": task_id, "execution_id": execution_id,
                    "status": "COMPLETED", "started_at": "2026-09-29T12:00:00Z",
                    "ended_at": ended_at, "durable_capture_path": "/private/path",
                })
                file = source / f"{execution_id}.json"
                file.write_text(data)
                entries.append({
                    "file": f"InnovativeNovels/.fable/checkpoints/TASK/executions/{execution_id}.json",
                    "sha256": hashlib.sha256(data.encode()).hexdigest(),
                })
            index = {"format": 1, "tasks": [{
                "source_format": "fable-execution-history-v1",
                "repo": "InnovativeNovels", "task_id": task_id, "records": entries,
            }]}
            index_file = private / "extra-task-sources.json"
            index_file.write_text(json.dumps(index))
            index_file.chmod(0o600)

            row = rows(private, workspace, {"InnovativeNovels"})[0]

            self.assertEqual(row["state"], "last")
            self.assertEqual(row["last_state"], "reported")
            self.assertEqual(row["completed_at"], "2026-09-29T12:02:00Z")
            self.assertIsNone(row["observed"])
            self.assertIsNone(row["executor"])
            self.assertEqual(len(row["refs"]), 2)
            self.assertNotIn("/private/path", json.dumps(row))

    def test_changed_result_or_non_allowlisted_repo_is_not_imported(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            workspace, private = root / "workspace", root / "private"
            source = workspace / "Sample/run"
            source.mkdir(parents=True)
            private.mkdir(mode=0o700)
            packet = "TASK_ID: T1\n"
            (source / "packet.md").write_text(packet)
            psha = hashlib.sha256(packet.encode()).hexdigest()
            result = json.dumps({"task_id": "T1", "packet_sha256": psha, "status": "COMPLETED"})
            (source / "result.json").write_text(result)
            index = {"format": 1, "tasks": [{"repo": "Sample", "task_id": "T1",
                     "packet": "Sample/run/packet.md", "packet_sha256": psha,
                     "result": "Sample/run/result.json", "result_sha256": hashlib.sha256(result.encode()).hexdigest()}]}
            path = private / "extra-task-sources.json"
            path.write_text(json.dumps(index))
            path.chmod(0o600)
            with self.assertRaises(ValueError):
                rows(private, workspace, set())
            (source / "result.json").write_text(result + " ")
            with self.assertRaises(ValueError):
                rows(private, workspace, {"Sample"})
