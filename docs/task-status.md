# 五來源任務回報

從 [歷史紀錄](../views/task-status.md) 看最後一次觀測。把 [唯讀看板](../views/task-status.html) 下載後用瀏覽器開啟，可搜尋任務、來源或事件識別，展開一列核對交接、驗收與未執行項目。頁面內嵌同一版 [任務資料](../data/task-status.json)，不需伺服器，不會查詢帳號或讀取對話。新回報匯入後要開啟新檔。

本檔獨立於 `dashboard.json` 的 `decisions[]` 和兩份進度清冊。任務數只來自已匯入的 `task_id`。沒有認領、派工、核准、重跑、合併或資料庫操作。PR、推送、審核與 CI 只能作為各自的觀測，均無法自動完成驗收。

## 怎麼看

| 顯示 | 依據 |
|---|---|
| 進行中 | 來源明確回報已開始或仍在執行，且在有效時間內。指派、認領與未執行不能當開工。 |
| 阻塞 | 必須附原因和解除條件。 |
| 已回報待驗 | 已交付或自測完成。Worker 的 PASS 到此為止。 |
| 已驗收 | 對應版本及範圍有獨立 PASS。公開檢視核對公開證據，本機檢視另可核對私人報告。未執行項目仍保留。 |
| 最後已知 | 來源離線、觀測過期、時間異常或狀態未知。展開可查當時狀態與原時間。 |
| 尚無回報 | 沒有可追溯的事件。Dot、Muse 只預留來源。 |

每個來源有自己的 `ttl_seconds`，初始沿用儀表板的一小時。截止取觀測時刻加來源時效與事件 `stale_at` 中較早者，到點即過期。來源離線時由協調者把 `sources.<來源>.offline` 設為 true 後執行 `python3 -B -m tools.task_status --build`。false 僅表示未標記離線。重新整理、重匯和重建都不改觀測時間。來源卡顯示最近一次觀測，無法證明平台在線。時間依閱讀裝置時鐘判斷，明細保留原時區。

## 匯入已檢查的摘要

在 repo 根目錄使用 Python 3.9+。把中間檔留在 repo 外。只讀取已允許匯出的單份回報。不要將聊天、完整 log、系統路徑、私人網址、帳號、憑證或未審查的轉接輸出送入公開檔案。先人工核對可公開範圍與 GitHub 證據可見性。離線驗證只能辨識常見風險。

1. 在原回報端取出穩定的任務識別、嘗試次數、版本與原始觀測時間。交接沿用同一 `task_id`，重試遞增 `attempt`。每次觀測使用可追溯且不含個資的 `source_ref`。私有證據留在原處。精確模型只有核實後才能連同 `model_ref` 填入，其他情況填 null。回報者、平台與驗收者分開填。
2. 轉出單筆事件、事件陣列或 Claude 批次檔。協調者也可手動按 [事件格式](../schema/task-event.schema.json) 整理。所有日期時間均含時區。沒有可核實的觀測時間時，保留前次紀錄或留空來源。只有量化比較才附 `metrics`，須有前後值、單位、範圍和固定 SHA，比率附分母。
3. 檢查公開文字後，執行下列指令。匯入僅更新本機任務 JSON 與兩份檢視。以同一提交保存，發布另行審查。

```sh
python3 -B -m tools.task_status --import-reviewed "$EVENTS"
python3 -B -m tools.task_status --check
```

`--import-reviewed` 可接多個檔案。驗證整批後才寫入。事件依 attempt 優先，其次按觀測時間排序。相同 event_id 重送保留最早匯入時間，實質內容衝突、跨 repo 重用 task_id 或同一次嘗試出現相同時刻的矛盾回報都拒收。每個 task_id 的陣列第一筆供列表顯示。驗收只屬於該筆事件。

### 各來源入口

- Codex 讀標準輸入的一份文字回報。只解析 STATUS，不複製 CHANGED 或 VERIFIED。含 NOT RUN 時另給公開摘要，逐項重複 `--not-run`。阻塞須加 `--blocker` 和 `--next-step`。下例的環境變數均來自原回報與已核對的摘要。
- [Claude](../adapters/claude_adapter.md) 的當次交付為 0.1 匯出格式。匯入器保留事件識別、報告雜湊和完整版本，僅投影允許的證據連結。可用 `adapters/claude_pilot/events.json` 重驗交付。該批中的單元測試結果屬於回報當時。
- [Gemini](../adapters/gemini.py) 採手動匯入。使用含明確 task_id、repo、attempt、observed_at、source_ref 的 JSON，經 `python3 -B -m adapters.gemini --input "$REPORT" --format json` 轉出。試點由協調者手動登錄本機交付與合成測試結果，未連線到平台。
- 各轉接輸出都須通過共用匯入。早期格式中的 pending_acceptance 轉成 REPORTED，未驗收欄轉 null。不能提供獨立驗收、缺實際阻塞原因、缺解鎖條件或含未允許證據的輸出，應回到來源補正。缺件不得自行推算。

### `/fable-method` 任務回報欄位

每一個逐項任務以 `repo + task_id` 唯一識別。交接沿用同一代號；有明確新嘗試時遞增 `attempt`，並記錄 `revision`、任務範圍、來源固定點及帶時區的 `observed_at`。來源平台、實際執行者 `executor`、回報者 `actor`、協調者及驗收者各自填寫，不可相互代用。未由同一任務版本的可信證據核實模型時，`model`、`model_ref` 保持 null。`completed_at` 只能表示來源所記錄的完成時刻，不能代替觀測時間或刷新回報時效。

