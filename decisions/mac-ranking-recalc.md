# mac-ranking-recalc

v2.2 · 2026-12-17T13:05:31+08:00 · 自 **2026-12-17T14:05:31+08:00** 起過期（含）

`data/dashboard.json` SHA-256: `dad27264ed2de9ee610e39df1d2399a65b47b2e0f70bff9ee2058d80699583d2`

唯讀快照。建議、認領及歷史結果皆不構成本次執行授權。

- `status`: pending
- `priority`: high
- `repo`: MathStatisticalAnalysis
- `target_repos`: kelvinhuang0327/MathStatisticalAnalysis
- `question`: MSA：是否對已核對的串接結果重算正式排名？
- `options`: write: 僅重算指定排名, defer: 暫緩
- `recommendation`: defer
- `option_actions`: {"defer": "defer", "write": "mac&#95;write"}
- `result`: —
- `owner_action_required`: True
- `decided_by`: —
- `decider_model`: —
- `recorded_by`: SK (v2.2 migration)
- `recorder_model`: gpt-6.3-astra
- `model`: gpt-6.3-astra
- `decided_at`: —
- `authorization_scope`: —
- `confidence`: unverified
- `requires`: {"decision&#95;id": "mac-readonly-precheck", "receipt&#95;kind": "precheck&#95;passed", "result": "precheck"}
- `depends_on`: mac-readonly-precheck
- `blocks`: —
- `supersedes`: mac-v2-write
- `superseded_by`: —
- `claimed_by`: —
- `claim_expires_at`: —
- `review_after`: —
- `must_recheck_live`: True
- `live_checks`: capacity, lease, source&#95;fingerprint, destination
- `next_step`: 須核對串接結果、排名預覽、備份及本項授權；不能藉此重跑串接或寫入 v2。

## Evidence

- agent-dashboard-data&#64;b87b26f8c450a7b695c9fa5e34e540a6ac357420:data/dashboard.json
- Source note: (mac-v2-write)
- docs/migration-v2.2.md
- Implementation attribution: docs/migration-v2.2.md (not an owner ruling)
