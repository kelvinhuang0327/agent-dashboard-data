import hashlib
import importlib.util
import json
from pathlib import Path

MODULE = Path(__file__).parents[1] / "tools" / "task_decision_links_preview.py"
spec = importlib.util.spec_from_file_location("dash14_p3", MODULE)
assert spec and spec.loader
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
build_preview = module.build_preview
REVISION = "c" * 40


def summary(repo="R", code="T", attempt=1, decision="D", version="v1"):
    return {"repo": repo, "code": code, "attempt": attempt, "revision": REVISION,
            "decision_id": decision, "ruling_version": version}


def pin(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def row(repo="R", code="T", attempt=1, kind="task"):
    return {"repo": repo, "code": code, "attempt": attempt, "kind": kind, "revision": REVISION}


def link(repo="R", code="T", attempt=1, decision="D", version="v1", evidence=None):
    return {"repo": repo, "code": code, "attempt": attempt, "decision_id": decision,
            "ruling_version": version, "revision": REVISION,
            "evidence_ref": evidence or pin(summary(repo, code, attempt, decision, version))}


def evidence(value=None):
    item = value or summary()
    return [{"evidence_ref": pin(item), "summary": item}]


def test_same_version_link_requires_matching_independent_summary():
    source_summary = summary("R1", "T1", 3, "D", "v1")
    result = build_preview([row("R1", "T1", 3)], [{"id": "D", "version": "v1"}],
                           [link("R1", "T1", 3, evidence=pin(source_summary))],
                           evidence_index=evidence(source_summary))
    assert result["counts"]["linked"] == 1
    assert result["associations"][0]["evidence_verified"] is True


def test_task_link_and_independently_pinned_summary_require_same_full_revision():
    decisions = [{"id": "D", "version": "v1"}]
    for value in (None, "unknown", "c" * 7, "b" * 40):
        for target in range(3):
            task, candidate, proof = row(), link(), summary()
            changed = (task, candidate, proof)[target]
            if value is None:
                changed.pop("revision")
            else:
                changed["revision"] = value
            candidate["evidence_ref"] = pin(proof)
            result = build_preview([task], decisions, [candidate], evidence_index=evidence(proof))
            assert result["counts"]["linked"] == 0
            assert result["associations"][0]["state"] in {"unverified", "stale"}
    proof = {**summary(), "revision": "e" * 64}
    result = build_preview([{**row(), "revision": proof["revision"]}], decisions,
                           [{**proof, "evidence_ref": pin(proof)}], evidence_index=evidence(proof))
    assert result["associations"][0]["revision"] == proof["revision"]
    assert result["counts"]["linked"] == 1


def test_format_valid_link_without_index_stays_unverified():
    result = build_preview([row()], [{"id": "D", "version": "v1"}], [link()])
    assert result["counts"]["unverified"] == 1
    assert result["counts"]["linked"] == 0
    assert result["associations"][0]["reason"] == "independent_evidence_missing"


def test_format_valid_but_wrong_evidence_identity_is_not_linked():
    wrong = summary(repo="Other")
    result = build_preview([row()], [{"id": "D", "version": "v1"}],
                           [link(evidence=pin(wrong))], evidence_index=evidence(wrong))
    assert result["counts"]["unverified"] == 1
    assert result["associations"][0]["reason"] == "evidence_identity_mismatch"


def test_summary_mutated_without_updating_pin_is_unverified():
    source = summary()
    bad_summary = {**source, "repo": "X"}
    result = build_preview(
        [row()], [{"id": "D", "version": "v1"}], [link(evidence=pin(source))],
        evidence_index=[{"evidence_ref": pin(source), "summary": bad_summary}],
    )
    assert result["counts"]["unverified"] == 1
    assert result["associations"][0]["reason"] == "evidence_summary_pin_mismatch"


def test_empty_or_nonpositive_attempt_is_rejected():
    for attempt in (None, 0, -1, True, "1"):
        result = build_preview([row(attempt=attempt)], [{"id": "D", "version": "v1"}],
                               [link(attempt=attempt)])
        assert result["counts"]["invalid_links"] == 1
        assert result["counts"]["linked"] == 0


def test_duplicate_links_and_duplicate_evidence_are_ambiguous():
    source = summary()
    item = evidence(source)[0]
    duplicate_links = build_preview([row()], [{"id": "D", "version": "v1"}],
                                    [link(), link(decision="D2")],
                                    evidence_index=evidence(source))
    assert duplicate_links["counts"]["ambiguous"] == 2
    duplicate_index = build_preview([row()], [{"id": "D", "version": "v1"}], [link()],
                                    evidence_index=[item, item])
    assert duplicate_index["counts"]["ambiguous"] == 1
    assert duplicate_index["counts"]["linked"] == 0


def test_current_decision_version_change_is_stale():
    source = summary(version="v1")
    result = build_preview([row()], [{"id": "D", "version": "v2"}], [link(version="v1")],
                           evidence_index=evidence(source))
    assert result["counts"]["stale"] == 1
    assert result["counts"]["linked"] == 0


def test_non_task_rows_and_duplicate_task_identity_do_not_link():
    source = summary()
    result = build_preview([row(kind="plan"), row(), row()], [{"id": "D", "version": "v1"}],
                           [link()], evidence_index=evidence(source))
    assert result["counts"]["ambiguous"] == 1
    assert result["counts"]["linked"] == 0
