# agent-dashboard-data

## ⚡ Quick decisions for agents

Updated: 2026-12-17T12:59:48+08:00 (Asia/Taipei) · Decided **9** · Pending **12** · Pending acceptance **1**

Read `data/dashboard.json` → `decisions[]`. Filter: `jq '.decisions[]|select(.status!="decided")' data/dashboard.json`

### ⏳ Pending (need ruling/action)

| Priority | ID | Question | Recommendation | Options |
|---|---|---|---|---|
| high | `msa-844-845-merge` | MSA #844、#845 全綠且 behind=0，是否依閘門 A 串行合併？ | `merge` | merge, wait |
| high | `msa-842-843-update` | MSA #842、#843 全綠但 behind，是否 update branch 重跑全綠後合併？ | `update-merge` | update-merge, wait |
| high | `sps123-next` | SPS #123 recreate 超過 2 小時未生效，下一步？ | `manual` | manual, wait, close |
| high | `msa-final-test-run` | MSA 終測合成 dry-run 是否放行實跑？（真實保留期另需 owner 按 y） | `synthetic-only` | synthetic-only, defer |
| high | `mac-batch` | Mac 批次是否一次執行（chain/排名/v2 寫入/P2 複本/Keychain 實測）？ | `run` | run, defer |
| medium | `wordgame-description-license` | wordgame repo 描述與 LICENSE 如何定案？ | `A-reserve` | A-reserve, other |
| medium | `msa-draft-acceptance` | MSA draft #839、#840、#841、#846 驗收轉正？ | `accept` | accept, hold |
| medium | `biglotto-replay-push` | 大樂透配對回放工具本機完成，429 冷卻後推送合併？ | `push` | push, hold |
| medium | `ci-patch-branch-protection` | SPS/IN CI patch 是否在確認 branch protection 後套用？ | `apply` | apply, defer |
| medium | `workflow-patches` | workflow patch 手動套用或補 GitHub App Workflows 權限？ | `app-permission` | manual, app-permission, defer |
| low | `moneymarket-ai-path` | MoneyMarket .ai context 文件本機路徑如何處置？ | `redact` | redact, keep |
| low | `msa-769-close` | MSA #769 加速草稿依 evolution 排除裁定關閉或保留？ | `close` | close, keep |
| low | `in-workers2-stability` | IN e2e workers:2 驗證 2/5 無 flake，滿 5 後結案或退回？ | `keep-if-clean` | keep-if-clean, rollback |

### ✅ Decided (do not reopen)

| ID | Result | Decided at |
|---|---|---|
| `merge-gate-a` | A | 2026-12-17T11:24:47+08:00 |
| `key-custody-a` | A | 2026-12-17T11:24:47+08:00 |
| `wordgame-task7-skip` | skip | 2026-12-16T22:36:00+08:00 |
| `evolution-engine-excluded` | exclude | 2026-12-15T16:47:00+08:00 |
| `holdout-frozen` | freeze | 2026-12-15T16:47:00+08:00 |
| `sps-effect-override-skip` | skip | 2026-12-15T16:53:00+08:00 |
| `wordgame-public` | public | 2026-12-10T16:41:00+08:00 |
| `betting-pool-removed` | remove | 2026-12-10T10:47:00+08:00 |
| `sps123-recreate` | recreate | 2026-12-17T10:33:25+08:00 |

## Progress

- Seven-repo: 58/88 (65.9%); MSA success plan ~83%; P2 replay 0% (needs Mac DB)
- Open PRs: MathStatisticalAnalysis 8 (#839,#840,#841,#842,#843,#844,#845,#846), Stock-Prediction-System 1 (#123), others 0

## Rules
- Coordinator writes; other agents read only. Update `decisions[]`, this README, and `decisions/<id>.md` together on every ruling.
- Schema in `schema/dashboard.schema.json` (v2); bump `schema_version` on breaking change.
- No secrets or private data. Merge gate A: behind=0 + all checks green on latest main, serial merges.
