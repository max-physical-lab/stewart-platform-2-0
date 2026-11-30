# 06 P3 執行章：校準面板與視覺整合

> **整合勘誤（2026-11-28，優先於本章其餘內容；見 [00-README](00-README.md)）**：校準動詞拆為 `cal`（觀察）與 `calrun`（寫入／驅動），列與 CLI 只在 12 §3.5（00-R2、00-R4）；不寫 `host/client/cal.py`（00-R5）；`/api/camera/stream` 固定降頻並加 tick 驗收（00-R10）；相機擁有者檔 `run/camera.owner` 是 P3.2c（13 §A9，00-R11），P3.10 的延遲改從 camd tap 量；bring-up 錄製是 P3.5c `calrun.record`（13 §B，00-R13），其前置 P4.3b／P4.3d 已移到 P3.5 之前；P3.11 已有數值閘（00-R31）；`--analyse` 不存在，用 `--real`。

> 本章是 workstream P3 的實作計劃（上位文件：[`02-architecture.md`](02-architecture.md) 的 P3 表 `:537-547`、ADR-06 `:299`、ADR-07 `:327`；現況盤點：[`01-inventory.md`](01-inventory.md)）。
> 本章是「程式碼唯讀」階段的產物：寫的時候沒有改任何 repo 檔案、沒有跑測試或建置、沒有動 felix 上的任何行程。
> 基準：oscar `main` = `3ba6e417`。felix 上 `~/tmp/sp2/board-wt` = `d4c6ee71`、`~/tmp/sp2/z-wt` = `004825d7`（唯讀查得）。
> 引用格式：`路徑:行號` 指 `3ba6e417` 的現況；標「新增」的檔案目前不存在；felix 上的事實附上當時下的唯讀指令。

---

## 0. 白話摘要

今天 felix 上跟「相機和校準」有關的東西散在五個行程、四種檔案裡，沒有人是唯一的擁有者：

- 兩個行程都開了同一台相機：`vision.camd`（pid 94302，埠 8751）和 `~/tmp/camsrv.py`（pid 65180，埠 8750，不在 repo 內）。
- 校準結果被寫成 `boardcal.json`、`zero.json`、`skip-baseline.json`，加上一段印在終端機上的 `lg zero …` 文字，要人照抄。
- 「skip 監視」是另一個獨立行程（`ident.skiplanding`，pid 93979），而且 `skipwatch check --apply` 可以只憑一張照片就改校準。
- 主機（`RealSession`）不讀任何「擬合後的相機、延遲」，一律用名目值（`host/served/realsession.py:195-211`）。

P3 做完之後：

1. **一個相機擁有者**：只有 `vision.camd` 開相機，加上看門與重啟；`camsrv` 刪除。頁面透過 hub 的 `/api/camera/*` 代理看畫面。
2. **視覺結果進校準 store**：`lens`、`board.selfcal`、`board.zero_proposal`、`board.model` 是 `calibration.json` 的段落，只經 P0 的 `CalStore.update` 寫入。
3. **一個動詞套用零點**：`calrun.zero.apply{source: manual|board|skip}`，GUI 和 `host.client cal …` 走同一條 ws 訊息、同一個租約。
4. **skip 監視住在擁有者裡面**：`host/cal/skipmonitor.py`，預設關、重啟後一律關；判斷規則只有一份（`host/cal/skiprule.py`）；單張照片永遠不寫入。
5. **主機用擬合結果**：`host/applied.py` 取代 `ident/apply.py`，`RealSession.open` 載入一次。
6. **板子錄製的驅動搬進 hub**：`calrun.board.record`；repo 裡不再有任何程式透過 tailnet 去打 `:8740`、`:8751`。

---

## 1. 目標

| # | 目標 | 可量測的終態 |
|---|---|---|
| G1 | 相機只有一個擁有者 | felix 的 `ps` 只有一個開相機的行程（camd）；`lsof -i :8750` 為空；`:8751` 只綁 `127.0.0.1` |
| G2 | camd 出錯會讓人知道，並自己重啟 | 擷取執行緒掛掉 → `/status` 回 503 `camera: dead`，行程 `exit(3)`，launchd 重啟 |
| G3 | 視覺結果只有一個家 | `rg "boardcal.json\|zero.json\|zero_commands\|lg zero" ident/ vision/ host/ tests/` 無結果 |
| G4 | 零點只有一個套用入口 | `calrun.zero.apply` 是唯一會呼叫 `rezero` 的動詞；GUI 與 CLI 一對一（`tests/test_verbs_parity.py` 與 `tests/control_verbs.test.mjs`，12 §6） |
| G5 | skip 監視一套規則、兩張照片、不碰單張 | `rg "skiplanding\|def lg\(\|skipwatch check\|check --apply" ident/ host/`（新動詞 `calrun.skip.watch` 自己的 `--apply` 旗標是核可的路徑，不在此列；X37） 無結果；felix 上沒有獨立的 skiplanding 行程 |
| G6 | 主機使用擬合後的相機與延遲 | `host/` 底下有 `Applied` 的 importer；`rg "ident.apply\|from .apply"` 無結果 |
| G7 | 球偵測與板子偵測共用一個擷取 | 一個 grab 執行緒、fan-out 給兩個頭（`TapSource`） |
| G8 | 步驟 bring-up（校準面板）從 GUI 與 CLI 都能走完 | 見 §9 與 §16 的實機步驟 |

---

## 2. 範圍與不做

**範圍（P3.1 到 P3.11）**：`vision/`（camd 拆分、tap、remote、cli、target）、`ident/`（boardcal、boardfit、boardhome、boardrun、skipwatch、skiplanding 的刪除、skiprule、stills、latency、apply 的搬移）、`host/`（calverbs、caljobs、boardrec、skipmonitor、visionwork、camproxy、applied、verbtable（不碰 `policy.py`，00-R4；不寫 `client/cal.py`，00-R5）、realcmd、realsession、livestate）、`web/control/calibrate/`、`tools/visionimport.py`、`deploy/` 內 camd 的 launchd 範本。

**不做**：

| 不做的事 | 原因 | 歸屬 |
|---|---|---|
| 修改 `plant/camera.py`、`balance/kin.py`、`plant/sensor.py`（在 155 檔簽章 closure 內） | `tools/closure-guard.py` 會擋，改了會讓 `law.json` 等失效 | 用 `px_map` 掛鉤與 `moved()`／`lens()` 包裝（皆在 closure 外）繞過 |
| 暗色球／decoys 的支援（`polarity != "bright"`） | decoys 需要 host 相信的板子姿態（`vision/sensor.py:166-168`），那是 host 狀態；我們選「傳偵測結果不傳影格」 | P5（登記為 R7） |
| `host/` 的 mode 開放（Balance 等） | P5 的範圍；P3 只提供 `Applied` 與 `RemoteSensor` | P5.1、P5.2 |
| 修改 hw-console | `cal` 訊息型別、frame 的 `cal` 區塊都是消費端自訂（F10），不需 schema 變動，所以不升 pin | — |
| 實機驅動、實機上電、點 TCC 提示 | agent 不碰實機（max-physical-lab CLAUDE.md 與 02-architecture §10） | 使用者（§16） |
| 永久刪除 felix 上舊資料（`camd.command`、`board-wt`、舊 `skip-baseline.json`、舊錄製） | 不可恢復（U9） | P4.5，且先問 |
| 重錄鏡頭、重擬合基準 | 需要人手持板子、需要人在場（U-P3-3） | 使用者（§16） |
| 改變 `rig.json`、`cad/*.step` | 鐵律 7 | — |

---

## 3. 前置依賴

P3 不是獨立可跑的；下表標明每個 P3 步驟需要哪些上游交付物。上游交付物的名稱取自 [`02-architecture.md`](02-architecture.md) 第 9 章的步驟表，**本章只引用其介面，不重新設計**。

| 上游 | 交付物（介面） | P3 哪裡用 | 若還沒落地 |
|---|---|---|---|
| P0.1 | `host/cal/calstore.py`：`CalStore(path)`、`.read()`、`.update(actor, reason, fn, expect_rev)`、`.restore(rev, actor)`、`Conflict`；`calib.save` 只改 7 個 host key（`02-architecture.md:500` 的 P0.1 列） | P3.4、P3.5、P3.7、P3.9 | P3.4 以後全部卡住；P3.1–P3.3 不受影響 |
| P0.2 | `ident/calfile.py` 變成 store 客戶端；抽出純函式 `calfile.provenance(...)`、`calfile.step_status(doc, step)` | P3.4（provenance）、P3.5（status）、P3.9（`Applied.load`） | P3.4 內自行抽出，P0.2 合併時對齊 |
| P0.3 | rezero journal（`begin/commit/abort`） | P3.5 的 `zero_apply` 經 rig 的 rezero | `calrun.zero.apply` 在 journal 之前不可上線 |
| P0.4 | sign-off 紀錄與 `require_signed` | P3.5 `signoff` 動詞 | 同上 |
| P0.6 | `TURN` 單一來源、`calib.check_rig` | P3.1（`boardhome.TURN`）、P3.4（`rig_sha`） | P3.1 先 import `host.cal.rezero.TURN` |
| P1.2 | `host/verbtable.py` 的 `VERBS` 表（欄位見 12 §1；推導函式 `host/verbs.py`） | P3.5 | 無退路（硬依賴，00-R4）；V4 已定案：`cal`／`calrun` 兩個 type |
| P1.3 | `host/client/` 變套件；free lease 改成 `holder in (None, page)`；CLI 由目錄自動產生 | P3.5 | **無：硬依賴**（00-R4、00-R5） |
| P1.5 | hello 的 `machineInfo.calibration {sha, rev, path, legacy}`、`verbs` | P3.5、P3.8 | — |
| P1.6 | 兩段式按鈕元件、租約晶片、gate、工作區切換 | P3.8 | P3.8 延後 |
| P1.7 | rig 介面：`rig.rezero(truth_rad, legs, keep_fraction, actor, reason)`、`rig.start_traj(samples, dt, peak, gate)`、`rig.run_phase()`、`rig.trim(leg, deg)`、`rig.current(ma)` | P3.5、P3.6、P3.7 | 這是 P3 最大的外部依賴；見 §10 的命名要求 |
| P1.10 | felix 的 `com.stewart2.real` 已擁有 G474 | P3.10 | P3.10 延後 |
| P4.1 | `core/paths.py`：`board_dir()`、`camd_sock()`、`calibration_path()`、`logs_dir()`、`endpoint()` | P3.2、P3.6 | P3.2 先在 `vision/camd.py` 內用暫時常數，P4.1 落地時換掉（commit 內註記） |
| P4.2 | launchd 範本、`deploy/install.sh camd [--terminal]` | P3.10 | — |
| P4.3 | `sp2.tape/1` 讀取器 | `boardcal.ticks` 之後換用 | 之前沿用 legs `run-*.jsonl` 的 tick 列 |

**可以立刻開工、不等任何人的步驟**：P3.1、P3.2、P3.3（只依賴現有程式碼）。P3.4 之後等 P0。

---

## 4. 完成定義（Definition of Done）

P3 整體完成，必須同時成立：

1. **程式面**：P3.1 到 P3.10 全部合併並 push；P3.11 有決定（做或不做，附理由）。
2. **grep 驗收總表**（全部在 repo 內、`docs/` 除外，`docs/` 由 P4.6 處理）：

   | 指令 | 預期 |
   |---|---|
   | `rg "ctl/status.txt\|LEGSD\|legs_status" vision/` | 無 |
   | `rg "boardcal.json\|zero.json\|zero_commands\|lg zero" ident/ vision/ host/ tests/` | 無 |
   | `rg "skiplanding\|def lg\(\|skipwatch check\|check --apply" ident/ host/`（新動詞 `calrun.skip.watch` 自己的 `--apply` 旗標是核可的路徑，不在此列；X37） | 無 |
   | `rg "8740\|8751\|100\.118\.39\.104" ident/ vision/ host/` | 只剩 `deploy/endpoints.json` 經 `core/paths.py` 讀取的路徑（P4.1 測試擋） |
   | `rg "def th_q\|def theta_of\|16 - th"` | 只在 `host/crankrig/crankmap.py`（P1.7 改名前是 `host/legs/safety.py:36-41`） |
   | `rg "0\.75 \*" vision/ ident/` | 只在 `vision/target.py` |
   | `rg "ident.apply\|from .apply"` | 無 |
3. **測試面**：本章列的每個測試名稱都存在且綠燈（pytest 由 `npm run test:changed` 選到，emu 整合測試經 `sh tools/run.sh` 送 felix）；`npm run lint` 綠燈；`uv run python tools/closure-guard.py` 回 `0 in it`；`tests/test_real_no_sim_imports.py` 的 `MODULES` 已加入本章列的模組且綠燈。
4. **felix 面**（P3.10）：`felix ps` 只有一個相機行程、沒有 camsrv、沒有 skiplanding；playground 的 Calibrate 工作區能顯示相機串流；`cal.status` 顯示 `lens`（warn）與 `board.model`（`twin_suspect: true`、`stale`）。
5. **文件面**：量測數字（camd CPU、tick 延遲 p99、`ready − t` p99、未修正的延遲偏差）寫進 `docs/hardware/camera.md`、`docs/simulation.md`；`docs/process/NN-calibrate-*.jpg` 與 README 一行（鐵律 5）。
6. **回報三件套**：成果、偏離計畫處（§13）、已替使用者決定的清單（§15）。

---

## 5. 現況查證（程式碼 `3ba6e417`；felix 唯讀）

### 5.1 camd：`vision/camd.py`，217 行

| 事實 | 證據 |
|---|---|
| 綁定位址與路徑寫死：`BIND, PORT = "100.118.39.104", 8751`；`OUT = ~/tmp/sp2/board`；`LEGSD = ~/tmp/sp2/ctl/status.txt` | `vision/camd.py:42-44` |
| **已經用 `UsbSource`**：`open_camera` 迴圈試 0 到 3 號裝置，要 1280×960 MJPG | `vision/camd.py:61-70`；`vision/source.py:82-145`。→ 設計稿 F1：02-architecture P3.1 寫的「改用 UsbSource」其實已成立，缺的是**監督** |
| 擷取執行緒 `_grab` 只有 `while (g := self.src.read()) is not None`，`CameraError`（`vision/source.py:129-131`）會讓它靜默結束；之後 `/status`、`/frame` 一直吐舊的 `self.last` | `vision/camd.py:83-87` |
| 工作執行緒 `_work` 沒有 try/except；`self.frame` 的讀寫有鎖（`vision/camd.py:86`、`:92`），但 `self.last`（`:101`）與 `self.rec` 的寫入沒有鎖，HTTP 執行緒也在讀寫 | `vision/camd.py:89-103` |
| `/snap` 在 HTTP 執行緒上用同一個偵測器 `self.det`（與 `_work` 共用） | `vision/camd.py:157-167` |
| `record`：`float(q.get("seconds", 120))`，NaN／inf 都收；NaN 永遠不結束；所有回應一律 HTTP 200（含 `ok:false`）；無影格時 `/snap` 回空 body（200） | `vision/camd.py:183`、`:189`、`:160-161` |
| `Target(square=a.square, marker=0.75 * a.square)`；`os.nice(NICE=10)`，另外 `camd.command` 還有 `nice -n 19` 疊上去 | `vision/camd.py:211`、`:49`、`:209` |
| rows 的欄位帶 legs 的 `theta`／`state`（讀 legs daemon 私有 ctl 檔）：`row = {"k","t","wall",**legs,"ids","px","img"}` | `vision/camd.py:52-58`、`:99`、`:118` |
| 120 fps 時每一幀都要解碼，在 felix 上花 1.3 顆核心（2026-11-28 註記） | `vision/camd.py:61-63`（`open_camera` 的 docstring） |
| felix 上目前：camd pid 94302（`board-wt` 的 venv，由 `~/tmp/sp2/camd.command` 在 Terminal.app 內起）；camsrv pid 65180；skiplanding pid 93979；legs daemon pid 18708（`z-wt`） | `felix 'ps -axo pid,etime,command \| grep …'`（本次唯讀執行） |

### 5.2 camsrv：`felix:~/tmp/camsrv.py`（47 行，不在 repo）

埠 8750，惰性開 `cv2.VideoCapture(i)`（`/cam/<i>.jpg`、`/stream/<i>` 10 fps）。repo 裡（不計本計畫 `docs/unify-plan/` 與 `.claude/worktrees/` 副本）唯一的引用是 `docs/entrypoints.md:28`。

### 5.3 視覺函式庫

