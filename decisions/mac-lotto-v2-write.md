# mac-lotto-v2-write

v2.2 · 2026-12-22T20:38:55+08:00 · 自 **2026-12-22T21:38:55+08:00** 起過期（含）

`data/dashboard.json` SHA-256: `7385777357d07300c69dc454a49733cb53c2db0b226e74642e893ab941ea80d0`

唯讀快照。建議、認領及歷史結果皆不構成本次執行授權。

- `status`: pending
- `priority`: high
- `repo`: MathStatisticalAnalysis
- `target_repos`: kelvinhuang0327/MathStatisticalAnalysis
- `question`: MSA：是否將大樂透 v2 寫入指定暫存庫？
- `options`: write: 僅寫指定暫存庫, defer: 暫緩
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
- `next_step`: 核對排名、v2 預覽及暫存庫指紋；本項須另核准並由 Owner 親自確認 y，不碰正式庫。

## Evidence

- agent-dashboard-data&#64;b87b26f8c450a7b695c9fa5e34e540a6ac357420:data/dashboard.json
- Source note: (mac-v2-write)
- docs/migration-v2.2.md
- Implementation attribution: docs/migration-v2.2.md (not an owner ruling)
