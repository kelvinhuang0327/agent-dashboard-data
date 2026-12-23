# mac-p2-copy-view

v2.2 · 2026-12-23T13:34:42+08:00 · 自 **2026-12-23T14:34:42+08:00** 起過期（含）

`data/dashboard.json` SHA-256: `5a6aa95d71fb7ad42cebe66378938b86933ca49ef9e5c78792e331949bcfc13e`

唯讀快照。建議、認領及歷史結果皆不構成本次執行授權。

- `status`: pending
- `priority`: high
- `repo`: MathStatisticalAnalysis
- `target_repos`: kelvinhuang0327/MathStatisticalAnalysis
- `question`: MSA P2：是否建立指定範圍的唯讀複本或檢視？
- `options`: copy&#95;view: 僅建立核定範圍的複本或檢視, defer: 暫緩
- `recommendation`: defer
- `option_actions`: {"copy&#95;view": "mac&#95;copy", "defer": "defer"}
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
- `requires`: {"decision&#95;id": "mac-p2-inventory", "receipt&#95;kind": "inventory&#95;verified", "result": "inventory"}
- `depends_on`: mac-p2-inventory
- `blocks`: mac-p2-execute
- `supersedes`: mac-p2-copy
- `superseded_by`: —
- `claimed_by`: —
- `claim_expires_at`: —
- `review_after`: —
- `must_recheck_live`: True
- `live_checks`: capacity, lease, source&#95;fingerprint, destination
- `next_step`: B 類，待 Owner 裁定：建議 defer。本機回放不需要把複本交給外部；任何傳輸仍須另行逐項核准。

## Evidence

- agent-dashboard-data&#64;b87b26f8c450a7b695c9fa5e34e540a6ac357420:data/dashboard.json
- Source note: (mac-p2-copy)
- docs/migration-v2.2.md
- Implementation attribution: docs/migration-v2.2.md (not an owner ruling)
- 2026-12-23 查證（B 類）：查無本項的核定清單或複本收據；前一步 P2 清單未完成。
- 2026-12-23 GitHub：#761 規劃大樂透挑選期回放批次，#824 只登記 Batch2/3 排除項，#854 加入大樂透配對回放工具。
- 2026-12-23 合併 PR： https://github.com/kelvinhuang0327/MathStatisticalAnalysis/pull/761 https://github.com/kelvinhuang0327/MathStatisticalAnalysis/pull/824 https://github.com/kelvinhuang0327/MathStatisticalAnalysis/pull/854
- 2026-12-23 本機唯讀紀錄（不公開原檔）：大樂透挑選期的版型與非版型回放已在 Mac 產生，12-16 與 12-18 併入正式庫。查無名為 P2 Batch1 的清單、複本或回放收據，不能認定本卡已完成。