- `UsbSource`／`VisionSensor` 實作 `Sensor` 介面（`update()`、`idle_until()`、`stop()`、`report()`）：`vision/sensor.py:73-92`；讀取迴圈在自己的執行緒（`:110-120`）；相機死掉會在下一次 `update()` 拋 `RuntimeError`（`:75-76`）。
- `vision/cli.py:27-36`（`parse`）只認 `sim|usb:<i>|video:<f>`；`host/livestate.py:25-33` 只給模擬的 `Live` 用。
- `pick_camera`：`--camera` 是 argv 最後一個時 `argv[i + 1]` 拋 `IndexError`：`host/livestate.py:46`。
- `VisionSensor` 的時鐘錨定邏輯在 `_anchor`（`vision/sensor.py:132-150`），`JUMP_S = 0.1`（`:35`）。
- 球偵測的 decoys 來自 host 對板子姿態的信念：`vision/sensor.py:166-168`、`vision/markers.py` 的 `decoys(cam, R, x_mm)`。

### 5.4 板子校準流程

- **`host/cal/boardcal.py`（242 行）**：`th_q`（`:48-50`）重複 `host/legs/safety.py:36-37`；`Still` 帶 legsd 的 `theta` 再導出 `q`（`:53-63`）；`ticks`（`:70-80`）、`retime`（`:83-96`）、`stills`（`:99-129`）；`lens` 寫 `intrinsics.json`（`:210`）；`selfcal` 寫 `boardcal.json`（`:236`，10 個參數、**不含 z**）、`zero.json`（`:237`），並印 `lg zero` 文字（`:238`；`zero_commands` `:191-194`）；沒有影格時 `sts[0]` 會 `IndexError`（`:221-224` 與 `first_guess` `:140`）；`Target(... marker=0.75 * a.square)`（`:207`）。
- **`host/cal/boardfit.py`**：`BoardCal`（10 個 `NAMES`）、`to_json`／`from_json`（`:64-74`）、`save`／`load`（`:76-81`）；`from plant.camera import Camera`（`:27`）。
- **`host/cal/boardhome.py`**：`TURN` 又一份重複（`:43`）；CLI 把 `ASSETS/rig.json` 寫死；`legs()` 回傳 `LegRead.truth`（crank 弧度，host q 座標系，`:77-100`），剛好是 `rezero` 要的輸入（`host/cal/rezero.py:61-63`）。
- **`host/cal/boardrun.py`（202 行）**：`LEGSD, CAMD` 是 tailnet 字面量（`:31`）；`theta_of` 是 theta↔q 對映的第三份（`:61-63`）；用 HTTP 驅動 legsd：`/api/start`（`:109`）、`/api/enable`（`:145`）、`/api/release`（`:170`）；前置檢查（腿離 pose 0 不超過 3°、相機看到至少 12 角）在 `go`（`:128-174`，`:135`、`:137`）；log 寫成目前目錄的 `boardrun-NAME.json`（`:173`）；`HOME_TOL = 0.5`（`:37`）。
- **`host/cal/skipwatch.py`（263 行）**：`Baseline` 沒有 target（`:55-69`）；`Model` 預設 `Target()`（marker 14.6，`vision/target.py:36`）而錄製檔是 14.625（`0.75 * 19.5`）；`fit_baseline` 也用 `Target()`（`:131`）；`grab` 用 HTTP 輪詢 camd `/frame` 與 legsd `/api/status`（`:171-182`）；`check --apply` 對**一張**照片的每條 bad 腿跑 `lg zero`，包括不是整齒的 "MOVED"（`:219-236`、`correction` `:113-116`）；`lg()` 用 ssh（`:211-216`）。
- **`ident/skiplanding.py`（107 行）**：`due()`（`:35-43`）、`same_skip()`（`:46-49`）、第二張照片規則（`landing` `:52-68`）、0.5 s 輪詢 legsd（`run` `:71-91`）、log `~/tmp/sp2/board/skiplog.jsonl`（`:32`）。

### 5.5 主機端的消費者

- `host/served/realsession.py:195-211`（`_balance`）：`Camera(p.rig)`（名目）、`KFSpec()`（預設）、`lag(self.ball)`（名目）；沒有任何擬合結果被讀。
- `ident/apply.py` 的 `Applied`：只被 `ident/*` 與測試匯入（`ident/sessions.py:14`、`ident/bringup.py:189`、`ident/step_ball.py:96`、`ident/dryrun.py:48,77`、`ident/step_validate.py:14`、`tests/test_ident_bringup.py:12`）；`host/` 沒有 importer。
- **零點來源與 PLACEHOLDERS 表互相矛盾**：`level` **或** `level-final` done 就取 zero（`ident/apply.py:65`），但 PLACEHOLDERS 寫的是 `level-final` 才取代它（`:27`）。
- `ident/latency.py`：`track(run, ik, trim=None)` 接受 trim（`:29-39`），但 `estimate` 呼叫 `track(run, ik)` 沒傳（`:54`）；呼叫者 `ident/step_drive.py:129`、`ident/validate.py:68`。
- `host/cal/rezero.py:61-99`：`rezero(session, truth, legs, path, keep_fraction)`；`on` 時先 stop（`:70-78`）；非 `off|stopped` 拒絕（`:80-81`）；最多 3 輪 `_still`（`STILL = 0.05°`，`:30`、`:51-58`）→ `plan` → `m.origin(k_of)` → 重讀（`TOLERANCE = 1°`，`:31`、`:92-93`）→ `_calib.save` 與 `host.cal`（`:94-97`）。它不在 closure 內。

### 5.6 擁有者、動詞與租約

- `host/policy.py:35`：`REAL_POLICY.free = {("power","stop")}`；`:27` `with_action = {power, sim}`；`:49` `KINDS`；`host/served/realcmd.py:36-41`：`leads()` 現在要求 `lease.holder == page`（P1.3 才改成 `holder in (None, page)`）；`:64-86`：`run` 的分派，`mode` 只收 `idle`（`:72-74`），沒有 `cal` 型別。
- `host/served/realcmd.py:47`（`_no` 內 `live._out(refused(msg, why, page))`，`refused` 於 `:41`）：拒絕訊息的底層形狀是 `live._out({"type":"refused","to":page,"re":kind,…})`（`host/policy.py:81`），`cal` 的答覆沿用這個形狀。
- `host/served/reallive.py`（288 行）：每個執行緒都包 `_guarded`（`:171-178`），任何一個死掉整個 session 結束（`_die` `:179`）；`_frames` 在 `:198`。
- `host/worker.py`（263 行）：`class Worker(factory, *args, qos=DEFAULT)`（`:91-92`），持久的 spawn 子行程、build-once、`call/cancel/progress`（檔頭 `:1-40`）；是「吃 GIL 的工作不放在 hub 位址空間」的先例。
- `host/server.py:112-114`：`X.add_routes(app)` 模式（`inspect`、`place`、`simulate`）。

### 5.7 關鍵架構事實（設計稿 F2、F3、F10，皆已對程式碼核對）

- **F2**：`plant/camera.py:30` 是 `import mujoco`；`host/cal/boardfit.py:27`、`host/cal/skipwatch.py:36` 都 import `plant.camera`。→ 視覺數學不能在真機 hub 的位址空間跑（D6：真機路徑不載入 mujoco；`tests/test_real_no_sim_imports.py:10` 的 `MODULES` 守這件事），首次呼叫的 numba JIT 也會卡住 tick。
- **F3**：`plant/camera.py`、`balance/kin.py`、`plant/sensor.py` 在 155 檔簽章 closure 內，P3 動到的其他檔案都在 closure 外（`tools/closure-guard.py:19`：ROOTS 為 `rl/fit.py`、`host/delivery.py`、`space/limits.py`、`twin/build.py`）。→ 不在 `Camera`、`Frame` 加欄位；鏡頭映射做成 `RemoteSensor` 的 `px_map` 掛鉤。
- **F10**：hwc/1 對未知訊息型別與頂層 key 一律放行（`hw-console/hwc/schema/wire.schema.json:5` 的 description）；free 指令不取租約（`hw-console/hwc/serve/lease.py` 的 `_free`）。→ `cal` 型別、frame 的 `cal` 區塊、讀取動詞都**不需要改 hw-console**。

### 5.8 felix 資料（唯讀）

| 路徑 | 內容 | 指令 |
|---|---|---|
| `~/tmp/sp2/board/` | `plate1 plate2 skip-baseline.json skiplanding.out skiplog.jsonl`（沒有 `runs/` 子目錄） | `felix ls ~/tmp/sp2/board` |
| `plate1`、`plate2` | 各 160、161 個項目：`info.json`、`rows.jsonl`、PNG；**沒有 `runs/`**。但 `skipwatch.recording` 讀 `<d>/runs/*.jsonl`（`host/cal/skipwatch.py:157-163`） | `felix ls ~/tmp/sp2/board/plate1` |
| `skip-baseline.json` | keys `cam, board, rod_mm, intr, rms_px, stills`；`rms_px` 0.646；`stills` 38；`cam` = `[-0.113,-1.478,-0.988,-2.110,3.224,-240.015]`；`board` = `[0.062,0.209,-120.377,-0.00915]`；`rod_mm` = `[9.32,0.49,4.33,3.13,5.60,7.49]`；`intr.rms` 0.6926、`intr.views` 40 | `felix python3 -c …` |
| `skiplog.jsonl` | 一行：state `off`，`e_deg` 最大 \|−0.549\|，rms 0.527 px，62 角，action `ok` | `felix tail -2 ~/tmp/sp2/board/skiplog.jsonl` |
| `calibration.current.json` | 扁平 7 key；`meta.signed_off: true`；`meta.measured: false`（布林，`ident/calfile.py:177` 期待 list，`{*False}` 會 `TypeError`：R10）；`sign` 全 `+1`「NOT measured」 | `felix cat` |
| launchctl | 只有 `com.stewart2.twin` | `felix launchctl list \| grep -i stewart` |

**兩個直接影響計畫的數字**：

- **3 重孿生**（F7）：基準的相機 `turn_z` = −240.015°、板子 yaw = −120.377°。`boardcal.first_guess` 的註解明說這個孿生會把各腿的零點轉「兩格」（`host/cal/boardcal.py:140-146`）。→ 新增安全閘：任何 board model／proposal 的 `|place_yaw| > 5°` 標 `twin_suspect`，禁止套用零點，skip 監視只回報。
- **鏡頭品質**（F8）：rms 0.6926 px（40 張），倉庫自己的「好」門檻約 0.3 px（`vision/intrinsics.py:11`）。→ 匯入時標 `quality: warn`，建議重錄（U-P3-3）。

---

## 6. 目標設計

### 6.1 行程與資料流（全在 felix）

```
page (control.html, Calibrate 工作區) ──/ws hwc/1 + 租約──┐
agent (host.client cal …) ─────────────/ws hwc/1 + 租約──┤
                                                         ▼
   com.stewart2.real : host.server --machine real:<dev> (RealLive)
     ├─ host/calverbs.py     cal.* 分派（command 執行緒）
     ├─ host/cal/boardrec.py     calrun.board.record：位姿計畫 → rig 軌跡 run + camd 錄製
     ├─ host/cal/skipmonitor.py  選用執行緒（不是 _guarded 致命）
     ├─ host/applied.py      open 時載入；供 mode 使用（P5）
     ├─ host/camera/camproxy.py     GET /api/camera/{status,snap,stream} → camd（loopback）
     ├─ Worker("host.camera.visionwork:VisionWork")  judge／rehome 的數學（mujoco+numba，子行程）
     └─ lane 工作（tools/lane.sh）lens／selfcal／baseline 擬合 → CalStore
                │ UDS ~/sp2-state/run/camd.sock（JSON lines，球偵測頭）
                ▼
   com.stewart2.camd : vision.camd（唯一相機擁有者；TCC）
     grab 執行緒 → TapSource fan-out → BoardHead（ChArUco ≤ MAX_FPS、錄製）
                                     → BallHead （VisionSensor，每個訂閱者一個）
     HTTP 127.0.0.1:8751（/status /frame /snap /stream /record /stop /profile）
```

- camd **沒有 tailnet 監聽**；頁面只透過 hub 的代理看相機，受 `hwc.serve.access` 白名單管。兩個對外的門變一個。
- camd **不讀也不寫校準，也不讀機器狀態**（F6：`boardcal.retime` 已經用 wall 時間把 legs 的 run tick 對到每一幀，`host/cal/boardcal.py:83-96`；測試 `test_retime_takes_theta_from_the_ticks_inside_a_run` 在 `tests/test_ident_boardcal.py:102`）。依賴方向只有一個：hub → camd。這與 `02-architecture.md` ADR-07「camd 用唯讀 `/ws` 問 real hub」**相反**，見 §13 差異 2。
- 模擬 hub（`:8730`）維持 `Sensor.drawn`（`host/live.py:172`）；真機 hub 用 `RemoteSensor`。兩者介面相同，所以每個 mode 在 sim 與 real 走同一條取影格程式碼。

### 6.2 校準 store 新增的段落

全部經 `CalStore.update(actor, reason, fn, expect_rev)` 寫入（P0.1），每次寫入都會快照歷史。單位：mm、deg；rad 處會標明。

```jsonc
"lens": {                        // actor "boardcal:lens"
  "K": [[fx,0,cx],[0,fy,cy],[0,0,1]], "dist": [k1,k2,p1,p2,k3], "size": [1280,960],
  "rms": 0.6926, "views": 40, "through_cover": true,
  "quality": "good" | "warn",    // good 若且唯若 rms <= LENS_GOOD (0.3)
  "sha": "<sha256 of canonical {K,dist,size,through_cover}>", "rec": "lens1" | "imported:skip-baseline", "at": "ISO"
},
"board": {
  "target": {"squares": [12,9], "square": 19.5, "marker": 14.625, "surface": "top"},
  "selfcal": {                   // actor "boardcal:selfcal"（相機 6 + 板子 4 + z 6）
    "params": {"eye_x":…, …, "scale":…}, "sd": {…}, "z_rad": [6], "z_sd_rad": [6],
    "rms_px": …, "per_still_px": […], "stills": 38, "recs": ["plate1","plate2"],
    "lens_sha": "…", "rig_sha": "…", "basis": {"rev": 12, "turns": [6], "zero": [6]},
    "twin_suspect": false, "noise_px": …, "at": "…"
  },
  "zero_proposal": {             // 與 selfcal 同時寫入，被 calrun.zero.apply{source:"board"} 消費
    "z_rad": [6], "sd_rad": [6], "from_rev": 13, "basis": {…},
    "applied_rev": null | int, "twin_suspect": false
  },
  "model": {                     // actor "skipwatch:baseline"（相機 6 + 板子 4 + 連桿 6，zero 固定）
    "cam": [6], "board": [4], "rod_mm": [6], "rms_px": …, "stills": …, "recs": […],
    "lens_sha": "…", "rig_sha": "…", "basis": {"rev": …, "turns": [6], "zero": [6]},
    "twin_suspect": bool, "stale": null | "why", "at": "…"
  }
},
"steps": { "lens": {…}, "board": {…}, "baseline": {…} }   // 沿用 calfile 的 provenance 格式（status, seq, at, mode, runs, estimator, values, gate）
```

**規則**：

1. **每個用途一份相機與板子位置估計**。`selfcal` 的目的是產出 `zero_proposal`；`model` 是 skip 監視與主機相機用的。對新錄製檔跑 selfcal 會把 `model.stale = "selfcal@rev N"`（決定 D-P3-4）。
2. **基準（basis）**：proposal 或 model 只有在 store 目前的 `(turns, zero)` 等於它的 `basis` 時有效。別的 actor 寫了 host key 會讓 `model.stale` 被設、未套用的 proposal 失效。**唯一的例外**：`skipmonitor` 修復整齒 skip，這是在恢復物理關係，所以同一次 update 內重設 `model.basis`。
3. **孿生閘**：`twin_suspect = abs(place_yaw_deg) > TWIN_YAW_DEG`（5°）。理由：板子是定位在座上的，沒有轉角（`host/cal/boardcal.py:140-146`；`vision/backing.py` 的定位孔與長槽）。
4. **`rig_sha`** 必須等於執行中 rig 的 sha（P0.6 的戳記檢查）；不一致就拒絕使用，訊息要指名 rig 檔。
5. `LENS_GOOD = 0.3` 是**新常數**（現在只存在於 `vision/intrinsics.py:11` 的 docstring 文字，沒有程式常數）；P3.4 在 `vision/intrinsics.py` 加上。

### 6.3 動詞表（餵給 P1.2 的 `VERBS`）

