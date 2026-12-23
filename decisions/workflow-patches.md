# workflow-patches

v2.2 · 2026-12-23T13:34:42+08:00 · 自 **2026-12-23T14:34:42+08:00** 起過期（含）

`data/dashboard.json` SHA-256: `5a6aa95d71fb7ad42cebe66378938b86933ca49ef9e5c78792e331949bcfc13e`

唯讀快照。建議、認領及歷史結果皆不構成本次執行授權。

- `status`: pending
- `priority`: medium
- `repo`: —
- `target_repos`: —
- `question`: workflow patch 手動套用或補 GitHub App Workflows 權限？
- `options`: manual: 手動套用, app-permission: 補 App 權限, defer: 暫緩
- `recommendation`: app-permission
- `option_actions`: {"app-permission": "needs&#95;review", "defer": "defer", "manual": "needs&#95;review"}
- `result`: —
- `owner_action_required`: True
- `decided_by`: —
- `decider_model`: —
- `recorded_by`: Muse (小黃)
- `recorder_model`: unknown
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
- `live_checks`: head, base, required&#95;checks, review, mergeable, behind
- `next_step`: B 類，待 Owner 裁定：建議 defer，不替 App 增加 Workflows 權限；之後的 workflow 變更照常開 PR。若仍有某個雲端代理的 patch 沒套上，請指出是哪一個。

## Evidence

- GitHub App lacks Workflows permission
- 2026-12-23 查證（B 類）：本卡建立後，workflow 檔變更仍可經 PR 合併，例如看板的 #5、#7 與 MathStatisticalAnalysis 的 #960。八個快照 repo 與看板目前沒有開啟中的 workflow PR。
- 2026-12-23 合併 PR： https://github.com/kelvinhuang0327/agent-dashboard-data/pull/5 https://github.com/kelvinhuang0327/agent-dashboard-data/pull/7 https://github.com/kelvinhuang0327/MathStatisticalAnalysis/pull/960
- 2026-12-23 底冊歷史與 2026-12-17 交接紀錄沒有記載是哪些 patch。GitHub App 的 Workflows 權限本身未查（需帳號設定頁）。
- 2026-12-23 卡片早期版本： https://github.com/kelvinhuang0327/agent-dashboard-data/blob/b87b26f8c450a7b695c9fa5e34e540a6ac357420/data/dashboard.json
