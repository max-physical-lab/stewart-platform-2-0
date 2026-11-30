# 19 唯一實作稽核（P1.14e）

> 依 04 §8 P1.14e 與使用者 2026-11-29 指示：「anything should be exactly one implementation, do not have the same mistake as legsd ever again」。**唯讀稽核，未改程式**。
> 基準：`origin/main` = `b90b5c8a`（M）；`origin/train-step6` = `550a08c8`（T）。`main..train` 175 commits、`train..main` 75 commits。行號格式 `檔:行`，M/T 分開標；同一行號者只寫一次。
> 架構圖格子：**介面**（control.html、host.client、replay 頁）→ **host.server**（指令表、安全規則、影子模擬、校正管理）→ **機器三選一**（sim＝MIL、emu＝SIL、real G474＝HIL）；**camd** 只把校正與跳齒送進校正管理。圖外的 `bench/*` 與離線工具另標。

## 0. 結論（5 行）

1. **同一概念有 > 1 份實作的地方共 39 項**（§1–§10），其中 M 上 legsd 整套（`host/legs/{engine,run,ops,safety}.py`，含 8740 與 `lg` 檔控）在 T 已搬進 `host/crankrig/`，但 T 仍留 min-jerk、MIN_PEAK、RELEASE_TILT、序列埠、FK/IK 的副本。
2. **校正檔**有 4 個寫入點（M：`calib.save`、`legs/ops.py`、`rezero.py`、`ident/calfile.py`；T 的唯一寫入者 `calstore.update` 已存在，但 `calib.save` 仍定義未刪）。守衛：只有 `calstore` 可寫 `calibration.json`。
3. **序列埠**有 4 個開啟者（`linkio.py` 之外：`bench/bridge.py`、`bench/fwlog.py`、`ident/camlatency.py`）。守衛：`serial.Serial(` 只在 `host/link/linkio.py`。
4. **運動模型**：min-jerk 同式 4 份、cosine 2 份（M/T 各 1 份以外的 run 形狀副本）、smoothstep（三次曲線）另立一份；三者需決定「一個 profile 模組」或「明確命名的三種」。
5. **需要新增 3 列計畫**（§12）：P1.14f（bench 與 ctl 入口、序列埠）、P1.14g（常數註冊表：RATE／HZ／DT／PEAK／RELEASE_TILT／MIN_PEAK 各一份）、P1.14h（FK/IK：`balance/kin.py` 為唯一，`space/`、`twin/` 副本改為由它匯入或互相校對）。

---

## 1. 動詞與 ctl 入口

| # | 概念 | 副本（M／T） | 格子 | 唯一的那份 | 移除它的列 | 守衛 |
|---|---|---|---|---|---|---|
| 1.1 | 指令表 | 唯一：`host/verbtable.py:26` `VERBS`（M＝T，檢查於 `host/verbs.py:83–89`） | host.server 指令表 | 即是 | P1.2（已列） | 見 §13-A |
| 1.2 | legsd 動詞分派 | M：`host/legs/ops.py:41` `api()`、`:151` `command()`（`:155–172` 第二張 if 鏈）；T：已無 `legs/ops.py`，搬到 `host/crankrig/verbs.py` | 機器 real（應消失） | `host/verbtable.py` | P1.8、P1.14b（已列） | 「8740 只剩退役註記」(§13-A) |
| 1.3 | legsd HTTP 路由 | M：`host/legs/daemon.py:141`（`/api/status`）、`:143`（`/`）、`:154`（`POST /api/<verb>`）；`deploy/endpoints.json:14` 仍登記 `legsd:8740` | 介面（不應存在） | host.server 的 HTTP 路由（12 §4，00-R6） | P1.8、00-R19（已列） | `rg 8740` 只剩退役註記 |
| 1.4 | ctl 檔協定（`lg <verb>` → `$CTL/cmd`、`status.txt`） | M：`host/legs/daemon.py:8`（說明）、`:35` `CTL_FILES`、`:40` `__init__`；`host/cal/boardcal.py:15, :192–194` 直接產生 `lg zero i v` 文字 | 介面（不應存在） | host.client（一條 ws 協定） | P1.8、P1.14c（已列；`lg zero` 刪除） | `tests/test_frozen_consumers.py:18–22` 已守 `:8740`、`ctl/status.txt`；擴充到 `cmd.tmp` |
| 1.5 | bench 控制台動詞 | `bench/jog.py:4`（自有 http :8745）、`bench/jog_http.py:15` `ROUTES`、`:66–68` `/api/state`、`/api/runs`；兩者都直接開序列埠（`bench/jog.py:280–294`） | 圖外（bench）→ 無列 | 併入 host.client 或退役 | **新增 P1.14f** | 同 §13-A；bench 路由由 AST 掃描只允許 `host/server.py`、`host/client/` |
| 1.6 | 動詞種類（kind）常數 | `host/kinds.py:53` `ALL = {**KINDS, **GESTURES}`；`host/verbs.py:17` 的 `ALL, MACHINE` 是另一個 `ALL`（同名不同義） | host.server | `verbs.py` 的 `ALL` 改名（00-R23 已列） | 00-R23 | 名稱守衛 §11 |
| 1.7 | 命令列 argparse | 唯一：`host/client/cli.py`（00-R5）；`bench/*` 各自 argparse（`bench/jog.py`、`bench/fwlog.py`…） | 介面 | `host/client/cli.py` | P1.3、00-R5 | bench 併入 §1.5 |

