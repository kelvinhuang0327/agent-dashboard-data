# dashboard-alignment-repair-or-pause-sync

v2.2 · 2026-12-22T14:53:27+08:00 · 自 **2026-12-22T15:53:27+08:00** 起過期（含）

`data/dashboard.json` SHA-256: `452b22281511ff02146663ff5aed6e9c00cd83bc8ac2888480263d97db907610`

唯讀快照。建議、認領及歷史結果皆不構成本次執行授權。

- `status`: pending
- `priority`: high
- `repo`: —
- `target_repos`: —
- `question`: 儀表板與共讀 repo 對齊修復或先暫停同步
- `options`: block-sync-repair-alignment: 先擋同步，再修復對齊 v2.2, pause-sync-only: 只暫停同步，不修模型, maintain-sync: 維持現行同步
- `recommendation`: block-sync-repair-alignment
- `option_actions`: {"block-sync-repair-alignment": "needs&#95;review", "maintain-sync": "needs&#95;review", "pause-sync-only": "needs&#95;review"}
- `result`: —
- `owner_action_required`: True
- `decided_by`: —
- `decider_model`: —
- `recorded_by`: Codex
- `recorder_model`: GPT-6
- `model`: unknown
- `decided_at`: —
- `authorization_scope`: —
- `confidence`: reported
- `depends_on`: —
- `blocks`: —
- `supersedes`: —
- `superseded_by`: —
- `claimed_by`: —
- `claim_expires_at`: —
- `review_after`: —
- `must_recheck_live`: True
- `live_checks`: target, scope
- `next_step`: 等待 Owner 裁定同步處置；對齊前以 decisions&#91;&#93; 為準。

## Evidence

- origin/main pending projection snapshot 2026-12-19T09:41:44.802Z
- Dashboard v2.2 had 34 canonical decisions; the legacy sync wrote incompatible decision projections and left alignment/pause for owner ruling.
