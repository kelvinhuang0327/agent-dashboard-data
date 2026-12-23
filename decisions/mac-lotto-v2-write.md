# mac-lotto-v2-write

v2.2 · 2026-12-23T13:34:42+08:00 · 自 **2026-12-23T14:34:42+08:00** 起過期（含）

`data/dashboard.json` SHA-256: `5a6aa95d71fb7ad42cebe66378938b86933ca49ef9e5c78792e331949bcfc13e`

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
- `next_step`: B 類，待 Owner 裁定：建議 defer。待重複批次核對完，只對最後要入庫的那一批走 msa&#95;merge.py 預覽與 y 確認；本卡不授權任何寫入。

## Evidence

- agent-dashboard-data&#64;b87b26f8c450a7b695c9fa5e34e540a6ac357420:data/dashboard.json
- Source note: (mac-v2-write)
- docs/migration-v2.2.md
- Implementation attribution: docs/migration-v2.2.md (not an owner ruling)
- 2026-12-23 查證（B 類）：查無本卡所稱「按 y 寫入指定暫存庫」的紀錄，正式併庫紀錄也沒有大樂透 v2。本機名稱與規模最接近的是 12-15 建立的 v2 待入庫暫存結果（78 個策略、95,558 個策略×期），尚未併入正式庫；是否就是本卡原指的 76 組，無法確認。
- 2026-12-23 本機唯讀紀錄（不公開原檔）：12-23 盤點建議不要直接匯入，78 個策略中 74 個已出現在其他待入庫批次，直接匯入會重複。期別與票面尚未核對。
- 2026-12-23 現行規則：建暫存庫是一般資料任務，只有寫正式庫需要 Owner 在終端機輸入 y。
- 2026-12-23 規則與併庫 PR： https://github.com/kelvinhuang0327/MathStatisticalAnalysis/blob/e1c8ce6401c0da0210cbab112094d33f1768c989/AGENTS.md https://github.com/kelvinhuang0327/MathStatisticalAnalysis/pull/828
