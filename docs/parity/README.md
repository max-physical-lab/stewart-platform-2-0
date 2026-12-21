# docs/parity — 遷移（CLAUDE.md 規則 11）

一個遷移＝一檔 `<名稱>.json`（schema `parity/2`）。三個狀態：

- `open`：舊實作仍在跑。
- `done`：舊實作與開關已移除；每項已對映並在新實作上證明。
- `retired`：舊實作與開關已移除；允許留下開放項目（後續修正清單），每個開放項目附 `issue: N`。退役的切換日、理由與證據寫在 `docs/decisions/`，遷移檔只放機器可檢查的內容。

兩道閘：

- `tools/migration_gate.py`（lint，只看結構與 commit，不跑測試）：檔案形狀與狀態；開放中的遷移，舊檔不准新增非空白行；`old_paths` 是單調集合（見下）；`done`、`retired` 的舊檔路徑與開關文字不得由任何 commit 重新加入（無 trailer 豁免）；守護的移除須有對應 trailer：項目、開關、整檔為 `Parity-drop`，`old_paths` 條目為 `Old-path-drop`。
- `tools/migration_proof.py`（`jobdesk parity-proof`，land 的閘之一）：跑對映測試。只在 diff 觸及該遷移（其路徑、對映測試的檔、開關）、或遷移轉為 `done`、`retired` 時跑。日報只讀本目錄的 JSON（`tools/dailyparity.py`），不跑證明；人工全查用 `jobdesk parity-proof --full`。

下例取自已完成的 rtcore 遷移（`rtcore.json`，`state: done`）：其中的舊路徑與開關皆已不在樹上，僅示檔案形狀。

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

- `old_paths`：整檔、可刪除的舊檔，單調集合。可隨時加入：路徑須在 git 歷史上存在過（否則為筆誤，拒絕）；加入當下存在的路徑即凍結（之後不准新增非空白行，除 `Old-path` trailer）。列出但不在樹上的路徑視為已完成，不報錯，開放或終態皆然；但刪除（或改名移走）它的那個 commit，若遷移仍開放、且仍有 `status: open` 的項目以它為 `old.file`，等於拿掉那些項目的對等，須 `Parity-drop` trailer（#1314；同一 commit 把項目改為 mapped，或把遷移轉 `retired`，則不需要）。條目移出須 `Old-path-drop` trailer。`done`、`retired` 時所列路徑必須皆不存在，條目保留為守護。`new_paths`：取代它的新檔；`open`、`retired` 時可為規劃中（尚未存在），`done` 時必須存在。
- `switch`：選擇新舊路徑的那一行（`file` 含 `text`）。`open` 時在；`done`、`retired` 時不在。
- `items`：舊實作的每一項量測（`measurement`）、紀錄種類（`log`）或測試（`test`）。`old` 是舊實作仍含的文字；`done`、`retired` 時該文字必須已自 `old.file` 消失（保留檔適用同一條）。
- `status` 與 `proved_on` 互推：`mapped` ⇔ `proved_on: "new"` ⇔ `new` 與 `test` 皆非 null；`open` ⇔ `proved_on: "old"` ⇔ `test` 為 null；`open` 項目可寫出規劃中的 `new`（要對應到的新側），此時須附 `issue: N`（把它接上的工作）。
- `issue`（僅開放項目，可選）：該項目後續修正的 GitHub issue 編號（正整數）。`retired` 時每個開放項目必填。閘只檢查格式，不查 GitHub。
- `safety`（可選，布林）：標示守護（超速、讀取步驟跳脫、延遲、鏈路監看、目標間隙、慢寫等）。閘只檢查型別，不另設規則；計數與用途由日報決定。
- `test` 為 `file::name`。`.py`：該函式的本體或參數須觸及 `RtDaemonProcess` 或 `RtMachine`（真 daemon 的 spawner；清單只在閘工具內，檔案不含 marker），這只是 lint 的預篩；`parity-proof` 跑測試時以 `tools/spawn_witness.py` 記錄每個測試實際啟動 sp2-daemon 的次數，通過卻沒啟動的對映測試算失敗（#1292：型別註記或替身也會「觸及」名稱）。啟動過 daemon 是必要、不是充分：被斷言的行為是否真的經過那個 daemon（測試另啟一個、卻對被斷言的路徑用替身），閘看不出，由審查負責。`.rs`：位於 `rtcore/` 下即算。
- 檔案不得有 `marker` 或其他欄位；頂層鍵恰為上例所列，項目的鍵恰為上例所列，另可加 `issue` 與 `safety`。