> **列、參數、租約、CLI 的唯一權威是 [`12-verb-catalog.md`](12-verb-catalog.md) §3.5**（00-R4）。校準動詞分兩個 type：觀察類 `cal`（status、history、diff、next、plan、skip.check；不 drives、免租約）與寫入／驅動類 `calrun`（zero.apply、trim、current、signoff、restore、record、lens.record、board.record、fit、skip.watch、step.run；drives、要租約）——06 V4 的提議就此定案，`test_type_level_flags_are_uniform` 守住。下表只保留**效果**欄，參數與 CLI 不再在此重寫。

線上格式：`{"type":"cal"|"calrun","action":"<a>","id":"<client id>", …參數}`。

- **答覆**：`{"type":"cal","re":"<a>","id":…,"to":page,"ok":true,"data":{…}}`。
- **拒絕**：沿用既有的 `refused`，`re:"cal"`／`re:"calrun"` 並帶 `action`（`cal`、`calrun` 都在 `with_action` 與 `refusal_action`，由 `host/verbtable.py` 推導；機制見 `host/policy.py:27-28`、`:80-82`）。
- 長工作答 `ok:true,"data":{"job":"<jid>"}`，進度之後經 `frame.cal.job` 到達。

| type.action | 狀態／rig 條件 | 效果 |
|---|---|---|
| `cal.status` | 任何 | §6.4 文件 |
| `cal.history` | 任何 | `[{rev,at,actor,reason,changed}]` |
| `cal.diff` | 任何 | `{key:[old,new]}` |
| `cal.next` | 任何 | `{step,title,human,gate}`（`CalFile.next_step`，`ident/calfile.py:194`） |
| `cal.plan` | 任何 | 板子位姿計畫（姿態、theta、秒數、峰值） |
| `calrun.zero.apply` | off／stopped（on 先 stopped，由 rezero 處理） | rig rezero，見 P3.5 |
| `calrun.trim` | on／stopped；crank-level rig | 經 store 的 trim |
| `calrun.current` | off | `current_ma` |
| `calrun.signoff` | 任何 | P0.4 的 sign-off 紀錄（`by` = 頁面或 client label） |
| `calrun.restore` | off | 新 rev = 舊快照（P0.1 `restore`） |
| `calrun.lens.record` | 任何（手持板子） | camd 鏡頭錄製 |
| `calrun.board.record` | off／on／stopped，腿離 pose 0 不超過 3° | P3.6：驅動計畫 + 錄製；結束時在 pose 0 放開 |
| `calrun.fit` | 任何 | lane 工作；寫 store；進度 |
| `cal.skip.check` | 靜止時 | 取兩張照片、判定、回傳；**從不寫入** |
| `calrun.skip.watch` | 任何 | 監視開關；`apply` 要求 `on` 且 model 不 stale、不 twin |
| `calrun.step.run` | 任何 | 對錄好的 run 做 bring-up 分析（lane 工作） |
| `calrun.record` | 依 step（13 §B） | 經 RealLive 錄 bring-up 步驟、寫 tape、`Run.from_tape` 匯出分析器要的檔（P3.5c） |

`Stop`、`stopScript` 維持免租約（P1.3）。執行中的 `board.record` 屬於 `DRIVES`，所以 Stop 或 Release 會中止它；租約被其頁面丟掉時由 watchdog 結束（`host/served/reallive.py` 的 `_watch`，`:253-264`）。

### 6.4 `cal.status` 文件與 `frame.cal`

`status.data`：

```
{rev, path, sha, kind, legacy, signed: {ok, why, legacy}, steps: {name: status},
 host: {legmap, sign, turns, zero_deg, current_ma}, rig: {sha_ok, crank_mm},
 limits: {lens_good, board_rms_max, sd_max_deg, twin_yaw_deg},
 lens: {rms, views, quality, at} | null,
 board: {model: {rms_px, stills, stale, twin_suspect, basis_ok} | null,
         proposal: {z_deg, sd_deg, rms_px, basis_ok, twin_suspect, applied_rev} | null},
 skip: {on, apply, last: {at, action, e_deg, rms_px} | null},
 camd: {state, profile, fps, corners, recording},
 placeholders: {name: why}}
```

`limits` 區塊是 P3.8 加的（見規則 6：網頁 JS 不得寫死門檻）。

`frame.cal`（頂層，**只在變動時送**）：`{rev, signed, skip:{on,apply,last_action}, camd:{state,fps,corners}, job:{id,step,stage,fraction,error}|null}`。由於「只在變動時送」，晚加入的頁面會漏掉目前狀態，所以頁面進入 Calibrate 工作區時**一律先問一次 `cal.status`**，之後每次 `frame.cal.rev` 變動再問（決定：以一個簡單規則取代週期性重送）。`machineInfo.calibration` 維持 P1.5 的 `{sha, rev, path, legacy}`。

### 6.5 camd 協定

**HTTP，127.0.0.1:8751**（只給 hub 與本機工具）：

| 路徑 | 行為 |
|---|---|
| `GET /status` | 200 JSON；相機死亡時 **503** `{camera:"dead", error}` |
| `GET /frame` | 最新角點 `{mono, wall, ids, px}`；沒有則 503 |
| `GET /snap` | 畫了角點的 JPEG；沒有影格 503 |
| `GET /stream` | MJPEG，≤ `STREAM_FPS` 5、縮成 640×480、品質 70；最多 3 個客戶端，第 4 個 503 |
| `POST /record {name, mode:"plate"\|"lens", seconds}` | 201；忙或名稱已存在 409；輸入錯 400 |
| `POST /stop` | 停止錄製 |
| `POST /profile {name:"board"\|"ball"}` | 重開裝置；錄製中 409 |

`/record`、`/stop`、`/profile` 用 POST + JSON body，GET 這些路徑回 405。

**UDS `~/sp2-state/run/camd.sock`**（權限 0600，球偵測頭），換行分隔 JSON：

- 客戶端送 `{"op":"subscribe","head":"ball","spec":{DetectorSpec 欄位},"f":…,"center":[cx,cy],"stamp_lag":s,"queue":16}`。
- camd 答 `{"op":"ok","info":{…UsbSource.info},"clock":"monotonic"}`，之後每幀一行 `{"k","t","ready","px":[u,v]|null,"d_px":…|null,"conf":…,"mode":"track"|"acquire","drop_q","drop_drv"}`；每 0.2 s 送 `{"op":"hb","mono"}`。
- 關閉 socket 即取消訂閱；最後一個球訂閱者離開，camd 回到 board profile。

**錄製檔**（`paths.board_dir()/<name>/`）：

- `rows.jsonl` 每幀：`{k, mono, t, wall, ids, px, img}`。`theta`、`state` 移除（F6），新增 `mono`。
- `info.json`：相機、target、started（mono 與 wall）、seconds。
- `link.json`，由 hub 的 `boardrec` 寫入：`{runs:[tape 路徑], plan, scale, rig_sha, calib_rev, basis, ended}`。

---

## 7. 步驟總覽與順序

```
P3.1 純函式單一來源 ─┬─ P3.2a tap+camd 監督+http ─ P3.2b uds+camproxy ─ P3.3 RemoteSensor ─┐
                     │                                                                     │
                     └─ P3.4 視覺擬合寫 store（需 P0）─┬─ P3.5a 動詞核心（需 P0/P1.2/P1.3/P1.5/P1.7）─ P3.5b jobs+client
                                                       │        └─ P3.6 calrun.board.record ──┐
                                                       │        └─ P3.7a/b skip 監視 ──────┤
                                                       └─ P3.9 host/applied.py ────────────┤
                                                                      P3.8 Calibrate 工作區（需 P1.6、P3.5、P3.2）
                                                                                           ▼
                                                              P3.10 felix 切換（需 P1.10、P4.2、P3.1–P3.9 已部署；使用者在場）
                                                                                           ▼
                                                              P3.11 估計器統一（決策閘；不擋 P5）
```

**每個步驟共通的合併閘**（02-architecture §8.3 與 CLAUDE.md 鐵律 8）：

1. `npm run lint`（ruff + tsc + basedpyright）。
2. `npm run test:changed`（已會送 felix）。
3. `uv run python tools/closure-guard.py` 必須是 `0 in it`。
4. `tests/test_repo_rules.py`（300 行規則）與 lint 一起跑（記憶：pre-push-repo-rules）。
5. 新的 pytest 檔案必須 import 它測試的模組，這樣 `test:changed` 的距離 1 選擇才會選到。
6. emu 整合測試與任何超過約 10 s 的工作，一律 `sh tools/run.sh [-m GB] <n> <指令>`（背景，送 felix），不在 oscar 長跑。
7. 每個 commit 完立刻 `git push`（記憶：push-every-commit）。
8. 每個檔案 ≤ 300 行。

**每步預設回退**：`git revert <sha>` 再 push，然後 `deploy-felix.sh <svc> <prev>`（P4.2，07 §8.6）部署回去；有資料回退的步驟另外寫。

---

## 8. 步驟細節

### P3.1 純函式的單一來源：target、theta↔q、Still 用 q

**依賴**：P1.7（`host/crankrig/crankmap.py` 是 `host/legs/safety.py` 改名）。P1.7 還沒落地就從 `host/legs/safety.py:36-41` 匯入，讓 P1.7 的改名帶過去。

| 動作 | 檔案 | 內容 |
|---|---|---|
| 改 | `vision/target.py:33-39` | `MARKER_RATIO = 0.75`；`marker: float \| None = None`；`__post_init__` 內若為 `None` 則 `object.__setattr__(self, "marker", MARKER_RATIO * self.square)`（`Target` 是 `frozen=True`，`:32`）。`Target()` 於是得 14.625；JSON 裡有顯式 marker 的舊檔照常載入 |
| 改 | `vision/camd.py:211`、`host/cal/boardcal.py:207`、`vision/backing.py:118`、`vision/target.py:115` | 刪 `0.75 * …` 字面量，改 `Target(square=a.square)` |
| 改 | `host/cal/boardcal.py` | 刪 `th_q`（`:48-50`）；`Still` 改為 `Still(t, q: np.ndarray rad, ids, px, frames)`（`:53-63`，刪 `theta` 欄與 `q` property）；新增 `rows_q(rows)`：把 legsd `theta` 列用 `limits.th_q` 轉成 `q`（rad，6 個），hub 的列直接帶 `q`；`stills()`（`:99-129`）改在 `np.degrees(\|Δq\|)` 上比 `STILL_DEG`（\|dθ\| = \|dq\|，行為與現況相同） |
| 改 | `host/cal/boardrun.py:61-63` | 刪 `theta_of`，改用 `limits.q_th` |
| 改 | `host/cal/skipwatch.py` | `Baseline`（`:55-69`）加 `target: dict`（存 `asdict(Target)`；載入時缺 key 視為 `Target()`）；`Model(rig, bl)`（`:84`）改用 `Target(**bl.target)`；`fit_baseline(rig, recs, target)`（`:129-131`） |
| 改 | `host/cal/boardhome.py:43` | `TURN` 改 `from host.cal.rezero import TURN`（P0.6 之後改 `host.cal.calib.TURN`） |
| 改 | `tests/test_ident_boardcal.py:20-22` | 測試輔助 `_theta` 的 docstring 與 `BC.stills(BC.load(tmp))` 改為 `BC.stills(BC.rows_q(BC.load(tmp)))` |

**函式與行為**：`rows_q(rows) -> list[dict]`：每列的 `theta`（度，legsd）以 `limits.th_q(i, th)` 轉成 `q`（rad）；沒有 `theta` 的列不動（`stills()` 本來就會跳過沒有 `theta`／`q` 的列，`:116-119`）。`retime`（`:83-96`）仍輸出 `theta`（來源是 legs 的 `run-*.jsonl` tick，格式相容），之後再過 `rows_q`。

**測試**（新增或改）：

- `tests/test_vision_board.py::test_marker_is_three_quarters_of_the_square_by_default`：`Target(square=19.5).marker == 14.625`；顯式 `marker=14.6` 被保留。
- `tests/test_ident_boardcal.py::test_still_q_from_theta_matches_legs_limits`：6 條腿，`rows_q` 的結果等於 `limits.th_q`。
- `tests/test_ident_skipwatch.py::test_baseline_carries_its_target`：往返保留 `square`、`marker`；沒有 `target` key 的舊檔載入後是 `Target()`。
- `tests/test_repo_rules.py::test_single_marker_ratio`：`rg "0\.75 \*"` 在 `vision/ ident/` 底下只命中 `vision/target.py`。
- 既有 `tests/test_ident_boardcal.py::test_selfcal_finds_the_zero_with_nothing_trusted`（`:52-61`）**必須用同樣的容差通過**：z 誤差 < 0.1°、rms < 0.1 px、sd < 0.05°。

**驗收**：上面的測試綠燈；`rg "def th_q\|def theta_of\|16 - th"` 只命中 `host/crankrig/crankmap.py`（或 P1.7 前的 `host/legs/safety.py`）；closure-guard `0 in it`。

**commit 邊界**：一個 commit。**回退**：revert；資料面無影響（舊 baseline 檔沒有 `target` key 仍可載入）。

---

### P3.2 camd 變成受監督的感測器服務

拆成兩個 commit：**P3.2a**（tap、camd 監督、HTTP）與 **P3.2b**（UDS、camproxy）。

**P3.2a 檔案**

| 動作 | 檔案（行數上限） | 內容 |
|---|---|---|
| 新增 | `vision/tap.py`（≤ 80） | `class TapSource(Source)`：`put(g: Grab)` 由 grab 執行緒呼叫，只保留最新一幀（`deque(maxlen=1)` 加 `Condition`）；`read()` 阻塞到有比上次更新的影格或來源關閉；`virtual = False`；`now() = time.monotonic`；`info` 同相機。**每個消費者一個 TapSource**，慢的頭不會拖慢別的頭 |
| 改 | `vision/camd.py`（≤ 220） | `Camd(open_src, target, max_fps)`、頭、錄製、監督、`main`。見下 |
| 新增 | `vision/camd_http.py`（≤ 200） | HTTP handler、狀態碼、`/stream`；`serve(camd, bind="127.0.0.1", port=paths.endpoint("camd").port)` |
| 改 | `vision/camd.py:52-58` 等 | 刪 `legs_status`、`LEGSD`（`:44`）、`record` 裡的 `legs_status()`（`:132`）、`status` 裡的 `"legs"`（`:148`） |

**`Camd` 的行為**

- `open_src(profile) -> UsbSource` 沿用 `open_camera`（`:61-70`）。`PROFILES = {"board": dict(fps=30.0), "ball": dict(fps=120.0)}`。
- `_grab()` 包 try/except（`CameraError` 與一般 `Exception`）：出錯時設 `self.dead = repr(e)`、關閉所有 TapSource、設 `self.exit = EXIT_DEAD = 3`。`main` 每 0.2 s 輪詢 `self.exit`，看到就 `os._exit(3)`，讓 launchd 的 `KeepAlive` 重啟（`ThrottleInterval 10`，P4.2 範本）。
- `_work()`（板子頭）：每幀 try/except；例外計入 `self.errors`、留 `self.error_last`、迴圈繼續。從自己的 TapSource 讀。`self.last`、`self.rec` 的每次寫入都在 `self.lock` 之下。偵測節奏不變：錄製中或被看（`watched`）時用 `period`，否則 1/s（`:97-98`）。
- `snap()`（`:157-167`）改用**另一個**偵測器實例（HTTP 這邊建一次 `detector(self.target)`），不再與 `_work` 共用同一個偵測器物件。
- `record(name, mode, seconds)`：`seconds` 必須是有限值且在 `(0, 600]`，否則 `BadRequest`；名稱必須符合 `^[a-z0-9_-]{1,40}$`；目錄 `paths.board_dir()/name`；rows 為 `{k, mono, t, wall, ids, px, img}`。
- `set_profile(name)`：錄製中拒絕；關來源、重開、重啟 grab 執行緒；重開失敗走 dead 路徑（exit 3）。
- `health() -> dict`：`{camera: "ok"|"dead", error, profile, fps, frames, corners, of, recording, errors, subscribers}`。
- `NICE = 10` 保留；`camd.command` 的 `nice -n 19` 隨 launchd 範本（P3.10）消失，所以有效 nice 變成 10，如常數本意。`cv2.setNumThreads(1)` 保留。

**P3.2b 檔案**

