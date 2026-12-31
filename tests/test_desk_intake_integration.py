"""Synthetic, temporary inputs for the local dashboard only."""
import json
from tempfile import TemporaryDirectory
from pathlib import Path

from tools.desk_acceptance_index import registrations_sha256
from tools.desk_auto_reports import convert
from tools.desk_decision_links import build_preview
from tools.desk_handoffs import collect
from tools.desk_queue import Desk
from tools.desk_snapshot import digest, package
from tools.desk_task_projection import project


def test_proofs_bound_to_observation_and_attempt():
    with TemporaryDirectory() as folder:
        home = Path(folder).resolve()
        exports = home / "codex-exports"
        exports.mkdir(mode=0o700)
        key = dict(repo="Example", task_id="T1", revision="a"*40, attempt=1,
                   scope="S", source_ref="ref-1", observed_at="2025-01-02T00:00:00Z")
        raw = dict(key, source_provider="codex", actor="writer", executor="worker1",
                   state="REPORTED", summary="Local only summary")
        file = exports / "sample.json"
        file.write_text(json.dumps(raw))
        entries = [dict(key, model="model-v1", model_ref="sha256:"+"b"*64,
                        verifier="reviewer", result="PASS", evidence=["sha256:"+"a"*64])]
        (home / "reviewed-models.json").write_text(json.dumps(dict(
            entries=entries, sha256=digest(entries), source_ref="models")))
        cfg = dict(workspace=str(home), repos=["Example"], inbox=True, auto_reports=True,
                   model_pins={"models": digest(entries)})
        reports = dict(package()["snapshot"]["reports"], tasks={})

        def current():
            feed = collect(cfg, reports, private_dir=home)
            assert not feed["warnings"], feed["warnings"]
            return project(feed)["rows"][0]

        first = current()
        assert first["state"] == "reported" and first["model"] == "model-v1"
        assert current() == first
        assert str(raw["summary"]) not in str(first)
        verdict = dict(repo="Example", code="T1", revision=key["revision"], scope="S",
                       attempt=1, verified_at="2025-01-03T00:00:00Z", verifier="reviewer",
                       role="independent", result="PASS", evidence_ref="review:sha256:"+"f"*64)

        def register(reviewer):
            rows = [dict(verdict, verifier=reviewer)]
            pin = registrations_sha256(rows)
            assert pin is not None
            (home / "reviewed-acceptance.json").write_text(json.dumps(dict(
                source_ref="reviews", source_sha256=pin, registrations=rows)))
            cfg["acceptance_pins"] = {"reviews": pin}

        register("worker1")
        assert collect(cfg, reports, private_dir=home)["rows"][0]["state"] == "reported"
        register("reviewer")
        assert current()["state"] == "accepted"
        file.write_text(json.dumps(dict(raw, attempt=2, source_ref="ref-2")))
        second = current()
        assert second["model"] == "未知" and second["state"] == "reported"
        assert [r["attempt"] for r in second["timeline"]] == [2, 1]


def test_explicit_negative_reports():
    raw = dict(repo="Example", task_id="T1", revision="a"*40, attempt=1,
               scope="S", source_ref="ref-1", observed_at="2025-01-02T00:00:00Z",
               summary="reported")
    when = "2025-01-03T00:00:00Z"
    for label, expected in (("FAILED", "FAILED"), ("NOT RUN", "NOT_RUN")):
        plain = dict(raw, status_text="STATUS: " + label)
        assert convert("codex", plain, when, "owner")["state"] == expected
        assert convert("gemini", dict(raw, state=label), when, "owner")["state"] == expected
        header = ("---\nformat: claude-task-report/v1\ntask_id: test-task-1\nattempt: 1\nrepo: owner/Example\n"
                  "actor: Claude1\nobserved_at: 2025-01-02T00:00:00Z\n---\n")
        text = header + "STATUS: " + label + "\nBLOCKER: not available\n"
        claude = dict(repo="Example", revision="a"*40, scope="S", repo_owner="owner", report=text)
        assert convert("claude1", claude, when, "owner")["state"] == expected


def test_conflict_preserves_sources_without_leaking_failures():
    with TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        cfg = dict(workspace=str(base), repos=["Example"], inbox=True, auto_reports=True)
        reports = dict(package()["snapshot"]["reports"], tasks={})
        for slot, state in (("gemini", "NOT_RUN"), ("codex", "FAILED")):
            folder = base / (slot + "-exports")
            folder.mkdir(mode=0o700)
            raw = dict(repo="Example", task_id="T1", revision="a"*40, attempt=1,
                       scope="S", source_ref="ref-1", observed_at="2025-01-02T00:00:00Z",
                       state=state, actor=slot, summary="private-content")
            (folder / "export.json").write_text(json.dumps(raw))
        (base / "codex-exports" / "private-file.json").write_text("broken")
        first = collect(cfg, reports, private_dir=base)
        second = collect(cfg, reports, private_dir=base)
        assert [d[-1] for d in first["import_details"]].count("created") == 2
        assert [d[-1] for d in second["import_details"]].count("duplicate") == 2
        view = project(second)
        assert view == project(first)
        assert "private-" not in str(view)
        assert "JSON" in str(view["warnings"])
        row = view["rows"][0]
        assert row["state"] == "conflict"
        assert {e["provider"] for e in row["timeline"]} == {"codex", "gemini"}
        assert {e["state"] for e in row["timeline"]} == {"failed", "not_run"}


def test_link_identity_and_version():
    decisions = [dict(id="D", version="1", status="pending")]
    rows = [dict(repo="R", code=k, attempt=1, revision="a"*40) for k in ("x", "y")]
    links = [dict(r, decision_id="D", ruling_version="1") for r in rows]
    assert build_preview(rows, decisions, links)["counts"]["linked"] == 2
    assert build_preview(rows, decisions, links + links)["counts"]["linked"] == 0
    assert build_preview(rows, decisions, [{**links[0], "revision": "d"*40}])["counts"]["linked"] == 0
    assert build_preview(rows, decisions, [{**links[1], "revision": None}])["counts"]["linked"] == 0
    assert build_preview(rows, decisions, [{**links[1], "attempt": None}])["counts"]["linked"] == 0
    decisions[0]["version"] = "2"
    assert build_preview(rows, decisions, links)["counts"]["linked"] == 0


def test_duplicate_transport_does_not_apply_twice():
    desk = Desk.__new__(Desk)
    subject = dict(id="D", version="1", options=[dict(id="A")])
    job = dict(subject=subject, provider="codex", phase="received")
    prior = dict(job, phase="automatic", answer=dict(choice="A", reason="evidence"))
    desk.jobs = [prior, job]
    desk.answer(job, "A", "evidence")
    assert "answer" not in job