**開放中的遷移**：舊檔寫出的每個紀錄種類都要在該舊檔上有一個項目：`old.file` 即該檔，key 為 `log:<kind>`；同一種類由多個舊檔寫出時，key 為 `log:<kind>.<檔名（不含副檔名）>`（未列出的紀錄種類，閘會報）。閘從 AST 讀種類（`written_kinds`，#1446），不是比對文字：EventLog 是 `<x>.log`、名稱 `log`，或檔內綁到這兩者或 `EventLog(...)` 的名稱；它的 `add` 第一個引數須是字串常數或其條件式（各分支都算），否則閘報該行讀不到。EventLog 的其他寫入者也算：`<log>.raw.down(`／`.up(`／`.add(` 寫出 raw 紀錄與每個 raw 段開啟時的 `clock` 錨點行（閘內 `VIA_WRITER`，#1439），`<log>.calibration(` 寫出 `calibration`（`VIA_METHOD`），`EventLog(..., raw=…)` 在建構時就寫第一段的 `clock`。`tests/test_migration_gate.py` 要求兩張表與 `host/base/eventlog.py` 一致。名稱綁定含逐元素拆包（`a, log_ = x, self.log`）。經其他途徑取得的 log（別名參數、容器）閘看不到，由審查負責。**隨舊檔退役的模組**：開放中遷移的舊檔所 import、而 tests/ 以外只有舊檔 import 的模組（`source/closure.py` 的讀法，`__init__.py` 除外），本身也要列進 `old_paths`，否則閘報它的名字（它寫的紀錄與行為會在舊檔刪除時一起消失；#1439 審查：寫 `state` 與 `fault_text` 的那個模組）。項目的 `new.file`（已對應或規劃中）不算；只列在 `new_paths` 不豁免。**已對應項目的新側要有人用**：`mapped` 項目的 Python `new.file` 至少要有一個既非舊檔、也不在 tests/ 的 importer，否則閘報 `mapped item X: its new side <file> is used only by old paths`（測試直接呼叫它、正式程式卻到不了，#1454：`espota.py` 只被 `realmachine.py` import）；Rust 新側經 daemon 到達，不在此檢查。**閘不檢查**量測（`measurement`）是否列全，由審查負責。

**不再回來**：列出的舊檔路徑若在父 commit 不存在，任何 commit 都不得讓它重新出現（開放或終態皆然，含整檔新增、rename 帶入；`Old-path` trailer 不放行）。`done`、`retired` 的開關文字同此。閘在 HEAD 與每個 commit 檢查。

**trailer**（commit 訊息的 body，逐 commit 判定，列印為 `audit:` 行）：

- `Old-path: <why>`：放行該 commit 對開放中遷移的舊檔新增行。
- `Old-path-drop: <why>`：放行該 commit 把路徑移出 `old_paths`（開放或終態皆然）。
- `Parity-drop: <why>`：放行下列移除：開放中遷移的項目；開放中遷移裡、仍有開放項目指向的舊檔被刪除（#1314）；`done`、`retired` 遷移的開關與整檔（項目亦然）。

**done 的條件**：`old_paths` 皆不存在；`switch` 已移除；`items` 全部 mapped 且 `proved_on: "new"`；`new_paths` 皆存在；每個對映測試通過（`jobdesk parity-proof`）。

**retired 的條件**：`old_paths` 皆不存在；`switch` 已移除；每個開放項目附 `issue`；已 mapped 的項目其對映測試通過（`new_paths` 不要求存在）。