## 2. 安全限制與常數

| # | 概念 | 副本（M／T） | 格子 | 唯一的那份 | 移除它的列 | 守衛 |
|---|---|---|---|---|---|---|
| 2.1 | `HOLD_ERR`／`RAMP_ERR` = 4° | M：`host/legs/safety.py:17`；T：`host/crankrig/crankmap.py:17`；測試 `tests/test_legs_pure.py:15,141` 各自 import | host.server 安全規則 | T `crankmap.py:17`（M 的 safety 整檔搬走後） | P1.7、P1.14b | §13-B 常數註冊表 |
| 2.2 | 限位 `TH_MIN`／`TH_MAX`（0, 95）、`TRAJ_TH_MAX` | M：`host/legs/safety.py:18, :22`；T：`host/crankrig/crankmap.py`（同名，搬移） | 安全規則 | 同 2.1 | P1.14b | §13-B |
| 2.3 | `MOVE_PEAK_MAX`（15）、`RUN_PEAK`（600）、`TRIM_PEAK`（60） | M：`host/legs/safety.py:19–21`；T：`host/crankrig/crankmap.py:19–21` | 安全規則 | 同 2.1 | P1.14b | §13-B |
| 2.4 | 預設 move 速度 `PEAK`（7） | M：`host/legs/ops.py:26`；T：`host/crankrig/verbs.py:15`；另 `host/cal/boardrec.py:30` `PEAK = 40.0`（T，「block traj 最快」）— 同名不同值 | 安全規則 | 一個 `DEFAULT_MOVE_PEAK` 於安全規則；boardrec 的上限讀它 | **P1.14g** | §13-B（名稱＋值） |
| 2.5 | 加速度上限 5000 deg/s² | 唯一：`host/safety/accel.py:15–17`（`A_CLEAN_OBS`、`A_LIM`）；`bench/load.py:26`、`bench/lab_drive.py:72`（伺服台架，不同概念） | host.server 安全規則 | `host/safety/accel.py` | P1.14a（已列） | 把 `A_LIM` 的引用限於 `host/safety/accel.py` 與 `host.server` |
| 2.6 | `RUN_PEAK` 與 `TRAJ_DT`、`TRAJ_START_TOL` | 同 2.3 | 安全規則 | 同 2.1 | P1.14b | §13-B |
| 2.7 | 速度最低可辨識值 `MIN_PEAK = 10` | M：`host/tapes/tapestat.py:9`；`host/shadow/metrics.py:24`（註解寫 「(tapestat)」卻自己定義）；T：`host/tapes/tapestat.py:21`、`host/shadow/metrics.py:24` | 機器 real／影子 | `host/tapes/tapestat.py:9`（或 T 的 `:21`） | P4.3c（已列：metrics 改 import） | §13-B |
| 2.8 | `MAX_DELAY`、`FINE_STEP`、`COUNT_DEG`、`MIN_PEAK_LEG` | 唯一：`host/tapes/tapestat.py:10–`（M）／`:22–`（T）；無重複 | 介面（replay） | `host/tapes/tapestat.py` | — | — |
| 2.9 | 釋放傾角 `RELEASE_TILT = 5` | `host/safety/powerrules.py:20`；`host/served/realsession.py:45`（M）／`:44`（T），註解逐字相同 | host.server 安全規則 | `host/safety/powerrules.py:20` | **P1.14g** | §13-B |
| 2.10 | 認證逾時 `LIMIT = 60` | `host/safety/certify.py:60`（wall 秒）；`host/served/realscripts.py:34`（M）／`:36`（T）`LIMIT = CERTIFY_S`（同概念，兩名） | host.server | `CERTIFY_S` 單一來源（`certify.py`） | **P1.14g** | §11 名稱守衛 |
| 2.11 | 停止 gate（χ²、σ）| `host/tiltlearn.py:45`、`host/level.py:41`、`host/wallrest.py:46` | 離線分析 | 各自（統計門檻，非安全） | — | 不列為重複（§11 說明） |
| 2.12 | 誤差閘的另一來源（尚未合併） | `limits-envelope` 分支 `host/crankrig/errgate.py` 的 `CURRENT = {"hold": 4.0, "ramp": 4.0}` 與 `crankmap.py:17` 同值 | host.server 安全規則 | `crankmap.py:17` 讀 `errgate` 的導出值，`CURRENT` 只留一處 | P1.14a 收尾時 | 併入 §13-B 的註冊表 |

## 3. 校正檔寫入者與路徑