| 動作 | 檔案 | 內容 |
|---|---|---|
| 新增 | `vision/camd_uds.py`（≤ 150） | `UdsServer(camd, path)` 實作 §6.5 的訂閱協定。每個訂閱者：`VisionSensor(TapSource, cam=_Pinhole(f, w, h), detector=Detector(DetectorSpec(**spec), f, center), clock=None, stamp_lag, autostart=True)` 加一個寫出執行緒，把 `update()` 的結果轉成 JSON 行。`VisionSensor` 本身**不改**（`vision/sensor.py`）；`_Pinhole` 是只有 `f`、`w`、`h` 的小命名空間（`Detector` 與 sensor 只讀這三個，`vision/sensor.py:45`）。第一個訂閱者切到 `ball` profile，最後一個離開切回；錄製中切換則拒絕訂閱：`{"op":"error","why":"recording"}` |
| 新增 | `host/camera/camproxy.py`（≤ 120） | `add_routes(app)`；`GET /api/camera/status`（camd `/status` 的 JSON，連不上回 503 `{camera:"down"}`）、`GET /api/camera/snap`、`GET /api/camera/stream`（aiohttp `StreamResponse` 的 chunked pass-through，經 loopback HTTP 連 camd；**proxy 只轉固定的降頻流 camd `/stream?fps=10&w=640`**，不接受頁面帶參數；同時最多 2 個串流客戶端，00-R10）；`health()`：連 camd 取狀態並**快取 1 s**，供 `calverbs.status` 與 `frame.cal` 使用 |
| 改 | `host/server.py:112-114` 之後 | 加一行 `camproxy.add_routes(app)` |
| 改 | `core/paths.py`（P4.1） | `camd_sock()`、`board_dir()`、endpoint `camd: {"http": "127.0.0.1:8751", "uds": "run/camd.sock"}` |

**測試**（pytest，不需要相機）

`tests/test_camd.py`（用 `FakeSrc`，一個可編排 `read()` 序列的假來源）：

- `test_grab_failure_reports_dead_and_exits`：五次 `None` 之後一個 `CameraError` → 1.0 s 內 `health()["camera"] == "dead"` 且 `camd.exit == 3`。
- `test_board_head_survives_a_detector_exception`：偵測器拋一次 → `errors == 1`，下一幀仍被偵測。
- `test_record_seconds_bounded`：NaN、inf、0、601 → `BadRequest`；600 → ok。
- `test_http_status_codes`（用 `camd_http` 在臨時埠）：死亡 → 503；忙時再 record → 409；壞名稱 → 400；GET `/record` → 405；沒影格時 `/snap` → 503。
- `test_rows_carry_mono_and_no_legs_state`：`"theta" not in row and "mono" in row`。
- `test_two_taps_never_block_each_other`：一個消費者睡 1 s，另一個在 30 幀中仍拿到 ≥ 25 幀。
- `test_profile_switch_refused_while_recording`。
- `test_recordings_are_never_overwritten`：由 `tests/test_ident_boardcal.py::test_camd_logs_rows_with_the_legs_and_never_overwrites`（`:77-99`）搬來，去掉 legs 狀態的斷言（那個測試目前還 `monkeypatch camd.OUT` 並呼叫 `camd.legs_status`，這兩者都會消失）。

`tests/test_camd_uds.py`：

- `test_subscribe_streams_frames_with_monotonic_stamps`：用 `tests/test_vision_sensor.py` 的 `VideoSource` 短片 fixture，`t` 不遞減、`ready ≥ t`。
- `test_last_unsubscribe_returns_to_board_profile`。

`tests/test_camproxy.py`（aiohttp test client + 假 camd）：`test_proxy_returns_503_when_camd_down`、`test_proxy_streams_bytes`。

**驗收**

- 以上全綠；`rg "ctl/status.txt\|LEGSD\|legs_status" vision/` 無結果；`vision/camd*.py`、`tap.py` 各 ≤ 300 行。
- **felix 量測在 P3.10 做（這裡不做）**：camd board profile 60 s 平均 ≤ 一顆核心的 60%（`ps -o %cpu`）；hub 的 tick lateness p99（`report()["tick"]`）在 camd 處於 ball profile 時比 camd 停止時增加 ≤ 10%。**加碼**（見 §13 差異 6）：另外量 ball profile（120 fps）時 camd 自己的 CPU；現況註記是 1.3 顆核心（`vision/camd.py:61-63`）。若超過 1 顆核心，ball profile 的 fps 要做成參數（`--ball-fps`，預設 120），量測後決定要不要降到 60，寫進 `docs/hardware/camera.md`。
- 無 emu：camd 沒有機器；只靠 fake source 跑測試。

**commit 邊界**：P3.2a 一個、P3.2b 一個。**回退**：revert；felix 上在 P3.10 之前什麼都沒變。

---

### P3.3 `RemoteSensor`：hub 取用 camd 的球偵測頭（Q5 的決定）

**研究結論**（寫進 `docs/hardware/camera.md`）：傳**偵測結果**，不傳影格。

1. **頻寬**：灰階 1280×960 每幀 1.23 MB，120 fps 約 147 MB/s；Python 複製這些資料的成本比偵測還高（追蹤 1.4–1.9 ms，`docs/hardware/camera.md:72`）。
2. **GIL**：在 hub 內偵測會跟 800 Hz tick 搶 GIL（`host/served/realrun.py:46` 的 `sys.setswitchinterval(5e-4)`）。
3. **先驗**：追蹤先驗在 `VisionSensor` 內部（`vision/sensor.py:122-130`），所以跟偵測在同一處。
4. **時鐘**：camd 與 hub 在同一台機器，共用單調時鐘，戳記可直接帶過去。

代價：decoys（`vision/sensor.py:166-168`，需要 host 對板子姿態的信念）不可用；這登記為 R7，P3 只支援 `polarity == "bright"`。

**檔案**

| 動作 | 檔案 | 內容 |
|---|---|---|
| 新增 | `vision/remote.py`（≤ 220） | `class RemoteSensor`，與 `VisionSensor` 同一個介面：`update()`、`idle_until()`、`stop()`／`close`、`wait()`、`report()`、`stamp`。建構子 `RemoteSensor(sock, spec: DetectorSpec, f, w, h, *, stamp_lag=0.0, clock=None, px_map=None, queue_max=16, dead_after=0.5)` |
| 新增 | `vision/clockmap.py`（≤ 60） | `class Anchor`：把 `VisionSensor._anchor`（`vision/sensor.py:132-150`）與 `JUMP_S`（`:35`）抽出，**兩個類別共用**，不留第二份 |
| 改 | `vision/sensor.py` | `_anchor` 改成呼叫 `Anchor`；行為不變 |
| 改 | `vision/cli.py:27-36` | `parse` 另認 `camd` 與 `camd:<socket 路徑>`；`sensor(spec, cam, clock, **o)` 在 `camd` 時回傳 `RemoteSensor`；`DEFAULTS`（`:23-24`）不變 |
| 改 | `host/livestate.py:40-48` | `--camera` 為最後一個 argv 時改拋 `SystemExit("--camera needs a value: sim \| usb:<i> \| video:<f> \| camd[:<sock>]")`（修 `:46` 的 `IndexError`）；幫助文字加 `camd`；`usb:<i>` 在 camd 活著時由 `vision/cli.open_source` 依 `run/camera.owner` 拒絕（P3.2c，13 §A9），所以真機 hub 只能用 `camd` |

**`RemoteSensor` 行為**

- 讀取執行緒把每一行解析成 `plant.sensor.Frame(t, ready, px, NO_TRUTH, d_px=…)`。
- `t = t_camd + offset`，其中 `offset = clock() - time.monotonic()` 每幀取一次，`JUMP_S` 重錨邏輯走 `Anchor`。`ready = clock()`（到達時，也就是 host 拿到影格的時間）。有鏡頭時 `px = px_map(px)`（見 P3.9）。
- 心跳或影格停了 `dead_after` s、或 socket EOF → 設 `self.error`，下一次 `update()` 拋 `RuntimeError("camera stopped: …")`（與 `vision/sensor.py:75-76` 相同契約）。
- `polarity != "bright"` → `ValueError("decoys need the host pose: dark/either is a P5 item (docs/unify-plan P3 R7)")`。
- 模組底部帶 `--probe SECONDS` 的小 CLI（`uv run python -m vision.remote --probe 60`），印出 `report()`，供 P3.10 量測。

**測試**

`tests/test_remote_sensor.py`（對假 camd 的 UDS 伺服器執行緒）：

- `test_frames_in_order_with_capture_stamp`：`t` 不遞減、`t ≤ ready`、數量等於送出數減丟棄數。
- `test_dead_camd_raises_at_next_update`：殺掉伺服器 → `update()` 在 0.6 s 內拋。
- `test_dark_polarity_refused`。
- `test_px_map_applied`。
- `test_clock_jump_reanchors`：用共用的 `Anchor`，斷言 `reanchored == 1`。

`tests/test_vision_live.py::test_the_servers_camera_option_is_taken_out_of_argv_and_checked`（`:54`）加案例：`--camera` 在最後 → `SystemExit`；`camd:/tmp/x.sock` 被接受。

`tests/test_vision_sensor.py`：**不改**；`Anchor` 抽出之後必須維持綠燈，這就是「重構沒改行為」的證據。

**驗收**

- 測試通過。
- felix（P3.10 步驟 6）：用 `uv run python -m vision.remote --probe 60` 量 hub 端 `ready − t` 的 p99，與**同一時段從 camd 的 tap 直接量**的 `ready − t` p99 比較：差 ≤ 2.0 ms；兩個數字寫進 `docs/hardware/camera.md`。**不再**同時開 `vision.snap --camera usb:0`（camd 活著時它會被 `camera.owner` 拒絕，13 §A9；Q5 因此不需要回答）。

**commit 邊界**：一個。**回退**：revert。

---

### P3.4 視覺擬合只經唯一寫入者寫進 store

**依賴**：P0.1 到 P0.6。

**檔案**

| 動作 | 檔案 | 內容 |
|---|---|---|
| 改 | `host/cal/boardcal.py`（目標 ≤ 260 行） | `main` 的步驟：`lens <rec>` → `CalStore.update(actor="boardcal:lens", reason=f"lens from {rec}", fn=set_lens)`；`selfcal <rec…>`：把給定的每個錄製檔的 stills **合併**（所以 felix 的 plate1+plate2 可以一起跑）；`turns <rec>`：只報告、不寫。刪 `zero_commands`（`:191-194`）、`boardcal.json`／`zero.json` 的寫入與 `lg zero` 的印出（`:236-238`）、`intr.save`（`:210`）。輸入是 camd 錄製檔加 `link.json` 的 run tape；`--runs` 保留成舊錄製檔的顯式覆寫 |
| 新增 | `host/cal/boardstore.py`（≤ 150） | 若 `boardcal.py` 超過 300 行就把寫 store 的部分放這裡（**預期會超過**：現在 242 行再加 store 寫入、basis 檢查、twin 檢查）。內容：`set_lens(doc, intr, rec)`、`set_selfcal(doc, …)`、`basis_of(doc)`、`twin_suspect(params)` |
| 改 | `host/cal/boardfit.py:76-81` | 刪 `save`／`load`（檔案 I/O）；`to_json`／`from_json`（`:64-74`）保留，作為 `board.selfcal.params`／`sd` 的編解碼 |
| 改 | `host/cal/skipwatch.py` | `baseline` 子命令寫 `board.model`（`CalStore.update(actor="skipwatch:baseline")`），basis 規則同 selfcal；鏡頭從 store 的 `lens` 段讀（`Baseline.intr` 改成 `lens_sha` 加從 store 讀出的 lens，不複製兩份）；刪 `Baseline.save/load`（`:64-70`）；新增 `Model.from_store(doc, rig)` 取代 `Model(rig, Baseline.load(...))` |
| 改 | `host/cal/boardhome.py:113-130` | CLI 加 `--rig`（現在寫死 `ASSETS / "rig.json"`，`:120`）；`BoardCal` 與 `Intrinsics` 預設從 store（`board.selfcal`、`lens`），仍保留 `--cal`／`--intrinsics` 檔案參數給離線除錯 |
| 改 | `vision/intrinsics.py` | 新增常數 `LENS_GOOD = 0.3`（見 §13 差異 3：現在只有 docstring 文字 `:11`） |
| 抽出 | `ident/calfile.py` | `provenance(step, outcome, mode)`、`step_status(doc, step)` 兩個純函式（P0.2 若已做就直接用），讓 provenance 只有一種格式 |
| 新增 | `tools/visionimport.py`（≤ 150） | 在 felix 跑，唯讀來源：把 `skip-baseline.json` 匯入 store：`lens` ← `intr`（`quality: warn`、`rec: "imported:skip-baseline"`）；`board.model` ← `cam`、`board`、`rod_mm`、`rms_px`、`stills`，`basis: {"rev": null, "imported": true}`、`twin_suspect` 由 yaw 算（felix 這份是 true：−120.4°）、`stale: "imported: basis unknown"`。只經 `CalStore.update(actor="import:skip-baseline")` 寫入，**不移動也不修改來源檔**（D7） |

**行為細節**

- `set_lens` 寫 §6.2 的 `lens` 段，`quality = "good" if rms <= LENS_GOOD else "warn"`，`sha` = `{K, dist, size, through_cover}` 的 canonical JSON 的 sha256。
- `selfcal` 寫：`board.selfcal`、`board.zero_proposal`、`board.target`；若已有 `model`，設 `board.model.stale = f"selfcal@rev {rev}"`；`steps.board` 的 provenance。
- **basis**：以讀 store 當下的 `(rev, turns, zero)` 作為 `expect_rev` 傳入。讀完之後 store 若被改，`update` 拋 `Conflict`，工作失敗、使用者重跑。`basis_ok` 由 `calverbs` 在讀取時**即時計算**，不存。
- **錄製檔自己的 basis** 來自 `link.json.basis`（P3.6）。錄製檔 basis 與 store 目前 basis 不符 → 拒絕擬合：「recording made under rev N; the calibration changed since: record again」（決定 D-P3-5）。
- `noise_px` = 各角點的「每個 still 內逐幀標準差」的中位數，用建構該 still 的原始 rows 算；標籤要寫明這是**角點雜訊，不是球雜訊**。
- `twin_suspect = abs(params["place_yaw"]) > TWIN_YAW_DEG`（5°）。
- 空 stills：現在會落到 `sts[0]` 的 `IndexError`（`host/cal/boardcal.py:221-224`）。改成 `SystemExit("0 stills in …: were the legs held during the recording (link.json runs)?")`，結束碼 2。
- 腳本在進度節點印 `PROGRESS <stage> <fraction>`（P3.5 的 job 讀它）。

**測試**

`tests/test_ident_boardcal.py`：

- 改寫 `test_selfcal_finds_the_zero_with_nothing_trusted`（`:52`）：跑 CLI 路徑寫進臨時 store；斷言 `board.zero_proposal.z_rad` 對隱藏的 z 誤差 < 0.1°，且 `steps.board.status == "done"`。
- `test_selfcal_refuses_a_recording_made_under_another_basis`。
- `test_twin_flagged`：`cam_turn=-120` 的錄製檔（延伸 `_recording(rig, 1, cam_turn=-120.0)`，`:25-49`）加上把板子轉 120° 起算 → `twin_suspect` 為 true。
- `test_empty_stills_exit_2`。
- **刪除** `test_the_zero_commands_carry_legsd_sign`（`:72`）。

其他：

- `tests/test_ident_skipwatch.py::test_baseline_writes_board_model_and_reads_lens_from_store`。
- `tests/test_visionimport.py::test_import_skip_baseline_is_report_only`：`stale` 有設、yaw −120.377 時 `twin_suspect` 為 true、來源檔 sha 不變。
- `tests/test_calstore.py`（P0）加 `test_board_sections_survive_host_save`：`calib.save` 之後 `lens`、`board` byte-identical。
- `tests/test_ident_board.py`（`boardfit`／`boardhome` 的測試）維持綠燈，確認 `save/load` 的刪除沒有人依賴（目前這個檔案沒有呼叫它們）。

**驗收**

- `rg "boardcal.json\|zero.json\|zero_commands\|lg zero" ident/ vision/ host/ tests/` 無結果（`docs/` 由 P4.6 處理）。
- `ls design/out` 看不到測試寫出的 `boardcal.json`。
- `host/cal/boardcal.py`、`host/cal/boardstore.py` 各 ≤ 300 行。

**資料遷移**：`tools/visionimport.py` 在 P3.10 於 felix 跑；舊檔唯讀保留到 P4.5 與 U9。**commit 邊界**：一個（若 P0 尚未合併，P3.4 整體延後）。**回退**：revert；store 段落是加法（P0.1 保留未知 key），不需轉換。

---

### P3.5 校準動詞：agent 與 GUI 共用的一扇門

**拆成兩個 commit**：**P3.5a**（動詞核心、policy、status）與 **P3.5b**（jobs、client）。

**依賴**：P0（CalStore、sign-off、journal）、P1.2（`VERBS`）、P1.3（租約與 client 套件）、P1.5、P1.7。

