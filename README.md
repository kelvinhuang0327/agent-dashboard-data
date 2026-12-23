# agent-dashboard-data

v2.2 · 2026-12-23T13:08:41+08:00 · 自 **2026-12-23T14:08:41+08:00** 起過期（含）

`data/dashboard.json` SHA-256: `a49e8356410fd90e331a59420b684da1593529b9ac4cdf6cf778b56392b63421`

[任務與裁定總覽](views/shared/index.html) · [Mac 私人操作與共讀](docs/decision-desk.md)

[裁定簡報](DECISIONS.md) · [任務回報紀錄](views/task-status.md) · [五來源唯讀看板](views/task-status.html)（下載後開啟） · [匯入與時效說明](docs/task-status.md)

共 **46** 筆，其中已裁定 22、待裁定 15、待驗收 0、受阻 1、被取代 8。

[需 Owner 處理 14](views/owner.json) · [協調者：全部未結 16](views/coordinator.json) · [待驗收 0](views/acceptance.json)（視圖有重疊，不可相加）

唯讀快照。建議不等於核准，認領不等於授權；到期後只能參考歷史。行動前必須重查：open PR list, checks, behind/ahead vs main, mergeable state。

## 未結事項

| 優先 | ID | 狀態 | 問題 | 建議（非核准） | 選項 | 需 Owner | 依賴 |
|---|---|---|---|---|---|---|---|
| high | [mac-readonly-precheck](decisions/mac-readonly-precheck.md) | pending | Mac 唯讀預檢是否執行（chain/排名/v2 預覽、空間與備份檢查，不寫入）？ | precheck | precheck, defer | 是 | — |
| high | [mac-chain-execute](decisions/mac-chain-execute.md) | pending | MSA：是否執行 85 組正式串接？ | defer | write, defer | 是 | mac-readonly-precheck |
| high | [mac-ranking-recalc](decisions/mac-ranking-recalc.md) | pending | MSA：是否對已核對的串接結果重算正式排名？ | defer | write, defer | 是 | mac-readonly-precheck |
| high | [mac-lotto-v2-write](decisions/mac-lotto-v2-write.md) | pending | MSA：是否將大樂透 v2 寫入指定暫存庫？ | defer | write, defer | 是 | mac-readonly-precheck |
| high | [mac-p2-inventory](decisions/mac-p2-inventory.md) | pending | MSA P2：是否只在 Mac 產生本機唯讀清單？ | defer | inventory, defer | 是 | — |
| high | [mac-p2-copy-view](decisions/mac-p2-copy-view.md) | pending | MSA P2：是否建立指定範圍的唯讀複本或檢視？ | defer | copy&#95;view, defer | 是 | mac-p2-inventory |
| high | [mac-p2-execute](decisions/mac-p2-execute.md) | pending | MSA P2：是否只對已核定的唯讀複本執行 Batch1 回放？ | defer | replay, defer | 是 | mac-p2-copy-view |
| high | [mac-fp-keychain](decisions/mac-fp-keychain.md) | pending | FamilyPlatform：是否在 Mac 單獨進行合成資料 Keychain 復原演練？ | defer | drill, defer | 是 | — |
| high | [mac-healthy-keychain](decisions/mac-healthy-keychain.md) | pending | Healthy：是否在 Mac 單獨進行合成資料 Keychain 復原演練？ | defer | drill, defer | 是 | — |
| high | [fp-canonical-surface](decisions/fp-canonical-surface.md) | pending | FamilyPlatform F1：哪個 surface 為 canonical？ | defer | single-canonical, keep-three, defer | 是 | — |
| high | [in-native-signing-release](decisions/in-native-signing-release.md) | pending | InnovativeNovels C4：iOS/Android 簽章發行如何驗收？ | stay-capacitor-8 | mac-signing-release, stay-capacitor-8, partial-platform | 是 | — |
| medium | [biglotto-replay-push](decisions/biglotto-replay-push.md) | blocked | 大樂透配對回放工具本機完成，429 冷卻後推送合併？ | push | push, hold | 否 | — |
| medium | [ci-patch-branch-protection](decisions/ci-patch-branch-protection.md) | pending | SPS/IN CI patch 是否在確認 branch protection 後套用？ | apply | apply, defer | 是 | — |
| medium | [workflow-patches](decisions/workflow-patches.md) | pending | workflow patch 手動套用或補 GitHub App Workflows 權限？ | app-permission | manual, app-permission, defer | 是 | — |
| medium | [in-journeys-in-ci](decisions/in-journeys-in-ci.md) | pending | InnovativeNovels A4：Journeys 是否納入 CI？ | measure-then-decide | measure-then-decide, exclude-ci, nightly | 是 | — |
| low | [in-workers2-stability](decisions/in-workers2-stability.md) | pending | IN e2e workers:2 驗證 2/5 無 flake，滿 5 後結案或退回？ | keep-if-clean | keep-if-clean, rollback | 否 | — |