| # | 概念 | 副本（M／T） | 格子 | 唯一的那份 | 移除它的列 | 守衛 |
|---|---|---|---|---|---|---|
| 3.1 | 校正檔寫入 | **唯一寫入者（T）**：`host/cal/calstore.py:135` `update()`，原子寫入經 `host/cal/calhist.py:95–121`（`os.replace`）。M 尚無 calstore | 校正管理 | `host/cal/calstore.py:135` | P0.1（已列） | §13-C |
| 3.2 | 舊寫入者 `calib.save` | M：`host/cal/calib.py:162`；T：`host/cal/calib.py:196`（**定義仍在，T 的 host／ident 已無呼叫者**，只剩 `tests/test_calib.py:16–127`、`tests/test_server_check.py:33`） | 校正管理 | 刪除 `save`，測試改用 calstore | P0.1 | §13-C（寫入 allowlist） |
| 3.3 | `lg zero`／trim 寫入 | M：`host/legs/ops.py:96`（`_calib.save(new)`）、`:125`；T：無（已搬 `crankrig/verbs.py`，改呼 `rig.rezero`） | 校正管理 | `calstore.update` 經 `calrun.zero.apply` | P1.14c | §13-C |
| 3.4 | 歸零的重新寫入 | M：`host/cal/rezero.py:94`（`_calib.save(new, path)`）；T：`host/cal/rezero.py:56,127,188,249,259`（`replace(...)` 記憶體內，寫入經 store） | 校正管理 | `host/cal/rezero.py`（唯一的 rezero 入口，00-R2） | P0.3、P1.14c | §13-C |
| 3.5 | 超過半圈的歸零暫存 | M：`host/legs/ops.py:101–102` 寫 `zero-unbounded.json`（第二個狀態檔） | 校正管理 | 併入 calstore 的 `zero` 欄位或 journal | P0.3 | §13-C（寫入 allowlist 含此檔） |
| 3.6 | bring-up 的校正檔寫入（另一個 `CalFile.save`） | M：`ident/calfile.py:118`（`save`，tmp＋`os.replace`，`:146` 呼叫）；T：`ident/calfile.py:16–17` 已宣告「CalFile has no save of its own」 | 校正管理（bring-up） | `host/cal/calstore.py` | P0.2（已列） | §13-C |
| 3.7 | camd 的校正輸入 | `vision/camd.py` 不寫校正（只寫 `info.json` `:123` 與幀 `:105–109`）；校正來源是 `host/cal/boardcal.py:192–194`（`lg zero` 文字）與 `host/cal/skipwatch.py:14`（歸零） | camd → 校正管理 | camd 只送 `calrun.zero.apply{source:"camera"}` | P1.14c、P3.4（已列） | §13-C（camd 不寫） |
| 3.8 | 校正檔路徑 | `host/cal/calib.py:40`（M）／`:43`（T）`PATH`；`core/paths.py:28–29` `calibration_path()`；`ident/bringup.py:34–41`（`design/out/calibration.json` 與 `SIM_DIR` 自算）；`ident/apply.py:3` 的字面路徑 | 校正管理 | `core/paths.py:28` | P4.1（已列） | §13-C（字面路徑 allowlist） |
| 3.9 | 校正的「one place」讀取 | M：`ident/apply.py:47` `class Applied`；T：`host/applied.py`（同一類，搬移） | 校正管理 | T 的 `host/applied.py` | P3.9 | 單一類別名稱守衛 |

## 4. 序列埠開啟者

| # | 概念 | 副本（M／T） | 格子 | 唯一的那份 | 移除它的列 | 守衛 |
|---|---|---|---|---|---|---|
| 4.1 | 開 G474 的序列埠 | 唯一應有者：`host/link/linkio.py:74`（M）／`:83`（T），`exclusive=True` | 機器 real（HIL） | `host/link/linkio.py` | P1.9（已列） | §13-D |
| 4.2 | bridge 台架 | `bench/bridge.py:24`（M＝T）`serial.Serial(port, 115200, … exclusive=True)` | 圖外（bench） | 經 `host/link/linkio.py` 或退役 | 00-R12（已列「第二開啟者先 owner.read()」）；**升級為禁止** → P1.14f | §13-D |
| 4.3 | 韌體紀錄 | `bench/fwlog.py:20`（M＝T）`serial.Serial(port, 115200, timeout=0.2)` | 圖外 | 同 4.2 | 00-R12／P1.14f | §13-D |
| 4.4 | 延遲量測 | `ident/camlatency.py:57`（M）／`:59`（T）`serial.Serial(port, baud)` | 圖外（camd 相關） | 同 4.2 | 00-R12／P1.14f | §13-D |
| 4.5 | 埠口列舉 | `host/machsel.py:88`（`serial.tools.list_ports`，T）；`bench/jog.py:284`、`bench/lab_connection.py:42,53,65`（`glob /dev/cu.usbmodem*`）— 三處自列舉 | host.server 機器選擇 | `host/machsel.py` | P1.5、P1.14f | §13-D（`cu.usbmodem` 字面值只在 machsel） |
| 4.6 | 重連邏輯 | `bench/lab_connection.py:42–65`（自寫）；`host/link/linkwatch.py:40`、`host/link/linkcore.py:41` | 機器 real | `host/link/linkcore.py`／`linkwatch.py` | P1.14f | §13-D（重連 allowlist） |

## 5. 運動模型