交付及自測通過只轉成 `REPORTED`。`ACCEPTED` 必須有同一任務、attempt、revision 及範圍相符的獨立驗收記錄。沒有逐項任務代號的專案摘要只列摘要，不能新建任務。沒有來源、狀態或時間證據的欄位填未知，不能由檔案修改時間、PR、CI 或總數推算。阻塞必須同時提供原因和下一個解除條件。

```sh
python3 -B -m adapters.codex --task-id "$TASK" --repo "$REPO" --attempt "$ATTEMPT" \
  --source-ref "$REF" --observed-at "$OBSERVED" --summary "$SUMMARY" \
  --not-run "$OMISSION" < "$REPORT" > "$EVENTS"
```

### 驗收與待裁定事項

驗收針對一筆已交付的工作版本，無法代表某個待裁定事項的審核意見。現有裁定資料顯示選項、單一建議和結果，沒有三方各自回覆的紀錄。不同代理審核同一選項、Owner 作成裁定及獨立驗收交付物，三者分開處理。

Claude 0.1 的來源說明保留原始交付時的限制。現在匯入端可識別完整版本的
`github:owner/repo@<40 位 SHA>`、以 `task_id#attempt` 和空格起頭的具體 SCOPE，以及獨立驗收記錄。
轉換後 `actor` 為 worker，`verification.verifier` 為驗收者。驗收者的模型不會填到 worker。
一般 Claude 回報若經來源核實模型，`model_ref` 指向來源報告雜湊。前後數值可用十進位數字文字，單位另填，固定點須為完整版本。缺少版本、範圍、證據或登錄就不能通過驗收。

#### 公開檢視

由協調者先讀取獨立驗收者的公開報告，核對身分、結果、任務、嘗試、工作版本與範圍。在 [驗收清單](../data/task-verifications.json) 增加該筆 `verification` 的全部欄位及同層的 `repo`，再匯入對應的新事件。驗收清單不由轉接器或匯入指令寫入。證據是允許公開的 GitHub `blob/<完整提交 SHA>/檔名` 固定連結。報告 SHA 與工作版本可不同。任務事件和驗收記錄中的 task_id、attempt、revision、scope 必須相符。FAIL 仍顯示未通過，編為 REPORTED 或有具體原因的 BLOCKED。無公開證據就維持待驗。清單核對不驗簽、不核實真人身分，也不給予執行權限。

#### 本機驗收檢視

協調者獨立確認報告作者、版本和範圍後，將私人驗收 JSON 放在 checkout 外。每份報告包含
`subject_event_id`、`task_id`、`attempt`、`repo`、`worker`、`revision`、`scope`、
`verifier`、`result`（PASS 或 FAIL）、`observed_at`、`published_at`、可顯示的
`summary`、`not_run`、選填的 `next_step` 及私人 `report` 正文。用檔案原始位元組的
SHA-256 命名為 `<64 位小寫雜湊>.json`，另以同目錄的 JSON 陣列逐筆登錄 `sha256:<雜湊>`。
登錄檔由協調者保管。雜湊檢查可發現檔案變更，無法取代人員身分核對。

```sh
python3 -B -m tools.local_reviews "$PRIVATE_REGISTER" > "$LOCAL_HTML"
```

兩個路徑都留在 repo 外。只讀取已登錄、雜湊吻合的檔案，核對工作版本、嘗試及原始回報者。
原事件與驗收各留一筆。私人正文、測試 log 與路徑不投影，檢視只保留安全摘要及摘要所對應的雜湊。
公開匯入不接受本機雜湊作為公開證據。輸出不會更動共用 JSON、公開驗收清單或 GitHub。

### 後續任務回報的共同欄位

Codex、Claude、Gemini 的轉接器會把同一組欄位整理成共用事件，來源平台由實際轉接入口填入。每筆回報都要提供穩定 task_id、attempt、revision、含時區的原始 observed_at，以及不含私人對話或路徑的 source_ref。actor（回報者）與 executor（實際執行者）分開填，來源未明示時留空。model 只在精確型號與同一任務、attempt、revision、觀測時間相符的可追溯證據核實後填入；其他情況為 null。

這些轉接器不讀私有對話、不背景輪詢，也不以檔案修改時間或 completed_at 代替 observed_at。自我回報的完成或測試通過只會列為已回報待驗；只有獨立驗收證據對應到同一工作版本時，才可顯示已驗收。Codex 命令列可選擇提供 actor 與 executor；未知時省略參數。Gemini 手動 JSON 可提供同名欄位；model_verified 單一布林值不足以核實模型。

## 離線驗證

```sh
python3 -B -m tools.task_status --check
python3 -B -m unittest discover -s tests -p 'test_*.py'
node --test tests/task-board.test.cjs
python3 -B -m tools.task_pilot > "$DEMO_HTML"
```

最後一個指令只將合成試點印到標準輸出。把 DEMO_HTML 設為 repo 外的新檔案。試點使用固定時間，含進行中、阻塞、已驗收各一，保留已交付待驗的歷史事件。合成資料不得匯入公開快照。`--check` 退出 0 表示內容一致，1 表示產物有差異，2 表示輸入或讀取錯誤。檢查不會延長時效。
