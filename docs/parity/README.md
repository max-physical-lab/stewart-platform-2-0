# docs/parity — 重寫的量測對等表（CLAUDE.md 規則 11）

一個檔案＝一次重寫（例：`rtcore.json`）。守門 `tests/test_parity.py` 逐檔檢查。

```json
{
  "schema": "parity/1",
  "switch": "pending",
  "items": [
    {
      "key": "metric8.link_stall",
      "kind": "measurement",
      "old": {"file": "host/…/old.py", "text": "link_stall"},
      "new": {"file": "rtcore/src/…/new.rs", "text": "link_stall"},
      "test": "rtcore/src/accel.rs::check_jump"
    },
    {
      "key": "log.g474_health_tail",
      "kind": "log",
      "status": "open",
      "old": {"file": "host/…/realrun.py", "text": "G474_HEALTH"},
      "new": null,
      "test": null
    }
  ]
}
```

- `key`：舊實作量到的一項（量測名、紀錄種類、或舊測試名），檔內唯一。
- `kind`：`measurement`（數值）、`log`（紀錄種類）、`test`（舊測試的行為）。
- `old` / `new`：`file` 與必須仍含有的 `text`。`switch` 為 `pending` 時必須有 `old`，檢查舊實作仍在；切換後設 `"switched"`，只檢查新側。
- `test`：`file::name`。`.py` 檔須有 `def name`（pytest），`.rs` 檔須有 `fn name`（Rust 測試，例 `rtcore/src/accel.rs::check_jump`）。檔案與名稱必須存在；測試必須通過（由 `jobdesk test` 驗）。
- `status`：`mapped`（預設）或 `open`。`open` 表示尚未對映：`new`、`test` 須為 `null`；只在 `switch` 為 `pending` 時允許，守門列出而不失敗。**切換時仍有 `open` 項即失敗**，所以切換前必須全部對映。
- 一項沒有 `new` 或 `test`（且不是 `open`）即是「未對映」，守門失敗。