| # | 概念 | 副本（M／T） | 格子 | 唯一的那份 | 移除它的列 | 守衛 |
|---|---|---|---|---|---|---|
| 5.1 | min-jerk 多項式 `10s³−15s⁴+6s⁵`（以 `τ` 回傳 u、du、d²u） | ① `host/plan.py:50` `min_jerk(tau)`（唯一完整版）；② M：`host/legs/safety.py:44` `minjerk(u)`（僅 u），`legs/engine.py:212` 使用；③ T：`host/crankrig/crankmap.py:44` `minjerk(u)`，`crankrig/engine.py:186` 使用；④ `host/shadow/anchor.py:19` `min_jerk(q0,q1,s)` | ② ③ 在 host.server；④ 在影子（host.server 內） | `host/plan.py:50` | ②③：**P1.7**（已列：`minjerk → plan.min_jerk(u)[0]`）；④：**P3.3**（Anchor 抽出時改 import） | §13-E：AST 掃描多項式樣式只允許 `host/plan.py` |
| 5.2 | 餘弦 run 形狀 `(1 − cos(kπu))/2`，`k=1` arrive、`k=2` roundtrip | M：`host/legs/run.py:86`；T：`host/crankrig/run.py:83`（同式）；形狀名稱表 `SHAPE[st.mode]` 同處 | host.server 運動模型 | `host/crankrig/run.py:83`（M 搬移後） | **P1.14b**（已列） | §13-E |
| 5.3 | 停留緩入 `EASE = 0.8 s` 與速率斜坡 | M：`host/legs/run.py:24`、`:78`；T：`host/crankrig/run.py:22`、`:75`。同一常數與同一斜坡算式 | host.server 運動模型 | `host/crankrig/run.py` | P1.14b | §13-B |
| 5.4 | 主機的 `plan_move`／`plan_path`（另一運動模型，用動力學） | `host/plan.py:148`、`:217`（主機自己的移動）；與 5.2 並存 | host.server 運動模型 | **決定**：兩者要成為一個 `Motion.plan` 接縫的兩個 profile（P1.4），不是兩套 run 機制 | P1.4（已列） | §12 決策 D1 |
| 5.5 | smoothstep `3u²−2u³`（三次，非 min-jerk） | `host/scripts.py:27` `smoothstep(u)`；使用者：`host/posehold.py:35`、`host/served/realscripts.py:51`、`ident/sim.py:82,147,175,198`、`ident/latency.py:16,24`；`host/profiles.py:8,15`（文件）；`bench/lab_trajectory.py:1`（註解「matches」） | 介面（腳本）／host.server | 同一處（`host/scripts.py:27`）；`plan.py` 收納 | 新 **D1** | §13-E：`smoothstep` 只定義於 `host/scripts.py` |
| 5.6 | `legs/ops.py`、`crankrig/verbs.py` 的 `ramp` 線性斜坡 | `host/legs/ops.py`（M）；`host/crankrig/verbs.py`（T） | host.server | `host/crankrig/` | P1.14b | §13-E |
| 5.7 | 網頁的 `EASE = 0.01`（播放平滑） | `web/control/playout.js:20` | 介面 | 無衝突（不同概念；見 §11） | — | — |

## 6. 錄製格式

| # | 概念 | 副本（M／T） | 格子 | 唯一的那份 | 移除它的列 | 守衛 |
|---|---|---|---|---|---|---|
| 6.1 | 錄製（tape）格式 `sp2.tape/1` | T：`host/tapes/tape.py`（`DT` `:26`、讀寫）、`host/tapes/tapeout.py`、`host/tapes/tape_export.py`；M 無 `host/tapes/tape.py`；M 的 `host/tapes/tapestat.py` 不依賴 tape（DT 語意仍留在 `legs/record.py`） | 介面（replay）／host.server | T 的 `host/tapes/tape.py` | P4.3（已列） | §13-F：只有 `host/tapes/tape.py` 寫 `*.tape.jsonl.gz` |
| 6.2 | legsd 錄製 `{"kind": …}` 列 | M：`host/legs/record.py:81`、`:104`；T：`host/legs/record.py` 只剩 3 行（已退化） | 機器 real（應消失） | `host/tapes/tape.py` | P1.7、P4.3 | §13-F |
| 6.3 | 回放格式 `hwc.run/1` | M：`host/record.py:7,90,101`（`hwc.run/1`）、`host/served/realrecord.py:1,85,124`；T：同檔，`realrecord.py:7` 說「tape 是來源、write_run」 | 介面（replay 頁） | 由 `host/tapes/tape.py` 匯出（`tape_export.py`），不另寫 | P4.3；**決定 D2** | §13-F |
| 6.4 | 影子的 wire 紀錄 | `host/shadow/wiretap.py`（M／T，名稱不得撞 `tape`，P2.2） | 影子 | 取 tape 的讀取器（P4.3） | P2.2（已列） | §13-F（命名） |
| 6.5 | Run 模型 | `host/tapes/runlog.py` 的 `Run`（`Run.from_tape`，`realrecord.py:7` 引用） | bring-up | 讀 tape 的唯一類別 | P4.3、00-R13 | §13-F |

## 7. DT／HZ／HOME／RATE／TICK 常數

