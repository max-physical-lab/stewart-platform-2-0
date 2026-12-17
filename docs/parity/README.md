# docs/parity — 遷移（CLAUDE.md 規則 11）

一個遷移＝一檔 `<名稱>.json`（schema `parity/2`）。三個狀態：

- `open`：舊實作仍在跑。
- `done`：舊實作與開關已移除；每項已對映並在新實作上證明。
- `retired`：舊實作與開關已移除；允許留下開放項目（後續修正清單），每個開放項目附 `issue: N`。退役的切換日、理由與證據寫在 `docs/decisions/`，遷移檔只放機器可檢查的內容。

兩道閘：

- `tools/migration_gate.py`（lint，只看結構與 commit，不跑測試）：檔案形狀與狀態；開放中的遷移，舊檔不准新增非空白行；`old_paths` 是單調集合（見下）；`done`、`retired` 的舊檔路徑與開關文字不得由任何 commit 重新加入（無 trailer 豁免）；守護的移除須有對應 trailer：項目、開關、整檔為 `Parity-drop`，`old_paths` 條目為 `Old-path-drop`。
- `tools/migration_proof.py`（`jobdesk parity-proof`，land 的閘之一）：跑對映測試。只在 diff 觸及該遷移（其路徑、對映測試的檔、開關）、或遷移轉為 `done`、`retired` 時跑；日報以 `--full` 全跑。

```json
{
  "schema": "parity/2",
  "owner": "Agent-Metrics (#1272)",
  "opened": "2026-12-17",
  "state": "open",
  "old_paths": ["host/served/realrun.py"],
  "new_paths": ["host/rtclient/machine.py"],
  "switch": {"file": "host/session/machsel.py", "text": "if rtenv.enabled(spec.kind):"},
  "items": [
    {
      "key": "log:camera_fault",
      "kind": "log",
      "status": "mapped",
      "proved_on": "new",
      "old": {"file": "host/served/realrun.py", "text": "runner.log.add(\"camera_fault\""},
      "new": {"file": "host/rtclient/machine.py", "text": "RtDaemonProcess("},
      "test": "tests/test_rtclient_e2e.py::test_abrupt_python_disconnect_triggers_daemon_brake"
    },
    {
      "key": "log:stall_watch",
      "kind": "log",
      "status": "open",
      "proved_on": "old",
      "old": {"file": "host/served/realrun.py", "text": "self.log.add(\"stall_watch\""},
      "new": null,
      "test": null,
      "issue": 1282
    }
  ]
}
```

**字段**

- `old_paths`：整檔、可刪除的舊檔，單調集合。可隨時加入：路徑須在 git 歷史上存在過（否則為筆誤，拒絕）；加入當下存在的路徑即凍結（之後不准新增非空白行，除 `Old-path` trailer）。列出但不在樹上的路徑視為已完成，不報錯，開放或終態皆然。條目移出須 `Old-path-drop` trailer。`done`、`retired` 時所列路徑必須皆不存在，條目保留為守護。`new_paths`：取代它的新檔；`open`、`retired` 時可為規劃中（尚未存在），`done` 時必須存在。
- `switch`：選擇新舊路徑的那一行（`file` 含 `text`）。`open` 時在；`done`、`retired` 時不在。
- `items`：舊實作的每一項量測（`measurement`）、紀錄種類（`log`）或測試（`test`）。`old` 是舊實作仍含的文字；`done`、`retired` 時該文字必須已自 `old.file` 消失（保留檔適用同一條）。
- `status` 與 `proved_on` 互推：`mapped` ⇔ `proved_on: "new"` ⇔ `new` 與 `test` 皆非 null；`open` ⇔ `proved_on: "old"` ⇔ `new`、`test` 皆為 null。
- `issue`（僅開放項目，可選）：該項目後續修正的 GitHub issue 編號（正整數）。`retired` 時每個開放項目必填。閘只檢查格式，不查 GitHub。
- `safety`（可選，布林）：標示守護（超速、讀取步驟跳脫、延遲、鏈路監看、目標間隙、慢寫等）。閘只檢查型別，不另設規則；計數與用途由日報決定。
- `test` 為 `file::name`。`.py`：該函式的本體或參數須觸及 `RtDaemonProcess` 或 `RtMachine`（真 daemon 的 spawner；清單只在閘工具內，檔案不含 marker）。`.rs`：位於 `rtcore/` 下即算。
- 檔案不得有 `marker` 或其他欄位；頂層鍵恰為上例所列，項目的鍵恰為上例所列，另可加 `issue` 與 `safety`。

**開放中的遷移**：舊檔的每個 `log.add("kind"` 都要在該舊檔上有一個項目：`old.file` 即該檔，key 為 `log:<kind>`；同一種類由多個舊檔寫出時，key 為 `log:<kind>.<檔名（不含副檔名）>`（未列出的紀錄種類，閘會報）。經變數傳入的種類只認閘內清單（三個 stall 種類）。**閘不檢查**量測（`measurement`）是否列全，由審查負責。

**不再回來**：列出的舊檔路徑若在父 commit 不存在，任何 commit 都不得讓它重新出現（開放或終態皆然，含整檔新增、rename 帶入；`Old-path` trailer 不放行）。`done`、`retired` 的開關文字同此。閘在 HEAD 與每個 commit 檢查。

**trailer**（commit 訊息的 body，逐 commit 判定，列印為 `audit:` 行）：

- `Old-path: <why>`：放行該 commit 對開放中遷移的舊檔新增行。
- `Old-path-drop: <why>`：放行該 commit 把路徑移出 `old_paths`（開放或終態皆然）。
- `Parity-drop: <why>`：放行下列移除：開放中遷移的項目；`done`、`retired` 遷移的開關與整檔（項目亦然）。

**done 的條件**：`old_paths` 皆不存在；`switch` 已移除；`items` 全部 mapped 且 `proved_on: "new"`；`new_paths` 皆存在；每個對映測試通過（`jobdesk parity-proof`）。

**retired 的條件**：`old_paths` 皆不存在；`switch` 已移除；每個開放項目附 `issue`；已 mapped 的項目其對映測試通過（`new_paths` 不要求存在）。