## 裁定紀錄

| ID | 狀態 | 結果 | 裁定者 | 裁定模型 | 登錄者 | 登錄模型 | 裁定時間 | 取代者 |
|---|---|---|---|---|---|---|---|---|
| [merge-gate-a](decisions/merge-gate-a.md) | decided | A | owner (Kelvin) | unknown | Muse (小黃) | unknown | 2026-12-17T11:24:47+08:00 | — |
| [key-custody-a](decisions/key-custody-a.md) | decided | A | owner (Kelvin) | unknown | Muse (小黃) | unknown | 2026-12-17T11:24:47+08:00 | — |
| [wordgame-task7-skip](decisions/wordgame-task7-skip.md) | decided | skip | owner (Kelvin) | unknown | Muse (小黃) | unknown | 2026-12-16T22:36:00+08:00 | — |
| [evolution-engine-excluded](decisions/evolution-engine-excluded.md) | decided | exclude | owner (Kelvin) | unknown | Muse (小黃) | unknown | 2026-12-15T16:47:00+08:00 | — |
| [holdout-frozen](decisions/holdout-frozen.md) | decided | freeze | owner (Kelvin) | unknown | Muse (小黃) | unknown | 2026-12-15T16:47:00+08:00 | — |
| [sps-effect-override-skip](decisions/sps-effect-override-skip.md) | decided | skip | owner (Kelvin) | unknown | Muse (小黃) | unknown | 2026-12-15T16:53:00+08:00 | — |
| [wordgame-public](decisions/wordgame-public.md) | decided | public | owner (Kelvin) | unknown | Muse (小黃) | unknown | 2026-12-10T16:41:00+08:00 | — |
| [betting-pool-removed](decisions/betting-pool-removed.md) | decided | remove | owner (Kelvin) | unknown | Muse (小黃) | unknown | 2026-12-10T10:47:00+08:00 | — |
| [sps123-recreate](decisions/sps123-recreate.md) | decided | recreate | owner (Kelvin) | unknown | Muse (小黃) | unknown | 2026-12-17T10:33:25+08:00 | — |
| [msa-844-845-merge](decisions/msa-844-845-merge.md) | superseded | — | — | — | Muse (小黃) | unknown | — | — |
| [msa-842-843-update](decisions/msa-842-843-update.md) | superseded | — | — | — | Muse (小黃) | unknown | — | — |
| [sps123-next](decisions/sps123-next.md) | decided | wait | owner (Kelvin) | unknown | Codex | GPT-6 | 2026-12-19T18:04:17+08:00 | — |
| [msa-final-test-run](decisions/msa-final-test-run.md) | decided | synthetic-only | owner (Kelvin) | unknown | Codex | GPT-6 | 2026-12-19T18:04:17+08:00 | — |
| [wordgame-description-license](decisions/wordgame-description-license.md) | decided | A-reserve | owner (Kelvin) | unknown | Codex | GPT-6 | 2026-12-19T18:04:17+08:00 | — |
| [msa-draft-acceptance](decisions/msa-draft-acceptance.md) | superseded | — | — | — | Muse (小黃) | unknown | — | — |
| [moneymarket-ai-path](decisions/moneymarket-ai-path.md) | decided | redact | owner (Kelvin) | unknown | Codex | GPT-6 | 2026-12-19T18:04:17+08:00 | — |
| [msa-769-close](decisions/msa-769-close.md) | superseded | — | — | — | Muse (小黃) | unknown | — | — |
| [mac-batch](decisions/mac-batch.md) | superseded | — | — | — | Muse (小黃) | unknown | — | mac-readonly-precheck, mac-v2-write, mac-p2-copy, mac-keychain-acceptance |
| [mac-v2-write](decisions/mac-v2-write.md) | superseded | — | — | — | Muse (小黃) | unknown | — | mac-chain-execute, mac-ranking-recalc, mac-lotto-v2-write |
| [mac-p2-copy](decisions/mac-p2-copy.md) | superseded | — | — | — | Muse (小黃) | unknown | — | mac-p2-inventory, mac-p2-copy-view, mac-p2-execute |
| [mac-keychain-acceptance](decisions/mac-keychain-acceptance.md) | superseded | — | — | — | Muse (小黃) | unknown | — | mac-fp-keychain, mac-healthy-keychain |
| [fp-non-loopback-tls](decisions/fp-non-loopback-tls.md) | decided | loopback-only | owner (Kelvin) | unknown | Codex | GPT-6 | 2026-12-19T18:04:17+08:00 | — |
| [healthy-real-corpus-policy](decisions/healthy-real-corpus-policy.md) | decided | synthetic-only | owner (Kelvin) | unknown | Codex | GPT-6 | 2026-12-19T18:04:17+08:00 | — |
| [healthy-license](decisions/healthy-license.md) | decided | rights-reserved-changelog | owner (Kelvin) | unknown | Codex | GPT-6 | 2026-12-19T18:04:17+08:00 | — |
| [healthy-node-pin-relax](decisions/healthy-node-pin-relax.md) | decided | lock-24.18.0 | owner (Kelvin) | unknown | Codex | GPT-6 | 2026-12-19T18:04:17+08:00 | — |
| [healthy-production-tls-positioning](decisions/healthy-production-tls-positioning.md) | decided | local-only | owner (Kelvin) | unknown | Codex | GPT-6 | 2026-12-19T18:04:17+08:00 | — |
| [ma-void-archive-wording](decisions/ma-void-archive-wording.md) | decided | adr-annotation | owner (Kelvin) | unknown | Codex | GPT-6 | 2026-12-19T18:04:17+08:00 | — |
| [ma-scope-expansion-scheduler-db-kelly](decisions/ma-scope-expansion-scheduler-db-kelly.md) | decided | no-expansion | owner (Kelvin) | unknown | Codex | GPT-6 | 2026-12-19T18:04:17+08:00 | — |
| [wordgame-evidence-email-retention](decisions/wordgame-evidence-email-retention.md) | decided | retain-unchanged | owner (Kelvin) | unknown | Codex | GPT-6 | 2026-12-19T18:04:17+08:00 | — |
| [dashboard-alignment-repair-or-pause-sync](decisions/dashboard-alignment-repair-or-pause-sync.md) | decided | block-sync-repair-alignment | owner (Kelvin) | unknown | Claude | Claude Opus 5.6 | 2026-12-22T20:38:55+08:00 | — |