| # | 概念 | 副本（M／T） | 格子 | 唯一的那份 | 移除它的列 | 守衛 |
|---|---|---|---|---|---|---|
| 7.1 | 主機 tick 800 Hz | `host/rate.py:5` `RATE = 800.0`（唯一定義）；`host/fwsend.py:52` `TICK = 1 / 800`（M＝T，重複的 800）；`host/delivery.py:65` `RATE = round(HOST_RATE)`（引用，但**同名**） | host.server／機器 | `host/rate.py:5` | **P1.14g** | §13-B 註冊表（800 的字面值只在 rate.py） |
| 7.2 | 讀取 100 Hz | `host/machine.py:51` `READ_HZ` | 機器 | 唯一 | — | — |
| 7.3 | 迴圈 200 Hz | M：`host/legs/engine.py:26` `HZ = 200.0`；T：`host/crankrig/engine.py:28` | host.server（真機迴圈） | `host/crankrig/engine.py:28` | P1.14b | §13-B |
| 7.4 | 影子 feed 20 Hz | `host/shadow/feed.py:20` `HZ = 20.0`（T）— 同名不同義 | 影子 | 改名 `FEED_PERIOD_S` | **P1.14g**（名稱） | §11 |
| 7.5 | 回放取樣 DT 5 ms | M：`host/legs/record.py:27` `DT = 0.005`；T：`host/tapes/tape.py:26` `DT = 0.005`（同值、同義）；`host/tapes/tapestat.py` 的 `from host.tapes.tape import DT` | 介面（replay）／host.server | `host/tapes/tape.py:26`（改名 `REPLAY_DT`） | P4.3 | §13-B |
| 7.6 | 求解器 RK4 步 `DT = 5e-3` | `host/launch.py:38`（M＝T）；**同值不同義**（solver step，非回放取樣） | 機器 sim | 改名 `SOLVER_DT` | **P1.14g**（名稱） | §11 |
| 7.7 | 家位（零位）pose | 唯一：`balance/kin.py:30` `ZERO = np.zeros(6)`；**另** `host/accept.py:25` `HOME = [0.0]*6`、`host/scripts.py:39` `HOME = lambda t: zeros`（同值，三份） | host.server | `balance/kin.py:30` | **P1.14g** | §13-B |
| 7.8 | 超時 `HOME = 20` s | `host/simulate.py:38`（同名、不同義：移動回家的時限） | 機器 sim | 改名 `HOME_TIMEOUT_S` | **P1.14g**（名稱） | §11 |
| 7.9 | 模擬 wall tick `TICK = 0.004` | `host/clock.py:28`（M＝T，時鐘 chunk，不同義） | 機器 sim | 改名 | P1.14g（名稱） | §11 |
| 7.10 | 相機視圖 `HOME_VIEW` | `host/robotjson.py:24` | 介面 | 無衝突 | — | — |

## 8. FK／IK

| # | 概念 | 副本（M／T） | 格子 | 唯一的那份 | 移除它的列 | 守衛 |
|---|---|---|---|---|---|---|
| 8.1 | 曲柄 IK／FK、pose 旋轉 | 唯一 Python 版：`balance/kin.py:62` `CrankIK`、`:35` `pose_rotation`；使用者：`host/hostfk.py:12`、`host/host.py:41`、`host/level.py:31`、`host/dynamics.py:39` | host.server | `balance/kin.py` | — | §13-G：`CrankIK` 只在 `balance/kin.py` |
| 8.2 | 空間搜尋用的 FK | `space/ik.py:96` `forward(P,W,q,R,t)`、`:256` `forward_legs`（M＝T） | 離線（space） | 由 `balance/kin.py` 驗證一致（或匯入） | **P1.14h** | §13-G：位元等價測試（同一組 q 比對） |
| 8.3 | 空間搜尋用的 IK | `space/nbgeom.py:99` `inverse(R,t)`、`space/nbscreen.py:61` `inverse_into` | 離線 | 同 8.2 | P1.14h | §13-G |
| 8.4 | 孿生的 FK／IK | `twin/home.py:36` `inverse(a)`、`:74` `forward(leg,q)` | 離線（twin/MJCF） | 同 8.2 | P1.14h | §13-G |
| 8.5 | JS 的旋轉（pose → Euler ZYX） | `web/shared/kin/plate.js:8` `plateEuler`（＝ `pose_rotation` 的 JS 版）；`web/shared/kin/placement.js:7` 匯入 `hwc/shared/kin/math.js` 的 `poseT`（**另一個 repo** 的第三份） | 介面 | 由主機送 `pose_R`（或 hwc 的一份）；頁面不另算 | **P1.14h** | §13-G（JS 旋轉只在 hwc） |

## 9. 頁面上的計算（應為零或只畫圖）

