"""Print a synthetic, fixed-time demo. Never write to the public snapshot."""
from adapters.claude_adapter import to_event
from adapters.codex import from_report
from adapters.gemini import normalize_gemini_event

from .task_status import PROVIDERS, ROOT, canonical, render, snapshot

NOW = "2026-12-17T10:15:00+08:00"
OBSERVED = "2026-12-17T10:02:00+08:00"
REPO = "agent-dashboard-data"


def pilot():
    sources = {key: {"offline": False, "ttl_seconds": 3600} for key in PROVIDERS}
    fixture = ROOT / "adapters/claude_fixtures/synthetic-in-progress.md"
    running = canonical(to_event(fixture.read_text(encoding="utf-8"), NOW))
    blocked = canonical(normalize_gemini_event({
        "task_id": "synthetic-import", "repo": REPO, "attempt": 1, "is_synthetic": True,
        "observed_at": OBSERVED, "source_ref": "synthetic:gemini:import-1", "state": "blocked",
        "summary": "已讀取測試匯出，時間欄位檢查失敗。", "blocker": "缺少觀測時區",
        "next_step": "取得含時區的原始回報後重新核對。",
    }, now=NOW, published_at=NOW))
    delivered = from_report(
        "STATUS: PASS\nNOT RUN: live", task_id="synthetic-readonly", attempt=1, repo=REPO,
        observed_at=OBSERVED, published_at=OBSERVED, source_ref="synthetic:codex:delivery-1",
        revision="a" * 40, summary="唯讀檢視已完成本機測試。", not_run=["外部同步"], synthetic=True,
        actor="synthetic-codex-reporter", executor="synthetic-codex-worker",
    )
    evidence = "https://github.com/kelvinhuang0327/agent-dashboard-data/blob/" + "b" * 40 + "/synthetic.md"
    review = {"task_id": delivered["task_id"], "attempt": 1, "revision": delivered["revision"],
              "scope": "唯讀檢視", "result": "PASS", "verifier": "synthetic-reviewer", "evidence": [evidence]}
    accepted = {
        **delivered, "event_id": "synthetic-review-1", "source_ref": "synthetic:review:1",
        "observed_at": NOW, "published_at": NOW, "state": "ACCEPTED", "scope": review["scope"],
        "verification": review, "summary": "已核對同一版本的唯讀操作與三種畫面尺寸。",
        "metrics": [{"name": "檢查通過", "before": 1, "after": 3, "denominator": 3,
                     "unit": "項", "scope": "畫面尺寸", "source_pin": delivered["revision"]}],
    }
    return snapshot(sources, [accepted, running, delivered, blocked], [{"repo": REPO, **review}], synthetic=True)


if __name__ == "__main__":
    print(render(pilot(), demo_time=NOW))
