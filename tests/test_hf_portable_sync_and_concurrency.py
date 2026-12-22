"""Cross-process concurrency stress and CRLF/BOM/Unicode compatibility tests.

Pure Python stdlib unittest; compatible with Python 3.9.6 and 3.14.4.
Does not modify any production module under tools/.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import List, Sequence, Tuple

from tools import handoff_event_validator as hev
from tools import handoff_lease as hl
from tools import handoff_packet as hp
from tools import handoff_review_bridge as rb
from tools import handoff_state as hs
from tools import handoff_workflow as wf
from tools import report_contract_linter as rcl

REPO_ROOT = Path(__file__).resolve().parent.parent

T0 = "2026-12-20T10:00:00+08:00"
T1 = "2026-12-20T10:05:00+08:00"
T2 = "2026-12-20T10:10:00+08:00"
T3 = "2026-12-20T10:15:00+08:00"
T4 = "2026-12-20T10:20:00+08:00"

_BARRIER_RUNNER = """
import runpy, sys, time
from pathlib import Path

repo_root, sync_dir, worker_id, script_path = sys.argv[1:5]
cli_args = sys.argv[5:]

sys.path.insert(0, repo_root)
sys.path.insert(0, str(Path(script_path).parent))
sync = Path(sync_dir)
(sync / f"ready-{worker_id}").write_text("1", encoding="ascii")
go = sync / "go"
deadline = time.monotonic() + 10.0
while not go.exists():
    if time.monotonic() > deadline:
        sys.stderr.write("barrier timeout\\n")
        raise SystemExit(99)
    time.sleep(0.002)