**檔案**

| 動作 | 檔案 | 內容 |
|---|---|---|
| 擴充 | `host/calverbs.py`（P1.7 建立，04 P1.7；本步擴到 ≤ 280） | `run(live, page, msg)` 依 type 與 `action` 分派。`host/served/realcmd.run`（`:64-86`）的分支擴成 `elif kind in ("cal", "calrun"): calverbs.run(live, page, msg)`（`cal` 觀察、`calrun` 寫入／驅動，12 §3.5） |
| 新增 | `host/cal/caljobs.py`（≤ 150） | job 管理（P3.5b） |
| 新增 | （無；CLI 由 `host/client/cli.py` 自目錄產生，00-R5） | `Client.cal`／`Client.calrun`／`wait_job` 加在 `host/client/api.py` |
| 改 | `host/verbtable.py`（P1.2 的 `VERBS`；**不碰 `host/policy.py`**，00-R4） | 加 12 §3.5 的 `cal.*`（全 free、不 drives）與其餘 `calrun.*`（全 lease、drives）列；`KINDS`、`with_action`、`refusal_action`、`REAL_POLICY.free` 由 `host/verbs.py` 推導，不手改 |
| 改 | `host/served/realframe.py:49-72` | frame 加 `cal` 區塊（有變動才加；來源是 `live` 上的小 view 物件） |
| 改 | sim hub | 註冊相同的讀取動詞；`cal.status` 在 sim 回 `{kind:"sim", …}`（讀模擬校準路徑）；寫入動詞在 sim 拒絕，code 為 `sim_has_no_calibration`（記憶：virtual-machine-fidelity：同樣的動詞、誠實的拒絕） |

**`host/calverbs.py` 的行為**

- **讀取動詞**以 `live._out({"type":"cal","re":a,"id":msg.get("id"),"to":page,"ok":True,"data":…})` 答覆（模式同 `host/served/realcmd.py:81`）。
- `status(live) -> dict` 組出 §6.4 的文件，來源：`CalStore(paths.calibration_path()).read()`、`calib.require_signed`（P0.4）、`calib.check_rig`（P0.6）、純函式 `ident.calfile.step_status(doc, step)`、`camproxy.health()`（快取 1 s）、`live.skip.snapshot()`、`Applied.placeholders()`（P3.9 之前此欄省略）。
- `zero_apply(live, msg)`（核心規則，≤ 60 行）：
  1. `expect_rev` 必須等於 store 的 rev，否則 `ValueError("calibration changed (rev N): look again")`。
  2. `legs` 是 0..5 的非空子集。
  3. 依 source 取 truth：
     - `manual`：`truth = radians(truth_deg)`。
     - `board`：proposal 必須存在、未套用、basis 有效、**不是 `twin_suspect`**、`rms_px ≤ BOARD_RMS_MAX (1.0)`、`max(sd) ≤ radians(0.1)`；然後 `truth = q_cal_now + z`，其中 `q_cal_now = status.q + calib.zero_error`，在 rig 靜止時取得。
     - `skip`：只接受 `live.skip.pending`（兩張照片都同意的決定，P3.7）；結果必須在 10 s 內、各腿自第二張照片以來沒動（每條 \|Δq\| < `rezero.STILL`）、model basis 有效且不是 twin；`truth = q_cal_now + radians(correction)`。
  4. `live.rig.rezero(truth, legs, keep_fraction=msg.get("keep_fraction") is True, actor=f"calrun.zero.apply:{source}", reason=…)`（P1.7 介面，見 §10）：平台 rig 包 `host/cal/rezero.rezero`（`host/cal/rezero.py:61`）與 `host.cal`；crank-level rig 在它的控制執行緒上跑 `LegsRig.zero`。兩者都用 P0.3 的 journal。
  5. 同一個 CalStore update 內：標記 `zero_proposal.applied_rev`（board）、重設 `model.basis`（skip）、或設 `model.stale`（manual 或 board）。
  6. 答覆 rezero 的結果：`{legs, turns, zero, read}`（`host/cal/rezero.py:61-99` 的回傳）。
  - **驗收實例（2026-11-29 實機，P3.5 的 replay 測試以它為 fixture）**：
    - **相機量到的誤差**：`skipwatch check`（skip-baseline，0.52 px）量到 id4 +21.26°，等於 19 個 stage-1 齒（21.375°），不是整圈 22.5°；id2 +3.88°（moved，不是整齒），其餘 ±1°。
    - **怎麼套用**：五條 `lg zero` 一次套全值（`keep_fraction=False`）。若用 `turn` 只保留分數，id4 會留下約 −1.2°；所以 `source: skip` 的修正一律套全值，不走整圈捷徑。
    - **套用後複查**：六腿都在 0.16° 內。
    - **證據檔**：felix `~/tmp/sp2/board/skiplog.jsonl`、`~/tmp/sp2/calibrations/calibration.pre-skipfix-20261129.json`，P3.5 測試要照這筆寫 journal 紀錄。
  - **board 模型（同日教訓）**：只解零點的 selfcal（相機 6、板 4、z 6）會把幾何誤差推進 z 和 scale（實測 scale −0.0285，z 偏到 8°）。正式 `fit` 要用 skip-baseline 的模型：加每腿等效桿長 6 參數，零點固定在已知的 calibration。平台是三重對稱的，板子實際的 yaw 約 −120°、相機約 −240°（板背卡在下一對座上），這是正解，不是錯解。
- `trim`、`current`、`signoff`、`restore`：對 rig 與 store API 的薄包裝。`signoff` 要求 `statement == "wiring checked"`，`by = f"page#{page}"` 或 `claim` 時帶的 client label；`restore` 要求 `off`。
- `lens_record`、`board_record`：見 P3.6。
- `fit`、`step_run`（P3.5b，`host/cal/caljobs.py`）：
  - `Job(step, argv)` 以 `start_new_session=True` 的子行程啟動 `sh tools/lane.sh 1 -m <GB> uv run python -m host.cal.boardcal …`（或 `host.cal.skipwatch baseline`、`ident.bringup <step> --real --dir <cal dir>`；`--analyse` 旗標不存在，`--real` 本身就是「分析錄好的 runs」，`ident/bringup.py:207`），stdout 寫 `paths.logs_dir()/cal-<jid>.log`。
  - 進度來自腳本印的 `PROGRESS <stage> <fraction>`。
  - 同時只能有一個 job；第二個被拒。job 啟動之後不再需要租約。
  - 記憶體數字（`-m`）在 P3.10 以 `/usr/bin/time -l` 量一次，寫進 `caljobs.MEM_GB` 的逐步驟表（坑：`lane-underdeclared`，見 CLAUDE.md「運算」）。
- **數學絕不在 hub 行程內跑**：hub 只 import `ident.calfile`（純）、`host.cal.skiprule`（純）、`host.cal.calstore`、`host.cal.rezero`；這幾個都加進 `tests/test_real_no_sim_imports.py` 的 `MODULES`（該檔 `:10`）。

**`host/client/api.py` 的校準方法（不另立 `host/client/cal.py`）**

- `Client.cal(action, timeout=10, **params) -> dict`：用 uuid `id` 送出，等 `type=="cal" and id==id`，或等標記之後出現的 `re=="cal" and action==action` 拒絕（沿用 `host/client.py:157-175` 的 `command` 模式：先記 `mark = len(self._refused)`，之後只看標記以後的拒絕）。
- 子命令由 `VERBS` 中設了 `cli` 欄位的項目**自動產生**。
- `wait_job(jid)`：追蹤 `frame.cal.job`。

**測試**

`tests/test_calverbs_emu.py`（emu hub，在 felix 經 `tools/run.sh` 跑；頁面端用 `tests/realws.py`，agent 端用 `host.client`）：

- `test_status_reports_rev_and_signoff`
- `test_read_verbs_are_free_without_lease`：頁面 B 在 A 持有租約時仍拿到 `cal.status`。
- `test_zero_apply_requires_lease_and_rev`
- `test_zero_apply_manual_on_emu_reads_truth_within_1deg`
- `test_zero_apply_board_refused_when_twin_or_stale_or_basis_changed`
- `test_signoff_gui_record_shape`：GUI 路徑產出的 signoff 紀錄形狀正確，且與 P0 `calcli signoff` 經同一個 `calsign.signoff`（10-C14）產出的紀錄除 `by` 外相同；`calrun.signoff` 依 12 §3.5 沒有 CLI（U3），agent 角色送它被拒。
- `test_restore_is_new_rev_and_requires_off`
- `test_one_job_at_a_time`

`tests/test_calverbs_pure.py`（不開 hub）：`test_status_document_shape`（golden keys）；`test_board_truth_is_q_now_plus_z`（純函式 `board_truth(q_cal, z)`）。

`tests/test_verbs.py`（P1.2 的檔案）：把 `cal.*`／`calrun.*` 加進推導 policy 的期望；`tests/test_verbs_parity.py`（12 §6）自動涵蓋新列。

`tests/test_real_no_sim_imports.py`：`MODULES` 加 `host.calverbs`、`host.cal.calstore`、`host.cal.skiprule`、`host.cal.skipmonitor`。

**emu 先行驗證（P3.10 之前必做）**：在 emu hub 上只經 `host.client`：claim → `cal zero --source manual --legs 0 --truth <q0+1.0°> --rev N` → `cal status` 顯示 rev N+1，history 有 actor `calrun.zero.apply:manual` → `power enable` → emu 的腿 0 讀值與目標差 < 1°（`rezero.TOLERANCE`，`host/cal/rezero.py:31`）。

**驗收**：以上全過；沒有任何 `cal.*` 寫入動詞能在沒有租約時成功；GUI／CLI 對應測試綠燈。

**commit 邊界**：P3.5a、P3.5b 各一個。**回退**：revert；emu 測試寫的 store 列只在臨時目錄。

---

### P3.6 `calrun.board.record`：`boardrun` 的驅動變成 host 程式

**依賴**：P3.2、P3.5、P1.7（`LegsRig.start` 的 traj）。

**檔案**

| 動作 | 檔案 | 內容 |
|---|---|---|
| 新增 | `host/cal/boardrec.py`（≤ 220） | `class BoardRecording`，在 command 執行緒上啟動，並開背景執行緒跑計畫 |
| 改 | `host/cal/boardrun.py`（202 → 約 90 行） | 只保留 `design`、`thetas`、`segment` 與 `plan` CLI。**刪** `_http`（`:90`）、`legs`（`:97`）、`_halt`（`:101`）、`_run`（`:108`）、`go`（`:128-174`）、`LEGSD`／`CAMD`（`:31`）與寫在目前目錄的 log（`:173`） |
| 新增 | `tests/fakecamd.py` | 說 §6.5 協定的假 camd（HTTP + UDS） |

**`BoardRecording` 的前置條件**（取自 `host/cal/boardrun.py:131-147` 的 `go`，逐項搬過來）：

- rig 是 crank-level；其他 rig 一律拒絕，訊息 `missing: ["rig: crank-level traj (P1.7)"]`。
- 狀態是 `off|on|stopped`、沒有 fault、每條腿離 pose 0 不超過 3°（`:134-135`）。
- camd 健康、處於 board profile、看到 ≥ 12 個角點（`:136-138`）。
- 名稱在 `board_dir()` 內尚未使用。

**序列**

1. camd `POST /record {name, mode:"plate", seconds: total + 120}`（`total` 的算法同 `:139`）。
2. 若 `off`，經 `Session.power` 與 P1.1 的 `powerrules` Enable。
3. 對每一塊 `PER_RUN`（`:36`）個姿態：`live.rig.start_traj(segment(q_th(now), chunk), dt=DT, peak=PEAK, gate=GATE)`，等 `done`／`aborted`。`aborted` 最多重試 `RETRIES`；其他情況（超過重試、fault、逾時）一律 Stop 並保持，然後結束。
4. 檢查在 pose 0 的 `HOME_TOL` 之內，才 Release；任何其他位置都是 **Stop 並保持，絕不 Release**（`host/cal/boardrun.py:8-14,170-176` 的既有安全紀律）。
5. camd `/stop`。
6. 寫 `link.json`：`{runs, plan, scale, rig_sha, calib_rev, basis, ended}`。

**Stop 與租約遺失**：Stop 或租約遺失會中斷計畫；rig 的 watchdog 保持住、camd 停止錄製、`link.json` 寫成 `ended:"stopped"`。

**`calrun.lens.record`**：就是 camd 的 `/record mode=lens`，沒有機器動作；使用者用手拿板子。

**測試**

`tests/test_boardrec_emu.py`（emu，felix lane），搭配 `tests/fakecamd.py`：

- FakeCamd 的角點模型用 `host.cal.marker.pixels` 渲染 emu 的**真實**板子姿態，加上隱藏的相機偏移與 0.15 px 雜訊，作法同 `tests/test_ident_boardcal.py:25-49`。姿態來源是 emulator 的 plant（`live.session.emulator`；確切屬性路徑在實作時確認，見 V3）。
- `test_record_plan_ends_released_at_pose0_and_links_runs`
- `test_stop_mid_plan_holds_and_writes_link_ended_stopped`
- `test_refused_off_pose0`
- **端到端**（同檔，重，felix）`test_board_flow_recovers_injected_zero_error`：以一份 `zero` 與完美值 `-err`（`host/emu/rig.py:65-67`）相差 δ = [+1.2, −0.8, 0.5, 0, −1.5, 0.9]° 的校準啟動 emu；然後 `cal board-record` → `cal fit selfcal` → `cal zero --source board`；斷言還原的 z 在 δ ± 0.05° 內，且套用後每條腿讀值與 emu 真值差 < 0.1°。

`tests/test_ident_boardcal.py::test_the_run_plan_starts_and_ends_at_pose_0_within_legsd_rules`（`:110`）保留，現在只 import 規劃器。

**驗收**

- `rg "8740\|8751\|100\.118\.39\.104" ident/ vision/ host/` 只命中 `deploy/endpoints.json` 經 `core/paths.py` 讀取的路徑。
- 端到端測試達到上面的數字。

**commit 邊界**：一個。**回退**：revert；felix 上的 `board-wt` 保有舊程式到 P4.5。

---

### P3.7 skip 監視住進擁有者：一套規則、兩張照片、絕不憑一張

拆成 **P3.7a**（`host/cal/stills.py`、`host/cal/skiprule.py`、`host/camera/visionwork.py`、`host/cal/skipmonitor.py` 與測試）與 **P3.7b**（刪 `skiplanding`、清 `skipwatch`）。

**依賴**：P3.4、P3.5。

**檔案**

| 動作 | 檔案 | 內容 |
|---|---|---|
| 新增 | `host/cal/stills.py`（≤ 120） | 純 numpy：`Still`、`stills()`、`rows_q()`、`STILL_*`、`MIN_IDS`，由 `host/cal/boardcal.py:43-63,99-129` 搬出。因為 `boardcal` import `plant.camera`（mujoco），要讓 `skipmonitor` 能 import 它就得拆出純的部分 |
| 新增 | `host/cal/skiprule.py`（≤ 120） | 純 numpy，**不 import `balance`**。從 `skipwatch.py` 搬來：`TOOTH`、`LIMIT`、`TRUST_PX`（`:47-49`）、`teeth`、`correction`、`verdict`（`:107-126`）、`Judgement`（刪 `cmds`，加 `q_rad`、`mono`）；從 `skiplanding.py` 搬來 `same_skip`（`:46-49`）；新增 `decide(j1, j2) -> Decision(action: "ok"\|"no still"\|"not judged"\|"flagged"\|"apply", legs, correction_deg, why)` |
| 新增 | `host/camera/visionwork.py`（≤ 120） | `host/worker.py` 的狀態類別：`Worker("host.camera.visionwork:VisionWork", rig_path, qos=BACKGROUND)`。`VisionWork(rig_path)` **只在子行程**內 import `host.cal.skipwatch`（mujoco 與 numba）。方法 `judge(call, model_json, still_json) -> dict`（一張 still 的 `crank_error`，`host/cal/skipwatch.py:90-104`）與 `rehome(call, board_json, lens_json, ids, px, q) -> list[LegRead]`（`boardhome` 路徑，給 P5 與 GUI 的「各 crank 在哪」讀數） |
| 新增 | `host/cal/skipmonitor.py`（≤ 220） | `class SkipMonitor(live)` |
| 改 | `host/served/reallive.py` | 建構 `SkipMonitor`（3 行）。檔案已 288 行，這 3 行放進 P1 拆出的 `host/served/realrig.py`／`realaux.py`，視 P1.7 留的空間 |
| 改 | `host/cal/skipwatch.py` | 保留 `Model`、`fit_baseline`、`with_rods`、`recording` 與 `baseline` CLI（即 `calrun.fit baseline` 跑的工作）；**刪** `grab`、`_get`、`judge`（HTTP 形式）、`lg`、`check`、`LEGSD/CAMD/FELIX/LG`（`:51-52,166-236`）與 `check` 子命令 |
| 刪 | `ident/skiplanding.py` | 測試先搬走（P3.7b） |

