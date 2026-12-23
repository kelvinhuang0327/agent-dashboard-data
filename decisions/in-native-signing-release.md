# in-native-signing-release

v2.2 · 2026-12-23T13:34:42+08:00 · 自 **2026-12-23T14:34:42+08:00** 起過期（含）

`data/dashboard.json` SHA-256: `5a6aa95d71fb7ad42cebe66378938b86933ca49ef9e5c78792e331949bcfc13e`

唯讀快照。建議、認領及歷史結果皆不構成本次執行授權。

- `status`: pending
- `priority`: high
- `repo`: InnovativeNovels
- `target_repos`: kelvinhuang0327/InnovativeNovels
- `question`: InnovativeNovels C4：iOS/Android 簽章發行如何驗收？
- `options`: mac-signing-release: Mac 批次遷移並做簽章驗收, stay-capacitor-8: 維持 Capacitor 8，暫不發行, partial-platform: 只做一個平台
- `recommendation`: stay-capacitor-8
- `option_actions`: {"mac-signing-release": "needs&#95;review", "partial-platform": "needs&#95;review", "stay-capacitor-8": "needs&#95;review"}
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
- `next_step`: B 類，待 Owner 裁定：建議 stay-capacitor-8、暫不發行；要發行時再排 Mac 簽章驗收。不放行原生簽章發行或大版本升級。

## Evidence

- migration-v2.2.json: in-native-signing-release
- owner direction: keep pending
- 2026-12-23 查證（B 類）：仍為 Capacitor 8。#33 的 Capacitor 9 升版未合併，#35 暫略大版本，#40 只併入遷移前置清單。
- 2026-12-23 PR： https://github.com/kelvinhuang0327/InnovativeNovels/pull/33 https://github.com/kelvinhuang0327/InnovativeNovels/pull/35 https://github.com/kelvinhuang0327/InnovativeNovels/pull/40
- 2026-12-23 repo 文件與 workflow：清單寫明尚未遷移、簽章發行驗收待裁定；CI 不跑原生測試與簽章。
- 2026-12-23 文件： https://github.com/kelvinhuang0327/InnovativeNovels/blob/e48566fb152c17ed7a9179c4a6d12ec5fdbdc5cd/docs/capacitor-9-migration-checklist.md https://github.com/kelvinhuang0327/InnovativeNovels/blob/e48566fb152c17ed7a9179c4a6d12ec5fdbdc5cd/.github/workflows/ci.yml
