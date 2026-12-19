# fp-non-loopback-tls

v2.2 · 2026-12-19T18:04:17+08:00 · 自 **2026-12-19T19:04:17+08:00** 起過期（含）

`data/dashboard.json` SHA-256: `9fec0ea256d270c6dae8c6f4e34c510d08d2db0fa0ed5fde9a3757e82c7ead40`

唯讀快照。建議、認領及歷史結果皆不構成本次執行授權。

- `status`: decided
- `priority`: high
- `repo`: FamilyPlatform
- `target_repos`: kelvinhuang0327/FamilyPlatform
- `question`: FamilyPlatform F5：網路暴露與 TLS 範圍為何？
- `options`: loopback-only: 僅 loopback, lan-tls: 區網 + TLS, public-tls-auth: 對外 + TLS/auth
- `recommendation`: loopback-only
- `option_actions`: {"lan-tls": "needs&#95;review", "loopback-only": "needs&#95;review", "public-tls-auth": "needs&#95;review"}
- `result`: loopback-only
- `owner_action_required`: False
- `decided_by`: owner (Kelvin)
- `decider_model`: unknown
- `recorded_by`: Codex
- `recorder_model`: GPT-6
- `model`: unknown
- `decided_at`: 2026-12-19T18:04:17+08:00
- `authorization_scope`: 政策決定僅限 loopback-only；不授權區網或對外部署。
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
- `next_step`: 維持 loopback-only；擴大暴露需新裁定與安全審查。

## Evidence

- migration-v2.2.json: fp-non-loopback-tls
- owner ruling in task request 2026-12-19