**決策規則 `decide(j1, j2)`**：`apply` 必須同時滿足：

1. 兩張照片都可信（`rms ≤ TRUST_PX`）。
2. `same_skip(j1, j2)`：同樣的腿、同樣的整齒（stage-1）、每條壞腿都是整齒。
3. 每條腿的 q 在兩張照片之間移動 < `rezero.STILL`。

**其他一切超過 `LIMIT` 的都是 `flagged`**，包括 MOVED 腿：「不是整齒：交給人」。這取代今天 `check --apply` 對所有壞腿一視同仁的行為（`host/cal/skipwatch.py:219-236`）。

**`SkipMonitor` 行為**

- 執行緒名 `real-skip`，**不包 `_guarded`**：自己的 try/except 把錯誤回報到 `frame.cal.skip.error`，**絕不讓 session 結束**，因為視覺失敗不是安全失敗（對比 `host/served/reallive.py:171-178` 的其他執行緒）。`on` 為 false 時睡眠。
- `due(view, last)`：改寫自 `skiplanding.due`（`:35-43`）。狀態來自 `session.machine.status().state`。「忙」＝rig 在跑 run 或 ramp、平台 mode 不是 idle、有腳本在跑、或 `board.record` 進行中；「停在 pose 0」＝`max|q_cal| < radians(HOME_TOL)`；「落地」＝`off`。每次到達只檢查一次，以「狀態加 `LEAVE`（2°）」為鍵。**注意**：`skiplanding.BUSY = ("arming","running","pausing","paused")`（`:31`）是 legsd 的相位字串；hub 的對應值必須由 P1.7 的 `rig.run_phase()` 提供，P3.7 開工時先列對照表並寫進 `due()` 的 docstring，不得假設字串相同（見 §13 差異 7）。
- `acquire(frames=8) -> Still | None`：以 10 Hz 經 loopback 輪詢 camd 的 `/frame`，把每筆 `{mono, ids, px}` 與監視器自己的 q 環（100 Hz 的 `status().q + zero_error`，以 `time.monotonic` 戳記）用 `np.interp(mono)` 配對，再交給純函式 `host.cal.stills.stills(rows)`。
- `check()`：兩次 acquire，各由 worker `judge`，然後 `skiprule.decide`。結果附加到 `paths.board_dir()/skiplog.jsonl`（列的形狀同 `skiplanding.landing`，加 `decision`），並發布。若 `decision.action == "apply"` 且 `self.apply` 為 true 且 model basis 有效且不是 twin：設 `live.skip.pending = decision`，並以系統 actor `skipmonitor` 呼叫與動詞**同一個函式**的 `calverbs.zero_apply(live, None, {"source":"skip","legs":…,"expect_rev":rev})`。
- 這個寫入**在 command 執行緒上**以「入列內部指令」的方式進行，才會跟頁面指令序列化。command 執行緒拒絕的 pending（例如有頁面拿了租約正在驅動）記為 `refused`，直到下一次到達才重試。
- `snapshot()`：給 status 與 frame。
- **執行期武裝不持久化**：重啟後預設 `on:false, apply:false`（決定 D-P3-7）。

**測試**

`tests/test_ident_skipwatch.py`：保留 `test_one_still_finds_the_skipped_leg_and_its_tooth`（`:15`），改從 `skiprule` 匯入 `verdict`、`correction`。

搬家：

- `test_a_landing_is_checked_once_per_arrival_at_pose_0_while_held`（`:35`）→ `tests/test_skipmonitor.py::test_due_once_per_arrival`（用 q 為基礎的 fixture）。
- `test_a_skip_is_applied_only_when_a_second_still_agrees`（`:48`）→ `tests/test_skiprule.py::test_second_still_must_agree`。

`tests/test_skiprule.py` 新增：

- `test_single_still_never_applies`：對每個 j，`decide(j, None).action != "apply"`。
- `test_non_whole_tooth_refused`：1.7° → `flagged`。
- `test_moved_between_stills_refused`
- `test_untrusted_rms_not_judged`

`tests/test_skipmonitor_emu.py`（emu，FakeCamd；在 baseline 之後對腿 2 注入 1.125° 的 crank 偏移）：

- `test_detects_and_flags_without_apply`
- `test_applies_with_apply_on_and_two_agreeing_stills`：套用後 skiplog 的 action 是 `applied`、store history 的 actor 是 `calrun.zero.apply:skip`、腿 2 的誤差 < 0.1°。
- `test_twin_model_reports_only`
- `test_monitor_exception_does_not_end_session`

`tests/test_real_no_sim_imports.py`：`host.cal.skipmonitor`、`host.cal.skiprule`（以及 `host.cal.stills`）import 時不載入 mujoco 或 coal。

**驗收**

- 全部測試通過。
- `rg "skiplanding\|def lg\(\|skipwatch check\|check --apply" ident/ host/`（新動詞 `calrun.skip.watch` 自己的 `--apply` 旗標是核可的路徑，不在此列；X37） 無結果。
- P3.10 之後，felix 的 `ps` 沒有 `ident.skiplanding` 行程。

**commit 邊界**：P3.7a、P3.7b 各一個。**回退**：revert；felix 上舊的 skiplanding 可以從 `board-wt` 暫時起回來，直到 P4.5。

---

### P3.8 playground 的 Calibrate 工作區

**依賴**：P1.6（租約晶片、gate、工作區切換，若 U7 選 B）、P3.5、P3.2 的代理。UI 方向見 §11（U-P3-1）。

**檔案**（每個 ≤ 300 行；`web/control/main.js` **不得變大**（現況 300 行，即 §11 的上限；P1.6 若落地並壓到 ≤ 280，以落地後行數為準））

| 檔案 | 內容 |
|---|---|
| `web/control/calibrate/panel.js` | 工作區根；訂閱 `frame.cal`，進入時與每次 `frame.cal.rev` 變動時問 `cal.status`，排版各卡片 |
| `web/control/calibrate/legs.js` | 腿表（legmap、sign、turns、zero°、current、signed）；Trim ±（只有 crank-level rig，依 `hello.verbs` 的可用性）；Current 編輯（off 才可）；Sign-off（要輸入聲明） |
| `web/control/calibrate/vision.js` | 相機卡：卡片可見時 `<img src="/api/camera/stream">`，否則移除（閒置時不吃頻寬）；狀態、fps、corners/of。鏡頭卡：rms 與 good/warn 晶片；Record lens；Fit lens。板子卡：model rms、stills、stale 與 twin 晶片；Record board（用 `cal.plan` 預覽計畫）；Fit selfcal；Fit baseline。Proposal 表：每條腿 z° ± sd、整圈數、basis ok；**Apply** 是 3 s 內的兩段式（與 P1.6 的 Release 同一個元件） |
| `web/control/calibrate/skip.js` | 監視開關；apply 開關（model stale 或 twin 時 disabled 並顯示原因）；最近判定；Check now |
| `web/control/calibrate/history.js` | 修訂清單、點擊看 diff、Restore（off 才可、兩段式） |
| `web/control/calibrate/jobs.js` | job 列（步驟、階段、進度、錯誤、經 `cal.status` 取得的 log 尾端） |
| `web/control/plan.js` | PLAN 加 `calibrate`，GROUPS 由它推導（P2.1 會刪掉重複的清單） |

**規則（鐵律 6）**：

- 每個寫入都是 ws 的 `cal` 指令；JS 內**不跑任何校準邏輯**。
- 按鈕可用狀態 ＝ `hello.verbs[...]` 的可用性 ∧ `frame.power_can`／state ∧ `status` 的閘（basis、twin、stale），每一項都帶 `why` 文字。
- JS 內不寫門檻常數：rms 門檻與 sd 上限來自 `cal.status.limits`（§6.4）。

**測試**（node，由 `test:changed` 跑）

`tests/control_calibrate.test.mjs`：

- 用 fixture 的 `cal.status` 渲染。
- felix 的 fixture（yaw −120.4）下，Apply 按鈕 disabled 且原因是 `twin`。
- 兩段式按下後武裝、3 s 後過期。
- 每個按鈕的 `data-verb` 都在 `hello.verbs` 內（這是 `tests/control_verbs.test.mjs` 的掛鉤，12 §6）。

`tests/control_calibrate_stream.test.mjs`：卡片隱藏時串流 `<img>` 被移除。

**驗收**

- 在 emu hub 加 FakeCamd 上（agent 驗證，`preview_start twin`，或 felix 的 sim hub）：用點擊走完 P3.6 的端到端，store 的修訂序列與 CLI 跑出來的一致。
- 截圖存成 `docs/process/NN-calibrate-*.jpg`，並在 `docs/process/README.md` 加一行（鐵律 5）。
- 結構要親眼看過（鐵律 4）：每一張卡片都要有渲染截圖，不能只靠 DOM 斷言。

**commit 邊界**：建議拆 3 個（`panel+legs+history`、`vision+jobs`、`skip+plan`），各自綠燈。**回退**：revert。

---

### P3.9 `host/applied.py`：主機使用擬合後的相機與延遲；延遲 trim 修正

**依賴**：P0.1、P3.4。

**搬移（不留 shim，決定 D-P3-2）**：把 `ident/apply.py` 搬成 `host/applied.py`，**同一個 commit** 更新全部 importer：`ident/sessions.py:14`、`ident/bringup.py:189`、`ident/step_ball.py:96`、`ident/dryrun.py:48,77`、`ident/step_validate.py:14`、`tests/test_ident_bringup.py:12`。完成後 `rg "ident.apply\|from .apply"` 必須為空。（`02-architecture.md` 的 P3.6 寫「`ident` 改成 re-export」，被這裡取代，見 §13 差異 4。）

**拆分**

| 檔案 | 內容 |
|---|---|
| `host/applied.py`（≤ 200） | 純資料加 host 側視圖：`Applied.load(doc_or_path)`（讀 `CalStore.read()` 或 dict，用 `ident.calfile.step_status`）、`trim(host)`、`camera(cam)`、`pixel_map(cam)`、`lag(default)`、`kf_noise()`、`ball`、`law`、`wall_of`、`placeholders()`、`describe()`。**只用延遲 import**；模組頂層**不得 import `balance`**（`plant.camera` 會載入 mujoco，F2） |
| `ident/sim.py` | 新增 `world_of(ap, ball, seed)` 與 `plant_of_applied(ap, ball)`，即舊 `Applied.world/plant`（`ident/apply.py:114-127`）。模擬建構器留在 ident。`ident/step_validate.py:66` 與 `tests/test_ident_bringup.py:156` 改呼叫 `world_of(ap)` |

**`Applied` 內的修正**

- **zero 只取自 `level-final`**，而且要是 done；粗的 `level` 不套用（修 `ident/apply.py:65` 與 PLACEHOLDERS `:27` 的矛盾）。
- `camera(cam)`，規則集中在 `camera_source()`：
  - `kind == "real"` 且 `steps.baseline` done、model 不 stale 也不 twin → `moved(lens_adjusted(cam), [*model.cam, 0.0])`（與 `skipwatch.Model.__init__` 同一個變換，`host/cal/skipwatch.py:86`），`pixel_map = to_model(lens, px, cam)`。
  - 否則 `steps.camera` done → `moved(cam, delta)`（標記重解，sim）。
  - 否則名目值，並登記 placeholder。
- `lag()`：`latency.tau_use` done 時用它，否則名目 `TAU_NOMINAL` 0.020 並登記 placeholder。

**`host/served/realsession.py` 的改動**

- `open`（`:60`）：`self.applied = Applied.load(paths.calibration_path())`，載入一次並用 `describe()` 記到 log。
- `_balance`（`:195-211`）：`Camera(p.rig)` → `self.applied.camera(Camera(p.rig))`；`lag(self.ball)` → `self.applied.lag(lag(self.ball))`；`KFSpec()` → `self.applied.kf_noise() or KFSpec()`。
- 這是**過渡性**的。P5.1 把消費搬進 `modectx.from_real` 並刪掉 `_balance`。

**`ident/latency.py`**：`estimate(run, ik, cam, local, span, skip, trim=None)` 把 `trim` 傳給 `track`（`:54`）。呼叫者傳 `ctx.zero`（`ident/step_drive.py:129`）與 dossier 的 zero（`ident/validate.py:68`）。

**測試**

`tests/test_applied.py`：

- `test_only_done_steps_applied`
- `test_coarse_level_not_used_for_zero`
- `test_real_camera_from_board_model_and_lens`：某已知點的投影與 `skipwatch.Model` 的差 < 1e-9 px。
- `test_stale_or_twin_model_falls_back_to_nominal_with_placeholder`
- `test_module_imports_without_mujoco`：subprocess 作法，同 `test_real_no_sim_imports`。

`tests/test_ident_latency.py::test_estimate_uses_trim`（**新增檔**；現況 `tests/` 無此檔）：一個 sim `shake` run，每條腿帶 1° 的零點誤差；`|tau(trim=zero) − tau_true| ≤ max(sd, 0.5 ms)`。**未修正的偏差要印出並寫進 `docs/simulation.md`**；這是量測值，不是假設（V6）。

`tests/test_ident_bringup.py`：更新 import；`ap.world()` 改成 `world_of(ap)`。

`tests/test_real_no_sim_imports.py`：`MODULES` 加 `host.applied` 與 `host.served.realsession`（Q10）。

**驗收**：`host/` 底下出現 `Applied` 的 importer；`rg "ident.apply\|from .apply"` 為空；測試通過；closure-guard `0 in it`（`ident/sim.py` 在 closure 外，commit 時以 guard 確認）。

**commit 邊界**：一個（搬移 + 修正）；若 diff 太大拆成 `a 搬移`、`b 修正與 realsession`。**回退**：revert。

---

### P3.10 felix 視覺切換（碰到實機邊緣；使用者在場）

**依賴**：P1.10（`com.stewart2.real` 擁有 G474）、P4.2（部署工具）、P3.1–P3.9 已合併並部署。

**檔案**：`deploy/launchd/com.stewart2.camd.plist.in`（P4.2 範本的欄位如下）與 `deploy/camd-app/`（bundle 配方：`Info.plist` 含 `CFBundleIdentifier local.sp2.camd`、`NSCameraUsageDescription`、一個 `exec` 包裝；用 `codesign -s -` 做 ad-hoc 簽名）。

**plist 欄位**：`Label com.stewart2.camd`；`ProgramArguments [<bundle>/Contents/MacOS/sp2camd]`；`KeepAlive {SuccessfulExit:false}`；`ThrottleInterval 10`；`ProcessType Background`；`Nice 10`；`StandardOut/ErrorPath ~/sp2-state/logs/camd.{out,err}.log`；`EnvironmentVariables {SP2_STATE_DIR}`。

**程序**（方括號是 agent 的唯讀檢查；每一次停止、啟動或 plist 變更都由使用者做，或在對話中明確同意後才做）：

1. [agent] `felix lsof -p 94302` 與 `felix ps` 記錄現況；切換前 `curl 127.0.0.1:8731/api/camera/status` 回 `down`（代理還沒有 camd 可連；**未驗證**：8731 在 repo 與 felix 的 `lsof` 皆未出現，真機 hub 的埠要在 P1.10 確認）。
2. **使用者**：關掉執行 `camd.command` 的 Terminal 視窗（pid 94302），停掉 camsrv（pid 65180）。
3. **使用者（U6）**：執行 `deploy/install.sh camd`。macOS 相機提示出現時（經螢幕共享 `vnc://`）按 Allow。
   - **通過**：`/api/camera/status` 回 `camera: ok`、fps ≈ 30，且 `launchctl kickstart -k gui/$(id -u)/com.stewart2.camd` 之後仍是 ok。
   - **失敗**（沒有提示，或 `camera dead: did not open`）：改跑 `install.sh camd --terminal`，把 `camd.command` 裝成 Terminal 的登入項目，這是已驗證過的路。
