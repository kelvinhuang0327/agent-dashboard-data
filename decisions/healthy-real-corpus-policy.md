# healthy-real-corpus-policy

v2.2 · 2026-12-19T18:04:17+08:00 · 自 **2026-12-19T19:04:17+08:00** 起過期（含）

`data/dashboard.json` SHA-256: `9fec0ea256d270c6dae8c6f4e34c510d08d2db0fa0ed5fde9a3757e82c7ead40`

唯讀快照。建議、認領及歷史結果皆不構成本次執行授權。

- `status`: decided
- `priority`: high
- `repo`: Healthy
- `target_repos`: kelvinhuang0327/Healthy
- `question`: Healthy H4：是否引入真實報告 corpus？
- `options`: synthetic-only: 維持 synthetic-only, deidentified-corpus: 引入去識別真實 corpus, policy-first: 先定保管政策再裁定
- `recommendation`: synthetic-only
- `option_actions`: {"deidentified-corpus": "needs&#95;review", "policy-first": "needs&#95;review", "synthetic-only": "needs&#95;review"}
- `result`: synthetic-only
- `owner_action_required`: False
- `decided_by`: owner (Kelvin)
- `decider_model`: unknown
- `recorded_by`: Codex
- `recorder_model`: GPT-6
- `model`: unknown
- `decided_at`: 2026-12-19T18:04:17+08:00
- `authorization_scope`: 僅 synthetic-only；不授權引入、讀取或處理真實健康 corpus。
- `confidence`: confirmed
- `depends_on`: —
- `blocks`: —
- `supersedes`: —
- `superseded_by`: —
- `claimed_by`: —
- `claim_expires_at`: —
- `review_after`: —
- `must_recheck_live`: True
- `live_checks`: target, scope
- `next_step`: Healthy 驗收只用 synthetic-only；不引入或讀取真實健康資料。

## Evidence

- migration-v2.2.json: healthy-real-corpus-policy
- owner ruling in task request 2026-12-19
