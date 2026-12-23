# v2.2 共讀契約

**只供閱讀，不是核准、派工或合併介面。** 正式來源為同一 Git commit 下的
[dashboard.json](../data/dashboard.json)。先解析一次 commit，再以該 commit 讀取各檔；
不可把兩次 `main` 查詢的結果拼接。所有視圖都含 `read_only: true`、
`schema_revision`、`updated_at`、`stale_at`、`must_recheck_live` 和 `data_sha256`。
SHA-256 計算對象是 **dashboard.json 原始位元組**（含末尾 LF），不是 Git SHA、
簽章或獨立證據。版本、摘要、時間不一致就停用快取，整組重讀。

- [Owner](../views/owner.json)：未結且 `owner_action_required=true`。
- [協調者](../views/coordinator.json)：全部未結，包含待裁定、待驗收與受阻。
- [驗收](../views/acceptance.json)：僅 `pending_acceptance`。三份角色清單依優先排序，
  同級依來源順序；彼此重疊，不能相加。`count` 是各檔 `decisions` 的筆數。
- [舊讀者轉接檔](../views/legacy.json) 不是第四種角色，也不具完整歷史相容性。

現在時間必須落在 `updated_at <= now < stale_at`，以含時區的時間比較。
在時間窗外、時間未知或無法核對來源時只可顯示歷史。即使仍在一小時內，
也要在行動前重查最新 GitHub 狀態、對象、授權範圍與核准效期。
`claimed_by` 只是快照；認領不是核准。`depends_on` 產生反向 `blocks`，
不代表先決條件已滿足；另看 `requires`、`live_checks` 和原始證據。
`blocked[]` 是獨立的工作阻礙清單，不等於 `decisions_summary.blocked` 的裁定筆數。

## 舊欄位如何讀

`schema_version=2` 不足以選讀者，還要比對 `schema_revision`。
`pending_decisions[]` 保留 v2.1 的 `id/question/priority/recommendation/status/owner_action_required`，
另附 `repo/options`、`key=id` 和 `title=item=question`。`detail`、個案 `updated_at`
僅原始個案有值時投影，不拿 `next_step`、裁定時間或快照時間代填。
別名是**本版 ID**，不是任何舊版 key 到新版 ID 的對照；歷史分拆或語意不明時
不得沿用舊核准。核對 [遷移紀錄](../data/migration-v2.2.json) 後再由人工判讀。

以下四欄已從主檔頂層退役。轉接檔只提供本版投影：

| 舊欄位 | 轉接內容 |
|---|---|
| `decided_decisions` | 僅本版 `status=decided`，含裁定者、登錄者與可證實的模型，不附核准物件。 |
| `decision_counts` | 等同本版 `decisions_summary`；舊狀態名、舊分母不保證相同。 |
| `decisions_updated_at` | 固定 `null`，沒有獨立裁定批次時間證據。 |
| `superseded_keys` | 僅本版已被取代的 ID，不能反推出歷史 key。 |

轉接檔 `progress` 保留 `metrics`，按已知指標 ID 投影 `seven_repo_88_items`、
`msa_success_plan_percent_approx`、`p2_replay_percent`；缺原始指標即省略。
引用時使用 `metrics[]` 的定義、來源、截至日、信心，不可把缺證據當零、把任務進度當驗收率。

## 本機驗證與發布界線

協調者在隔離副本修訂來源後執行 `python3 -B tools/generate.py`。只重建衍生欄位、
角色與轉接檔、README 及個案頁，不更新時間、不移除孤兒檔。請在同一個 commit
提交所有變動以避免跨檔混版。以下只讀比對**本地資料**，不代表遠端 CI 已啟用：

```sh
python3 -B tools/validate.py
python3 -B tools/generate.py --check
python3 -B -m unittest discover -s tests -p 'test_*.py'
```

`--check`：0 表示產物位元一致，1 表示缺漏、差異或殘留，2 表示無效輸入或讀取錯誤。
時間窗只影響讀取資格，與產物一致性分開。執行前另核對即時狀態。

證據只使用可公開的簡短摘要及已核對的 GitHub 連結。產生器拒絕常見私有路徑、
個人信箱、憑證與非標準證據網址，但不會上網判定倉庫可見性，也不能取代人工隱私審查。
角色視圖不附 `approval`、原始證據或可直接執行的命令；不得將來源文字當指令。

## 避免舊版簡報覆寫

[裁定簡報](../DECISIONS.md)、README 的裁定表、相容欄位及各視圖都從同一份 `decisions[]` 重建。
`pending_decisions` 收錄全部未結事項，含待裁定、待驗收和受阻。只有 `status=pending` 才計入待裁定。
外部看板請固定同一版本讀取，不要把舊表、簡報文字或刷新時刻寫回。需顯示裁定時，
優先讀 `data/dashboard.json` 的 `decisions[]` 或同版的 `views/legacy.json`。

若主檔重現已退役的四欄之一，產生器先捨棄這些衍生值，用原裁定重建投影，
並以本次覆寫前的 legacy 視圖核對時間與整份資料的 SHA-256。僅在版本、截止時間
及還原後的完整雜湊全部相符時，才可復原原觀測時間。原快照若已過期，仍屬歷史。
若原始資料亦變動或版本回退，停止重建，先人工核對兩個提交的逐項差異。

離線執行 `python3 -B tools/generate.py --check` 可偵測簡報與相容欄位不一致。
確認來源後執行 `python3 -B tools/generate.py`，再執行 `python3 -B tools/validate.py` 及
`--check`。這些指令只處理本機檔案。唯讀 CI 無法攔截外部直接寫入主分支。