4. [agent] 在 felix 跑 `tools/visionimport.py` → `cal status` 顯示 `lens`（warn，0.6926 px）與 `board.model`（`twin_suspect: true`、`stale: imported`）；來源檔 sha256 不變。
5. **使用者**：停掉 skiplanding（pid 93979）。[agent] 確認 `ps` 沒有 `ident.skiplanding`。`cal skip-watch on`（`apply` 維持**關**：twin 的 model 只能報告）。在 pose 0 的一次落地之內，skiplog 要多一列帶 `decision` 的紀錄。
6. [agent] 量測 P3.2／P3.3 的驗收數字（CPU；球 profile 訂閱 60 s 且驅動器**關**時的 tick p99；`ready − t` p99（從 camd tap 量，不開第二個相機行程）；**兩個分頁同時看 `/api/camera/stream` 60 s 時的 tick p99：比基線增加 ≤ 10 %，否則 Calibrate 卡改為 `/api/camera/snap` 每 0.5 s 輪詢、串流路由移除**（00-R10）；以 `/usr/bin/time -l` 量各 lane job 的 RSS 填 `caljobs.MEM_GB`），寫進 `docs/hardware/camera.md`。
7. **建議的重新基準（U-P3-3，使用者在場，驅動器開）**：
   1. 去掉孿生：板子放回定位銷上，按 `vision/backing.py` 的作法對準列印的原點。
   2. `cal lens-record lens2`（手持、至少 40 張、傾斜 ±30°），然後 `cal fit lens lens2`（目標 rms ≤ 0.3）。
   3. `cal board-record plate3 --scale 0.5`，然後 `cal fit selfcal plate3`。
   4. 在 Calibrate 卡片上看 proposal。**是否 Apply 由使用者決定。**
   5. 然後在新的 basis 下 `cal board-record plate4`，再 `cal fit baseline plate4`，**最後**才在使用者想要自動修正時 `cal skip-watch on --apply`（U-P3-4）。

**實機安全閘**：

- agent 絕不在 felix 上 Enable 或驅動，也絕不點 TCC 提示。
- `board.record` 在腿離 pose 0 超過 3° 時拒絕，且只在 pose 0 Release。
- 零點套用拒絕 twin、stale、basis 已變、或 sd 過高的 proposal。
- 每個寫入都能用 `cal restore` 復原（需要 `off`）。

**驗收**

- `felix ps` 恰好一個相機行程（launchd 下的 camd，或 Terminal 登入項目），沒有 camsrv、沒有 skiplanding。
- `lsof -i :8750` 為空，`:8751` 只綁 `127.0.0.1`。
- playground 的 Calibrate 工作區能串流相機。

**回退**：`launchctl bootout gui/$(id -u)/com.stewart2.camd`，然後從 Terminal 起舊的 `~/tmp/sp2/camd.command`（保留到 P4.5）。基準檔與舊錄製檔沒被碰過，因為只做了複製。

---

### P3.11 決策閘：模擬與真機共用一個相機估計器

**剩下的重複**：兩個估計器餵同一個消費者：

- 標記重解 `ident/step_camera.py`（sim 的 bring-up，24 個 `CAM_POSES`，`host/cal/calibrate.py`）；
- ChArUco 板子（真機，21 姿態的 `boardrun.design`）。

`host/cal/boardfit.py:13-14` 的註解仍把 `CAM_POSES` 稱為預設計畫，已過時；「像素空間的鏡頭」與「相機內的 f/pp」是同一組內參的兩種表示（`ident/step_camera.py:70-71` 的 `f_scale`／`principal_point_px` 段；像素空間的對映是 `vision/intrinsics.py:79` 的 `to_model`，`host/cal/boardcal.py:148` 等處使用）。

**建議**：讓 bring-up 的 `camera` 步驟在兩種 kind 上都跑板子 pipeline。sim 用 sim plant 合成板子 rows（測試已經這樣做：`tests/test_ident_boardcal.py:25-49`），或經 `vision/boardsynth.py` 渲染。`step_camera` 的標記重解與 `CAM_POSES` 刪除；板子上的標記只留給 `latency`。

**閘（數值通過標準）**：動工前先證明 sim dry-run（`ident.dryrun`）用板子版相機得到與現在相同的 Balance 驗證數字，具體為：(1) 擬合出的相機延遲 `tau` 差 ≤ 1.0 ms；(2) `ready − t` p99 差 ≤ 2 ms；(3) `ident.validate` 的每個指標仍在 `ident/suite.py:20` `TOL` 內，且 `crank_rms_deg`、`plate_rms_mm` 的變化 ≤ 各自容差的 20 %；(4) `vision.simhash --mode balance` 的 Balance 追蹤誤差 rms 差 ≤ 5 %。四項全過才刪 `step_camera` 的標記重解；任一項不過就維持兩個估計器並在 `docs/hardware/camera.md` 記下差異。

**影響測試**：`tests/test_ident_board.py:14` 匯入 `host.cal.calibrate.CAM_POSES`，一旦決定做就要改。

**狀態**：這是唯一一個「主機用擬合後相機」之外的 P3 項目；列出來是因為使用者禁止「這裡定義、那裡略有不同地再定義」；排在最後，因此不會擋 P5。**回退**：revert。

---

## 9. 校準面板的 bring-up 流程（GUI 與 CLI 對照）

這是 `cal.next` 的順序（legmap → lens → board → apply → baseline → skip watch）。每一步在 GUI 是一張卡片，在 CLI 是一行指令，兩者送出完全相同的 ws 訊息。

| 步驟 | GUI（Calibrate 工作區） | CLI（`host.client`） | 需要使用者實體動作 |
|---|---|---|---|
| 0 看狀態 | 頁首 `cal-header` | `cal status`、`cal next` | 無 |
| 1 腿表與 sign-off | `legs.js`：Sign-off（輸入「wiring checked」） | `cal signoff --rev N --statement "wiring checked"` | **要**：實體接線核對（U-P3-2） |
| 2 錄鏡頭 | `cal-lens-record` | `cal lens-record lens2` | **要**：手持板子 |
| 3 擬合鏡頭 | `cal-fit-lens` | `cal fit lens lens2` | 否 |
| 4 錄板子 | `cal-board-record` | `cal board-record plate3 --scale 0.5` | **要**：驅動器開、人在旁邊 |
| 5 擬合 selfcal | `cal-fit-selfcal` | `cal fit selfcal plate3` | 否 |
| 6 檢視並套用零點 | Proposal 表 + `cal-zero-apply-board`（兩段式） | `cal zero --source board --legs 0,1,2,3,4,5 --rev N` | **要**：決定是否 Apply（U-P3-5） |
| 7 錄基準 | 同步驟 4 | `cal board-record plate4` | **要** |
| 8 擬合基準 | `cal-fit-baseline` | `cal fit baseline plate4` | 否 |
| 9 開監視 | `cal-skip-watch` | `cal skip-watch on [--apply]` | `--apply` 要使用者武裝（U-P3-4） |
| 反悔 | `cal-restore` | `cal restore REV --rev N` | 機器要 off |

---

## 10. 與其他 workstream 的契約

| WS | P3 需要或提供什麼 | 契約 |
|---|---|---|
| **P0** | `CalStore.read/update/restore/history`、`Conflict`、sign-off 紀錄、rezero journal、`check_rig`、`TURN` 單一來源、純函式 `calfile.provenance`／`step_status` | P3 只經 `update` 寫入，actor 為 `boardcal:lens`、`boardcal:selfcal`、`skipwatch:baseline`、`calrun.zero.apply:{manual,board,skip}`、`skipmonitor`、`import:skip-baseline`。P0.1「保留未知 key」承載 `lens` 與 `board` |
| **P1.2** | `cal.*` 的 `Verb` 項目（§6.3），欄位 `lease`、`drives`、`kinds`、`rigs`、`widget`、`cli`；`with_action += cal` | 若 `Policy` 無法標「單一 `(type, action)` 為 drive」，`board.record` 另立型別 `calrun`（V4：P1.2 先落地後決定；兩種形式都只有一張表） |
| **P1.3** | `host/client/` 套件；free lease 改成 `holder in (None, page)` | 讀取動詞免租約、寫入動詞要租約 |
| **P1.5** | `machineInfo.calibration {sha, rev, path, legacy}` | P3 加 `frame.cal` 與 `cal` 答覆型別，皆為消費端自訂（F10） |
| **P1.6** | 兩段式元件、租約晶片、gate、工作區切換 | Calibrate 工作區全部重用 |
| **P1.7** | **必須**提供 `rig.rezero(truth_rad, legs, keep_fraction, actor, reason) -> dict`、`rig.start_traj(samples, dt, peak, gate)`、`rig.run_phase()`、`rig.trim(leg, deg)`、`rig.current(ma)` | **校準寫入一開始就命名為 `calrun.trim`、`calrun.current`、`calrun.zero.apply{source:"manual"}`**（04 P1.7 已照此建立，並建立 `host/calverbs.py` 與 `live.rig` 介面）；沒有 `legs.trim/current/zero`，**不留別名**（00-R2） |
| **P1 命名** | felix 的機器今天**裝著板子**：板子 stills 有 plate，連桿擬合出 0.5 到 9.3 mm（felix `skip-baseline.json` 的 `rod_mm`） | 提醒 P1：「crank-level」這個名字對今天的 crank-level rig 可能不對；應稱它的實際身份（crank-level 控制，平台有沒有裝都可） |
| **P2** | 不需要 | 影子孿生的「從校準 set_zero」讀同一個 store；P3 的 `cal` 寫入會推進 `rev`，P2 應在 rev 變動時重新錨定 |
| **P4.1** | `core/paths.py`（`board_dir`、`camd_sock`、`calibration_path`、`logs_dir`）與 `deploy/endpoints.json` | P3.2、P3.6 import 它們，不用字面量 |
| **P4.2** | launchd 範本、`install.sh camd [--terminal]`、`deploy/camd-app/` | P3.10 使用 |
| **P4.3** | tape 格式 `sp2.tape/1` | `boardcal.ticks`（`host/cal/boardcal.py:70-80`）在 P4.3 落地後改經 tape 讀取器；之前照舊讀 legs 的 `run-*.jsonl` tick 列 |
| **P4.4／4.5** | 把 `~/tmp/sp2/board/{plate1,plate2,skiplog.jsonl,skip-baseline.json}` 複製到 `~/sp2-state/board/`，依 run tape 的時間重疊寫 `link.json`（F9）；P3.10 之後刪 camsrv、`camd.command`、`board-wt`、skiplanding | 刪除只在使用者確認後（U9） |
| **P5** | `Applied.camera/pixel_map/lag/kf_noise`、經 `--camera camd` 的 `RemoteSensor` | P5.2 用這些建真機感測器。decoys 與暗色極性（R7）與時鐘對應（Q11）是 P5 的 |

---

## 11. 限制：closure、hwc、300 行

- **closure**（AST `closure()` 實測 159 個檔案）：`plant/camera.py`、`balance/kin.py`、`plant/sensor.py` 在內；`vision/*`、`ident/{boardcal,boardfit,boardhome,boardrun,skipwatch,skiplanding,apply,latency,calfile,extrinsics,marker,step_camera,step_drive,sessions}.py`、`host/{calib,rezero,realsession,reallive,livestate,realcmd,policy,realframe,server,client,wire,wiremsg}.py` 在外。
  - **禁止**：在 `Camera` 加鏡頭欄位、在 `Frame` 加欄位、改 `CrankIK`。
  - **繞法**：`RemoteSensor` 的 `px_map`、`moved()`／`lens()` 包裝（本來就在 closure 外）、`Applied` 的視圖。
  - 每個 commit 前跑 `uv run python tools/closure-guard.py`，必須 `0 in it`。
- **hwc/1 凍結、只加不改**：新的訊息型別 `cal`、frame 的 `cal` key、status 文件都是消費端 payload（F10）。**沒有 hw-console 變動，所以沒有升 pin。**
- **D6：真機路徑不載入 mujoco**：由 `tests/test_real_no_sim_imports.py` 的 `MODULES` 新條目強制：`host.calverbs`、`host.cal.calstore`、`host.cal.skipmonitor`、`host.applied`、`host.cal.skiprule`、`host.cal.stills`、`host.served.realsession`、`host.served.reallive`。所有碰到 `plant.camera` 的數學都在 `host/worker.py` 子行程或 lane 工作內。
- **300 行規則**：
  - `vision/camd.py`（217）拆成 4 個檔。
  - `host/cal/boardcal.py`（242）加 store 寫入後預期超過，**必須**拆出 `host/cal/boardstore.py`（P3.4）。
  - `host/served/reallive.py`（288）不增加行數；掛鉤放進 P1 拆出的檔案。
  - `host/client.py`（293）只經 P1.3 的套件擴充。
  - `web/control/main.js`（300）不增加。

---

## 12. Calibrate 工作區的 UI 方向（U-P3-1）

| 選項 | 版面 | 優點 | 缺點 |
|---|---|---|---|
| **A. 流程欄加內容窗（建議）** | 左：bring-up 與視覺步驟的垂直清單（`cal.next` 順序：legmap → lens → board → apply → baseline → skip watch），每步有狀態晶片（todo、done、stale、failed、twin）與一個主要動作。右：選到的步驟的內容（鏡頭與板子步驟顯示帶角點的即時相機；apply 顯示 proposal 表；trim 與 current 顯示腿表；restore 顯示 history）。P1.6 的安全列留在最上面 | 鏡像 `cal.next` 與 DEPENDS 順序，使用者不會漏掉 model stale 或 twin；每個畫面只有一個決定 | 要到不是當前步驟的卡片需要兩次點擊 |
| B. 卡片儀表板 | Legs、Lens、Board、Proposal、Skip watch、History、Jobs 的卡片網格，全部同時可見 | 一眼看完，最像今天的桌面 | 「一半被拒絕」的問題回來：很多 disabled 按鈕，每個都要附原因 |
| C. 以相機為中心 | 大的即時串流加疊圖（每個 still 的角點重投影殘差、板子姿態）；窄的側欄放步驟 | 最適合鏡頭與板子錄製時人手持板子的情境 | 相機跟 trim、current、sign-off 無關，且串流在手機上耗頻寬 |

**建議：A，並把 C 的疊圖放進 A 的鏡頭與板子步驟的內容窗。** P3.8 先建 A 的骨架，拋光之前先給使用者 2 到 3 張草圖（U7 本來就要求草圖）。

---

## 13. 與設計稿的差異（設計稿與程式碼、或與 `02-architecture.md` 不一致之處）

「設計稿」指本章依據的 P3 設計；以下凡設計稿與程式碼衝突，本章**依程式碼**。

