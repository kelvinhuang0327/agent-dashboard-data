# mac-ranking-recalc

v2.2 · 2026-12-23T13:34:42+08:00 · 自 **2026-12-23T14:34:42+08:00** 起過期（含）

`data/dashboard.json` SHA-256: `5a6aa95d71fb7ad42cebe66378938b86933ca49ef9e5c78792e331949bcfc13e`

唯讀快照。建議、認領及歷史結果皆不構成本次執行授權。

- `status`: superseded
- `priority`: high
- `repo`: MathStatisticalAnalysis
- `target_repos`: kelvinhuang0327/MathStatisticalAnalysis
- `question`: MSA：是否對已核對的串接結果重算正式排名？
- `options`: write: 僅重算指定排名, defer: 暫緩
- `recommendation`: defer
- `option_actions`: {"defer": "defer", "write": "mac&#95;write"}
- `result`: —
- `owner_action_required`: False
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
- `next_step`: 已結案。沒有重算寫入步驟；本列不授權任何寫入。

## Evidence

- agent-dashboard-data&#64;b87b26f8c450a7b695c9fa5e34e540a6ac357420:data/dashboard.json
- Source note: (mac-v2-write)
- docs/migration-v2.2.md
- Implementation attribution: docs/migration-v2.2.md (not an owner ruling)
- 2026-12-23 查證（A 類）：沒有另外的正式排名寫入步驟。官方排行以唯讀方式讀回放庫，讀取當下套用串接結果再計算。
- 2026-12-23 讀取端與排行修正 PR： https://github.com/kelvinhuang0327/MathStatisticalAnalysis/pull/975 https://github.com/kelvinhuang0327/MathStatisticalAnalysis/pull/885
- 2026-12-23 本機唯讀紀錄（不公開原檔）：main 上的排行程式 replay&#95;official&#95;ranking.py 以唯讀模式開庫；串接後 12-23 已實測六個排行窗，覆蓋 453/517。此覆蓋率不代表策略有效。
- 2026-12-23 Owner 在對話確認 D22F 的 A 類結案句：「排行在讀取時依串接結果計算，不需要重算寫入裁定，本卡結案。」由 Claude 登錄。