## 進度（不同口徑不可合計）

以下為來源所報數字，不代表獨立逐筆核帳通過。參見 [核帳工具](tools/progress.py) 與 [原始清單](data/progress-evidence.json)。

| 指標 | 數值 | 定義 | 來源 | 截至 | 信心 |
|---|---|---|---|---|---|
| Seven-repo task list | 58/88 (65.9%) | 88 staged tasks from 2026-12-16 re-analysis; F8+H6 landed, W9-W12 owner-skipped; inclusion of skips in numerator unverified | handoff reports + GitHub merges | 2026-12-17 | reported |
| Formal acceptance gates | 15/28 (53.6%) | 正式驗收關卡 (per Codex note 2026-12-17); denominator definition not in repo yet | 2026-12-17 seven-repo handoff, SHA-256 88d29f25b4f5e3b4d1475a0e0511b24765c71919554b51c5057a3bef3f8075bd (member evidence incomplete) | 2026-12-17 | unverified |
| MSA success plan | 83% | approx overall (research &#126;99%, production &#126;62%) | 2026-12-15 handoff | 2026-12-15 | reported |
| MSA P2 selection replay | 0% | actual replay execution; blocked on Mac DB copy | P2 batch1 report | 2026-12-16 | confirmed |

## 儲存庫快照

- MathStatisticalAnalysis：5 筆開啟中 PR（#889, #888, #887, #886, #885）
- Healthy：2 筆開啟中 PR（#92, #91）
- Stock-Prediction-System：1 筆開啟中 PR（#123）
- MoneyMarketStrategies：0 筆開啟中 PR（—）
- InnovativeNovels：0 筆開啟中 PR（—）
- wordgame：0 筆開啟中 PR（—）
- FamilyPlatform：0 筆開啟中 PR（—）
- MatchAnalysis：0 筆開啟中 PR（—）

## 核對說明

核對 data/migration-v2.2.json：歷史對應不授權、不自動復辦。僅 decisions&#91;&#93; 是工作清單；外部顯示須比對同一 commit 與計數，不可由本檔推定同步或刷新取樣時間。

合併規則（快照）：A: behind=0 and all checks green on latest main, serial merges

## 維護

- 只由協調者編輯 [dashboard.json](data/dashboard.json) 的 `decisions[]` 和快照來源欄位。裁定者與登錄者分開記錄，模型無法確認時填 `unknown`。
- `claimed_by` 僅是快照；[實驗租約](docs/local-coordination.md) 不代表執行授權。
- `python3 tools/generate.py` 重建本頁、裁定簡報、個案、視圖及衍生欄位。`--check` 只比對本機產物，不會更新時間或查詢遠端狀態。
- [讀取契約](docs/reader-compatibility.md) · [轉接檔](views/legacy.json) · [Schema](schema/dashboard.schema.json) · [CI 範本](docs/workflow-template-consistency.yml.txt)
