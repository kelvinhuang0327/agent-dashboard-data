# mac-chain-execute

v2.2 · 2026-12-23T13:08:41+08:00 · 自 **2026-12-23T14:08:41+08:00** 起過期（含）

`data/dashboard.json` SHA-256: `a49e8356410fd90e331a59420b684da1593529b9ac4cdf6cf778b56392b63421`

唯讀快照。建議、認領及歷史結果皆不構成本次執行授權。

- `status`: pending
- `priority`: high
- `repo`: MathStatisticalAnalysis
- `target_repos`: kelvinhuang0327/MathStatisticalAnalysis
- `question`: MSA：是否執行 85 組正式串接？
- `options`: write: 僅執行已核對的串接, defer: 暫緩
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
- `next_step`: A 類，待 Owner 確認：「85 組串接已由 12-16 與 12-18 的正式串接涵蓋，本卡結案、不重跑」。略過的 cohort 不在本卡授權內。

## Evidence

- agent-dashboard-data&#64;b87b26f8c450a7b695c9fa5e34e540a6ac357420:data/dashboard.json
- Source note: (mac-v2-write)
- docs/migration-v2.2.md
- Implementation attribution: docs/migration-v2.2.md (not an owner ruling)
- 2026-12-23 查證（A 類）：串接工具 #784 為 85 個多版本 cohort 而做；#801 記載 116 條串接、退役 214 個版本、略過 92 個。
- 2026-12-23 合併 PR： https://github.com/kelvinhuang0327/MathStatisticalAnalysis/pull/784 https://github.com/kelvinhuang0327/MathStatisticalAnalysis/pull/801
- 2026-12-23 本機唯讀併庫紀錄（不公開原檔）：正式串接實際執行過兩次，皆經終端機確認並先備份。12-16 串 116 組（退役 214、略過 92）；12-18 串 141 組（退役 321、略過 89）。沒有剛好 85 組的批次。
