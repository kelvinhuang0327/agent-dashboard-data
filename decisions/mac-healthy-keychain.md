# mac-healthy-keychain

v2.2 · 2026-12-23T13:34:42+08:00 · 自 **2026-12-23T14:34:42+08:00** 起過期（含）

`data/dashboard.json` SHA-256: `5a6aa95d71fb7ad42cebe66378938b86933ca49ef9e5c78792e331949bcfc13e`

唯讀快照。建議、認領及歷史結果皆不構成本次執行授權。

- `status`: pending
- `priority`: high
- `repo`: Healthy
- `target_repos`: kelvinhuang0327/Healthy
- `question`: Healthy：是否在 Mac 單獨進行合成資料 Keychain 復原演練？
- `options`: drill: 僅演練合成備份, defer: 暫緩
- `recommendation`: defer
- `option_actions`: {"defer": "defer", "drill": "mac&#95;drill"}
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
- `requires`: —
- `depends_on`: —
- `blocks`: —
- `supersedes`: mac-keychain-acceptance
- `superseded_by`: —
- `claimed_by`: —
- `claim_expires_at`: —
- `review_after`: —
- `must_recheck_live`: True
- `live_checks`: capacity, lease, source&#95;fingerprint, destination
- `next_step`: B 類，待 Owner 裁定：建議 drill，照 repo 手冊以合成資料及隔離測試金鑰執行，不得存取真實備份。

## Evidence

- agent-dashboard-data&#64;b87b26f8c450a7b695c9fa5e34e540a6ac357420:data/dashboard.json
- Source note: (mac-keychain-acceptance)
- docs/migration-v2.2.md
- Implementation attribution: docs/migration-v2.2.md (not an owner ruling)
- 2026-12-23 查證（B 類）：雙層加密備份已由 #90 併入（2026-12-17）。
- 2026-12-23 合併 PR： https://github.com/kelvinhuang0327/Healthy/pull/90
- 2026-12-23 repo 手冊：已列合成資料還原演練步驟，並註明真實 macOS Keychain 路徑需在 Owner 的 Mac 首次實測。
- 2026-12-23 手冊： https://github.com/kelvinhuang0327/Healthy/blob/d36bfd322b3702e2a834d148bcb30f22422b52c7/docs/backup-restore-runbook.md
- 2026-12-23 本機唯讀搜尋：查無該演練的執行紀錄。本次未操作 Keychain。
