# healthy-node-pin-relax

v2.2 · 2026-12-19T18:04:17+08:00 · 自 **2026-12-19T19:04:17+08:00** 起過期（含）

`data/dashboard.json` SHA-256: `9fec0ea256d270c6dae8c6f4e34c510d08d2db0fa0ed5fde9a3757e82c7ead40`

唯讀快照。建議、認領及歷史結果皆不構成本次執行授權。

- `status`: decided
- `priority`: medium
- `repo`: Healthy
- `target_repos`: kelvinhuang0327/Healthy
- `question`: Healthy H12：Node 版本如何限制？
- `options`: lock-24.18.0: 精確鎖定 24.18.0, relax-24.x: 放寬為 24.x 並加 CI matrix, defer: 暫緩
- `recommendation`: lock-24.18.0
- `option_actions`: {"defer": "defer", "lock-24.18.0": "needs&#95;review", "relax-24.x": "needs&#95;review"}
- `result`: lock-24.18.0
- `owner_action_required`: False
- `decided_by`: owner (Kelvin)
- `decider_model`: unknown
- `recorded_by`: Codex
- `recorder_model`: GPT-6
- `model`: unknown
- `decided_at`: 2026-12-19T18:04:17+08:00
- `authorization_scope`: 只裁定 Node pin 為 24.18.0；不授權升級或變更 runtime。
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
- `next_step`: 維持精確版本鎖定 24.18.0；不放寬版本範圍。

## Evidence

- migration-v2.2.json: healthy-node-pin-relax
- owner ruling in task request 2026-12-19
