# v2.2｜先對帳，不接續舊授權

[來源](https://github.com/kelvinhuang0327/agent-dashboard-data/blob/efd752e3bfbfb4aa00998028ebc07147f2a45de2/data/dashboard.json)同時存在兩套清單。舊投影的 12 筆待辦與 7 筆裁定，**不是**同檔 22 筆 decisions 的另一種統計。以 [v2.1 基準](https://github.com/kelvinhuang0327/agent-dashboard-data/blob/b87b26f8c450a7b695c9fa5e34e540a6ac357420/data/dashboard.json) 的 decisions 為起點；不對兩套數字做加減推定，也不把舊 key 當新 ID。

[逐筆對照](../data/migration-v2.2.json)含來源 commit、Git blob、JSON Pointer、原始 key、分類、關聯 ID 與原因。它是不可派工的歷史索引，不是第二份工作清單。19/19 指對帳覆蓋率，不是 19 件已解決。

| 分類 | 筆數 | 處理 |
|---|---:|---|
| mapped | 4 | 對應排名與 v2、MMS 路徑、雙層保管、閘門 A 的議題，不繼承核准、時間或執行結果。 |
| superseded | 1 | Mac 排程已拆項。沿 superseded_by 追到有效子項，原卡不可執行。 |
| unresolved | 14 | 10 筆無等價卡；4 筆舊裁定與新卡範圍不明，先阻擋。 |

## 下一步由誰處理

- 缺等價卡：FamilyPlatform F1/F5、Healthy H4/H10/H12/H13、InnovativeNovels A4/C4、MatchAnalysis D4/F4。協調者先找原始裁示與有效範圍，無證據就保持未解；不復辦、不猜測裁定者。
- 範圍待核對：SPS #123、MSA 終測、大樂透推送、wordgame 描述與授權。協調者先核對原文、版本與是否撤回；不因重審到期自動升級，不把推送推定為合併，不把合成測試擴及真資料。只有確認仍有新決策時才列為 Owner 待辦。
- [MSA #769](https://github.com/kelvinhuang0327/MathStatisticalAnalysis/pull/769) 已合併；問題失效，並非有人選了「關閉」。舊 Mac 批次的 split-into-4 也是遷移標記，不是核准。舊值仍可於基準版本查考。

## 操作界線

Mac 預檢、正式串接、排名重算、v2 暫存庫寫入逐項核准；已有串接紀錄時先核對避免重跑。P2 依序為本機盤點、限定複本或檢視、回放；傳輸對象及目的地必須另有明確範圍，未確認不得外傳。FamilyPlatform 與 Healthy 各用隔離合成資料，保管政策不等於還原演練。

本次拆項由 SK（gpt-6.3-astra）登錄，不是 Owner 裁定。舊登錄者與模型依原文保留；無法核對模型時標 unknown，尚無裁定者的模型為 null。空目標不是萬用範圍，needs_review 不是執行許可。快照時間沿用基準，沒有以編輯時間代替查證時間。所有核准欄均從未授權開始；公開引用不代替私有原始證據。

## 驗證方式

執行 `python3 -B -m unittest discover -s tests -p test_migration.py`。離線測試以來源 key、狀態及位置的固定摘要檢查遺漏、重複、誤對應；追溯原文時需同時核對來源 Git blob。歷史索引不隨後續工作狀態變更而改寫。
