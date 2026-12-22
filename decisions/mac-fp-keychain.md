# mac-fp-keychain

v2.2 · 2026-12-22T20:38:55+08:00 · 自 **2026-12-22T21:38:55+08:00** 起過期（含）

`data/dashboard.json` SHA-256: `7385777357d07300c69dc454a49733cb53c2db0b226e74642e893ab941ea80d0`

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
- `next_step`: 只使用隔離測試金鑰及合成資料建立、檢查、還原並比對。不得存取真實備份或公開金鑰。

## Evidence

- agent-dashboard-data&#64;b87b26f8c450a7b695c9fa5e34e540a6ac357420:data/dashboard.json
- Source note: (mac-keychain-acceptance)
- docs/migration-v2.2.md
- Implementation attribution: docs/migration-v2.2.md (not an owner ruling)