| # | 計算 | 位置 | 問題 | 應在哪 | 移除它的列 | 守衛 |
|---|---|---|---|---|---|---|
| 9.1 | 每軸 lag＝命令 − 讀數（無延遲補償） | `web/control/panels/legbars.js:15–19` `legLag` | 與主機 `tapestat.stat` 的誤差定義不同（主機扣掉延遲）；同一個數字兩種算法 | host.server 算，頁面顯示 | P4.3c／P1.14g | §13-H：頁面不得含 `theta_cmd` 相減 |
| 9.2 | 拖曳姿態（指標射線 → pose） | `web/control/dragmath.js:33` `dragPose` | 把點換成 pose 目標；主機的 IK 才算關節 | 頁面只送目標 pose；**判定為可接受**（非關節解） | — | §13-H：無 `inverse`／`ik` 名稱 |
| 9.3 | 投擲規格的換算（`command`、`toLog`、`fromLog`、`RANGE`、`ENVELOPES`、`randomShot`） | `web/control/catch/throwspec.js:17,45,50,56,65,67` | 同類範圍表另有 `host/rallylive.py:34` `RANGE`、`host/commands.py:87` `AIM_RANGE`（三份，同為 distance／azimuth／height 的界）；Python 端發球模型在 `host/pitch.py`（未逐行比對） | 範圍表只留 Python 一份，頁面只讀 | **P1.14f／P5.x**（決定 D3） | §13-H：範圍表只在一處（D3 指定） |
| 9.4 | 圓盤裁切（投擲點在半徑內） | `web/control/catch/pitcher.js:18–25` `clampDisc` | 主機也有 `AIM_RANGE` 裁切（`host/commands.py:87`，同類界） | 主機裁，頁面顯示裁後值 | 同 9.3 | §13-H |
| 9.5 | 旋轉與 atan2 的顯示換算 | `web/control/catch/pitcher.js:156`；`web/replay/wall.js`（sin/cos） | 顯示用，可接受 | 留頁面（僅顯示） | — | — |

## 10. sim／emu／real 路徑的重複 host.server 邏輯

| # | 概念 | 副本（M／T） | 格子 | 唯一的那份 | 移除它的列 | 守衛 |
|---|---|---|---|---|---|---|
| 10.1 | real 的迴圈與運動引擎 | M：`host/legs/engine.py`（`Engine`）＋`daemon.py`；T：`host/crankrig/engine.py` | 機器 real（HIL）→ 應併入 host.server | `host/crankrig/engine.py` | P1.7、P1.8、P1.14b | §13-A |
| 10.2 | real 的執行器（`RealRunner`／`RealLive`／`RealMachine`／`RealSession`／`RealConsole`／`RealCmd`／`RealRig`） | `host/served/realrun.py:32`、`host/served/reallive.py:49`、`host/served/realmachine.py:34`、`host/served/realsession.py`、`host/realconsole.py`、`host/served/realcmd.py`、`host/served/realrig.py`（M 有 7 個：realcmd、realconsole、realrun、realscripts、realsession、reallive、realmachine；T 另有 realrig） | 機器 real | 一個 `RealMachine`（machine.py 的 Protocol 實作）；其他為 CLI／顯示 | P1.5、P1.8、P1.14b（部分）；**新增 P1.14f 內含** | §13-A（`class Real*` 數量上限） |
| 10.3 | sim 機器 | `host/machine.py:81` `SimMachine`、`host/simulate.py:46` `Simulator`（M＝T，各自 loop） | 機器 sim（MIL） | `host/machine.py:81`（`Machine` Protocol `:69`） | P1.1、P1.14f（simulate 的 `/api/simulate` 只在 sim 掛，00-R9） | §13-A |
| 10.4 | emu 的 plant（兩種） | `host/emu/plants.py:23` `CrudePlant`、`:59` `MujocoPlant`；`host/emu/rig.py:57,59` 依旗標選擇 | 機器 emu（SIL） | 保留兩者但**選擇由 `--plant` 單一參數**；`CrudePlant` 必須標為「快速近似」 | 決定 D4 | §13-A（emu 只用 `host/emu/plants.py` 的 `Plant` 型別） |
| 10.5 | emu 的驅動 zero | `host/emu/drivelink.py:58` `zero(t)` | 機器 emu | 經 `machine` 的歸零（P1.14c） | P1.14c | §13-C |
| 10.6 | 三套 `emulator` 入口 | `host/emulator.py:44` `Emulator`、`:106` `EmuProcess`；`host/emu/rig.py` | 機器 emu | 一個 | P1.1、P1.14f | §13-A |
| 10.7 | 影子 vs 真機 的狀態機 | `host/shadow/metrics.py:130` `StateMachine`（名稱重複概念）；`host/shadow/engine.py`、`host/shadow/machine.py`（T） | 影子 | 名稱改 `ShadowMetrics`；狀態機只在 `shadow/machine.py` | P2.x（影子） | §11 |

## 11. 同名不同義（名稱守衛）