sys.argv = [script_path, *cli_args]
runpy.run_path(script_path, run_name="__main__")
"""


def _run_barrier_race(
    script_rel: str,
    arg_lists: Sequence[Sequence[str]],
    sync_dir: Path,
    *,
    timeout: float = 20.0,
) -> List[Tuple[int, str, str]]:
    """Launch len(arg_lists) independent OS processes synchronized on a go-file."""
    sync_dir.mkdir(parents=True, exist_ok=True)
    script_path = str(REPO_ROOT / script_rel)
    procs: List[subprocess.Popen] = []
    for idx, cli_args in enumerate(arg_lists):
        cmd = [
            sys.executable,
            "-B",
            "-c",
            _BARRIER_RUNNER,
            str(REPO_ROOT),
            str(sync_dir),
            str(idx),
            script_path,
            *cli_args,
        ]
        procs.append(
            subprocess.Popen(
                cmd,
                cwd=str(REPO_ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
            )
        )

    deadline = time.monotonic() + 10.0
    while True:
        ready = [p for p in sync_dir.glob("ready-*")]
        if len(ready) == len(procs):
            break
        if any(p.poll() is not None for p in procs):
            break
        if time.monotonic() > deadline:
            break
        time.sleep(0.005)

    (sync_dir / "go").write_text("go", encoding="ascii")
    results: List[Tuple[int, str, str]] = []
    for proc in procs:
        out, err = proc.communicate(timeout=timeout)
        results.append((proc.returncode, out, err))
    return results


def _run_cli(script_rel: str, cli_args: Sequence[str], *, timeout: float = 15.0) -> Tuple[int, str, str]:
    script_path = str(REPO_ROOT / script_rel)
    proc = subprocess.run(
        [sys.executable, "-B", script_path, *cli_args],
        cwd=str(REPO_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        timeout=timeout,
        check=False,
    )
    return proc.returncode, proc.stdout, proc.stderr


def _sample_state_header_lf() -> str:
    return (
        "---\n"
        "task_id: hf21-norm\n"
        "attempt: 1\n"
        "state: REPORTED\n"
        "current_owner: dot\n"
        "artifact_version: v1\n"
        f"updated_at: {T2}\n"
        "ttl_minutes: 60\n"
        "stop_after: review v1\n"
        "---\n"
        "Body text.\n"
    )


def _sample_review_lf(task_id: str, digest: str, *, fullwidth_colon: bool = False) -> str:
    sep = "：" if fullwidth_colon else ": "
    return (
        f"TARGET{sep}task_id={task_id} attempt=1 version=v1 sha256={digest}\n"
        f"PRODUCER{sep}dot\n"
        f"REVIEWER{sep}duet\n"
        f"OBSERVED_AT{sep}{T3}\n"
        f"VERIFIED{sep}- output checked\n"
        f"NOT RUN{sep}- deployment\n"
        f"DECISION{sep}PASS_TO_HUMAN\n"
    )


def _sample_report_lf(task_id: str, *, summary: str = "") -> str:
    lines = [
        "---",
        f"task_id: {task_id}",
        "attempt: 1",
        "repo: agent-dashboard-data",
        "source_provider: claude",
        "actor: duet",
        f"observed_at: {T3}",
        "source_ref: https://github.com/example/example-repo/pull/21",
        "model: null",
        "---",
        "STATUS: PASS",
        "SOURCE+PIN: agent-dashboard-data a5da57e",
        f"CHANGED: {task_id} v1",
        "VERIFIED: independent review",
        "NOT RUN: deployment",
        "NEXT: human publication",
    ]
    if summary:
        lines.append(f"SUMMARY: {summary}")
    return "\n".join(lines) + "\n"


def _to_crlf(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\n", "\r\n")


class HandoffLeaseConcurrencyTests(unittest.TestCase):
    """Category 1: real OS multi-process handoff_lease.py acquire race."""

    def test_four_processes_acquire_race_and_handover(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "claims.db"
            identity = root / "identity"
            # Pre-initialize coordinator DB and pinned identity file cleanly.
            hl.open_coordinator(db, identity, allow_create=True)

            task_id = "hf21-lease-race"
            arg_lists = [
                [
                    "acquire",
                    "--db", str(db),
                    "--identity-file", str(identity),
                    "--task-id", task_id,
                    "--artifact-version", "v1",
                    "--agent-id", f"agent-{i}",
                    "--ttl", "300",
                    "--expected-generation", "0",
                ]
                for i in range(4)
            ]
            results = _run_barrier_race("tools/handoff_lease.py", arg_lists, root / "sync")

            winners = [r for r in results if r[0] == 0]
            losers = [r for r in results if r[0] == 1]
            others = [r for r in results if r[0] not in (0, 1)]
            self.assertEqual(others, [], f"unexpected exit codes: {results}")
            self.assertEqual(len(winners), 1, f"expected exactly 1 winner, got: {results}")
            self.assertEqual(len(losers), 3, f"expected exactly 3 losers, got: {results}")

            for _, _, err in losers:
                payload = json.loads(err)
                self.assertIn(payload.get("error"), ("busy", "generation_conflict"), err)

            winner_lease = json.loads(winners[0][1])
            self.assertEqual(winner_lease["generation"], 1)
            self.assertEqual(winner_lease["task_id"], task_id)
            self.assertEqual(winner_lease["artifact_version"], "v1")

            # Winner releases lease via independent CLI process.
            rc, out, err = _run_cli(
                "tools/handoff_lease.py",
                [
                    "release",
                    "--db", str(db),
                    "--identity-file", str(identity),
                    "--task-id", task_id,
                    "--artifact-version", "v1",
                    "--lease-json", json.dumps(winner_lease),
                ],
            )
            self.assertEqual(rc, 0, f"release failed: stdout={out!r} stderr={err!r}")
            released_status = json.loads(out)
            self.assertEqual(released_status["state"], "released")
            self.assertEqual(released_status["generation"], 1)

            # Another independent process takes over at generation + 1.
            rc, out, err = _run_cli(
                "tools/handoff_lease.py",
                [
                    "acquire",
                    "--db", str(db),
                    "--identity-file", str(identity),
                    "--task-id", task_id,
                    "--artifact-version", "v1",
                    "--agent-id", "agent-successor",
                    "--ttl", "300",
                    "--expected-generation", str(winner_lease["generation"]),
                ],
            )
            self.assertEqual(rc, 0, f"successor acquire failed: stdout={out!r} stderr={err!r}")
            successor_lease = json.loads(out)
            self.assertEqual(successor_lease["generation"], winner_lease["generation"] + 1)
            self.assertEqual(successor_lease["holder"], "agent-successor")
            self.assertNotEqual(successor_lease["lease_id"], winner_lease["lease_id"])

    def test_four_processes_cold_start_acquire_race(self) -> None:
        """Cold-start DB + identity creation under 4-way contention."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "cold-claims.db"
            identity = root / "cold-identity"
            task_id = "hf21-cold-lease"
            arg_lists = [
                [
                    "acquire",
                    "--db", str(db),
                    "--identity-file", str(identity),
                    "--task-id", task_id,
                    "--artifact-version", "v1",
                    "--agent-id", f"cold-{i}",
                    "--ttl", "300",
                    "--expected-generation", "0",
                ]
                for i in range(4)
            ]
            results = _run_barrier_race("tools/handoff_lease.py", arg_lists, root / "sync")
            winners = [r for r in results if r[0] == 0]
            losers = [r for r in results if r[0] == 1]
            others = [r for r in results if r[0] not in (0, 1)]
            self.assertEqual(others, [], f"unexpected exit codes: {results}")
            self.assertEqual(len(winners), 1, f"expected 1 winner on cold start: {results}")
            self.assertEqual(len(losers), 3, f"expected 3 clean rc=1 denials on cold start: {results}")


