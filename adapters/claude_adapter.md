# Claude 轉接端（唯讀）

把 Claude 任務**已經交出的回報**轉成共用任務事件。只顯示狀態，不派工、不認領、不核准、不重跑、不合併。事件欄位依 2026-12-17 交接報告；正式 schema 由 Codex 定（`schema/task-event.schema.json`），在那之前這是草案契約。

## 來源：只讀允許的匯出

- 輸入是一份報告檔：Claude 任務最後的 `/fable-method` v2 回報（STATUS / CHANGED / VERIFIED / NOT RUN，可另有 SOURCE + PIN、NEXT、BLOCKER、PENDING、SUMMARY、METRIC），由 Owner 或協調者複製進來，加上一段標頭。
- 不讀 Claude 對話、本機 transcript、完整 log，也不呼叫任何 API；不需要帳號、token 或常駐服務。
- 找不到回報就沒有事件，看板應顯示「尚無回報」。不從 PR、CI 或指派紀錄推測狀態。

```text
---
format: claude-task-report/v1
kind: status              # 或 verification
task_id: dash5-claude-adapter   # 跨 agent 交接不變；大小寫照原樣保留
attempt: 1
repo: owner/name
actor: claude-code        # 可留空
model: null               # 只有同時寫 model_verified_by 才保留，否則一律 null
observed_at: 2026-12-17T14:30:00+08:00   # 實際看見狀態的時刻，須含時區
source_ref: github:owner/name@<sha>      # 或 github:owner/name#<PR>；其他寫法改成報告雜湊
synthetic: false
---
STATUS: PASS
CHANGED: ...
VERIFIED: ...
NOT RUN: ...
NEXT: ...
```

## 狀態對照

| 回報 STATUS | state | 說明 |
|---|---|---|
| IN_PROGRESS / RUNNING / STARTED | in_progress | 有開工回報才算；ASSIGNED / CLAIMED / QUEUED 一律 unknown |
| BLOCKED / NOT RUN / PENDING | blocked | 須有 BLOCKER、PENDING 或 NOT RUN 原因，否則拒收 |
| PASS / DONE / PARTIAL | reported | 已回報待驗；Worker 自報、PR、CI 都不會升成 accepted |
| FAIL / FAILED | reported | 公開契約沒有 FAILED；`adapter.reported_status` 保留 FAIL |
| DUPLICATE_RUN / WRONG_CONVERSATION | unknown | 本對話沒有執行該任務 |
| 其他 | 拒收 | 不猜 |

**accepted** 只來自 `kind: verification` 的另一份報告：`RESULT: PASS`；`SCOPE:` 以 `<task_id>#<attempt>` 開頭，與標頭相符（舊 attempt 的驗收不能挪用）；驗收者不是 worker、CI 或 bot；`EVIDENCE:` 至少一項公開連結或 `github:` 參照。`RESULT: FAIL` 轉成 reported。

公開匯入（`tools/task_status.py`）另有規定：ACCEPTED 只接受協調者驗收清單 `data/task-verifications.json` 已登錄的那筆驗收。本轉接器的 verification 輸出結構跟 v1 契約不同，匯入時一律拒收，不會變成已驗收（見 `test_public_import_never_accepts_adapter_verification`）。

## 時效

`stale_at = observed_at + TTL`：in_progress 4 小時、blocked 24 小時、reported 72 小時，accepted 不過期。公開看板另取來源 `ttl_seconds`（目前 1 小時），以兩者中較早的為準。時效只從 observed_at 算，重匯入或刷新頁面都不會延長。`display_state(event, now)` 過期後回傳 `last_known`。

## 去重與重跑

- `event_id = claude-` 加上正規化報告（換行、行尾空白）SHA-256 的前 32 碼：同一份回報重送，event_id 不變；內容不同就是新事件，同一 task_id 和 attempt 仍可串在一起。
- `published_at` 是第一次匯入時刻；用 `--out` 重跑時保留舊值，所以輸出逐位元相同。
- 誰新誰舊、attempt 排序和合併視圖由 Codex 的匯入處理，這裡不處理。

## 公開輸出不含私有資訊

- 沒有 SUMMARY 時，摘要只寫狀態和變更項數，不帶 CHANGED 等標籤或檔名（公開匯入會拒收這兩種）。
- 只複製有標籤的欄位；散文、對話（Human:/Assistant:）、程式碼區塊和 log 全部丟掉，只記行數（`adapter.dropped_lines`）。
- 移除：本機路徑、`file://`、非允許清單的網址（含 claude.ai）、email、token 或金鑰樣式、Claude session id；每段文字最多 280 字。github.com 連結只保留 `--public-repo` 列出的 repo（預設只有本 repo）；把 repo 加進清單前，先確認它是公開的。
- 輸出前再全欄掃一次；有任何殘留就拒絕輸出（退出碼 2）。

## 指令

```sh
python3 -B adapters/claude_adapter.py adapters/claude_fixtures --published-at 2026-12-17T13:00:00+08:00
python3 -B adapters/claude_adapter.py adapters/claude_pilot --published-at <時刻> --out adapters/claude_pilot/events.json --check
python3 -B -m unittest tests.test_claude_adapter -v
```

## 與 v1 公開契約的差距

- `tests/test_claude_adapter.py` 會用 `tools.task_status.canonical` 加 `tools.task_events.validate_event`，實際匯入檢查狀態回報（合成 fixture 和真實 pilot）。
- 還沒對齊：verification 輸出的結構；`metrics` 的前後值仍是文字，契約要求數字；有 `model_verified_by` 時不會產生 `model_ref`。這三種輸出目前都會被匯入拒收，只會失敗、不會誤收。要支援時，由 Codex 決定欄位後再改。
- 匯入器的公開文字規則比本轉接器嚴格：SUMMARY、NEXT、BLOCKER、NOT RUN 不能有 `/`、`@`、反引號或網域名稱，所以真實回報要寫純文字。