| # | 項目 | 設計稿／上位文件 | 程式碼實況 | 本章的處理 |
|---|---|---|---|---|
| 1 | 步驟編號 | `02-architecture.md` P3 表只有 P3.1–P3.7 | 設計稿展開成 P3.1–P3.11 | 本章用設計稿編號。對照：02 的 P3.1 → 本章 P3.2；P3.2 → P3.3；P3.3 → P3.4（加 P3.1 的純函式）；P3.4 → P3.5；P3.5 → P3.7；P3.6 → P3.9；P3.7 → P3.6；新增 P3.8（GUI）、P3.10（felix 切換）、P3.11（估計器統一） |
| 2 | camd 讀誰的狀態 | `02-architecture.md` ADR-07：camd 用唯讀 `/ws` 問 real hub | camd 其實不需要機器狀態：`boardcal.retime` 已用 wall 時間對齊 legs 的 tick（`host/cal/boardcal.py:83-96`） | 刪掉 camd 對機器的依賴（含 `legs_status`）；依賴方向變成 hub → camd。測試名 `test_reads_state_from_hub_not_ctl` 因此不存在，改為 `test_rows_carry_mono_and_no_legs_state` |
| 3 | `LENS_GOOD` | 設計稿稱 `vision/intrinsics.py:11` 有 `LENS_GOOD (0.3)` | 該行只是 docstring 文字「`rms` under ~0.3 px is a good calibration」，**沒有程式常數** | P3.4 在 `vision/intrinsics.py` 新增常數 `LENS_GOOD = 0.3` |
| 4 | `Applied` 搬家 | `02-architecture.md` P3.6：`ident` 改成 re-export | 專案規則禁止同一件事兩條 import 路徑 | 不留 shim，同 commit 改全部 importer（D-P3-2） |
| 5 | camd 傳輸 | `02-architecture.md` P3.2：`RemoteSource(url)`、影格或偵測結果待研究 | 研究後（P3.3）選偵測結果；decoys 需要 host 姿態（`vision/sensor.py:166-168`） | 改為 `RemoteSensor`（偵測結果），frame 層的 `Source` 留作 camd 內部的 `TapSource` |
| 6 | 球頭 CPU | 設計稿的 CPU 驗收只涵蓋 board profile（≤ 60% 一顆核心） | `vision/camd.py:61-63` 註記 120 fps 時每幀解碼在 felix 上花 1.3 顆核心（2026-11-28） | P3.2 的驗收加量 ball profile 的 camd CPU，超過一顆核心就把 ball fps 做成參數（`--ball-fps`）並決定是否降到 60 |
| 7 | skip 監視的「忙」狀態 | 設計稿用「rig run 或 ramp、平台 mode 非 idle、腳本、`board.record`」 | `skiplanding.BUSY` 是 legsd 相位字串 `("arming","running","pausing","paused")`（`ident/skiplanding.py:31`） | hub 的對應值由 P1.7 的 `rig.run_phase()` 提供；P3.7 開工時先列對照表，不得假設字串相同 |
| 8 | 文件行號引用 | 設計稿引 `docs/hardware/camera.md:5`、`:81` 支持「球相機即板子相機」與「decoys 用 host 姿態」 | `camera.md:5` 只是型號列（DECXIN-2633V2）；`:81` 是一個驗證步驟（`vision.snap`），都不支撐那兩個論點 | 改引：「同一台相機」→ `vision/target.py:3`（"The under-plate camera sees the plate's whole pose"）與 `vision/camd.py:62`；「decoys」→ `vision/sensor.py:166-168`、`vision/markers.py`。型號仍引 `camera.md:5` |
| 9 | `setswitchinterval` 行號 | 設計稿引 `host/served/realrun.py:41` | 實際在 `host/served/realrun.py:46` | 引 `:46` |
| 10 | `boardrun` 的 log 行號 | 設計稿 `:181` | 實際 `host/cal/boardrun.py:173`（`go` 為 `:128-174`） | 引實際行號 |
| 11 | 零點的真值來源 | `02-architecture.md` P3.4：`calrun.zero.apply` 直接用 `boardhome.legs` 的 crank 弧度真值呼叫 `rezero` | 設計稿的作法是 `truth = q_cal_now + z`（用 selfcal 的 proposal） | 依設計稿：板子零點來自 `zero_proposal`（D-P3-6）；`boardhome.legs()` 的 `LegRead.truth` 保留給單張照片的「各 crank 在哪」讀數（P5 與 GUI 唯讀顯示），**不是**零點套用的來源 |
| 12 | `tests/test_ident_board.py` | `02-architecture.md` P3.7 說這檔要改寫 | 這個檔案測的是 `boardfit`／`boardhome`，不是 `boardrun` | P3.4／P3.6 不需改它；只有 P3.11 決定做時才要改（`:14` 匯入 `CAM_POSES`） |
| 13 | 租約現況 | 設計稿說讀取動詞免租約 | 現在 `leads()` 對非 free 指令要求 `lease.holder == page`（`host/served/realcmd.py:36-41`），P1.3 才改 | 讀取動詞放進 `REAL_POLICY.free` 即可免租約；寫入動詞在 P1.3 之前要先 `claim`，P1.3 之後第一個被收下的指令取得租約 |
| 14 | `boardcal` 的 300 行 | 設計稿：「超過再拆 `boardstore`」 | 242 行再加 store 寫入、basis 與 twin 檢查必然超過 | 直接規定要拆 `host/cal/boardstore.py` |
| 15 | 「只在變動時送」的 `frame.cal` | 設計稿 | 晚加入的頁面會漏掉目前狀態 | 加規則：進入 Calibrate 工作區時先問一次 `cal.status`（§6.4） |

---

## 14. 尚未查證的事項（每項都設了閘）

| # | 項目 | 閘 |
|---|---|---|
| V1 | launchd GUI 網域下、ad-hoc 簽名的 bundle 能不能拿到相機 TCC；或 TCC 會不會歸給 venv 的 python | P3.10 步驟 3 的通過／失敗測試，附退路（Terminal 登入項目） |
| V2 | 兩個行程能不能同時開 DECXIN（CoreMediaIO）；今天 camd 與 camsrv 都活著 | P3.10 之後只有一個開啟者，不再重要 |
| V3 | emu 內「真實板子姿態」的屬性路徑（給 FakeCamd） | P3.6 實作時確認；只影響測試 |
| V4 | P1.2 的 `Policy` 能否標單一 `(type, action)` 為 drive | **已定案**：不能（`drives` 以 type 為鍵，`host/policy.py:22-23`），所以拆 `cal`／`calrun` 兩個 type（12 §3.5、00-R2） |
| V5 | RemoteSensor 的真實 `ready − t` 成本；camd 在 120 fps 時與 hub 並存的 CPU | P3.10 步驟 6；驗收寫在 P3.2、P3.3 |
| V6 | 未修正的延遲偏差的大小 | P3.9 的測試印出並寫進 `docs/simulation.md` |
| V7 | hub 的 tick 時鐘是 `time.monotonic`（戳記可直接帶過去）還是 link clock | Q11，P5.2 之前；`RemoteSensor` 不管哪種都接受 `clock=` |
| V8 | felix `calibration.current.json` 的 `meta.measured: false`（布林）：若被當 CalFile 開，`ident/calfile.py:177` 的 `{*False}` 會 `TypeError` | 回報給 P0.2；P0.7 匯入時正規化成 list |
| V9 | `link.json` 對舊錄製檔（plate1、plate2，沒有 `runs/`）的時間窗連結是否能找到對應的 legs run tape（F9） | P4.4 遷移時做；找不到的錄製檔標 `link: missing`，不能用於擬合 |

---

## 15. 已替使用者決定的清單（每項一句理由）

| # | 決定 | 理由 |
|---|---|---|
| D-P3-1 | 傳偵測結果不傳影格 | 影格 147 MB/s 加上與 800 Hz tick 搶 GIL 的代價，比 decoys 功能（延到 P5）大 |
| D-P3-2 | 搬 `Applied` 不留 shim | 使用者禁止同一件事兩條 import 路徑 |
| D-P3-3 | 孿生 yaw 閘值 5° | 板子坐在定位銷上沒有轉角，任何大 yaw 都是 3 重孿生 |
| D-P3-4 | selfcal 把 model 標 stale | 同一時間只用一份相機估計 |
| D-P3-5 | 跨 basis 變動的錄製檔拒絕擬合 | 精確且簡單；靠歷史重新換算 basis 容易出錯，代價只是多錄一次 |
| D-P3-6 | 零點套用 = `q_now + z`，在擁有者內進行 | 不必叫人「別動腿」，且 rezero 的靜止與 1° 檢查照樣生效 |
| D-P3-7 | skip 監視每次重啟都是關 | 自動修改校準需要人在每次重啟後明確武裝 |
| D-P3-8 | 擬合跑 lane 工作、判定跑 worker 子行程 | 重運算受記憶體閘控，hub 的 tick 絕不被擋 |
| D-P3-9 | 讀取動詞免租約；sim 以代碼拒絕寫入 | 任何人都能檢視；sim 誠實失敗，且 sim 與 real 有同一組動詞 |
| D-P3-10 | camd 去掉 `legs_status` | 用時間對齊的作法已存在且有測試 |
| D-P3-11 | 進入 Calibrate 工作區先問一次 `cal.status` | 「只在變動時送」的 `frame.cal` 最簡單的補洞辦法 |
| D-P3-12 | 新增常數 `LENS_GOOD`、`TWIN_YAW_DEG`、`BOARD_RMS_MAX` 放在 Python（`vision/intrinsics.py`、`host/cal/boardstore.py`、`host/calverbs.py`），經 `cal.status.limits` 給網頁 | 規則 6：網頁 JS 不寫死門檻 |

使用者專屬的決定（P3 專用，U6 已在 02-architecture 內）：

| # | 決定 | 預設 |
|---|---|---|
| U6 | camd 的 TCC 授權：app bundle 或 Terminal 登入項目 | 先試 bundle，失敗退回 Terminal（P3.10 步驟 3） |
| U-P3-1 | Calibrate 工作區版面（§12） | A，加上 C 的相機窗 |
| U-P3-2 | agent 能不能 `calrun.signoff`：sign-off 代表有人做了實體接線核對 | 為了對等允許，但必須帶明確聲明並記錄 `by`；建議使用者本人簽 |
| U-P3-3 | 重做鏡頭（0.69 px > 0.3 px）並從 3 重孿生（yaw −120.4°）重新基準：兩者都需要使用者拿板子或擺板子 | 任何板子零點套用之前建議做；在那之前只報告 |
| U-P3-4 | 乾淨基準之後是否武裝 skip 自動套用（`skip-watch --apply`） | 關；每次重啟都回到關 |
| U-P3-5 | 在真機上套用第一份板子零點 proposal | 使用者看過 proposal 再按 Apply；可由 `cal restore` 復原 |

---

## 16. 風險與回退

| # | 風險 | 影響 | 緩解 | 回退 |
|---|---|---|---|---|
| R1 | 相機 TCC 不吃 launchd 加 bundle | camd 無法在 launchd 下開相機 | P3.10 步驟 3 的通過／失敗測試；退路是 `install.sh camd --terminal`（Terminal 登入項目，已驗證過的路） | `launchctl bootout …camd`；從 Terminal 起舊 `camd.command`（保留到 P4.5） |
| R2 | camd 120 fps 的 CPU（1.3 核，`vision/camd.py:61-63`）拖慢 hub 的 800 Hz tick | 真機 tick 抖動 | camd `nice 10`；P3.10 量測 tick p99；超標就把 `--ball-fps` 降到 60；ball 頭只在有訂閱者時才啟動 | 取消訂閱即回到 board profile；`SP2_CAMERA=off` 的環境變數（P3.3 的 `parse` 加）讓 hub 完全不連 camd |
| R3 | `calrun.zero.apply` 寫錯零點，機器位置信念錯誤 | 平台掉到限位或撞擊 | 閘：lease、`expect_rev`、twin、stale、basis、rms 與 sd 門檻、rezero 的靜止與 1° 檢查、P0.3 journal；機器必須 off 或 stopped；使用者兩段式確認 | `cal restore` 回到前一個 rev（需要 `off`）；歷史快照是寫入前的完整檔 |
| R4 | skip 監視誤判整齒而自動套用 | 零點被錯誤修改 | 兩張照片必須一致、不能在兩張之間移動、model 要 basis 有效且非 twin；預設關；每次重啟回到關；log 記每次判定 | `cal skip-watch off`；`cal restore` |
| R5 | felix 的基準在 3 重孿生上，依賴它的 model 不可靠 | skip 監視結果錯 | `twin_suspect` 閘；匯入時 `stale`；在使用者重新基準之前 `apply` 被禁止 | 不匯入即可（`tools/visionimport.py` 只加不改，且可 `cal restore`） |
| R6 | macOS 對 AVFoundation 不回報 fourcc、曝光 `-1.0`（felix `camd.log`、`plate1/info.json`），手動曝光不被接受 | 曝光與延遲量測受限 | `info.json` 記錄實際協商模式；不依賴手動曝光；`stamp_lag` 由 `ident.camlatency` 量 | — |
| R7 | 暗色球需要 decoys，而 decoys 需要 host 姿態 | P5 的球偵測受限 | P3 的 `RemoteSensor` 對非 bright 極性明確拒絕；P5 決定把 decoys 以姿態串流送進 camd，或把偵測搬進 worker | — |
| R8 | 視覺 worker 子行程 build 時的 numba JIT 要數秒到數分鐘 | 第一次判定延遲 | 子行程 `qos=BACKGROUND`；`skipmonitor` 啟用時預熱；`due` 有取消與逾時 | 關閉監視 |
| R9 | `link.json` 對舊錄製檔無法連結（F9） | 舊錄製檔無法用於新擬合 | 標 `link: missing`；重新錄製（本來就建議重做，U-P3-3） | — |
| R10 | `meta.measured: false` 型別錯誤（V8） | 舊檔當 CalFile 開會 `TypeError` | P0.7 匯入時正規化；`Applied.load` 對布林 `measured` 防禦處理 | — |
| R11 | P1.7 的介面名稱與本章不同 | P3.5 要改名 | §10 的命名要求；若已出 `legs.*` 名稱，P3.5 同 commit 改名且不留別名 | revert |
| R12 | P0 尚未落地 | P3.4 以後被擋 | P3.1–P3.3 與 P3.2b 先做；P3.4 以後排在 P0 之後 | — |
| R13 | `test:changed` 對新檔案的選擇不到 | 回歸漏網 | 每個新 pytest 檔 import 它測試的模組；emu 測試顯式用 `sh tools/run.sh` 在 felix 跑 | — |
| R14 | 資料遷移：舊錄製檔與 `skip-baseline.json` | 資料遺失 | 只複製、不移動、不改；永久刪除要等 P4.5 與 U9 | 刪掉新的 state 目錄即可 |
| R15 | `/api/camera/stream` 同時開太多 | hub CPU 與頻寬 | 最多 3 個客戶端；卡片隱藏時前端移除 `<img>` | 取消代理路由（一行） |

**整體回退順序**（若 P3 整體要撤）：P3.10（`launchctl bootout` 並起回 `camd.command`）→ P3.8 → P3.7 → P3.6 → P3.5 → P3.9 → P3.4 → P3.3 → P3.2 → P3.1，每一步 `git revert` 加 `deploy-felix.sh <svc> <prev>`；store 段落是加法，不需轉換資料。

---

## 17. 需要使用者在場的實機步驟

agent 在整個 P3 內**不碰實機**：不 Enable、不驅動、不點 TCC 提示、不停止或啟動 felix 行程、不碰序列埠。下列步驟只能由使用者做，或在對話中給出明確同意後才做。

| # | 時機 | 使用者要做什麼 | 通過標準 | 中止條件 | 對應 |
|---|---|---|---|---|---|
| H1 | P3.10 步驟 2 | 關掉跑 `camd.command` 的 Terminal 視窗（pid 94302）；停掉 camsrv（pid 65180） | `felix ps` 沒有這兩個行程 | 多出不認得的相機行程 → 回報、不再動 | U9 邊界 |
| H2 | P3.10 步驟 3 | 執行 `deploy/install.sh camd`；macOS 相機提示出現時（螢幕共享）按 Allow | `/api/camera/status` 回 `camera: ok`、fps ≈ 30；`kickstart` 之後仍 ok | 沒有提示或 `camera dead: did not open` → 改 `install.sh camd --terminal` | U6、V1 |
| H3 | P3.10 步驟 5 | 停掉 skiplanding（pid 93979） | `ps` 沒有 `ident.skiplanding`；`cal skip-watch on` 後一次落地內 skiplog 有 `decision` 列 | 監視拋錯 → `cal skip-watch off` | D-P3-7 |
| H4 | P3.10 步驟 7.1 | 去掉 3 重孿生：把板子放回定位銷、依列印原點對準 | 之後的 selfcal 的 `\|place_yaw\| ≤ 5°` | — | U-P3-3 |
| H5 | P3.10 步驟 7.2 | 手持板子錄鏡頭：至少 40 張、傾斜 ±30°、覆蓋影像四角 | `cal fit lens` 的 rms ≤ 0.3 px（`quality: good`） | rms 仍 > 0.3 → 重錄 | U-P3-3 |
| H6 | P3.10 步驟 7.3 | 驅動器開、人在機器旁，執行 `cal board-record plate3 --scale 0.5` | `link.json` 的 `ended` 不是 `stopped`；結束時腿在 pose 0（`HOME_TOL`）並已 Release | 任何 fault、Stop 或離 pose 0 → 計畫已保持住，**不 Release**；人工處理 | `host/cal/boardrun.py:168-176` 的紀律已搬進 `boardrec` |
| H7 | P3.10 步驟 7.4 | 在 Calibrate 卡片上看 proposal，決定是否 Apply（兩段式） | 套用後各腿讀值與 proposal 差 < 1°（`rezero.TOLERANCE`）；歷史多一個 `calrun.zero.apply:board` 的 rev | 機器不是 off／stopped、或 proposal 為 twin／stale → 動詞會拒絕 | U-P3-5 |
| H8 | P3.10 步驟 7.5 | 在新 basis 下 `cal board-record plate4`，`cal fit baseline plate4`；之後**自己決定**是否 `cal skip-watch on --apply` | model 不 stale、不 twin | — | U-P3-4 |
| H9 | `calrun.signoff` | 實體接線核對（腿對應、方向、sign）後簽 sign-off | store 的 sign-off 紀錄 `by` 為使用者 | — | U-P3-2、U5 |
| H10 | P4.5 之後 | 確認是否永久刪除 felix 上舊檔（`camd.command`、`board-wt`、舊錄製、舊 `skip-baseline.json`） | 先封存到冷藏碟並核對 sha | 不確定就不刪 | U9 |

**agent 可以獨立做的唯讀檢查**（不需使用者在場）：`felix ps`、`felix lsof -p <pid>`、`felix ls`、`felix cat`、`curl 127.0.0.1:8731/api/camera/status`、`cal status`／`history`／`diff`／`next`／`plan`、`cal skip-check`（讀取、不寫入，且只在機器靜止時）。
