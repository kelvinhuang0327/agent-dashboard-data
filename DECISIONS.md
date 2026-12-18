# 待裁定簡報（12/18 18:43 台北）
未裁定 14 項｜已裁定 12 項｜快照資料時間 12/18 18:41
共讀 repo：https://github.com/kelvinhuang0327/agent-dashboard-data
機器讀 JSON：https://raw.githubusercontent.com/kelvinhuang0327/agent-dashboard-data/main/data/dashboard.json

## 未裁定（需要 Kelvin 裁定，依優先序）
1. [dashboard-alignment-repair-or-pause-sync] 儀表板與共讀 repo 對齊修復或先暫停同步
   建議：建議先擋同步止血（方案 A 步驟 0），再裁定兩套待裁定清單對帳方式後完成模型對齊。
   選項：先擋同步，再修復對齊 v2.2 / 只暫停同步，不修模型 / 維持現行同步
   背景：12-18 對齊修復計畫：儀表板舊模型（未裁定 12／已裁定 7）與 repo v2.2（decisions[] 34 筆：待裁定 15／已裁定 9／待驗收 1／blocked 4／superseded 5）口徑不一致，舊同步已寫入 repo 造成欄位矛盾；修復或暫停同步待 Kelvin 裁定，對齊前計數以 repo decisions_summary 為準。
2. [msa-ranking-recalc-and-biglotto-v2-write] MSA 正式排名重算與大樂透 v2 暫存庫按 y 寫入（MathStatisticalAnalysis）
   建議：建議先跑 Mac 唯讀摘要確認 chain，再依序排名重算、v2 預檢後按 y；避免未確認就寫正式庫。
   選項：先唯讀確認 chain，再排名與 v2 預檢 / 直接授權排名重算與 v2 按 y / 暫緩，維持現況
   背景：85 組 cohort chain 推斷已於 Mac 執行（待唯讀摘要確認）；正式排名重算與大樂透 v2（76 組）暫存庫按 y 寫入仍待 Kelvin 確認。Mac 批次驗收清單已備，含預檢與按 y 停點。
3. [wordgame-evidence-email-retention] wordgame evidence email 形字串維持原樣結案確認（wordgame）
   建議：建議維持原樣結案：地址本已公開，保留可保證據完整性與 seal 有效。
   選項：維持原樣，結案 / 遮罩 + reseal 單一 PR 處理 / 暫緩
   背景：12-18 唯讀複查：evidence 內真 email 形同一地址 5 處，為原遊戲開發方公開寫在 client 錯誤訊息的客服信箱，屬 REA 證據原文；刪改會使 seal 失效需 reseal。建議維持原樣、可結案為已確認無需處理，待 Kelvin 確認後從待裁定移除。
4. [fp-canonical-surface] FP 三 surface 何者 canonical（F1）（FamilyPlatform）
   建議：建議儘早裁定 canonical surface，遷移與權威化才有單一目標。
   選項：裁定單一 canonical surface / 維持三 surface 並存 / 暫緩，先做遷移演練
   背景：Inventory/Shopping 三 surface 並存，裁定後寫回 runbook；F2 遷移在裁定前只做設計與 synthetic 演練。
5. [fp-non-loopback-tls] FP 非 loopback 暴露 / TLS 決策（F5）（FamilyPlatform）
   建議：建議維持 loopback：家庭資料無對外暴露需求時，攻擊面最小。
   選項：維持 loopback only / 開放區網 + TLS / 開放對外 + TLS/auth
   背景：目前僅綁 127.0.0.1、無 production 部署；未裁定維持 loopback。
6. [healthy-real-corpus-policy] Healthy 真實報告 corpus 引入政策（H4）（Healthy）
   建議：建議維持 synthetic-only，直到去識別與保管政策定版再引入真實 corpus。
   選項：維持 synthetic-only / 引入去識別真實 corpus / 先定政策文件再裁定
   背景：OCR corpus 目前 synthetic；未裁定維持 synthetic-only。真實報告引入涉及健康資料去識別與保管政策。
7. [healthy-license] Healthy LICENSE 選型 + CONTRIBUTING/CHANGELOG（H10）（Healthy）
   建議：建議先保留所有權利並補 CHANGELOG，授權放寬隨時可做、不可撤回。
   選項：保留所有權利 + 補文件 / MIT + 補文件 / Apache-2.0 + 補文件
   背景：README 自述尚無 LICENSE/CONTRIBUTING/CHANGELOG；裁定後 LICENSE 落地並同步 README。
8. [healthy-node-pin-relax] Healthy Node 精確鎖定放寬評估（H12）（Healthy）
   建議：建議維持精確鎖定：本機營運求可重現，放寬收益低。
   選項：維持精確鎖 24.18.0 / 放寬為 24.x 範圍 + CI matrix / 暫緩評估
   背景：Node 精確鎖 24.18.0；放寬需裁定記錄或 CI matrix 驗證。
