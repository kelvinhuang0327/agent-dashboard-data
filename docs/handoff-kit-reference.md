# Handoff Kit 一頁速查參考手冊

零外部相依（純 Python stdlib，相容 Python 3.9.6 / 3.14.4），全程可離線驗證；任何工具皆不會自動派工、對外留言或核准發布。

## 工具模組總覽

| 模組（`tools/`） | CLI 入口 | 退出碼語意 | 核心安全紅線 |
| :--- | :--- | :--- | :--- |
| `handoff_packet.py` | `init` / `record-artifact` / `verify` | `0` PASS；`1` 稽核失敗；`2` 參數／契約／IO 錯誤 | `O_EXCL` 僅新增不覆寫；單一寫入者＋SHA-256 `manifest.json`；拒 symlink 與同步衝突檔 |
| `handoff_state.py` | `parse` / `check-transition` / `status` / `dedupe` | `0` 成功；`2` 欄位／轉移／時間格式錯誤 | 8 欄 frontmatter＋顯式時區；僅 `human` 可轉 `PUBLISHED`；`event_id` 衝突拒收 |
| `untrusted_signals.py` | `wrap` / `scan` / `verify-brief`（可加 `--strict`） | `0` 通過；`1` `--strict` 檢出高危／隔離失敗；`2` 錯誤 | 外部文字一律標為 `DATA_ONLY_NEVER_EXECUTE`；`trust_level` 不可覆寫；嚴禁混入 `00-brief` |
| `handoff_review_bridge.py` | `verify` / `to-event` | `0` PASS；`2` 解析／綁定／不安全文字錯誤 | 驗收單須綁定 `task_id`/`attempt`/`version`/`sha256`；禁自審與 CI 冒審；事件僅輸出 `REPORTED` |
| `handoff_workflow.py` | `start-task` / `capture-signal` / `submit-artifact` / `submit-review` / `human-publish` / `audit` | `0` PASS；`1` 隔離／`--strict` 高危／`audit` 失敗或 `STALE`；`2` 違規或 IO 錯誤 | `state-logs/` 與 `signals/` 外置於 `tasks/<id>/`；非人類帳號禁呼 `human-publish` |
| `handoff_lease.py` | `acquire` / `renew` / `complete` / `release` / `status` | `0` 成功；`1` `ClaimError`／SQLite 錯誤；`2` 參數／JSON／IO 錯誤 | 鎖鍵固定 `task_id:artifact_version`；外置 `identity_file` 防換庫；`status` 不洩漏 `lease_id` |
| `handoff_actor_auth.py` | `init-key` / `sign` / `verify` | `0` 成功；`1` 驗證拒絕；`2` 參數／金鑰／簽章錯誤 | 私有 keyfile（`0600`）；HMAC-SHA256 簽章綁定 actor、任務、角色、版本與產物 SHA-256 |
| `report_contract_linter.py` | `lint <target> [--json]` | `0` PASS；`1` 含違規 findings；`2` 讀檔／解碼錯誤 | 強制 `STATUS`／`SOURCE+PIN`／`NOT RUN`；禁佔位符、本機路徑、密鑰、`@` 與反引號 |
| `handoff_event_validator.py` | `validate` / `batch-check` | `0` 通過；`1` 驗證失敗／重複鍵／非有限數；`2` 參數／解析／IO 錯誤 | 拒絕私密路徑與未核准證據 URL；`ACCEPTED` 必配獨立外部 `verification.result=PASS` |
| `handoff_index.py` | `scan <root> --now <ISO> [--format json\|markdown] [--fail-on-issues]`；Python API：`scan_workspace(root, now_iso=...)`、`render_markdown(report)` | `0` 成功；`1` `--fail-on-issues` 且有失敗／`STALE`／`BLOCKED`；`2` 錯誤 | 純唯讀掃描跨任務目錄，不修改 `<root>` 下任何檔案；拒 symlink 並彙整需人工注意項目 |
| `scripts/check_handoff_kit_release.py` | `--json` / `--skip-demo` | `0` 全部已執行檢查通過；`1` 有檢查失敗 | 唯讀檢查 schema、stdlib imports、單元測試與 7/7 Demo；`--skip-demo` 明確標示 `NOT_RUN` |

## 一鍵重現離線 Demo

於 repo 根目錄執行（全程使用暫存目錄，零網路、零殘留）：

```sh
python3 -B scripts/demo_handoff_kit.py
```

依序驗證 7 個情境並回傳退出碼 `0`（7/7 PASS）：

1. 正常 `Dot → Duet → Human` 生命週期（`start-task` → `prompt v1` → `output v1` → `review PASS_TO_HUMAN` → `human-publish` → `audit` PASS）。
2. 鎖競態防雙重開工（`dot` 取鎖、`muse` 被拒、`dot` 釋放後 `muse` 以 `generation+1` 接手）。
3. 間接提示詞注入隔離（`wrap_signal` ＋ CLI `--strict` 退出碼 `1`，`00-brief` SHA-256 未變）。
4. 舊版 `v1` 驗收單錯配 `v2` 成品被拒（`handoff_review_bridge` 與 `submit_review` 綁定護欄）。
5. 逾時 `STALE` 投影與公開 `task-event` 乾跑驗證（`handoff_state` ＋ `handoff_event_validator`）。
6. 跨多任務唯讀總覽與異常清單（`handoff_index.scan_workspace` ＋ `render_markdown`）。
7. 可選 actor attestation：建立私鑰、簽署產物並由 Workflow 驗證通過；錯誤金鑰與產物雜湊不符皆拒絕，且封包與狀態紀錄不變。

## 故障排查速查

| 症狀／錯誤訊息 | 常見原因 | 處置方式 |
| :--- | :--- | :--- |
| `unregistered file` / `sync conflict file` | `tasks/<task_id>/` 混入非 manifest 檔、暫存檔或雲端衝突副本 | 將日誌與訊號移至 `state-logs/`、`signals/`，移除衝突檔後重跑 `audit` |
| `review is bound to a different task/attempt/version/sha256` | 拿舊版 `v1` 驗收單審 `v2` 成品，或內容遭改動 | 重新對目標版本計算 SHA-256 並產出新版驗收單 |
| `missing_identity_file` / `coordinator_changed` | 換用新 SQLite 檔、遺失或替換 `identity_file` | 恢復原 DB 與配對 `identity_file`，或改用全新路徑初始化 |
| `state is STALE`（`audit` 退出碼 `1`） | 距 `updated_at` 已超過 `ttl_minutes`（狀態仍為進行／阻塞／待審） | 由負責角色確認現況後補交新狀態紀錄並更新時間戳 |
| `brief isolation failed` / `capture-signal --strict` 退出碼 `1` | 外部留言含注入指令、隱藏字元或機密樣式 | 保留於 `signals/` 隔離區，僅以 SHA-256 引用；清理 `00-brief` 後重啟 |