| 名稱 | 出現處 | 義 | 處置 |
|---|---|---|---|
| `ALL` | `host/kinds.py:53`；`host/verbs.py:17` | 動詞種類 vs 機器種類 | 00-R23 改名 |
| `HOLD` | `host/legs/`（HOLD_ERR）；`web/control/chart/timeaxis.js:7` | 誤差門檻 vs 圖表平滑秒數 | 網頁改 `HOLD_S` |
| `EASE` | `legs/run.py:24`（s）；`web/control/playout.js:20`（per s） | 緩入秒數 vs 平滑速率 | 網頁改 `PLAYOUT_RATE` |
| `HZ` | `legs/engine.py:26`（200，loop）；`shadow/feed.py:20`（20，period） | 迴圈率 vs 取樣週期 | 影子改 `FEED_PERIOD_S` |
| `DT` | `tape.py:26`（回放取樣）；`launch.py:38`（RK4） | 同值、不同義 | 改 `REPLAY_DT`／`SOLVER_DT` |
| `HOME` | `accept.py:25`、`scripts.py:39`（零位 pose）；`simulate.py:38`（秒） | 位姿 vs 時限 | 時限改 `HOME_TIMEOUT_S` |
| `PEAK` | `legs/ops.py:26`（7）；`boardrec.py:30`（40）；`verbs.py:15`（7） | 同概念、不同值 | §2.4 收斂 |
| `LIMIT` | `certify.py:60`；`realscripts.py:34` | 同概念、兩名 | §2.10 |
| `TICK` | `clock.py:28`（chunk）；`fwsend.py:52`（1/800） | 不同概念 | 改 `CHUNK_S`、`F5_PERIOD_S` |
| `MIN_PEAK` | `tapestat.py:9`；`shadow/metrics.py:24` | 同值 10 的兩份 | §2.7 |
| `RATE` | `rate.py:5`；`delivery.py:65` | 同一個 800 的兩名 | §7.1 |

## 12. 計畫列：既有與新增

**既有列即可移除的**：P0.1、P0.2、P0.3（calstore 與 rezero journal）；P1.2（verbtable）；P1.4（`Motion.plan`）；P1.5（machsel）；P1.7（`crankrig/` 搬移與 minjerk）；P1.8（legsd 退役）；P1.9（serial.owner）；P1.14a（`accel_bound`）；P1.14b（legs 運動模型併入）；P1.14c（`calrun.zero.apply`、`lg zero` 刪除）；P2.2（wiretap 命名）；P3.3（Anchor）；P3.4（boardcal 寫 store）；P3.7（skip 路徑）；P3.9（`Applied`）；P4.1（`paths.calibration_path`）；P4.3（sp2.tape/1）；P4.3c（metrics 引用 tapestat）；00-R2、00-R4、00-R5、00-R6、00-R9、00-R12（序列埠第二開啟者）、00-R13、00-R19（8740 停用）、00-R22（crankrig 命名）、00-R23（ALL 改名）。

**新增（本稽核提議，待協調者排程）**：

| 新列 | 內容 | 所屬 lane | 依賴 | 驗收 |
|---|---|---|---|---|
| **P1.14f** 控制與硬體入口一份 | `bench/*`（jog、jog_http、bridge、fwlog、lab_connection）與 `ident/camlatency.py` 不再開序列埠、不再有自己的 HTTP 路由；經 host.client（或退役）；`bench/bridge.py:24`、`bench/fwlog.py:20`、`ident/camlatency.py:57` 改走 `host/link/linkio.py`；`real*` 類收斂為一個 `RealMachine`（§10.2） | Lane A | P1.2、P1.8 | §13-A、§13-D 綠 |
| **P1.14g** 常數註冊表 | 每個常數一個擁有者：`RATE`（rate.py）、`HZ`（crankrig/engine）、`REPLAY_DT`（tape）、`SOLVER_DT`（launch）、`ZERO`（balance/kin）、`DEFAULT_MOVE_PEAK`（安全規則）、`RELEASE_TILT`（powerrules）、`MIN_PEAK`（tapestat）、`CERTIFY_S`（certify）；同名不同義全部改名（§11） | Lane A（改名）／Lane D（守衛） | 無 | §13-B 綠 |
| **P1.14h** FK／IK 一份 | `balance/kin.py` 為唯一；`space/ik.py`、`space/nbgeom.py`、`space/nbscreen.py`、`twin/home.py` 若需向量化，以 numba 核心實作並以**位元等價測試**對 `CrankIK`；JS 旋轉只留 hwc 一份 | Lane B（space／twin）＋ Lane E（JS） | P1.14g | §13-G 綠 |

## 13. 守衛測試設計（`tests/test_one_implementation.py`，隨 P1.14a–c 落地）

Repo 規則測試用 AST／字串掃描（與 `test_repo_rules` 同型），每條有 allowlist；新增違規即失敗。**不用**行號（會隨改動漂移）。