9. [healthy-production-tls-positioning] Healthy Production / TLS 定位（H13）（Healthy）
   建議：建議定位為本機-only 並寫明威脅模型，避免健康資料對外暴露。
   選項：本機-only 定位 / 區網 + TLS 定位 / 對外 production 定位
   背景：目前本機執行、僅綁 127.0.0.1；裁定後威脅模型寫回 README。
10. [mms-ai-local-path] MMS `.ai` 本機路徑裁定（M8）（MoneyMarketStrategies）
   建議：建議裁定後立即開 PR 收尾，避免路徑守門長期懸置。
   選項：裁定保留並守門 / 裁定移除/遷移路徑 / 暫緩
   背景：`.ai` 本機路徑守門收尾，裁定後開 PR 落地。
11. [in-journeys-in-ci] IN Journeys 納入 CI 與否（A4）（InnovativeNovels）
   建議：建議先實測時長增量再裁定，避免 CI 變慢又引入 flake。
   選項：實測後納入 CI / 不納入，維持現行 e2e / 僅 nightly 納入
   背景：裁定前需時長增量實測；e2e 目前約 2 分 09 秒，workers:2 穩定性仍在觀察（12-18 已驗證 3/5）。
12. [in-native-signing-release] IN iOS/Android 簽章發行驗收（C4）（InnovativeNovels）
   建議：建議排入 Mac 批次一次做遷移清單與簽章驗收，不放行 dependabot 自動升級。
   選項：排 Mac 批次做 Capacitor 9 + 簽章 / 維持 Capacitor 8，暫不發行 / 只做 Android 或只做 iOS
   背景：卡 Mac + 待裁定：需 Mac release build；Capacitor 9 已 GA 但遷移需 Node ≥24、Xcode 27 與原生建置。
13. [ma-void-archive-wording] MA VOID 封存/重開條件文件化措辭（D4）（MatchAnalysis）
   建議：建議核准措辭後文件化封存條件，避免日後重開爭議。
   選項：核准措辭，寫入 ADR 附註 / 修改措辭後再寫入 / 暫不文件化
   背景：VOID 結算未啟用且已裁定不再新增 VOID contract phases；本項僅 ADR 附註措辭、零程式變更。
14. [ma-scope-expansion-scheduler-db-kelly] MA Scheduler/DB/Kelly 等範圍擴張（F4）（MatchAnalysis）
   建議：建議維持不擴張：先守住結算契約與報告可重現，執行面風險最高。
   選項：維持不擴張（預設否） / 核准部分擴張並定範圍 / 全面核准擴張
   背景：預設否：無裁定不啟動執行面擴張，維持 paper 決策品質方向。

## 已裁定（最近優先，依裁定執行、不要重問）
- [backup-key-custody-fp-healthy] FP + Healthy 備份金鑰保管策略（解鎖 F8/H6） → A：雙層 Keychain + passphrase（12/17 12:36）
- [merge-gate-a-or-b] 合併閘門 A（update-branch 全綠）或 B（merge queue） → A：update-branch 全綠才合併（12/17 12:36）
- [sps-123-recreate-wait-or-manual-upgrade] SPS #123 等 recreate 或改關閉人工升級 → 暫不處理，僅監看（12/17 12:36）
- [mac-batch-acceptance] Mac 批次驗收排程 → 排入 Mac 批次（12/17 12:32）
- [msa-lotto-replay-push] 大樂透配對回放工具推送 → 推送（12/17 12:26）
- [wordgame-description-and-license] wordgame About 描述與 LICENSE → 描述 A 版 + 保留所有權利（12/17 12:25）
- [msa-final-test-release] MSA 終測實跑放行 → 放行實跑（12/17 12:25）
- [wordgame-w9-w12-skip] wordgame 任務 7（W9–W12）略過 → 略過，不要再問放行（12/16 08:00）
- [msa-evolution-engine-exclusion] MSA evolution_engine 正式排除不回放（ADR-0006） → evolution_engine 一組正式排除不回放（12/15 08:00）
- [msa-holdout-freeze-539-powerlotto] 539／威力彩保留期維持凍結不更新 → 539／威力彩保留期維持凍結不更新（12/15 08:00）
- [sps-effect-override-skip] SPS effect override 略過、等 Prisma 放寬 → 略過 effect override，先處理其他部分，維持等 Prisma 放寬（12/15 08:00）
- [wordgame-public-repo] wordgame 維持 Public repo → 確認維持 Public（12/10 08:00）

## Agent 使用規則
- key 是穩定識別碼；同一事項不要另建新 key。
- 未裁定事項不要自行假設結果；已裁定事項依 choice 執行。
- 本簡報與共讀 repo 的 dashboard.json 由儀表板自動同步；時間較新者為準。
- 已被取代的舊紀錄（不要執行、不要重建）：sps-123-disposition、wordgame-description-license、backup-key-custody、merge-gate