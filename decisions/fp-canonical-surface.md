# fp-canonical-surface

v2.2 · 2026-12-23T13:34:42+08:00 · 自 **2026-12-23T14:34:42+08:00** 起過期（含）

`data/dashboard.json` SHA-256: `5a6aa95d71fb7ad42cebe66378938b86933ca49ef9e5c78792e331949bcfc13e`

唯讀快照。建議、認領及歷史結果皆不構成本次執行授權。

- `status`: pending
- `priority`: high
- `repo`: FamilyPlatform
- `target_repos`: kelvinhuang0327/FamilyPlatform
- `question`: FamilyPlatform F1：哪個 surface 為 canonical？
- `options`: single-canonical: 指定單一 canonical surface, keep-three: 維持三個 surface 並存, defer: 暫緩並先做遷移演練
- `recommendation`: defer
- `option_actions`: {"defer": "defer", "keep-three": "needs&#95;review", "single-canonical": "needs&#95;review"}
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
- `next_step`: B 類，待 Owner 裁定：建議 single-canonical，以 /inventory-shopping 為準（加密備份、稽核與 CSRF 都做在這個面）；同時決定 location、expiresOn 要保留欄位或接受捨棄。裁定前不改真實資料。

## Evidence

- migration-v2.2.json: fp-canonical-surface
- owner direction: keep unresolved
- 2026-12-23 查證（B 類）：選項「暫緩並先做遷移演練」中的演練已由 #38 完成（雙向 synthetic，第二次執行零新增）。
- 2026-12-23 合併 PR： https://github.com/kelvinhuang0327/FamilyPlatform/pull/38
- 2026-12-23 repo 手冊仍寫明 F1 未裁定；household 兩頁併入 inventory-shopping 會掉 location、expiresOn，需一併決定。
- 2026-12-23 手冊： https://github.com/kelvinhuang0327/FamilyPlatform/blob/435675d0126230a94f568c25a36fa887c7f2ed7d/docs/runbooks/canonical-inventory-migration.md
