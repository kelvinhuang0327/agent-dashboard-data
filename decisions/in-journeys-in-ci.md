# in-journeys-in-ci

v2.2 · 2026-12-23T13:08:41+08:00 · 自 **2026-12-23T14:08:41+08:00** 起過期（含）

`data/dashboard.json` SHA-256: `a49e8356410fd90e331a59420b684da1593529b9ac4cdf6cf778b56392b63421`

唯讀快照。建議、認領及歷史結果皆不構成本次執行授權。

- `status`: pending
- `priority`: medium
- `repo`: InnovativeNovels
- `target_repos`: kelvinhuang0327/InnovativeNovels
- `question`: InnovativeNovels A4：Journeys 是否納入 CI？
- `options`: measure-then-decide: 先量測再裁定, exclude-ci: 不納入 CI, nightly: 僅 nightly
- `recommendation`: measure-then-decide
- `option_actions`: {"exclude-ci": "needs&#95;review", "measure-then-decide": "needs&#95;review", "nightly": "needs&#95;review"}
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
- `next_step`: A 類，待 Owner 確認：「Journeys 已在每支 PR 的 CI 執行，維持現狀，本卡不適用並結案」。現有三個選項沒有「已納入」這一項。

## Evidence

- migration-v2.2.json: in-journeys-in-ci
- owner direction: keep pending
- 2026-12-23 查證（A 類）：Journeys 已在 CI。#20（2026-12-12 合併，早於本卡建立）把原 test:e2e:journeys 併入每支 PR 都跑的 e2e job。
- 2026-12-23 合併 PR： https://github.com/kelvinhuang0327/InnovativeNovels/pull/20
- 2026-12-23 Actions 紀錄與 repo 文件：57 個測試中 36 個是 journeys（4 種裝置各 9 個），全部通過；整個測試步驟約 1 分鐘，e2e job 約 2 分鐘。原生 iOS/Android 旅程測試不在 CI。
- 2026-12-23 紀錄與說明： https://github.com/kelvinhuang0327/InnovativeNovels/actions/runs/50478378139 https://github.com/kelvinhuang0327/InnovativeNovels/blob/e48566fb152c17ed7a9179c4a6d12ec5fdbdc5cd/README.md
