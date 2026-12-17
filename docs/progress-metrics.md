# 進度核帳：兩個分母，兩份底冊

`data/dashboard.json` 是對外進度快照；`data/progress-evidence.json` 保留相同日期的原始報告數字、來源與可核對的明細。後者不是第二份裁定，核帳程式只讀取、不回寫，不會自動核准或更新任何決策。

| 2026-12-17 報告 | 可驗證的部分 | 仍缺 |
|---|---|---|
| 階段任務 `seven-repo-88`：58/88（65.9%） | 可對回固定版本的儀表板，含 [wordgame 本批略過裁定](../decisions/wordgame-task7-skip.md) | 原始任務清單、逐項完成證據、88 是否已排除 W9–W12。不能直接改成 58/84。 |
| 正式驗收 `formal-acceptance-gates`：15/28（53.6%） | 原交接報告的 FamilyPlatform 3/4 加另六案各 2/4，可重算合計 | 逐關 ID、驗收條件、狀態與證據。報告的檔名、行號與 SHA-256 見底冊，原件未隨 repo 發布。 |

兩者不是同一批工作，不能加總、互除、互相替代，也不代表模型命中率。MSA 概估與 P2 執行比例沒有完整分母，不參加本次核帳。

## 查詢與驗收

從專案根目錄執行，僅需 Python 3.9+ 標準程式庫：

```sh
python3 -B tools/progress.py
python3 -B tools/progress.py --json
python3 -B tools/progress.py --require-complete
python3 -B -m unittest discover -s tests -p test_progress.py
```

- 一般模式退出 0：結構與現有數字一致；**不表示已取得底冊**。輸出逐筆區別 `incomplete` 與 `reconciled`。目前兩筆都是 `incomplete`。
- 退出 1：證據格式不符、重複 ID、數字漂移、跨範圍或逐案矛盾等。退出 2：嚴格模式下仍缺底冊或狀態未知（命令參數錯誤也會退出 2）。
- `--dashboard PATH --evidence PATH` 可離線核對另一對檔案。`--json` 分開輸出回報數、分案合計、逐項已知數與缺口。沒有底冊時 `listed=0` 只表示沒有逐筆資料，`known_counts` 和 `by_state` 為 null，非「零完成」。
- `reconciled` 只表示明細與報告數字一致。程式不連線、不下載或執行證據，也不能驗證來源真偽及授權有效性。

## 補入真實成員

1. 先取得各自原始清單與固定版本的證據，勿由報告總數反推成員。保留 `reported` 當對照組；新快照應一併更新來源、`as_of`（YYYY-MM-DD）、定義、分案合計、缺口及 dashboard 快照。
2. 將該筆 `inventory: null` 換成物件，含 `metric_id`（對應上層 ID）、`as_of`（同一日期）、`source`（原始清單位置或固定修訂）、`complete`（是否為全量清單，布林值）與 `members`（陣列）。部分清單標 false，保留 `gap`。只有來源本身證實已齊備時才可標 true。
3. 每筆成員需有範圍內唯一、穩定的 `id`、`repo`、`state`、`evidence`（可追溯的證據引用；未知須指向缺件紀錄）。驗收關卡的證據需能定位驗收條件與結果；專案代號取自 `rollup`，MatchAnalysis 與 Betting-pool 只算一案。
4. 一般模式先除錯，嚴格模式驗是否可逐筆對帳。逐案狀態若對調，即使總和不變也會攔截。完整合成範例只在 [測試](../tests/test_progress.py) 中。

| 成員 state | 分子 | 分母 | 補充要求 |
|---|---:|---:|---|
| done | 1 | 1 | 正式關卡要有正式通過證據 |
| pending / failed / blocked | 0 | 1 | 待處理、失敗、受阻仍是工作量 |
| skipped | 0 | 0 | 引用適用於這一批的略過裁定 |
| superseded | 0 | 0 | `replaced_by` 指向本底冊同案的有效成員；若多次取代，指向最終有效項 |
| unknown | 不推定 | 不推定 | 已知數不含此列；只要有一項未知就不能核帳完成 |

比例按已報分子、分母四捨五入至小數一位。待補清單不產出另算的百分比。部分清單的已知完成與已知未完成數都不能超過報告對應數；無法還原來源時保留缺口，不把缺失算為略過。