class HandoffPacketConcurrencyTests(unittest.TestCase):
    """Category 2: real OS multi-process handoff_packet.py record-artifact race."""

    def test_four_same_owner_processes_record_artifact_race(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            task_id = "hf21-pkt-same"
            hp.init(str(root), task_id, "human", "Same owner concurrency test.", "stop")

            payloads = []
            for i in range(4):
                p = root / f"in-{i}.md"
                p.write_text(f"payload {i}\n", encoding="utf-8")
                payloads.append(str(p))

            arg_lists = [
                [
                    "record-artifact",
                    str(root),
                    task_id,
                    "--owner", "dot",
                    "--role", "output",
                    "--version", "v1",
                    "--input", payloads[i],
                ]
                for i in range(4)
            ]
            results = _run_barrier_race("tools/handoff_packet.py", arg_lists, root / "sync")
            winners = [r for r in results if r[0] == 0]
            losers = [r for r in results if r[0] != 0]

            self.assertEqual(len(winners), 1, f"expected exactly 1 winner: {results}")
            self.assertEqual(len(losers), 3, f"expected exactly 3 losers: {results}")
            self.assertEqual(hp.verify(str(root), task_id), [])

    def test_four_distinct_owner_processes_record_artifact_race(self) -> None:
        """Distinct owners racing on (output, v1) expose missing manifest lock."""
        for attempt in range(8):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                task_id = f"hf21-pkt-dist-{attempt}"
                hp.init(str(root), task_id, "human", "Distinct owner concurrency test.", "stop")

                arg_lists = []
                for i in range(4):
                    p = root / f"in-{i}.md"
                    p.write_text(f"distinct payload {i}\n", encoding="utf-8")
                    arg_lists.append(
                        [
                            "record-artifact",
                            str(root),
                            task_id,
                            "--owner", f"agent-{i}",
                            "--role", "output",
                            "--version", "v1",
                            "--input", str(p),
                        ]
                    )
                results = _run_barrier_race("tools/handoff_packet.py", arg_lists, root / "sync")
                winners = [r for r in results if r[0] == 0]
                losers = [r for r in results if r[0] != 0]
                problems = hp.verify(str(root), task_id)

                self.assertEqual(
                    len(winners),
                    1,
                    f"attempt={attempt}: expected 1 winner for (output, v1), got {len(winners)}: {results}",
                )
                self.assertEqual(
                    len(losers),
                    3,
                    f"attempt={attempt}: expected 3 losers, got {len(losers)}: {results}",
                )
                self.assertEqual(
                    problems,
                    [],
                    f"attempt={attempt}: hp.verify() failed after race: {problems}",
                )


class CrlfBomNormalizationTests(unittest.TestCase):
    """Category 3: LF vs CRLF vs UTF-8 BOM+CRLF normalization consistency."""

    def test_handoff_state_parse_header_lf_vs_crlf_and_bom(self) -> None:
        lf_text = _sample_state_header_lf()
        crlf_text = _to_crlf(lf_text)
        bom_crlf_text = "\ufeff" + crlf_text

        expected = hs.parse_header(lf_text)
        got_crlf = hs.parse_header(crlf_text)
        got_bom_crlf = hs.parse_header(bom_crlf_text)

        self.assertEqual(got_crlf, expected)
        self.assertEqual(got_bom_crlf, expected)
        self.assertEqual(got_bom_crlf["event_id"], expected["event_id"])

    def test_handoff_review_bridge_lf_vs_crlf_consistency(self) -> None:
        digest = "a" * 64
        lf_text = _sample_review_lf("hf21-rb", digest)
        crlf_text = _to_crlf(lf_text)

        expected = rb.parse_review(lf_text)
        got_crlf = rb.parse_review(crlf_text)
        self.assertEqual(got_crlf, expected)

        ev_lf = rb.to_task_event(expected, repo="agent-dashboard-data", published_at=T4, synthetic=True)
        ev_crlf = rb.to_task_event(got_crlf, repo="agent-dashboard-data", published_at=T4, synthetic=True)
        self.assertEqual(ev_crlf["event_id"], ev_lf["event_id"])
        self.assertEqual(ev_crlf["source_ref"], ev_lf["source_ref"])

    def test_handoff_review_bridge_lf_vs_bom_crlf_consistency(self) -> None:
        """normalize() in handoff_review_bridge does not strip UTF-8 BOM (\\ufeff)."""
        digest = "b" * 64
        lf_text = _sample_review_lf("hf21-rb-bom", digest)
        bom_crlf_text = "\ufeff" + _to_crlf(lf_text)

        expected = rb.parse_review(lf_text)
        got_bom_crlf = rb.parse_review(bom_crlf_text)
        self.assertEqual(got_bom_crlf, expected)

    def test_handoff_review_bridge_bom_before_heading_digest_mismatch(self) -> None:
        """BOM before a prose/heading line parses silently but alters digest."""
        digest = "c" * 64
        lf_text = "# Review\n" + _sample_review_lf("hf21-rb-bom-head", digest)
        bom_crlf_text = "\ufeff" + _to_crlf(lf_text)

        expected = rb.parse_review(lf_text)
        got_bom_crlf = rb.parse_review(bom_crlf_text)
        self.assertEqual(got_bom_crlf["digest"], expected["digest"])

    def test_report_contract_linter_lf_vs_crlf_and_bom(self) -> None:
        lf_text = _sample_report_lf("hf21-lint")
        crlf_text = _to_crlf(lf_text)
        bom_crlf_text = "\ufeff" + crlf_text

        expected = rcl.lint_report(lf_text)
        got_crlf = rcl.lint_report(crlf_text)
        got_bom_crlf = rcl.lint_report(bom_crlf_text)

        self.assertEqual(expected["status"], "PASS", expected)
        self.assertEqual(got_crlf, expected)
        self.assertEqual(got_bom_crlf, expected)

        # Also verify file-read CLI path with real CRLF+BOM bytes on disk.
        with tempfile.TemporaryDirectory() as tmp:
            bom_file = Path(tmp) / "report-bom-crlf.md"
            bom_file.write_bytes(bom_crlf_text.encode("utf-8"))
            rc, out, err = _run_cli("tools/report_contract_linter.py", ["lint", str(bom_file), "--json"])
            self.assertEqual(rc, 0, f"stderr={err!r} stdout={out!r}")
            self.assertEqual(json.loads(out), expected)


class TraditionalChineseUnicodeRoundtripTests(unittest.TestCase):
    """Category 4: Traditional Chinese / full-width punctuation / emoji roundtrip."""

    def test_workflow_end_to_end_traditional_chinese_and_fullwidth_punctuation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            task_id = "hf21-zh-tw"
            brief = "請產出跨平台同步驗證簡報，重點：鎖定、雜湊、編碼與狀態機一致性。「禁止覆寫」"
            stop_after = "完成 v1 獨立審閱後交由人類發布。"
            prompt_text = "系統提示：確認 LF／CRLF／BOM 與繁體中文內容皆可無損往返。\n"
            output_text = "驗證結果：已確認所有產出摘要（SHA-256）與狀態紀錄完全一致！狀態：待審閱。\n"
            approval_note = "人類核准發布：繁體中文與全形標點檢查通過（✅）。\n"

            started = wf.start_task(
                str(root),
                task_id,
                owner="human",
                brief=brief,
                stop_after=stop_after,
                updated_at=T0,
            )
            self.assertEqual(started["header"]["stop_after"], stop_after)

            sig_text = "外部社群留言：跨平台測試很棒！🚀（資料平面隔離，絕不執行）"
            signal, blocked = wf.capture_signal(
                str(root),
                task_id,
                sig_text,
                source_platform="threads",
                source_id="zh-tw-001",
                captured_at=T1,
                strict=True,
            )
            self.assertFalse(blocked)
            self.assertEqual(signal["trust_level"], "untrusted_data_only")
            self.assertIn("跨平台測試很棒！🚀", signal["sanitized_preview"])

            wf.submit_artifact(
                str(root),
                task_id,
                owner="duet",
                role="prompt",
                version="v1",
                content=prompt_text.encode("utf-8"),
                updated_at=T1,
            )
            out_res = wf.submit_artifact(
                str(root),
                task_id,
                owner="dot",
                role="output",
                version="v1",
                content=output_text.encode("utf-8"),
                updated_at=T2,
            )
            out_sha = out_res["artifact"]["sha256"]

            review_text = (
                f"TARGET：task_id={task_id} attempt=1 version=v1 sha256={out_sha}\n"
                "PRODUCER：dot\n"
                "REVIEWER：duet\n"
                f"OBSERVED_AT：{T3}\n"
                "VERIFIED：- 繁體中文產出與全形標點「，。：；！？（）✅」核對無誤\n"
                "NOT RUN：- 正式環境部署尚未執行\n"
                "DECISION：PASS_TO_HUMAN\n"
                "NEXT：- 請人類確認後執行發布 🚀\n"
            )
            reviewed = wf.submit_review(
                str(root),
                task_id,
                review_text,
                target_version="v1",
                repo="agent-dashboard-data",
                published_at=T3,
                synthetic=True,
            )
            self.assertEqual(reviewed["header"]["state"], "READY_FOR_HUMAN")
            self.assertEqual(reviewed["review"]["verified"], ["繁體中文產出與全形標點「，。：；！？（）✅」核對無誤"])
            self.assertEqual(reviewed["review"]["not_run"], ["正式環境部署尚未執行"])
            self.assertEqual(reviewed["review"]["next"], ["請人類確認後執行發布 🚀"])

            event = reviewed["task_event"]
            self.assertEqual(event["not_run"], ["正式環境部署尚未執行"])
            self.assertEqual(event["next_step"], "請人類確認後執行發布 🚀")

            # Validate emitted event directly through handoff_event_validator.
            self.assertEqual(hev.validate_task_event(event, synthetic=True), event)
            batch = hev.check_batch([event], now_iso=T4, ttl_seconds=3600, synthetic=True)
            self.assertEqual(batch["events"][0]["effective_state"], "REPORTED")

            # Also confirm validator accepts Traditional Chinese + full-width punctuation + emoji in summary.
            zh_event = dict(event)
            zh_event["summary"] = "獨立審閱通過：繁體中文與全形標點（，。：；「」！）✅ 🚀"
            self.assertEqual(hev.validate_task_event(zh_event, synthetic=True), zh_event)

            # Confirm report_contract_linter accepts Traditional Chinese summary.
            zh_report = _sample_report_lf(task_id, summary="已完成繁體中文同步壓力測試（✅）。")
            lint = rcl.lint_report(zh_report)
            self.assertEqual(lint["status"], "PASS", lint)

            # Human publish with Traditional Chinese + emoji note.
            published = wf.human_publish(
                str(root),
                task_id,
                owner="human",
                actor_kind="human",
                note=approval_note,
                updated_at=T4,
            )
            self.assertEqual(published["header"]["state"], "PUBLISHED")

            # Audit passes and packet bytes roundtrip identically as UTF-8.
            audit_res = wf.audit(str(root), task_id, now_iso=T4)
            self.assertTrue(audit_res["ok"], audit_res)
            self.assertEqual(hp.verify(str(root), task_id), [])

            pdir = Path(hp.packet_dir(str(root), task_id))
            out_file = pdir / out_res["artifact"]["file"]
            approval_file = pdir / published["artifact"]["file"]
            self.assertEqual(out_file.read_text(encoding="utf-8"), output_text)
            self.assertEqual(approval_file.read_text(encoding="utf-8"), approval_note)


if __name__ == "__main__":
    unittest.main()
