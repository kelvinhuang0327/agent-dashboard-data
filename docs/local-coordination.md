# 本機認領與模擬回執（11、14）

**認領不是批准。** `tools/claims.py` 只管理合成任務，不讀寫儀表板、不取用憑證、不呼叫外部服務。回執只代表本機記錄完成，不是核准、PR 合併、資料庫寫入或驗收證據。快照內的 `claimed_by` 與 `claim_expires_at` 不能用來取得鎖。

## 最小演練

在專案根目錄執行，只需要 Python 標準函式庫。以下資料庫會隨合成演練結束而移除。

```sh
python3 -B -m unittest discover -s tests -p 'test_claims.py'
python3 -B - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from tools.claims import Coordinator

with TemporaryDirectory() as demo:
    path = Path(demo) / "claims.db"
    c = Coordinator(path)
    task, key = "demo-11:revision-1", "demo-11:revision-1:check:1"
    token = c.claim(task, "agent-A", 30, expected_generation=0)
    token = c.renew(token, 60)
    first = c.complete(token, key, {"simulation": "ok"})
    restarted = Coordinator(path, expected_identity=c.identity)
    assert first == restarted.receipt(task, key)
    assert first == restarted.complete(token, key, {"simulation": "ok"})
    print(restarted.status(task)["state"], first["result_sha256"])
PY
```

## 協調規則

- **一個受信任協調器、一份本機檔案。** 需要延續時，用 Git 工作目錄外、私有目錄內的固定檔案；首次建立後另存 `c.identity`，重啟時傳入 `expected_identity`。檔案消失或身份不同就停下，不得另開空庫重試。狀態查詢也會更新時鐘高水位，不能以唯讀方式開啟。不要同步到雲端、網路磁碟或各 agent 的工作目錄。
- **同案一位持有者。** `status(task)` 提供 `state` 和 `generation`，不回傳權杖。新案為 `available`、世代 0。用觀察到的世代呼叫 `claim`，在 SQLite `BEGIN IMMEDIATE` 內比對；已被認領或世代改變就拒絕。每次重新認領增加世代。識別字限 1–128 個 ASCII 字元，首字英數，其餘可含 `_.:@#/-`；勿放個資、密碼或密鑰。
- **到期即失效。** TTL 為 1–3600 整秒，以協調器取得鎖後的時間為準；`now >= expires_at` 即 `expired`。續租只能延長，必須保存 `renew` 給的新權杖；舊權杖、舊世代和已釋放者不能續租、釋放或完成。`release(token)` 後可用最新世代重新認領。`ClaimError`、檔案錯誤、鎖逾時或時鐘倒退均應停止該次操作。權杖遺失就等到期，不以持有者名字取代權杖。
- **完成是終態。** 一個 task 對應一個不可變工作版本，一個 key 在整份資料庫中只能用一次。請以工作版本、動作與範圍產生穩定的 key，勿把重試次數或權杖放入 key。完成及回執在同一交易落盤，僅保留結果的 SHA-256（JSON 鍵排序、無額外空白、UTF-8、禁止 NaN），不保存結果原文。只有完全相同的權杖、key 及結果摘要可以讀回舊回執；換 key 或換結果均拒絕。
- **當機後先查回執。** `receipt(task, key)` 找不到時為 `None`，不代表外部動作沒有執行。此原型只允許重試同一次本機記帳。已提交但回覆遺失時讀回原回執；未提交時僅有效持有者能重新記帳。若外部效果不明，必須先人工核對，不能自動重送。

## 尚未保證

測試涵蓋兩個同機競爭者、到期換手、續租、時鐘倒退、提交前後程序中斷與重試。未驗證跨機鎖、停電、磁碟故障、同一資料庫回復舊備份或惡意寫入。這不是外部動作的 exactly-once 保證；正式串接前仍須有身分驗證、獨立核准、即時狀態重查及目標系統的去重與對帳。
