# 雙代理試跑：只驗證交接，不授權執行

本儀表板適合讓不同代理讀取同一份資料、識別缺件。公開 JSON、建議、已裁定、租約、測試通過都**不是執行授權**。本工具不查網路、不連 GitHub、不操作 Mac、資料庫或金鑰，不發出任何執行命令。它只比較呼叫者給的兩份 JSON，不驗證簽章、授權人身分或現場資料真偽。檔案一致不代表觀測真的發生。

## 先做離線交接

從儲存庫根目錄，以 Python 3.9+ 執行：

```sh
python3 -B -m unittest discover -s tests -p 'test_readiness.py' -v
python3 -B tools/readiness.py msa-844-845-merge
```

第二個指令預期是 **BLOCKED**（退出碼 2）。若有獨立觀測檔，使用 `--observations FILE`，可用 `--dashboard FILE` 指定完整快照。輸出第一個阻擋原因。只有所有條件一致才回 **REVIEW_ONLY**（退出碼 0），意思是「可交給人複核」。兩種結果一律 `execution_allowed: false`；不可把退出碼 0 接到寫入或合併流程。

1. 代理 A 與 B 取得同一個快照 SHA，獨立比對同一筆決策。先驗證資料契約與衍生檔，不以 README 或 view 代替原始資料。
2. 在同一個受信任的本機協調者下，A 先領取測試項，B 同時申領必須被拒。A 逾時後，B 以目前代次接手，A 舊憑證交件必須被拒。**不要在兩台機器各啟一個 SQLite 協調者**。
3. B 僅提交模擬報告。重送相同鍵與結果須取得同一回執。A 讀回並核對。協調者的「報告收到」不等於「外部動作成功」，也不是下游的 PASS 證據。
4. 讓前次動作結果變成 UNKNOWN，或更換 main SHA；兩者都必須擋下。前者先人工查帳，禁止重試；後者重新觀測、重跑檢查並重審範圍，不沿用舊許可。

驗收由 `tests/test_readiness.py` 的 `test_two_agent_handoff_and_reconciliation` 用兩個本機客戶端、可控時鐘與暫時 SQLite 重現。這不是兩台實機上線，也不保證外部副作用恰好一次。若哪一步出現雙重受理或舊憑證仍有效，就停止認領試跑，回到唯讀並保留紀錄核對。

## 輸入契約

完整合成範例見測試內的 `fixture(True)`（PR）與 `fixture(False)`（Mac）。請勿把真實授權、金鑰、路徑、機器識別或觀測檔提交到公開儲存庫。

- 僅接受 v2.2。快照時間 `updated_at ≤ 現在 < stale_at`，有效期最多 1 小時。舊版、缺欄、已被取代、待驗收、審查到期、無明確同意、暫緩或不支援的行動都擋下。重新生成頁面不能延長現場觀測。
- 決策必須有明確 `result`、相符的 `option_actions[result]`、單一 `target_repos: ["owner/name"]`。公開資料原則上保留 `approval: null`。合成測試中的 approval 含 `authority=owner`、`status=approved`、`decision_id`、`result`、`action`、`approved_at`、`expires_at`、`scope_sha256`。範圍指紋由 `tools.readiness.digest(scope)` 計算：UTF-8，鍵排序，無多餘空白，非 ASCII 字元不轉義。
- 觀測檔頂層為 `decision_id`、`dashboard_sha256`、`source`（僅 github 或 mac）、`observed_at`、`scope`、`live`、`receipts`。CLI 使用快照檔案**原始位元組**的 SHA-256；直接在記憶體使用 `evaluate` 時預設用 `digest(dashboard)`。所有時間都要含時區。觀測不得在快照之前或在未來，亦不得超過 5 分鐘。這是複核上限，並非可用 5 分鐘執行。
- `scope.repo` 與 `live.repo` 必須完全一致。`live.previous_outcome` 僅接受 NONE。已完成不重做，失敗或結果不明先核對。未知來源或缺輸入則擋下。
- 每個 `depends_on` 都要有相符的 `requires: [{decision_id, result, receipt_kind}]`。逐層核對裁定仍有效、正向結果吻合，以及 `receipts[decision_id]` 的三個同名欄位、`status=PASS`、`observed_at`（核准後、觀測前、5 分鐘內）、上游 `scope_sha256` 和本次 `target_scope_sha256`。撤銷、過期、缺件、錯綁、循環或只記「已裁定」都不通過。

## 兩種現場比對

**PR**：只模擬單一 `merge → pr_merge`。scope 與 live 同時提供 `number, head_sha, base_sha, base_ref, required_checks, required_reviews`。需完整 SHA、最新 main、OPEN、非草稿、可合併、behind=0、ahead>0、串行就緒、無組合衝突。每個必要檢查具名且所有檢查均 SUCCESS；檢查綁定目前 head 與 base（checks_head_sha、checks_base_sha），審核綁定目前 head，至少一位核准者。兩張各自全綠不代表可以連續合併；第一張若改變 main，第二張原觀測即失效。更新分支、關閉 #769、修改工作流程或調整權限均不在模擬範圍。

**Mac**：scope 與 live 同時提供 `source_sha256, destination_id, lease_id, lease_bytes`，均為測試用識別，不放私密路徑或憑證。目標需確認安全、空間租約有效未過期，驗證預留前 `live.free_bytes ≥ scope.min_free_bytes + scope.lease_bytes`。正式寫入需預檢成功（precheck_passed）；複本需清冊確認（inventory_verified）；重播需複本確認（copy_verified）。寫入、複本、重播、合成 Keychain 驗收皆不可套用舊批次或其他子項核准。未獨立確認原始授權、裝置、當下磁碟與備份前，不得實作任何現場操作。
