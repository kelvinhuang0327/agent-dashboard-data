# mac-fp-keychain

v2.2 · 2026-12-23T13:08:41+08:00 · 自 **2026-12-23T14:08:41+08:00** 起過期（含）

`data/dashboard.json` SHA-256: `a49e8356410fd90e331a59420b684da1593529b9ac4cdf6cf778b56392b63421`

唯讀快照。建議、認領及歷史結果皆不構成本次執行授權。

- `status`: pending
- `priority`: high
- `repo`: FamilyPlatform
- `target_repos`: kelvinhuang0327/FamilyPlatform
- `question`: FamilyPlatform：是否在 Mac 單獨進行合成資料 Keychain 復原演練？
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
- `next_step`: B 類，待 Owner 裁定：建議 drill，程式前置已具備。只使用隔離測試金鑰及合成資料建立、檢查、還原並比對，不得存取真實備份。

## Evidence

- agent-dashboard-data&#64;b87b26f8c450a7b695c9fa5e34e540a6ac357420:data/dashboard.json
- Source note: (mac-keychain-acceptance)
- docs/migration-v2.2.md
- Implementation attribution: docs/migration-v2.2.md (not an owner ruling)
- 2026-12-23 查證（B 類）：雙層加密備份已由 #42 併入（2026-12-17），PR 註明真實 Keychain 仍待 Mac 實測。
- 2026-12-23 合併 PR 與決策文件： https://github.com/kelvinhuang0327/FamilyPlatform/pull/42 https://github.com/kelvinhuang0327/FamilyPlatform/blob/435675d0126230a94f568c25a36fa887c7f2ed7d/docs/adr/0021-encrypted-backup-dual-key-custody.md
- 2026-12-23 本機唯讀搜尋：查無合成資料 Keychain 復原演練的執行紀錄。既有的 key-rotation 演練手冊用金鑰檔，不是 Keychain。本次未操作 Keychain。