- **A. 入口與動詞**：掃 `host/`、`bench/`、`ident/`、`vision/`、`web/`；`self.path ==`、`add_route`、`ROUTES`、`BaseHTTPRequestHandler`、`websockets`／`aiohttp` 的 route 註冊只允許 `host/server.py`、`host/client/`、`host/web*`；`8740`、`ctl/status.txt`、`cmd.tmp` 字面值為零（`legs/daemon.py` 退役後）。`real*`／`Emu*`／`Sim*` 類數量上限（§10）。`VERBS` 的鍵集合等於 HTTP 與 ws 實際服務的動詞集合。
- **B. 常數**：`MODULE_OWNERS = {name: "host/…py"}`（RATE、HZ、REPLAY_DT、SOLVER_DT、ZERO、DEFAULT_MOVE_PEAK、RELEASE_TILT、MIN_PEAK、CERTIFY_S、HOLD_ERR、RAMP_ERR、TH_MIN、TH_MAX、RUN_PEAK、MOVE_PEAK_MAX、TRIM_PEAK、EASE、A_LIM、READ_HZ）。AST 找模組層賦值：每個名稱只能出現在擁有者；字面 `800`、`0.005`、`200.0` 不得出現在擁有者之外的 `= …` 賦值。
- **C. 校正寫入**：寫入 `calibration.json` 的呼叫（`open(…,"w")`、`write_text`、`os.replace`、`os.rename`、`json.dump` 到該路徑）只允許 `host/cal/calstore.py`、`host/cal/calhist.py`；`calib.save` 不得存在（刪後）；`zero-unbounded.json` 等第二狀態檔不得存在；字面 `design/out/calibration.json` 只在 `core/paths.py`；camd 模組不得 import `calib`／`calstore`。
- **D. 序列埠**：`serial.Serial(`、`serial_for_url(`、`os.open("/dev/`、`glob("/dev/cu.usbmodem`、`cu.usbmodem` 字面值的允許清單：`host/link/linkio.py`、`host/machsel.py`（只列舉）。
- **E. 運動模型**：多項式樣式（`10 *` … `15 *` … `6 *`，或 AST 常數 10/15/6 的 BinOp 組合）只允許 `host/plan.py`；`(1 - np.cos` 與 `np.cos(np.pi` 的 run 形狀只允許 `host/crankrig/run.py`；`def smoothstep` 只允許 `host/scripts.py`。
- **F. 錄製**：`*.tape.jsonl`、`sp2.tape/1` 字面值的寫入只在 `host/tapes/tape.py`、`host/tapes/tapeout.py`；`hwc.run/1` 的寫入只在 `host/tapes/tape_export.py`；`from host.legs.record` 不得存在。
- **G. FK/IK**：`class CrankIK`、`def pose_rotation` 只在 `balance/kin.py`；`space/`、`twin/` 的 FK 函式以**等價測試**（隨機 1000 個 q，`np.allclose` 1e-9）對 `CrankIK.forward` 比對（測試而非禁止，因為 numba 核心需要）。JS：`function plateEuler`、ZYX Euler 字面值只在 hwc。
- **H. 頁面**：`web/control/**/*.js` 不得含 `theta_cmd` 相減（`- …theta`）、`inverse(`、`ik(`；範圍表（`RANGE = {`、`ENVELOPES = {`、`AIM_RANGE = {`）只在 Python 一份（D3）；`throwspec.js` 只讀該表。

## 14. 決策（需協調者或使用者裁定；稽核不替代）

- **D1 運動 profile**：min-jerk（plan）、cosine（run）、smoothstep（scripts）是三種曲線。建議：`host/plan.py` 收納三者，命名 `profile_minjerk`、`profile_cosine`、`profile_smoothstep`，腳本與 run 都 import；若要保留 smoothstep 的語意，在檔內寫明它不是 min-jerk。
- **D2 錄製**：`sp2.tape/1` 為唯一錄製格式；`hwc.run/1` 只當匯出格式。建議採用。
- **D3 投擲規格**：三份範圍表（`host/rallylive.py:34`、`host/commands.py:87`、`web/control/catch/throwspec.js:56`）合併為一份（指定擁有者後，頁面只讀）。
- **D4 emu plant**：`CrudePlant` 與 `MujocoPlant` 是兩個真實的選項（快速 vs 真力學），建議保留但改為單一參數，不得在 `rig.py` 硬分支。

### 裁定（協調者 2026-11-29 21:0x）

- **D1**：三種曲線是三個不同的形狀，各一份、放同一個純模組 `host/profile.py`（`min_jerk`、`cosine`、`smoothstep`，各自寫明語意與用途；實機路徑可 import）；`host/minjerk.py` 併入它，`stamp-minjerk` 改 import `host/profile.py`。
- **D2**：採用。`sp2.tape/1` 是唯一錄製格式，`hwc.run/1` 只當匯出。
- **D3**：一份投擲規格，擁有者在 host（Python，`host/` 內單一模組）；頁面只從 hello 讀，不再有自己的表。
- **D4**：採用。emu plant 是一個參數（crude／mujoco），`rig.py` 不硬分支。
- **P1.14f**（控制與硬體入口一份）→ Lane C；**P1.14g**（常數註冊表與改名）→ Lane D（守衛＋改名，避開 Lane A 正在改的檔，衝突時排在 Lane A 的系列之後）；**P1.14h**（FK／IK 一份）→ Lane D，觸及 closure（`space/`、`twin/`），排入**下一個** stamp day（X71：在那之前 numba 副本以位元等價測試釘住 `CrankIK`，固定終點）。

## 15. 未覆蓋與限制

- 未逐行比對 T 上所有 `host/crankrig/*` 與 M 上 `host/legs/*` 的差異；只列上表所引用的行。
- `limits-envelope` 分支（`errgate.py`、`a8909138`）不在 M／T 上，只在 §2.12 以「尚未合併」標記。
- 未執行 `grep` 以外的靜態工具（basedpyright、vulture）；「未使用」的判定（如 T 的 `calib.save`）以 `git grep` 呼叫點為準。
- 網頁端 `web/replay/wall.js` 的 sin／cos 未逐行判定。
- 「唯一的那份」是建議，不是既成事實；D1–D4 未裁定前，對應列保持待定。
