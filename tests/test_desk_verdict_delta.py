from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

CANDIDATE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CANDIDATE))
INDEX_SPEC = importlib.util.spec_from_file_location(
    "candidate_desk_acceptance_index", CANDIDATE / "tools/desk_acceptance_index.py"
)
assert INDEX_SPEC and INDEX_SPEC.loader
index = importlib.util.module_from_spec(INDEX_SPEC)
INDEX_SPEC.loader.exec_module(index)

MODULE = CANDIDATE / "tools/desk_verdict_delta.py"
SPEC = importlib.util.spec_from_file_location("isolated_desk_verdict_delta", MODULE)
assert SPEC and SPEC.loader
delta = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(delta)

AS_OF = "2026-12-21T01:00:00Z"
TASK = {
    "repo": "synthetic/repo",
    "code": "SYNTH-1",
    "attempt": 2,
    "revision": "a" * 40,
    "scope": "synthetic scope",
    "state": "reported",
    "actor": "worker-a",
    "observed": "2026-12-21T00:00:00Z",
    "until": "2026-12-21T02:00:00Z",
}


def registration(**updates):
    return {
        "repo": TASK["repo"],
        "code": TASK["code"],
        "attempt": TASK["attempt"],
        "revision": TASK["revision"],
        "scope": TASK["scope"],
        "result": "PASS",
        "verifier": "reviewer-b",
        "role": "independent",
        "actor": "worker-a",
        "evidence_ref": "synthetic:sha256:" + "b" * 64,
        "verified_at": "2026-12-21T00:30:00Z",
        **updates,
    }


def trusted_registry(*registrations):
    source_ref = "synthetic://isolated-receipts"
    rows = list(registrations)
    digest = index.registrations_sha256(rows)
    return {"source_ref": source_ref, "source_sha256": digest, "registrations": rows}, {
        source_ref: digest
    }


def test_freshness_and_source_categories_are_kept_separate():
    rows = [
        TASK,
        {**TASK, "code": "SYNTH-2", "state": "unverified", "observed": None, "until": None},
        {**TASK, "code": "SYNTH-3", "state": "refuted"},
        {**TASK, "code": "SYNTH-4", "state": "failed", "until": "2026-12-21T00:30:00Z"},
    ]
    result = delta.summarize_verdict_delta(rows, None, None, as_of=AS_OF)
    assert result["outcomes"] == {
        "accepted": 0, "pending_verification": 1, "missing_evidence": 1,
        "refuted": 1, "failed": 1, "other": 0,
    }
    assert result["freshness"] == {"fresh": 2, "last": 1, "missing": 1}


def test_nonempty_pinned_independent_pass_is_accepted():
    registry, pins = trusted_registry(registration())
    result = delta.summarize_verdict_delta([TASK], registry, pins, as_of=AS_OF)
    assert result["outcomes"]["accepted"] == 1
    assert result["outcomes"]["pending_verification"] == 0
    assert result["receipts"]["trusted_index_rows"] == 1


def test_mismatched_attempt_is_rejected_and_does_not_promote():
    registry, pins = trusted_registry(registration(attempt=1))
    result = delta.summarize_verdict_delta([TASK], registry, pins, as_of=AS_OF)
    assert result["outcomes"]["pending_verification"] == 1
    assert result["outcomes"]["accepted"] == 0
    assert result["receipts"]["identity_conflicts"] == 1


def test_self_verification_is_rejected_even_with_a_nonempty_pin():
    registry, pins = trusted_registry(registration(verifier="worker-a"))
    result = delta.summarize_verdict_delta([TASK], registry, pins, as_of=AS_OF)
    assert result["outcomes"]["pending_verification"] == 1
    assert result["outcomes"]["accepted"] == 0
    assert result["receipts"]["self_verification_rejected"] == 1
    assert result["receipts"]["rejected"] == 1


def test_duplicate_receipts_and_duplicate_task_rows_never_double_count():
    receipt = registration()
    registry, pins = trusted_registry(receipt, dict(receipt))
    result = delta.summarize_verdict_delta([TASK, dict(TASK)], registry, pins, as_of=AS_OF)
    assert result["outcomes"]["accepted"] == 0
    assert result["outcomes"]["pending_verification"] == 1
    assert result["receipts"]["duplicate_verdicts"] == 1
    assert result["receipts"]["duplicate_task_rows"] == 1


@pytest.mark.parametrize("result_name, expected", [("NOT_MET", "refuted"), ("FAIL", "failed")])
def test_nonpass_receipts_keep_refuted_and_failed_distinct(result_name, expected):
    registry, pins = trusted_registry(registration(result=result_name))
    result = delta.summarize_verdict_delta([TASK], registry, pins, as_of=AS_OF)
    assert result["outcomes"][expected] == 1
    assert result["outcomes"]["refuted"] + result["outcomes"]["failed"] == 1
