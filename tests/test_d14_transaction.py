"""Synthetic transaction tests for DASH14-P1; no external or repository data."""
import hashlib
import json

import tools.desk_handoffs as handoffs
from tools.desk_queue import transaction
from tools.desk_snapshot import digest, shared_files


NOW = "2025-01-03T00:00:00+00:00"
REVISION = "a" * 40
SUMMARY = {
    "repo": "Example",
    "code": "SYNTHETIC-T1",
    "attempt": 1,
    "revision": REVISION,
    "decision_id": "D1",
    "ruling_version": "v1",
}
LINK_PIN = "sha256:" + hashlib.sha256(
    json.dumps(SUMMARY, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
               allow_nan=False).encode("utf-8")
).hexdigest()


def _packet():
    snapshot = {
        "read_only": True,
        "format": 1,
        "updated_at": "2025-01-01T00:00:00Z",
        "stale_at": "2030-01-01T00:00:00Z",
        "decisions": [{"id": "D1", "version": "v1", "status": "pending"}],
        "ledgers": [],
        "links": {},
        "reports": {"tasks": {}},
    }
    return {"snapshot": snapshot, "sha256": digest(snapshot)}


def _row(state):
    return {
        "repo": "Example",
        "code": "SYNTHETIC-T1",
        "title": "Synthetic transaction fixture",
        "kind": "task",
        "state": state,
        "attempt": 1,
        "revision": REVISION,
        "observed": "2025-01-02T00:00:00Z",
    }


def _write_private(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    path.chmod(0o600)


def _write_sources(folder):
    previous_snapshot = {
        "read_only": True,
        "format": 1,
        "task_feed": {"rows": [_row("registered")], "edition_at": "2025-01-02T00:00:00Z"},
        "ledgers": [],
    }
    pin = digest(previous_snapshot)
    _write_private(folder / "previous.json", {
        "snapshot": previous_snapshot,
        "sha256": pin,
    })
    _write_private(folder / "repo-sources.json", {
        "comparison": {"file": "previous.json", "sha256": pin},
        "dependency_review": {
            "D1": {"version": "v1", "reason": "missing_no_send"},
        },
        "decision_links": [{
            "repo": "Example",
            "code": "SYNTHETIC-T1",
            "attempt": 1,
            "revision": REVISION,
            "decision_id": "D1",
            "ruling_version": "v1",
            "evidence_ref": LINK_PIN,
        }],
        "decision_link_evidence": [{"evidence_ref": LINK_PIN, "summary": SUMMARY}],
    })
    _write_private(folder / "local-task-sharing.json", {"format": 1, "enabled": True})


def test_transaction_projects_same_links_and_comparison_with_or_without_intake(tmp_path, monkeypatch):
    packet = _packet()
    slots = ("codex", "claude1", "claude2", "gemini")
    results = []

    for name, intake in (
        ("zero-load-slots", {slot: {"loaded": 0, "skipped": 0} for slot in slots}),
        ("no-intake", None),
    ):
        folder = tmp_path / name
        folder.mkdir(mode=0o700)
        _write_sources(folder)
        feed = {
            "rows": [_row("reported")],
            "repos": ["Example"],
            "warnings": [],
            "import_details": [],
        }
        if intake is not None:
            feed["intake"] = intake
        monkeypatch.setattr(handoffs, "private_sources", lambda *args, feed=feed, **kwargs: feed)

        with transaction(folder, root=tmp_path, when=NOW, loader=lambda _root: packet) as desk:
            view = desk.view()
            private_view = desk.view(private=True)
            assert private_view["sha256"] == view["sha256"]
            assert private_view["snapshot"]["task_feed"] == view["snapshot"]["task_feed"]
            files = shared_files(view)

        shared = json.loads((folder / "shared" / "snapshot.json").read_text(encoding="utf-8"))
        assert files["snapshot.json"] == (folder / "shared" / "snapshot.json").read_text(encoding="utf-8")
        assert shared["sha256"] == digest(shared["snapshot"])
        projected = shared["snapshot"]["task_feed"]
        assert projected["edition_at"] == NOW
        assert projected["comparison"]["before"] == 1
        assert projected["comparison"]["changed"] == 1
        assert shared["snapshot"]["review_blocks"] == {"D1": "missing_no_send"}
        assert shared["snapshot"]["task_decisions"] == [{
            "repo": "Example",
            "code": "SYNTHETIC-T1",
            "attempt": 1,
            "revision": REVISION,
            "decision_id": "D1",
            "ruling_version": "v1",
            "evidence_ref": LINK_PIN,
            "evidence_verified": True,
            "evidence_summary_sha256": LINK_PIN[7:],
            "state": "linked",
            "reason": None,
            "decision_status": "pending",
        }]
        if intake is not None:
            assert projected["intake"] == intake
        else:
            assert "intake" not in projected
        combined = "\n".join(files.values())
        assert str(folder) not in combined
        results.append((projected["comparison"], shared["snapshot"]["review_blocks"],
                        shared["snapshot"]["task_decisions"]))

    assert results[0] == results[1]
