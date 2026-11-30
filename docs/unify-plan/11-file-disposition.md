# 11 — 檔案處置總表（file disposition）

> **整合勘誤（2026-11-28，優先於本章其餘內容；見 [00-README](00-README.md)）**：11-C4 已刪除（與 10-C2 矛盾，00-R2）；11-C7 的命名已定 `crank-level`（00-R22）；§5 的 E 系列是 P 步驟的檢視、不是獨立 commit（00-R26）；新增 §2.O 進入點註冊表（189 個入口，00-R25）；stamp-day 項移到 13 §C（00-R30）。

> 範圍：統一化（unification）觸及的每個檔案／模組／頁面／腳本／行程／felix 產物，以及所有已發現的孤兒與重複。
> 本文件只是「計劃」，代碼唯讀；不執行、不改任何 repo 檔案（除本檔）。
> 基準：oscar `main` = `3ba6e417`（`git worktree list` 驗證）。路徑相對 `stewart-platform-2-0`，除非另註。
> 來源：T11（測試／約束／孤兒／重複）、T1（所有權）、T6（紀錄）、T10（部署）分析，以及 P0–P5 設計（`03`–`08` 號文件）。

---

## 0. 讀法

### 0.1 去向代碼

| 代碼 | 意義 |
|---|---|
| keep | 不動（含「被他人 import 但不編輯」） |
| change | 原地修改，檔名不變 |
| merge into X | 功能併入 X，原檔刪除（原檔不留 shim，除非「過渡 shim」另註） |
| delete | 刪除（git 可還原的，先做後報；felix 上不可還原的需使用者在聊天中確認，見 §6） |
| historical-keep | 保留、凍結，只供重現／引用，不再維護 |
| add | 新增檔案（表內「現在的角色」寫「不存在」；已用 `ls` 驗證不存在） |

### 0.2 workstream 步驟編號

步驟編號採**各設計文件自己的編號**（`03` = P0.x、`04` = P1.x、`05` = P2.x、`06` = P3.x、`07` = P4.x、`08` = P5.x）。
全資料夾的 P3 編號一律用 `06` 的（**camd 監督 = P3.2**、**視覺擬合寫 store = P3.4**、**校準動詞 = P3.5**、**skip 監看併入 owner／移除 `skipwatch.lg()` = P3.7**、**felix 視覺切換與 TCC = P3.10**）；`07`、`03`、`04`、`08` 內舊的架構編號已就地改正。

### 0.3 存在性驗證

下列路徑皆已用 `ls`／`wc -l` 驗證（oscar）或 `felix ls`（felix）。
**驗證結果為「不存在」的路徑**（均屬「待新增」，不是遺漏）：
`host/paths.py`、`host/cal/calstore.py`、`deploy/`（整個目錄）、`docs/deploy.md`、`hwc.json`（本 repo 無此檔；T11 更正）、`lg`（只在 felix `~/tmp/sp2/bin/lg`，repo 內沒有）。

### 0.4 每則事實的證據

表內事實附 `path:line`。標「（設計表）」者表示行號取自 `03`–`08` 設計文件的當時驗證，本次未重讀；實作者在動工前必須先重跑 `rg -n` 對一次行號。

---

## 1. 禁區與硬規則（所有處置都不得違反）

| 規則 | 內容 | 驗證方式 |
|---|---|---|
| 簽章 closure（實數 159，非文件所寫 155） | 以下檔案**不可編輯**：`host/{__init__,clocksync,delivery,dynamics,firmware,fwbase,fwboot,fwkernel,fwplay,fwpower,fwreads,fwsend,fwslots,host,hostfk,level,machine,modes,plan,rate,runner,usb,usbring}.py`、`balance/{camera,kin,sensor,plant,control,estimator,ball,joints}.py`、`space/limits.py`、`rl/fit.py`、`twin/build.py`、`source/closure.py`、`source/provenance.py` | 每個 commit 跑 `uv run python tools/closure-guard.py`，必須 `0 in it`（`tools/closure-guard.py:19`；`tests/test_closure_guard.py:124-126` 只斷言 `len > 100`，故改成比對 `--count`，見 §5 E14） |
| 300 行 | `.py .js .mjs .c .h` 每檔 ≤ 300（`tests/test_repo_rules.py:18,23,41-51`，`OVER={}` 且精確）。已貼線：`host/live.py`(300)、`host/safety/certify.py`(300)、`web/control/main.js`(300)、`space/limits.py`(300)、`tools/stages.py`(299)、`tests/test_lane_place.py`(299)。**這些檔案不可增行** | `tests/test_repo_rules.py` |
| hwc/1 凍結 | 只加不改；新 wire 欄位走 consumer 自有的 `**extra`（hello／frame 頂層鍵）。若真要動 hw-console：先在 hw-console commit＋push，再 `uv lock --upgrade-package hwc` | P4.3a 是唯一的 hw-console 改動（行為，不是 schema） |
| 每個 commit 立刻 push | 新 worktree 從 origin/main 切 | — |
| 重運算只在 felix | `sh tools/run.sh …`；oscar 只跑幾秒內的輕檢查 | `tools/run.sh:125` |
| 合併閘 | `npm run lint` ＋ `npm run test:changed`；不跑 `npm test` | — |
| STEP／`web/assets/` | 不手改 | — |
| 實機 | 任何步驟不得開 serial、不得 Enable；需使用者在場的實機門檻（H-*）另列 | 見各設計 |
| bench 編號檔 | 不改名（結果 README 引用，`docs/entrypoints.md:41`） | — |

---

## 2. 處置總表（依區域）

### 2.A host（真機路徑與核心）

| 路徑 | 現在的角色 | 去向 | workstream 步驟 | 理由 |
|---|---|---|---|---|
| `host/cal/calib.py` | 7 鍵 host 校準：`Calib.to_json()` 只輸出 `version,legmap,sign,turns,zero,current_ma,meta`（`:81-83`）；`save()` 整檔覆寫（`:162-176`）；`require_signed`（`:130-138`）；`PATH`（`:40`）、`default_path()`（`:142`） | **change** | P0.1（`save` 變 shim、新增 `write_host`、`Calib.rev/gate`）、P0.4（`require_signed` 用 `gate`）、P0.6（單一 `RATIO`/`TURN`）、P4.1b（`default_path()`→`paths.calibration_path()`） | B1 資料遺失：writer 丟掉其他區段（`ident/calfile.py:109-116`），須改為讀-改-寫並保留未知頂層鍵 |
| `host/cal/calstore.py` | 不存在 | **add** | P0.1 | 唯一寫入者：flock、欄位級樂觀鎖、每 rev 一份 gz 快照、`restore`/`diff` |
| `host/calsign.py` | 不存在 | **add** | P0.4（`geom_of`/`check_geom` 於 P0.6） | 簽核閘：`wiring_hash(legmap,sign)`、`verdict()`；關閉 B2 |
| `host/cal/calcli.py` | 不存在 | **add** | P0.4 | P0 的操作介面（status/history/diff/restore/signoff/restamp…）；P3.5 的 `cal.*` ws verb 呼叫同一批函式，不另寫 |
| `host/cal/rezero.py` | 重設零點：`TURN`（`:29`）、`rezero()`（`:61-99`）、存檔（`:94`）、更新 `host.cal`（`:97`）；失敗後 G474 已被 ORIGIN 重標但檔案未動，docstring「machine is as it was」不成立（T11/P0 F8） | **change** | P0.3（journal＋rollback＋`reconcile`）、P0.6（`from host.cal.calib import TURN`） | 重標是 RAM 揮發（`firmware/g474/core/fw_config.c:1-3`），可用 `origin(floor0)` 精確還原 |
| `host/served/realmachine.py` | 真機 `Machine`：`power`、`origin`（`:151-189`）、`_require_live`（`:190-199`） | **change** | P0.3（`hold_enable`、`adopt()`）、P1.4（`set_calib` 取代外部直接改 `m.expect`，見 legs/ops）、P1.1（powerview 取用） | rollback 失敗時需阻擋 enable；`current` 不得再從外部戳 `m.cfg_sent` |
| `host/served/realsession.py` | 真機 Session：`MODES`（`:46`）、`power`（`:103-157`）、`_release_guard`、`release_retry(force=True)`（`:141`）、`set_mode`（`:159-170`）、`_balance`（`:195-211`）、`open` 洩漏（`:71-80`）、`serve/main`（`:231-269`） | **change**（大改） | P1.1（規則抽到 `powerrules`、`release_retry` 預設 `force=False`、`open` 失敗清理、拒絕 runner 死後 enable）、P0.3（open 時 `reconcile`）、P1.4（刪 `MODES`）、P1.8（刪 `serve/main`）、P3.9（載入 `Applied`）、P5.1（刪 `set_mode`/`_balance`） | 真機與 sim 規則只能有一份；`_balance` 用名目相機/濾波，沒套用校準 |
| `host/realconsole.py` | stdin 無 lease 主控台（`:31-55`）；stdin EOF 即停機（`:33`） | **delete** | P1.8 | 被 `host.server --machine real`＋`host.client` 取代；`tests/test_realsession_safety.py:79-140` 的 serve 類測試一併刪 |
| `host/served/reallive.py` | 真機 served session（288 行）：3 個 guarded thread、`drive`（`:135-149`）、`hold`、`_watch`；imports `realsession`（`:34`）、懶載入 `plant.params/servo`（`:277-278`） | **change** | P1.1（`drive(epoch=)`，Stop 作廢待啟動）、P1.7（一次拆成 `realrig`、`realstops`、`realdrive`〔搬 `_watch/drive/hold`〕，加 `companions`，降到 < 230 行；10-C9）、P2.4c（`ShadowFeed` 掛 `companions`）、P5.2（只改 `realdrive`） | 已 288 行，**任何新增都必須先拆檔**（300 行規則） |
| `host/served/realdrive.py` | 不存在 | **add** | P1.7（搬移，10-C9）；P5.2、P5.4 擴充（相機檢查、trial） | 承接 `drive/hold/_watch`、trial 邏輯；讓 `reallive.py` 留空間 |
| `host/served/realrun.py` | 800 Hz 真機 tick：`sent_log`（`:41,100-101`）、`_tick`（`:84-101`）、`_die`（`:70-75,103-110`） | **change** | P2.2（刪 `sent_log`、加 `recent()`）、P5.2（`sensor.poll()`；相機故障轉 Hold，不 `_die`） | `sent_log` 與 `Recorder` 記同一份 `(t,q)`（P2 F2） |
| `host/served/realframe.py` | 真機 hello/frame：`MODES`（`:25`）、`mode_of`（`:28-29`）、tilt cap 無 guard（`:36-39`）、`driver`（`:73`）、不含 est/cam/catch/ret | **change** | P1.4（hello 用 `modereg`＋readiness）、P1.5（`machineInfo`/`verbs`/`power_can`/`lease`）、P2.4c（`shadow`）、P5.4（`readiness`/`trial`/`mode_keys`） | 與 sim 同一套 hello/frame 詞彙；修 `tests/test_real_live.py:45` 已過期的 modes 斷言 |
| `host/served/realcmd.py` | 真機命令閘：`ACTIONS`（`:18`，與 `wiremsg.py:22` 完全相同）、`claim`/`leads`（`:29-38`）、`mode` 只收 idle（`:72-76`）、`:85-86` 拒絕其餘、`record` verb（`:89-97`）、`meta.hz`（`:94`） | **change** | P1.2（刪 `ACTIONS`；用 `verbs`）、P1.3（`leasing`）、P1.7/P3.5（加 `legs`/`cal` 分支）、P5.5（`mode`→`realmodes.start`；刪 `record` kind，改為 `script.record` 欄位） | 動作名單只能一份；GUI 目前永遠送不出 `claim`，真機無法操作（T1 Critical） |
| `host/policy.py` | `POLICY`/`REAL_POLICY`/`TAKEN`/`KINDS`；`REAL_POLICY.free` 只有 `power stop`（`:35`） | **change** | P1.2（改為 `verbs.policy_for(kind)` 導出） | 兩張政策表（D3）合為一張 verb 表；`stopScript` 在真機改為 free |
| `host/verbs.py`／`host/safety/powerrules.py`／`host/safety/powerview.py`／`host/leasing.py` | 不存在 | **add** | P1.1（powerrules＋powerview）、P1.2（verbs）、P1.3（leasing） | 單一 verb 表、單一電源規則、單一 lease 規則（sim 與 real 共用） |
| `host/commands.py` | sim 命令分派；power 分支只擋 `h.lost` 後直送（`:69-72`）；`AIM_RANGE`/`aim()`（`:81-97`） | **change** | P1.1（power 走 `powerrules`）、P1.4（move/script modeless、`dry`）、P5.5（aim 範圍移到 `aims.py`） | sim 也要有 release guard；aim 範圍三處定義合一 |
| `host/report.py` | sim hello/frame（`:197-246`） | **change** | P1.3/P1.5（`driver`/`lease`/`power_can`/`machineInfo`）、P2.4c（`shadow: null`）、P5.4（mode keys 搬 `modeframe`） | 詞彙對齊 |
| `host/live.py` | sim Live（**300 行，不可增**）；`KF = KFSpec()`（`:54`） | **change**（淨行數 ≤ 0） | P1.3（`self.lease`）、P5.1（`KF` 改從 `modectx` 匯入、`_enter` 改呼叫新 builder） | `KFSpec()` 在 `host/live.py:54` 與 `host/served/realsession.py:210` 重複定義 |
| `host/livestate.py` | `pick_camera`（`:40-48`）；`--camera` 為最後一個 argv 時 `IndexError`（`:45-46`） | **change** | P3.3 | 改為 `SystemExit` 並加入 `camd[:sock]` 規格 |
| `host/modereg.py` | 8 個 mode 的註冊（21 行） | **change** | P1.4（`ModeSpec` 加 `group/summary/needs`）、P5.4（`stage/camera/needs/balls`） | 三套 mode 詞彙（`modereg.MODES`、`realframe.MODES`、`Session.MODES`）合一 |
| `host/safety/modegate.py`／`host/safety/ladder.py`／`host/safety/trialmeter.py`／`host/modeframe.py`／`host/modectx.py`／`host/aims.py`／`host/served/realmodes.py` | 不存在 | **add** | P1.4（readiness 骨架）→ P5.1（modectx）、P5.4（readiness 全、ladder、trialmeter、modeframe）、P5.5（realmodes、aims） | 真機啟動 Balance/Catch/Return/Rally 的階梯、同一份 readiness 供 GUI 與 CLI |
| `host/automodes.py` | sim mode builder，直接讀 `live.*`（51 行） | **change** | P5.1 | 改為 `build(ctx, mode, plan)`，讀 `ModeContext`；sim 與 real 共用 |
| `host/returner.py` | Return（296 行）；glide lambda（`:66`）、`AIM`（`:58`） | **change** | P5.1、P5.5 | glide lambda 與 `rallylive.py:81` 逐字重複→`ModeContext.glide()`；`AIM` 移 `aims.py`；已貼線，只准淨減 |
| `host/rallylive.py` | Rally（183 行）；`AIM/RANGE`（`:33-34`）、`wall`（`:46-50`）、`of`（`:75-84`）、`configure`（`:53-72`） | **change** | P5.1、P5.5、P5.7 | 同上；真機 `set_wall=None`（牆是實體） |
| `host/retlearn.py` | Return 接觸擬合；`call(learned,args)` 同步等待（`:80-104`，`:97`） | **change** | P5.6 | 真機不能在 tick 內阻塞：新增 `wall` 模式（非阻塞送出、逐 tick `poll(0)`） |
| `host/hostframe.py` | 共用 frame 建構（104 行）；被 `reallive.py:30` 匯入，會帶進 mujoco | **change** | P1.5（`identity()`）、P5.5（`aims_hello`） | P4.3d 之後，`host.served.realrecord` 不再經它載入 mujoco；`hostframe` 本身的重 import 待 P1.8 處理 |
| `host/machsel.py` | 機器選擇／gate：`run_real`（`:125-129`）、`--machine` 預設 `sim`（`:55`）、`gate`（`:87-97`） | **change** | P1.7（`--rig`）、P1.8（刪 `run_real`）、P4.2a（`--check`、`SP2_MACHINE`）、P0.6（`gate(rig=)`）、P1.9（owner claim） | `run_real` 無呼叫者（T1 孤兒）；env 預設讓 launchd 不改 plist 即可切換 |
| `host/server.py` | hub 組裝（138 行）：`RUNS`（`:49`）、`real_config`（`:62-74`）、`add_routes`（`:112-120`）、SIGHUP 只註冊真機（`:110-111`）、`offwire.prestart` 只非真機（`:129-131`） | **change** | P1.3（`max_msg=4 MiB`、lease）、P4.1b（`RUNS`→`paths.runs_dir()`）、P4.2a（`--check`、`/api/deploy`）、P3.2（`camproxy.add_routes`）、P5.6（真機有相機時 prestart） | 保持 ≤ 300；新路由放新模組 |
| `host/client.py` | agent 客戶端（**293 行**）；`RENEW=1.0`（`:28`）；power stop 也先 claim（`:280-283`）；`_params` 錯誤（`:225-230`） | **merge into** `host/client/`（套件） | P1.3 | 拆成 `host/client/{__init__,api,cli,render,__main__}.py`（12 §5），`from host.client import Client` 與 `python -m host.client` 仍有效；子命令全由 `cli.py` 自目錄產生，**不新增** `cal.py`、`modes.py`（00-R5） |
| `host/record.py` | sim 錄製（hwc.run/1）；寫入 `OUT`（`:45`）；rounding 4 dp | **change** | P4.1b（`paths.runs_dir()`）、P4.3f（寫 `meta.kind="sim-ball"`）、P4.3c（rounding/provenance 對齊） | 與 `realrecord` 的 provenance／取整不一致（T6 §2.3-4） |
| `host/served/realrecord.py` | 真機 script 錄製：`sent`（`:55`）、`calibration_sha`（`:138-141`）、`unique()`（`:114-120`）、`sent_mismatch`（`:105-110`） | **change** | P2.2（刪 `sent`/`sent_mismatch`、加 `meta.wire`）、P4.3d（寫 tape＋hwc doc；`calibration_sha`→`tape.calibration_identity()`；重 import 移進函式；刪 `unique()`） | 保存原始 Run，使 ident 可用真機資料（T6 Important）；去掉 mujoco 的連帶載入（P4 F4） |
| `host/emulator.py` | pty 模擬 G474 子行程（180 行） | **change** | P5.3（`--camera-fd`、`ball` 指令、曝光對齊） | emu-first 驗證需要相機/球通道 |
| `host/emu/rig.py` | emu 校準：`TURN`（`:26`） | **change** | P0.6 | `TURN` 單一來源（`from host.cal.calib import TURN`） |
| `host/emu/camwire.py`／`host/emucam.py` | 不存在 | **add** | P5.3 | 模擬相機側通道 |
| `host/link/linkcore.py` | 序列連線核心；`_write`（`:90-111`）、`_pump`（`:140-159`）；CONFIG 傳送條件（`:207-216`） | **change** | P2.2（`self.tap`＋4 行）、P1.1（Q2：若測試失敗才加 `drives` 條件） | 線上位元組的唯一旁路點 |
| `host/link/linksup.py` | 連線監督；CONFIG 閘（`:108-113`） | **change（條件式）** | P1.1 Q2 | 僅當 `test_config_not_sent_to_booting_g474_with_drive_on` 失敗才改 |
| `host/link/linkio.py` | `SerialTransport(exclusive=True)`（`:72`）；busy 錯誤訊息（`:74-76`） | **change** | P1.9 | 錯誤訊息附上 `serial.owner` 描述 |
| `host/link/linklog.py` | 原始 link log（`RawLog`、`read_raw`） | **keep** | — | 作為 P2.7 離線 replay 的輸入；tap 與它並行，不取代 |
| `host/safety/certify.py` | 認證 worker；`save_run`（`:123-125`）；**300 行** | **change（淨行數 ≤ 0）** | P2.2 | `save_run` 簽名改為不帶 `sent`；已貼線 |
| `host/served/realmove.py`／`host/served/realscripts.py` | 真機 Move／Script；`FIRST_SCALE`/`RUNG`（`realscripts.py:36-37,55-57`）；`:133-138` | **change** | P1.1（`epoch`）、P5.4（`FIRST/RUNG/max_scale` 搬 `ladder.py`，realscripts 改 import） | 單一階梯定義 |
| `host/world.py`／`host/disturb.py` | sim 動作名單（`world.py:17`、`disturb.py:46`）；`disturb.py` 295 行 | **change** | P1.2 | 動作 tuple 改由 `verbs` 匯入；`disturb.py` 只准淨減 |
| `host/trial.py`／`host/launch.py` | `MODES` 子集（`trial.py:29`、`launch.py:40`） | **change** | P1.4 | 改名 `TRIAL_MODES`/`LAUNCH_MODES`，並加斷言為 `modereg` 子集 |
| `host/served/realtwin.py` | 真機的 Plant twin（41 行）；`twin_of`（`:20-25`）使真機 process 本來就載入 MuJoCo | **keep** | — | 真機 process 載入 mujoco 是既成事實（P2 F3）；`tests/test_real_no_sim_imports.py` 只管模組 import 時機 |
| `host/robotjson.py` | `source_hash`＝canonical rig 的 sha256（`:47`） | **keep** | — | 與 `calibration_sha` 不同概念（D7）；僅在文件註明，不改 |
| `host/frf.py` | 平衡 chirp 的 log-band H1 FRF | **keep** | — | 與 `host/legs/frf.py` 是**不同演算法**，數值 A/B 通過前不合併（T6 §2.6） |
| `host/plan.py`／`host/machine.py`／`host/host.py`／`host/runner.py`／`host/fwpower.py`／`host/rate.py`／`host/level.py` 等 closure 檔 | 簽章 closure 內 | **keep（禁止編輯）** | — | 以呼叫側包裝處理；`min-jerk` 重複（D13）的修正只在 closure 外的副本，`host/plan.py` 為 owner |
| `host/tapes/tape.py`／`host/tapes/tapestat.py`／`host/tapes/tape_export.py`／`host/paths.py`／`host/preflight.py`／`host/deployinfo.py`／`host/deploygate.py` | 不存在 | **add** | P4.3b／P2.4a（建立；P4.3c 擴充，11-C1、10-C7）／P4.3e／P4.1a／P4.2a／P4.2a／P4.2b | 見 §3 重複解決與 §5 步驟 |
| `host/applied.py` | 不存在（原 `ident/apply.py`） | **add**（由 `ident/apply.py` 搬來） | P3.9 | 讓 host 真的吃到擬合後的相機與延遲；`ident/apply.py` 無 host 匯入者（T9） |
| `host/calverbs.py`／`host/cal/caljobs.py`／`host/cal/boardrec.py`／`host/cal/skipmonitor.py`／`host/camera/visionwork.py`／`host/camera/camproxy.py` | 不存在 | **add** | `calverbs`：P1.7 建立（`calrun.{zero.apply,trim,current}`）、P3.5 擴充；`caljobs`：P3.5；`boardrec`：P3.6；`skipmonitor`、`visionwork`：P3.7a；`camproxy`：P3.2 | 校準 verb、板子錄製、skip 監看（owner 內）、worker 內的視覺數學、camd 代理 |
| `host/crankrig/`（`limits/run/engine/verbs/loop/replay.py`）、`host/served/realrig.py`、`host/served/realstops.py` | 不存在 | **add** | P1.7 | 腿對腿（crank-level）能力成為 owner 內的 rig；daemon 退場 |
| `host/shadow/`（`wiretap/events/metrics/engine/anchor/feed/machine/floor/replay.py`） | 不存在 | **add** | P2.2、P2.3、P2.4a–c、P2.7 | 影子孿生（名稱見 §4 C3） |
| `host/owner.py` | 不存在 | **add** | P1.9 | `serial.owner` 諮詢式鎖：說出誰佔用序列埠 |

### 2.B host/legs（腿對腿 daemon 與分析函式庫）

| 路徑 | 現在的角色 | 去向 | 步驟 | 理由 |
|---|---|---|---|---|
| `host/legs/daemon.py` | 第二個 G474 owner：HTTP＋ctl 目錄；預設 8740（`:41,176`）；runs 預設（`:178`）；`open_session`（`:165-167`） | **delete** | P1.8（先 P1.7 搬完功能、P3.7/P1.8 把消費者改指 hub） | 兩套 verb、兩份格式、兩份安全規則；與 `lab:15` 的 8740 衝突（D10） |
| `host/legs/engine.py` | 200 Hz 引擎，直接 `m.power`（`:129-156`）繞過 `Session.power` | **merge into** `host/crankrig/engine.py` | P1.7 | 一律走 `session.power`；刪 `try_release` 與 `status_txt/status_seq/cid` |
| `host/legs/ops.py` | HTTP/ctl 兩個門的 verb 邏輯；`calib.save`（`:92,121`）；`zero-unbounded.json`（`:97-98`）；ctl 單 token 行會讓 daemon 崩（`:147-149`）；ctl `move` 覆寫進行中的 run（`:193`） | **merge into** `host/crankrig/verbs.py` | P1.7（+P0.5） | 持久化改走 `calstore`（`trim_pending`）；ctl 兩個 bug 隨門刪除而消失，**不另修**（P1 DV7） |
| `host/legs/run.py` | run 流程；`calibration_sha()`（`:30-36`）；`SHAPE`（`:25-28`） | **merge into** `host/crankrig/run.py` | P1.7；P4.3b（header 改 `tape.header`） | `calibration_sha` 重複（F6）→ `tape.calibration_identity()` |
| `host/legs/safety.py` | 軌跡驗證／限幅；`th_q/q_th`（`:36-37`）；`minjerk`（`:44`，不 clamp） | **merge into** `host/crankrig/crankmap.py` | P1.7 | `th_q/q_th` 成為唯一來源（`host/cal/boardcal.py:48-50`、`host/cal/boardrun.py:61-63` 改 import）；`minjerk` 改呼叫 `host.plan.min_jerk`（closure 內只呼叫不編輯） |
| `host/legs/looptime.py` | `LoopStats`（overrun = 週期 > 1.5×） | **merge into** `host/crankrig/loop.py` | P1.7（定義統一至 `realrun.jitter` 屬 P4.3） | 兩種 overrun 定義（T1） |
| `host/legs/page.py` | legs 自己的 HTTP 頁 | **delete** | P1.8 | 功能併入 `web/control` 的 Bench workspace（P1.7 `web/control/bench/legs.js`） |
| `host/legs/record.py` | 逐行 JSONL RunWriter（163 行） | **merge into** `host/tapes/tape.py` | P4.3b；過渡 shim 至 P4.5 | 唯一原始紀錄格式 `sp2.tape/1`；舊檔 `tape/0` 由 reader 正規化，**不改寫** |
| `host/legs/runstat.py` | `stat()`（35 行） | **merge into** `host/tapes/tapestat.py` | P2.4a（建立並讓 `runstat` 成 re-export shim）、P4.3c、shim 於 P4.5 刪 | 統計只留一份定義（`tapestat.stat`） |
| `host/legs/gap.py` | 跨 run 比較表＋ledger（`--ledger` 無預設，`:75`） | **change** → 瘦成 CLI | P4.3c、P2.7（接受 `*.shadow.json` 窗） | ledger 預設走 `paths.state_dir()`；比較改看 `cmd_root` |
| `host/legs/frf.py` | Welch/CSD FRF（`:18,20`） | **change**（僅 import） | P4.3c | `FS = 1/tape.DT`；演算法不變 |
| `host/legs/replay.py` | 以 urllib 把 run 的指令 POST 給 daemon（`:21-24,29-30`） | **merge into** `host/crankrig/replay.py` | P1.7、P4.3c | 改走 `host.client legs.run`；標籤改為「實際送出 bytes 的雜湊」並附 `replay_of` |
| `host/legs/protocol.py` | 識別軌跡（`DT`、`HOME`） | **change** | P4.3b | `DT/HOME/HZ/FPS` 常數合為單一來源（T6 §2.9） |
| `host/legs/__init__.py` | 模組地圖（`:1`、`:10`） | **change** | P4.6 | 更新模組清單 |

### 2.C web（頁面）

| 路徑 | 現在的角色 | 去向 | 步驟 | 理由 |
|---|---|---|---|---|
| `web/zmove.html`、`web/zmove/*` | 未被任何頁面連結的 Z 移動頁；自己的 WebSocket 迴圈、自己的電源表（`web/zmove/main.js:11,13,47,149`）；全 repo 唯一會送 `claim` 的地方 | **merge into** `web/control`（Z tool 面板：`web/control/bench/ztool.js`、`gauge.js`）→ **delete** | P1.7（新增）→ P1.8（刪） | 重複的電源表（D2）與租約續租（D5）；`tests/test_real_move.py:50-56` 改為 control 頁測試 |
| `web/control/main.js` | playground 入口，**300 行**；mode 列寫死（`:173-179`）；`real = !m.sim`（`:214`）；Pitcher 僅限 sim（`:125`） | **change**（淨減至 ≤ 280） | P1.6、P2.5、P3.8 | 規則全搬到 host；任何新功能先拆模組 |
| `web/control/status.js` | 閘與原因文字（`:112-127`）、電源狀態從文字推導（`:153-160`） | **change** | P1.6 | 閘改由 `hello.verbs`／`frame.power_can` 驅動 |
| `web/control/power.js` | 電源面板；`CAN` 表（`:10-17`）；E-stop 依狀態啟用（`:98`） | **change** | P1.6 | 刪 `CAN`；Release 兩段式；E-stop 恆可用（P1 DV8） |
| `web/control/{link,bar,playout}.js` | 與 `hwc/web/operator/{link,bar,playout}.js` 同名不同簽章（`makePlayout`、`makeBar` 238 vs 52 行）（D4） | **keep（延後合併）** | — | 兩個 consumer 共用層，合併須動兩邊 pin（T11 已否決立即複製） |
| `web/control/ghost.js` | 單一目標 ghost（100 行） | **change** | P2.1 | `makeGhost(app, {token,opacity,name,order})` 允許第二個 ghost |
| `web/control/plan.js`、`web/control/win/phone.js` | 桌面 PLAN；手機自有 `GROUPS`（`web/control/win/phone.js:19-20`） | **change** | P2.1（刪 `GROUPS`，改由 PLAN 導出）、P1.7（`PLANS={operate,bench}`）、P2.5、P3.8 | 兩份視窗清單（T11/P2 §P2.1） |
| `web/control/pace.js` | 只被 `tests/pace.test.mjs:4` 與 `tools/ghostlat.mjs:14` 匯入（43 行） | **change**（搬到 `tools/pace.js`） | P4.5 | 不該留在 `web/control`；`docs/architecture.md:126` 同步 |
| `web/control/{lease,modebar,machinepill,preflight}.js`、`web/control/compare/{shadow,window}.js`、`web/control/calibrate/*.js`、`web/control/bench/{legs,ztool,gauge}.js` | 不存在 | **add** | P1.6／P2.5／P3.8／P1.7／P5.5 | 見各設計 |
| `web/replay/main.js` | replay 頁（100 行）；`kind==='script'` 分支（`:52,77`）；其餘一律當 sim 球 run，解構 `run.meta.metrics`（`:62,83-85`）會對未知 kind 拋例外 | **change** | P4.3f | 改為 `kinds.js` 登錄表；未知 kind 走 generic，不丟例外 |
| `web/replay/{kinds,compare}.js` | 不存在 | **add** | P4.3f | kind registry、`?vs=` 第二 ghost |
| `web/control.html`、`web/replay.html`、`web/index.html` | 三個頁面（使用者操作／回放／agent 唯讀） | **keep**（`control.html` 可能加入口元素） | — | 鐵律 6：agent 頁不加輸入 |

### 2.D bench（單馬達實驗室，bridge 韌體；與 owner 互斥）

| 路徑 | 現在的角色 | 去向 | 步驟 | 理由 |
|---|---|---|---|---|
| `bench/jog.py` | 第三個序列埠擁有者；綁 `127.0.0.1`（`:284`）；預設 8745（`:272`）；`stop_all` 遇第一個失敗即停（`:234-240`） | **change** | P1.9（啟動時查 `serial.owner`）、P4.7（`stop_all` 逐顆 try） | 保留為 LAB 工具；明示與 owner 互斥（需重燒 bridge 映像） |
| `bench/jog_http.py` | LAB HTTP，無 Host/Origin 檢查 | **change** | P4.7（`bench/jog_guard.py`） | 迴圈位址仍是 CSRF 向量 |
| `bench/jog_guard.py` | 不存在 | **add** | P4.7 | 見上 |
| `bench/suite.py`、`bench/tune.py`、`bench/multi_tune.py`、`bench/limits.py` | 活躍 LAB 工具；只在正常路徑 `rig.stop_all()`（`suite.py:89`、`tune.py:114`、`multi_tune.py:78`、`limits.py:143`）；`limits.py:72` 取 `bus_states()[0]` 可能空 | **change** | P4.7 | `try/finally rig.stop_all()`；空 `bus_states()` 容錯（T11 4.3） |
| `bench/recover.py`、`bench/hang_hunt.py` | 自己 `Session.open(real:)`，第四種 owner（`recover.py:31-32,37`；`hang_hunt.py:41,80`） | **change** | P1.1（`release_retry(force=True)` 改顯式＋警告）、P1.9 | 走同一個 `Session.open` 因而會 claim owner |
| `bench/limits_plot.py` | 零引用（`git grep limits_plot` 為空） | **delete** | P4.5 | 孤兒；可由 git 還原 |
| `bench/oscillation.py` | 含 `trajectory()`（`:14-17`），僅 `tests/test_bench_oscillation.py:10,15` 使用 | **change**（刪 `trajectory`） | P4.5（先驗證數值等同 `bench/lab_trajectory.py` 的 `reference`） | 與 `bench/lab_trajectory.py` 的 `reference` 重複 |
| `bench/tune_plot.py`、`report.py`、`plots4.py`、`load_fit.py`、`fwlog.py` | 手動 CLI（文件有列） | **historical-keep** | — | 靠檔名慣例讀檔；`docs/entrypoints.md:41` 引用，不改名 |
| `bench/campaign.py`、`metrics*`、`protection`、`gaps`、`load*`、`bench/results/2026-10-17-*` | 歷史可重現腳本與原始資料 | **historical-keep（凍結）** | — | 只供重現；`report.analyze` 對 `protection`/`gaps` 原始檔會崩，不修 |
| `bench/lab_record.py`、`lab_group.py` | LAB 紀錄／npz（自己的 queue 8192，`lab_record.py:20`） | **keep** | —（日後橋接 P4.3） | bench 成為 machine layer 的 client 之前保留自己的 reader，但要重用共享 writer 類別（延後） |
| `bench/motor.html` | LAB 頁；文字「位置讀取 400 Hz」（`:38`）但 `READ_HZ=500` | **change** | P4.7（先驗證 gate G-B1） | 文案與常數一致 |
| `bench/LAB.md` | 說 8745 | **keep**（與 `lab` 對齊） | — | `lab` 才是錯的 |
| `lab`（repo 根的 launcher） | `HTTP_PORT=${PORT:-8740}`（`:15`） | **change** | P4.1c | 8740 是 legs daemon 的埠（D10）；改由 `deploy/endpoints.json` 讀 8745 |

### 2.E ident（校準／估測）

| 路徑 | 現在的角色 | 去向 | 步驟 | 理由 |
|---|---|---|---|---|
| `ident/calfile.py` | 豐富校準檔 `CalFile`；自己的原子寫入（`:118-128`）；`record` 逐次 `derive_host()` 會還原 rezero 的 turns（F5）；`_measured` 彈出 `signed_off`（`:172-179`）；`meta.measured` 為 bool 時 `{*False}` 會 TypeError（`:177`） | **change** | P0.2（改為 store client、刪 `save()`、`step_status` 變純函式）、P0.4（刪 pop）、P3.4/P3.5（`provenance` 抽出） | 唯一寫入者；felix 的 `measured:false` 於 P0.7 匯入時正規化 |
| `ident/bringup.py` | bring-up CLI（276 行） | **change** | P0.2（`Conflict`→exit 2、`dry_step` 走 store）、P0.4、P0.6 | 276 行：新增程式碼放新模組 |
| `ident/apply.py` | `Applied`，無 host 匯入者；zero 取 `level` 或 `level-final`（`:65`）與 PLACEHOLDERS（`:27`）不符 | **merge into** `host/applied.py` | P3.9 | 六個 importer（`bringup`、`sessions`、`step_ball`、`dryrun`、`step_validate`、`tests/test_ident_bringup.py`）同一 commit 改完，不留 shim |
| `ident/latency.py` | `estimate` 呼叫 `track(run, ik)` 不帶 trim（`:54`） | **change** | P3.9 | 帶入 zero/trim；偏差以測試量出、不假設 |
| `host/tapes/runlog.py` | `Run`／`Recorder`／npz；`frame_truth_t` 必填（`:97`） | **change** | P4.3d（`Run.from_tape`、`frame_truth_t` 改可選） | 讓真機錄製可餵 ident |
| `host/cal/boardcal.py` | ChArUco 自校準；`th_q`（`:48-50`）；寫 `boardcal.json`/`zero.json`（`:235-238`）；印 `lg zero`（`:191-194`） | **change** | P3.1（刪 `th_q`）、P3.4（寫入 store 的 `lens`/`board`；刪 json 與 `lg zero`） | 單一寫入者；GUI/CLI 同一動詞 `calrun.zero.apply` |
| `host/cal/boardfit.py` | `BoardCal` 10 參數；`save/load` 檔案 I/O（`:76-81`）；`CAM_POSES` 敘述過期（`:13-14`） | **change** | P3.4 | 刪檔案 I/O，保留 `to_json/from_json` 當編碼 |
| `host/cal/boardhome.py` | `TURN`（`:43`）；CLI 寫死 `ASSETS/rig.json`（`:120`） | **change** | P0.6、P4.1b | `TURN` 單一；rig 路徑走 `paths.rig_json()` |
| `host/cal/boardrun.py` | 以 HTTP 驅動 legsd（`LEGSD/CAMD` 在 `:31`；`:90-181`）；`theta_of`（`:61-63`）；log 寫 CWD（`:181`） | **change**（只留規劃器） | P3.1（刪 `theta_of`）、P3.6（驅動搬 `host/cal/boardrec.py`） | 驅動屬 host（鐵律 6 精神）；daemon 退場前必須先改指 hub（P1 DV4） |
| `host/cal/skipwatch.py` | skip 判斷與 baseline；`LEGSD/CAMD/FELIX/LG`（`:51-52`）；`grab/_get/judge/lg/check`（`:166-236`）；`check --apply` 單一 still 即套用（`:219-236`） | **change** | P3.1（`Baseline.target`）、P3.4（baseline 寫 `board.model`）、P3.7（刪 `grab/check/lg`；純規則移 `skiprule`） | 單一 still 不得寫入；`skipwatch` 只保留 `Model`/`fit_baseline`/CLI `baseline` |
| `ident/skiplanding.py` | 常駐行程（felix pid 93979）：`due`（`:35-43`）、`same_skip`（`:46-49`）、第二 still 規則（`:52-68`）、輪詢 legsd（`:71-91`）、log `skiplog.jsonl`（`:32`） | **delete** | P3.7（邏輯併入 `host/cal/skipmonitor.py`＋`host/cal/skiprule.py`） | owner 內的 monitor 取代外部行程 |
| `host/cal/skiprule.py`、`host/cal/stills.py` | 不存在 | **add** | P3.7 | 純規則（不 import mujoco）；`stills()` 從 `boardcal` 抽出（`boardcal` 會經 `plant.camera` 載入 mujoco） |
| `ident/live.py` | `record_can` 直接 `machsel.open_machine`（`:38-48`）；第 7 種序列埠進入點 | **change** | P0.6（`calibration_so_far` 不帶 rig）、P1.9（刪 `record_can`，00-R12、13 §A3）、P3.5c（`poll_can` 邏輯搬進 `host/cal/calrecord.py`，`can` 改由 `calrun.record{step:"can"}` 錄製，13 §B） | 不再自己開序列埠 |
| `ident/steps.py` | `importlib` 載入 `step_ball`/`step_validate`（`:80`） | **keep** | — | **不是**孤兒（T11 更正） |
| `ident/step_ball.py`、`ident/step_validate.py` | 由 `steps.py` 動態載入 | **change**（僅 import 路徑） | P3.9 | `Applied` 搬家連帶 |
| `ident/step_camera.py`、`host/cal/calibrate.py`（`CAM_POSES`） | 模擬 bring-up 的 marker resection 相機估測 | **change（條件式）→ 可能 delete** | P3.11（決策 gate） | 兩種相機估測器（marker resection vs ChArUco）並存是第二個重複；gate 通過才刪 |
| `ident/camera.py`（`pose_rows` `:22`）、`ident/sim.py`（`hold_at` `:78`）、`ident/turns.py`（`from_markers` `:33`） | 僅測試使用 | **keep** | — | 先記為待查孤兒（U20 sheet）；非本次統一的阻礙，不處置 |
| `host/cal/boardrun.py` 的 `boardrun-NAME.json` | CWD 輸出檔 | **delete（輸出）** | P3.6 | 改寫 `link.json` 於錄製目錄 |

### 2.F vision

| 路徑 | 現在的角色 | 去向 | 步驟 | 理由 |
|---|---|---|---|---|
| `vision/camd.py` | 相機 daemon（217 行）：綁 tailnet IP:8751、`LEGSD` 讀 legs ctl 檔（`:42-44`）；`_grab` 不擋 `CameraError`（`:83-87`）；`_work` 無 try（`:89-103`）；`Target(marker=0.75*…)`（`:211`） | **change**（拆 4 檔） | P4.1b（路徑／埠走 `paths`）、P3.2（監督、fan-out、HTTP 狀態碼、UDS） | 唯一相機 owner；不再讀 legs 狀態檔（時間對齊已存在於 `boardcal.retime`） |
| `vision/{camd_http,camd_uds,tap}.py` | 不存在 | **add** | P3.2 | 拆檔以守 300 行 |
| `vision/remote.py`、`vision/clockmap.py` | 不存在 | **add** | P3.3 | `RemoteSensor` 取偵測結果而非整張影像（頻寬與 GIL） |
| `vision/cli.py` | `parse`/`sensor`（73 行） | **change** | P3.3 | 新增 `camd[:sock]` 規格 |
| `vision/sensor.py`、`vision/source.py` | `VisionSensor`、`UsbSource` | **change（小）** | P3.3（`_anchor` 抽成 `clockmap.Anchor`） | 兩個類別共用一份時鐘重錨邏輯 |
| `vision/target.py`、`vision/backing.py` | 標靶；`marker = 0.75 * square` 字面值（`backing.py:118`） | **change** | P3.1 | `MARKER_RATIO` 單一常數；`Target()` 預設 14.625 |
| `vision/boardsynth.py`、`vision/validate.py` | 僅測試使用 | **keep** | — | 測試 fixture |
| `~/tmp/camsrv.py`（felix） | 第二個相機開啟者（8750），不在 repo | **delete** | P3.10（切換後）、P4.5（felix 刪除，需確認） | 兩個相機 owner 不協調（D12） |

### 2.G balance／其他程式

| 路徑 | 現在的角色 | 去向 | 步驟 | 理由 |
|---|---|---|---|---|
| `balance/sweep.py` | 有測試、`docs/simulation.md:58` 引用的證明工具 | **keep** | — | **推翻 T11**：不是孤兒（P4 F9） |
| `balance/stepcost.py` | 無 importer，僅測試使用 | **keep** | — | 有測試 |
| `plant/camera.py` 等 closure 內 balance 檔 | 在簽章 closure 內，且 `plant/camera.py:30` 頂層 import mujoco | **keep（禁止編輯）** | — | 視覺數學因此必須跑在 `host/worker.py` 子行程或 lane job（P3 F2） |
| `rl/*`（`POLICY_HZ=100` ×5、`rl/catchres.py` smoothstep、`rl/impactfull.py` min-jerk） | 在 closure 內 | **keep** | — | D9/D13/D14 的 `rl/` 副本只在 stamp day 處理 |
| `space/limits.py`、`tools/stages.py` | 300／299 行 | **keep（不增行）** | — | 見 §1 |
| `rally/record.py` | rally 寫 hwc.run/1（`:22`） | **change** | P4.3f | 寫 `meta.kind="sim-ball"` |

### 2.H tools（腳本與共用工具）

| 路徑 | 現在的角色 | 去向 | 步驟 | 理由 |
|---|---|---|---|---|
| `tools/run.sh`、`tools/lane-pin.sh` | header 與 `lane-pin.sh:4` 說「計時／serving 不移走」；`run.sh:125` 實際一律先送 felix | **change**（僅註解） | P4.5（與 T11 §7 對齊） | 註解過期 |
| `tools/closure-guard.py` | 簽章 closure 檢查（`:19`） | **change** | P4.5（`--count`） | 文件改指向程式輸出，不再手寫 155/159 |
| `tools/felix-gc.sh` | 已會掃 `/tmp/sp2-run-*` 孤兒 worktree（P4 F11） | **keep** | P4.5（只是**執行**） | 不需新程式 |
| `tools/felix-lib.sh`（`:5-6`）、`tools/where.sh`（`:11`） | felix 位址字面值 | **change** | P4.1c | 改以 `jq` 讀 `deploy/endpoints.json` |
| `tools/pgperf.mjs`（`:5`） | felix 位址字面值 | **change** | P4.1c | 同上 |
| `tools/ghostlat.mjs`（`:14`） | 匯入 `web/control/pace.js` | **change** | P4.5 | 改匯 `tools/pace.js` |
| `tools/test-changed.sh`（`:55`） | 訊息有字面 `<$>` placeholder（T11 4.16） | **change** | 隨手（任一 P4 commit） | 小錯字 |
| `tools/clouddash/server.py` | HTTP mini-server，8720 | **keep** | — | 登錄於 `deploy/entrypoints.json` 為 `tool` |
| `tools/calimport.py`、`tools/visionimport.py`、`tools/sp2migrate.py` | 不存在 | **add** | P0.7、P3.4、P4.4 | 一律「複製並驗證」，不動來源 |
| `tools/pace.js` | 不存在 | **add**（由 `web/control/pace.js` 搬） | P4.5 | 見 §2.C |
| `tools/lint.sh` | lint 閘（`:39-45`） | **keep** | — | — |

### 2.I deploy（新目錄）

| 路徑 | 現在的角色 | 去向 | 步驟 | 理由 |
|---|---|---|---|---|
| `deploy/endpoints.json` | 不存在 | **add** | P4.1a | 位址／埠的單一來源（目前 felix IP 字面值散落約 9 個檔） |
| `deploy/entrypoints.json` | 不存在 | **add** | P4.5 | 監聽者／序列埠擁有者登錄；`tests/test_entrypoints.py` 比對 |
| `deploy/sp2-host.sh`、`deploy-felix.sh`、`install.sh`、`backup.sh` | 不存在 | **add** | P4.2b | 部署、安裝、備份；每個 `.sh` ≤ 300 行 |
| `deploy/launchd/com.stewart2.{sim,real,camd,backup}.plist.in` | 不存在 | **add** | P4.2b | 由 repo 產生 plist，補上 `ExitTimeOut 60`（`docs/architecture.md:271` 已宣稱但 plist 沒有） |
| `deploy/camd-app/` | 不存在 | **add（條件式）** | P3.10 | TCC app-bundle 方案（U6）；失敗則退回 Terminal 登入項目 |

### 2.J tests

| 路徑 | 現在的角色 | 去向 | 步驟 | 理由 |
|---|---|---|---|---|
| `tests/test_real_move.py` | `:39` 優先順序 bug：`(A and B) or C`，`dry is False` 在預期路徑上從未被檢查 | **change** | 最早一個動它的 commit（P1.1 前即可獨立修） | 改為 `A and (B or C)`；`:50-56` 後續改 control 頁測試（P1.8） |
| `tests/test_real_no_sim_imports.py` | 只查 4 個模組、只禁 `mujoco`/`coal`（`:10`） | **change** | P0.1、P1.8、P2.4c、P3.5、P4.3b/d、P5.2 各自加模組 | 分「必須無 sim」與「允許（附理由）」兩組；`realsession`/`reallive` 是否傳遞載入 mujoco 為待驗事項（Q10） |
| `tests/test_repo_rules.py` | 300 行規則（`:18,23,41-51`），不含 `.sh`/`.md` | **change** | P4.5（加 `.sh`；現有 `.sh` 最大 296 行，不需 `OVER`） | 與鐵律 2「每個檔案」一致 |
| `tests/test_closure_guard.py` | 只斷言 `len > 100`（`:124-126`） | **change** | P4.5 | 與 `closure-guard --count` 比對，使飄移會報錯 |
| `tests/test_lane_place.py` | `:44` 設 `SP2_HEAVY_HERE=1`，預設路徑從未被測；299 行 | **change**（淨行數 ≤ 0） | P4.5 | 新增不帶該 env 的測試前先精簡 |
| `tests/test_calib.py`（`:105-109`、`:115-129`） | 斷言「非 identity 的平檔不需 `signed_off` 就通過」；列舉目錄 | **change** | P0.1、P0.4（刻意翻轉） | DV5：legacy 檔必須 `meta.signed_off is True` |
| `tests/test_rezero.py`、`tests/test_ident_hostcalib.py` | rezero／host 校準測試 | **change** | P0.3、P0.2/P0.4 | 加 journal/rollback；`:89-90` 與 `:95-105` 重寫 |
| `tests/test_legs_pure.py`（255）、`test_legs_record.py`、`test_legs_protocol.py` | 純函式測試，import `host.legs.*` | **change**（僅 import 路徑） | P1.7、P4.3b（`test_legs_record.py`→`tests/test_tape.py`） | 斷言不變，證明搬移不改行為 |
| `tests/test_legs_emu.py`、`tests/test_legs_signals.py` | legs daemon 的 emu／訊號測試（`test_legs_emu.py` 標 slow） | **delete** | P1.8 | 由 `tests/test_crankrig_emu.py`（新）與 `tests/test_real_signals.py:42` 取代 |
| `tests/test_realsession_safety.py:79-140`、`tests/test_link_hostsafety.py:247-258,261` | 主控台解析（重複）與 serve 類測試 | **delete（對應部分）** | P1.8 | 保留 `test_link_hostsafety.py` 其餘；`test_realsession_safety.py:134` 與其重複 |
| `tests/test_real_live.py` | `:45` 斷言 modes==`['idle','script']`（已過期，`realframe.py:25` 有三個）；`:63-74`（未 claim 被拒）；`:85-88` | **change** | P1.3/P1.4/P1.5（重寫） | 與新 lease 語意一致 |
| `tests/test_real_scripts.py`、`tests/test_real_emu.py` | script／emu 驗收；`:83-91` 的 Balance 斷言 | **change** | P2.2（`extra.sent` 來源）、P4.3d、P5.1（Balance 段搬 `test_real_modes_emu.py`） | — |
| `tests/control_sync.test.mjs` | `:77` 對 `main.js` 原始碼做 regex（source-text 測試） | **change** | P1.6 | 換成 drag-and-follow 行為測試 |
| `tests/pace.test.mjs` | `:4` 匯入 `web/control/pace.js` | **change** | P4.5 | 改指 `tools/pace.js` |
| `tests/linkkit.py`、`tests/realws.py`、`tests/test_legs_emu.py` 內 | 三份 `until`（D11） | **merge into** 共用 `tests/helpers.py` | P4.5（新增 `tests/helpers.py`） | 一份 `until`、一份 console fixture |
| `tests/fake_g474.py`、`tests/fake_g474_proc.py` | 兩份假 G474（D11） | **keep（暫）** | — | 合併風險高於收益；記錄待辦，不在本統一範圍 |
| 新增測試（`test_calstore.py`、`test_calsign.py`、`test_legs_calstore.py`、`test_rezero_reconcile.py`、`test_calimport.py`、`test_powerrules.py`、`test_verbs.py`、`test_modegate.py`、`test_ladder.py`、`test_owner.py`、`test_sim_lease.py`、`test_playground_emu.py`、`test_crankrig_emu.py`、`test_shadow_*.py`、`test_camd*.py`、`test_remote_sensor.py`、`test_applied.py`、`test_calverbs_*.py`、`test_boardrec_emu.py`、`test_skiprule.py`、`test_skipmonitor*.py`、`test_paths.py`、`test_server_check.py`、`test_deploy_*.py`、`test_tape.py`、`test_tapestat.py`、`test_tape_export.py`、`test_ident_from_tape.py`、`test_sp2migrate.py`、`test_entrypoints.py`、`test_bench_jog_guard.py`、`test_bench_stop_all.py`、`tests/*.test.mjs`） | 不存在 | **add** | 各步驟自帶 | 每個新檔 ≤ 300 行 |

### 2.K docs

| 路徑 | 現在的角色 | 去向 | 步驟 | 理由 |
|---|---|---|---|---|
| `docs/entrypoints.md` | 51 行；列了 5 個並行操作面、`~/tmp/sp2` 區塊（`:49-51`）、8740 列（`:25`）、行 `:37` 重複 | **change**（重寫） | P4.6 | 一個 owner、LAB 工具、單一紀錄格式；表格由 `deploy/endpoints.json` 產生 |
| `CLAUDE.md` | `:8` 曲柄 68.8 mm（硬編碼）、`:41` 「155 檔」、「即時 twin 的家是 felix，現在停著」（§運算資源）、playground 部署散文（`:58`） | **change** | P4.6 | 曲柄值只存在 `cad/hardware.json:2`；closure 數字改指 `closure-guard --count`；部署改指 `docs/deploy.md` |
| `README.md`（`:24`、`:41`） | 字面 URL、曲柄值 | **change** | P4.6 | 指向 `deploy/endpoints.json` |
| `docs/architecture.md` | `:271` 宣稱 `ExitTimeOut 60`；`host/gate.py` 已不存在；mode 清單過時；`:126` 引用 `web/control/pace.js`；`:263-265` oscar 本機 twin 敘述 | **change** | P4.6、P4.5 | 對齊現況 |
| `docs/bringup.md`（381 行） | §1.2、homing 選項 C、資料位置 | **change** | P0.4、P3、P4.6、P5.9 | 簽核規則、`current_ma`、歷史、S1–S5 |
| `docs/workflow.md`（`:28`、`:67`） | pin 說明；「即時機器是 oscar 本機的 twin」 | **change** | P4.6 | 刪過時句，連到 `docs/deploy.md` |
| `docs/compute.md` | felix 服務列表 | **change** | P4.6 | 改指標 |
| `docs/deploy.md` | 不存在 | **add**（≤150 行） | P4.6 | 狀態目錄、服務、閘門碼、回滾、備份、TCC |
| `docs/hardware/camera.md`、`docs/simulation.md` | 相機規格、模擬 | **change** | P3.3（量測數字）、P3.9（延遲偏差） | 只寫量到的數字 |
| `docs/unify-plan/01`–`11` | 本計劃 | **keep** | — | — |
| `docs/process/` | 過程截圖 | **keep** | — | 鐵律 5 |

### 2.L felix `~/tmp/sp2`、`~/tmp`、`~/deploy`、worktrees（以 `felix ls` 驗證）

> 全部是**不可由 git 還原**的東西 → 一律「先複製→驗 sha256→歸檔至冷藏碟→再經使用者聊天確認（U9）才刪」。

| 路徑（felix） | 現在的角色 | 去向 | 步驟 | 理由 |
|---|---|---|---|---|
| `~/tmp/sp2/calibration.current.json` | 真機**實際使用**的校準檔（平 7 鍵，`signed_off:true`），僅經 `lg` 的 `SP2_CALIBRATION` 到達 | **change**（複製到 `~/sp2-state/calibration.json`，來源保留） | P0.7、P4.4 | 部署後單一路徑；原檔不動，直到使用者確認 |
| `~/tmp/sp2/calibration.pre-board-20261128.json`、`calibration.pre-skiptest-20261128.json`、`calibrations/`（15 檔） | 手動快照（共 17 個，皆 `signed_off:true`） | **historical-keep** → 匯入 `calibration.history/` 為 `rev 0 import-NNN` | P0.7 | 歷史資料；`tools/calimport.py` 以 byte-for-byte 儲存 |
| `~/tmp/sp2/runs/`（163 `run-*.jsonl` 約 2.0 GB、102 `link-*`、1 `zero-unbounded.json`） | 真機唯一的歷史紀錄；皆為原型 `legsd.py` 所寫（無 `git`/`cmd_sha1`/`dropped`，98 檔 `to` 為純量） | **historical-keep** → 複製為 `~/sp2-state/tapes/legacy/`、`links/legacy/`、`legacy/zero-unbounded.json`；reader 視為 `sp2.tape/0` | P4.4（+P4.3b reader） | 不可重製；**不原地改寫** |
| `~/tmp/sp2/board/`（plate1、plate2、`skip-baseline.json`、`skiplog.jsonl`） | camd 錄製與 baseline（無 `runs/` 子目錄，P3 F9） | **historical-keep** → `~/sp2-state/board/`；baseline 經 `tools/visionimport.py` 匯入 store（標 stale、`twin_suspect`） | P4.4、P3.4 | baseline 落在 3-fold twin（yaw −120.4°，P3 F7） |
| `~/tmp/sp2/bin/{lg,lge,lg.proto}` | legs daemon 的 shell 前端；`lg` 內含 `LEGSD=proto` 分支 | **delete** | P4.5（P1.10 後） | repo 內無此檔；ctl 目錄門隨 daemon 退場 |
| `~/tmp/sp2/legsd.py`、`legsd-old/`、`legsd.log`、`runstat.py`、`xtraj.py` | 原型 daemon 及其副本；沒有行程參照 | **delete**（先歸檔） | P4.5 | 孤兒 |
| `~/tmp/sp2/ctl/`、`ctl-emu/`、`runs-emu/`、`data/`（613 項）、`scripts/`、`proto/`、`arms/`、`probe.py`、`rel.py`、`rel2.py`、`stamp.sh`、`stamp*.log`、`assets108b.log`、`run100*.json`（約 22 MB 各）、`manifest.json`、`up_reference.json`、`__pycache__`、`logs/` | 實驗殘留 | **historical-keep（歸檔）→ delete** | P4.4（歸檔）→ P4.5（刪，需 U9） | 歸檔：`/Volumes/TOSHIBA EXT/project-archive/stewart-platform-2-0/tmp-sp2-<date>.tar.gz` ＋ `.sha256` |
| `~/tmp/sp2/z-wt`（`[bench-108]` @ `004825d7`） | 目前**真機 daemon（pid 18708）的程式來源**；其 HEAD 是 oscar main 祖先 | **delete**（`git worktree remove`） | P4.5（P1.10 切換後，且 `lsof +D` 確認無行程以其為 cwd） | 從非 main 程式服務類生產行程；分支 `bench-108` 已合併 |
| `~/tmp/sp2/board-wt`（detached `d4c6ee71`） | camd、skiplanding 的程式來源 | **delete**（`git worktree remove`） | P4.5（P3.10 後） | 同上 |
| `~/tmp/sp2/camd.command`、`camd.log` | camd 在 Terminal.app 的啟動腳本（TCC） | **historical-keep（回滾用）→ delete** | P3.10 保留至 P4.5 | 回滾路徑；7 天穩定後刪 |
| `~/tmp/camsrv.py`、`~/tmp/camsrv.command` | 第二個相機 owner（8750），不在 repo | **delete** | P3.10→P4.5 | 見 §2.F |
| `~/tmp` 其他 | `arch.sh`、`branch.py`、`creep.py`… 等無關散檔 | **keep（不碰）** | — | 非 stewart 專案範圍 |
| `~/deploy/sp2-live`（detached `56a18328`，2026-10-30） | 目前 `com.stewart2.twin`（8730，sim）的程式來源 | **keep 原地**（不 `git worktree move`：`.venv` 的絕對 shebang 會失效，00-R28）→ P4.5 才刪 | P4.2c、P4.5 | 新部署以 `sp2-<sha12>` 為單位另開 worktree；`~/deploy/sim` 第一次就指向新目錄 |
| `~/deploy/sp2-<sha12>`、`~/deploy/{sim,real,camd}`（symlink） | 不存在 | **add** | P4.2b/c | 每個服務一個 symlink，使 sim 可先升而 real 不動 |
| `~/sp2-state/`（`calibration.json`、`calibration.history/`、`env/`、`tapes/`、`links/`、`runs/`、`board/`、`logs/`、`run/`、`legacy/`、`deploy.log`、`MANIFEST.sha256`） | 不存在（P4 F-table：felix `~/sp2-state` 尚未建立） | **add** | P4.2c | 唯一狀態目錄；備份到冷藏碟 |
| `/private/tmp/sp2-run-1cda97fb…-28194` | 無行程的孤兒 lane worktree | **delete** | P4.5（`sh tools/felix-gc.sh -n` 再執行） | `felix-gc.sh` 本來就會掃 |
| `~/project/max-physical-lab/stewart-platform-2-0`（felix main，`7fb8fb62`） | felix 上的 main checkout；`camsrv` 用它的 venv | **change**（`git pull --ff-only`） | P4.2c | 不執行 `uv sync`，因此不影響仍在跑的 camsrv |
| `~/Library/Logs/stewart2-twin.{out,err}.log` | 未輪替（err 約 52 MB，最後寫入 10-23；原因是 launchd 在 Tailscale 位址出現前啟動，`OSError: could not bind`，`ThrottleInterval 10` 每 10 秒一則 traceback，P4 F3） | **historical-keep（歸檔）→ delete** | P4.5 | 新服務 log 在 `~/sp2-state/logs/`（輪替） |
| `~/Library/Logs/com.butler.stewart*.log`（70–96 MB） | Stewart 1.0 | **keep（不碰）** | — | 使用者決定（U10） |

### 2.M launchd

| Label／plist | 現在的角色 | 去向 | 步驟 | 理由 |
|---|---|---|---|---|
| `com.stewart2.twin`（`~/Library/LaunchAgents/com.stewart2.twin.plist`；pid 52436，last-exit 1） | 8730 sim playground，從 `~/deploy/sp2-live`；無 `--machine` 即 sim；無 `ExitTimeOut` | **merge into** `com.stewart2.sim`（舊 plist 移 `~/sp2-state/legacy/`） | P4.2c | 切換 ≤ 30 秒；先 `bootout` 後 `bootstrap` |
| `com.stewart2.real`（8731） | 不存在；真機目前由手動 `nohup` 的 legs daemon 擁有 | **add** | P1.10（安裝）、P4.2b（模板） | 唯一的 G474 owner；`KeepAlive` 但**絕不自動 enable**；`install.sh real` 需先過 `deploygate` |
| `com.stewart2.camd`（127.0.0.1:8751） | 不存在；camd 目前是手動 Terminal 啟動 | **add** | P3.10 | 唯一相機 owner；TCC 方案（U6）二選一 |
| `com.stewart2.backup` | 不存在 | **add** | P4.2d | 經 `uv run --no-project /bin/bash` 才有冷藏碟 FDA（P4 F13） |
| `com.stewart2.legsd`（臨時） | `T10` 設計曾提議過渡用 | **不新增** | — | P1 路線（併入 owner）取代；legs daemon 在 P1.10 直接停用（手動 `lg quit`），不先 launchd 化 |
| `com.butler.stewart`（1.0，node，:3000，已載入?否：plist 存在、未載入） | 休眠 | **keep（不碰）** | — | U10 由使用者決定 |
| `com.kg.*`、`com.butler.felix-status` 等 | 與 Stewart 無關 | **keep（不碰）** | — | felix 與 KG 後端共用；不得干擾 |
| butler `~/butler/MANIFEST.json` `stewart-platform-2-0.services` | `com.stewart2.twin:8730` | **change** | P4.2c（`bpush`＋`pcheck`） | 新增 `com.stewart2.sim`、`com.stewart2.backup` |

### 2.N repo 層級：worktree、hw-console、環境

| 項目 | 現在的角色 | 去向 | 步驟 | 理由 |
|---|---|---|---|---|
| `.claude/worktrees/vision-rehome`（branch `skip-landing-rest`，`d4c6ee71`） | 整份程式的重複工作樹（D15）；`git worktree list` 驗證 | **delete**（`git worktree remove`＋刪分支，本機與 origin） | P4.5 | 分支已併入 main（`merge-base --is-ancestor` 為真）；唯一未追蹤內容是 `web/assets`（建置產物） |
| `hw-console/hwc/run.py:137-139`、`:143-155`、`:165` | `write` 非原子；`write_index` 固定 tmp 名（會與 sim+real 共用 `runs/` 競態）；任何 dict 都列為有效 | **change**（在 hw-console） | P4.3a（先 commit＋push，再 `uv lock --upgrade-package hwc`） | 唯一的 hw-console 改動；行為不涉及 schema |
| `hw-console/hwc/web/replay/page.js:138` | `replaceState` 會丟掉 `?vs=` | **change**（在 hw-console） | P4.3a | 兩個 run 並排的前提 |
| `hw-console/hwc/web/operator/{shell,keys,props}.js` | Stewart 不用；duck-sim 使用 | **keep** | — | 不是 hwc repo 的孤兒 |
| `hwc.json` | **本 repo 不存在**（`ls` 失敗；T11 更正） | — | — | `source_hash` 與 `calibration_sha` 的描述不要引用此檔 |
| `pyproject.toml:99-100`（hwc pin `950c360`） | hwc rev pin | **change** | P4.3a | `uv lock --upgrade-package hwc` |

---

### 2.O 進入點註冊表初始內容（`deploy/entrypoints.json`；00-R25）

> 查法：`git grep -l '__name__ == "__main__"' -- '*.py' ':!tests'`（`3ba6e417`，共 **189** 個；設計稿說的 70 個只算了 host／bench／ident／vision）。碰硬體與否：檔內有 `serial.Serial`、`Bridge(`、`open_machine`、`default_port`、`<port>` 參數、`usb:`／`open_source`（逐檔 grep，再讀 docstring 第一行確認）。
> 角色：`service`（launchd 常駐）、`client`（操作介面）、`lab`（碰硬體的實驗工具；hub／camd 活著時必須拒絕）、`analysis`（只讀檔）、`study`（模擬研究，重運算走 `sh tools/run.sh`）、`build`（產生 `web/assets` 等產物）、`tool`（開發工具）。`owner_check`：`serial`／`camera`／`n/a`。
> `test_no_orphan_entrypoints`：每個入口都必須在本表（目錄預設＋逐檔覆寫）；`role: lab` 者 `owner_check ≠ n/a` 且檔內呼叫 `owner.read()`（A3、A9）。處置欄是 11 §2.A–N 已定的去向；本節只補角色。

**逐檔（host、bench、ident、vision、tools、source、twin、space）**

| 檔 | 角色 | 碰硬體 | owner_check | 處置（引用） |
|---|---|---|---|---|
| `host/server.py` | service | 是（real） | serial（它就是擁有者） | keep（§2.A） |
| `host/client.py` → `host/client/` | client | 否 | n/a | P1.3 拆套件（12 §5） |
| `host/served/realsession.py` | lab → 刪 `main` | 是 | serial | P1.8 刪 `serve`／`main`（§2.A） |
| `host/legs/daemon.py` | lab → 刪 | 是 | serial | E4（§5） |
| `host/legs/replay.py` | client | 否 | n/a | keep；P1.7 改經 `host.client legs start --traj`，不再 `urllib` 打埠（04 P1.7、D12） |
| `host/legs/{frf,gap}.py` | analysis | 否 | n/a | P4.3c 遷到 `host/tapes/tapestat.py` 的讀者 |
| `host/legs/protocol.py` | tool（產軌跡） | 否 | n/a | 搬 `host/crankrig/`（P1.7） |
| `host/emulator.py` | tool | 否（pty） | n/a | keep |
| `host/record.py` | study | 否 | n/a | keep（sim 錄製） |
| `host/delivery.py` | build（`npm run delivery`） | 否 | n/a | keep（closure 根） |
| `host/{battery,capcheck,delivery_study,limits,perf,perfab,perfmodes,perfsplit,streamlat,tapline,tapmodes,tapsweep}.py` | study | 否 | n/a | keep |
| `host/tapreport.py` | analysis | 否 | n/a | keep |
| `bench/{campaign,gaps,hang_hunt,limits,load,multi_tune,protection,suite,tune}.py` | lab（bridge 韌體） | 是 | serial | keep，加 owner 檢查（A3）；`hang_hunt` 依 §2.D |
| `bench/jog.py` | lab | 是 | serial | keep，owner 檢查（04 P1.9） |
| `bench/recover.py` | lab | 是 | serial | 依 §2.D（第二擁有者） |
| `bench/fwlog.py` | lab | 是 | serial | keep 為 hub 不在時的工具，owner 檢查（A3）；hub 在時用 `fw log`（A4） |
| `bench/read_cadence.py` | study（emu） | 否 | n/a | keep |
| `bench/{limits_plot,load_fit,load_inertia,load_report,plots3,plots4,report,suite_report,tune_plot}.py` | analysis | 否 | n/a | keep（`limits_plot` 依 E1） |
| `ident/bringup.py` | analysis（`--real` 只分析；`--sim` 是 study） | 否（`--machine` 刪，A3） | n/a | keep |
| `ident/{boardcal,boardhome,design,dryrun}.py` | analysis／study | 否 | n/a | keep |
| `ident/validate.py` | analysis（擬真度閘） | 否 | n/a | **keep → 接進 `calrun.step.run{step:"validate"}`**（A8） |
| `host/cal/boardrun.py` | client（對 legsd） | 否（經網路） | n/a | P1.8 停用入口，P3.6 改寫（00-R19） |
| `host/cal/skipwatch.py`、`ident/skiplanding.py` | client | 否（經網路） | n/a | P1.8 停用，P3.7／E6 併入 owner |
| `vision/camd.py` | service | 是（相機） | camera（它就是擁有者） | keep（P3.2） |
| `vision/{snap,latency}.py` | lab | 是（相機；`latency` 另開序列埠控 LED） | camera＋serial | keep，owner 檢查（A9） |
| `vision/{backing,target}.py` | tool（產圖檔） | 否 | n/a | keep |
| `vision/{validate,simhash}.py` | analysis／study | 否 | n/a | keep（`simhash --mode` 即 P5.0） |
| `tools/clouddash/server.py` | service（oscar 本機 8720） | 否 | n/a | keep |
| `tools/clouddash/sampler.py` | tool（跑在雲端箱） | 否 | n/a | keep |
| `tools/{closure-guard,stages,shardmerge,cloud_cpu,cloud_kpi,cloud_mem}.py` | tool | 否 | n/a | keep |
| `source/{affected,jitdir,platform,provenance}.py` | tool | 否 | n/a | keep |
| `twin/build.py` | build（`npm run build`） | 否 | n/a | keep（closure 根） |
| `twin/{constrain,drawing,restamp}.py` | tool | 否 | n/a | keep |
| `space/__main__.py` | build（`npm run space`） | 否 | n/a | keep |
| `space/{audit,bench,boxrun,calibrate,climbaudit,cores,wallab}.py` | study | 否 | n/a | keep |

**目錄預設：`role: study`、碰硬體否、`owner_check: n/a`、處置 keep**（全部是模擬研究或其分析；重運算一律 `sh tools/run.sh`）

| 目錄 | 檔（`.py` 省略） |
|---|---|
| `balance/` | contacts envelope fidelity montecarlo mrvalidate oracle scenarios sensing sensitivity stepcost sweep validate |
| `catching/` | aimcmp authority capability ceiling compare cost depthscreen drop frontier gates heave ladder lateral plots posecheck sensitivity stroke tilt tiltreach trace |
| `design/` | coverage_parity extcam_ceiling extcam_fish extcam_hw extcam_layout extcam_level extcam_validate plot_method plot_study run select study threshold trial_digest |
| `mech/` | mech plots servo_bench servo_fit servo_score sim singmap |
| `rally/` | bench compare hitstats identity inspect pair perf probe record restprobe returnmap screen sensitivity svprobe trace |
| `returning/` | audit bench culprits envelope fit pairs plots prior reach sensitivity sheet wait zone |
| `rl/` | ars bank bench catchbc catchbench catchenveval catcheval catchfid catchsmoke catchtrain evaluate fidelity fit frontier gain impactbench impactfull impactrep impactrl overshoot region train |

`balance/sweep.py` 依 §4 C9 保留。新增入口必須在同一個 commit 登錄。

## 3. 重複定義 → 統一後的唯一來源

| # | 重複項目 | 現況（證據） | 統一後只剩 | 步驟 |
|---|---|---|---|---|
| D1 | 校準寫入者 | `host/cal/calib.py:162-176 save()`（7 鍵）與 `ident/calfile.py:118 CalFile.save()`（全部區段）寫同一預設路徑 | `host/cal/calstore.py` `CalStore.update`；`calib.save` 為 3 行 shim；`CalFile.save` 刪除 | P0.1、P0.2 |
| D2 | 電源轉換表 | `host/fwpower.py`（closure）、`host/served/realmachine.py:143-159`、`host/legs/engine.py:81`、`web/zmove/main.js:11`、`web/control/status.js:153-160` | `host/safety/powerrules.py`（Python 單一）；JS 只看 `frame.power_can`。fwpower 保持原狀，以測試釘住 | P1.1、P1.6 |
| D3 | 政策表 | `hwc/serve/policy.py:36-44` 與 `host/policy.py` | `host/verbs.py` 導出 | P1.2 |
| D4 | operator 層 | `web/control/{link,bar,playout}.js` 與 `hwc/web/operator/*` | **延後**（兩邊 pin 要一起動） | — |
| D5 | 租約續租 | `web/zmove/main.js:13`（1 s）、`host/client.py:28`（`RENEW=1.0`）、`host/served/realcmd.py:29-30` | `hello.leaseRenewS`（= `LEASE/5`），由 `host/leasing.py` 提供 | P1.3 |
| D6 | 四種 run 紀錄 | `hwc/run.py:129`、`host/record.py`、`host/served/realrecord.py`、`host/legs/record.py` | 原始：`sp2.tape/1`（`host/tapes/tape.py`）；衍生：`hwc.run/1`（`host/tapes/tape_export.py`、sim `host/record.py`） | P4.3 |
| D7 | `source_hash` vs `calibration_sha` | `host/robotjson.py:47` vs 校準 sha | 僅文件註明不同概念，不改碼 | P4.6 |
| D8 | `TURN = 2π/16` | `host/cal/rezero.py:29`、`host/emu/rig.py:26`、`host/cal/boardhome.py:43`、`tests/test_g474c_app.py:22`（`rg` 驗證四處） | `host/cal/calib.py` `TURN`；測試以 AST 掃描斷言僅一處賦值 | P0.6 |
| D9 | 速率常數 | `host/rate.py:5`（800 Hz，closure）與 7+ 字面值；`rl/` 的 `POLICY_HZ=100` | closure 內者不動；其餘 `DT/HOME/HZ/FPS` 合一 | P4.3b |
| D10 | 埠 8740 | `lab:15` 與 `host/legs/daemon.py:41,176`；`bench/jog.py:272` 為 8745 | `deploy/endpoints.json`（bench=8745；legsd 退場） | P4.1c、P1.8 |
| D11 | 測試輔助 | 三份 `until`、兩份假 G474、`test_real_jump_guard.py` 自帶 Clock/Machine/Host | `tests/helpers.py` 的 `until`、console fixture；假 G474 暫留 | P4.5 |
| D12 | HTTP mini-server | daemon、camd、clouddash、`bench/jog_http.py`、felix `camsrv.py` | 只刪 daemon 與 camsrv；其餘各登錄為 `service/lab/tool` | P1.8、P3.10、P4.5 |
| D13 | min-jerk quintic | `host/plan.py`（closure，owner）、`host/returnbits.py`、`host/legs/safety.py:44`（不 clamp）、`rl/impactfull.py` | `crankrig/crankmap.py` 呼叫 `host.plan.min_jerk`；`returnbits` 副本待另案；`rl/` 留待 stamp day | P1.7 |
| D14 | smoothstep | `host/scripts.py`、`rl/catchres.py`；`host/profiles.py` 文件寫 smoothstep、實作是 raised cosine | **不在本統一範圍**（記錄待辦） | — |
| D15 | 整份工作樹複本 | `.claude/worktrees/vision-rehome` | 刪除 | P4.5 |
| D16 | `calibration_sha()` | `host/legs/run.py:30`、`host/served/realrecord.py:138`（`git grep` 驗證） | `host/cal/calstore.py` `sha()`（別名 `tape.calibration_identity()`） | P0.1、P4.3b |
| D17 | theta↔q 對映 | `host/legs/safety.py:36-37`、`host/cal/boardcal.py:48-50`、`host/cal/boardrun.py:61-63` | `host/crankrig/crankmap.py` `th_q/q_th` | P1.7、P3.1 |
| D18 | `ACTIONS` tuple | `host/link/wiremsg.py:22` 與 `host/served/realcmd.py:18` | `wire.ACTIONS` | P1.2 |
| D19 | `KFSpec()` 與 glide lambda | `host/live.py:54` vs `host/served/realsession.py:210`；`returner.py:66` vs `rallylive.py:81` | `host/modectx.py` | P5.1 |
| D20 | Aim 範圍 | `host/returner.py:58`、`host/commands.py:81-97`、`host/rallylive.py:33-34` | `host/aims.py` | P5.5 |
| D21 | Mode 詞彙 | `modereg.MODES`、`host/served/realframe.py:25`、`host/served/realsession.py:46`、`web/control/main.js:173-179` | `host/modereg.py` | P1.4、P1.6 |
| D22 | 相機估測器 | marker resection（`ident/step_camera.py`）與 ChArUco（`host/cal/boardfit.py`） | **待 gate**（P3.11） | P3.11 |
| D23 | 校準之外的零點座標 | `tests`/`rezero` 失敗路徑（B4） | `rezero` journal | P0.3 |

---

## 4. 設計文件之間的衝突與裁決

| # | 衝突 | 裁決與理由 |
|---|---|---|
| C1 | `host/tapes/tapestat.py` 由誰建立：P2.4a（`05`）建立並讓 `runstat` 成 shim；P4.3c（`07`）寫成「吸收」 | **P2.4a 先建**（它是更早且較小的步驟）；P4.3c 只擴充（加 `ticks/command/identity/lossy/table/ledger_row`）。若 P4.3c 比 P2.4a 先做，則 P2.4a 退化成只引用 |
| C2 | 影子模組名稱：`05` 用 `host/shadow/`，`07` 要求 P2.2 命名為 `host/twin/wiretap.py` | **採用 `05` 的 `host/shadow/`**（P2 自己的設計；`twin` 已有 4 種意義）。`07` 的引用在實作時以 `host/shadow/wiretap.py` 為準 |
| C3 | `hello.machineInfo` 來源：P1.5、P4.2a `deployinfo`、P0.6 `geom` | 單一函式 `machsel.describe(spec, rig)`（P4.2a）供三者共用 |
| ~~C4~~ | （已刪除，00-R2）| `cal.*` schema 只以 10-C2 為準；P1.7 建 `calrun.zero.apply{source:"manual"}`、`calrun.trim{leg,deg}`、`calrun.current{ma:[6]}`（12 §3.5）。本列原寫「以 P1 DV3 為準」，與 10-C2 矛盾，作廢 |
| C5 | camd 綁定：`10`（T10）用 tailnet＋allow-list；P3 設計用 127.0.0.1＋UDS，頁面經 hub proxy | **採 P3**（一道網路門；`com.stewart2.camd` 只在 loopback） |
| C6 | legs daemon 過渡：T10 提議 `com.stewart2.legsd`（臨時 plist） | **不採用**：P1.10 直接停掉手動 daemon、改由 `com.stewart2.real` 擁有（少一個要清的 launchd 項） |
| C7 | 「legs-apart」命名／現場是否裝了板 | 證據顯示現場板子已裝（P1 DV2、P3 §4）；`--rig` 是啟動旗標，P1.10 切換時由使用者確認（U13）。命名**已定 `crank-level`**（00-R22），裝了什麼仍是 U13 |
| C8 | 紀錄：P4.3d 批次寫 tape，T6 提議 `Recorder.sink` 串流 | **批次**（零 tick 成本；`Recorder` 本來就在記憶體） |
| C9 | `balance/sweep.py` 孤兒判定 | **保留**（T11 判刪；P4 F9 證實有測試與文件引用） |
| C10 | `ident/skiplanding.py` 是否孤兒 | 不是孤兒，但**被併入 owner 後刪除**（P3.7） |
| C11 | `record` 動詞：P5 D13 刪 `{type:'record'}` | 與 P4.3d 一致：錄製成為 `script`／`mode` 的 `record` 欄位 |
| C12 | `host/served/realrecord.py` 重 import 移進函式（P4.3d）與 P2.2 的 `sent` 刪除、P5 的 `record` 欄位 | 依序：P2.2 → P4.3d → P5.5；每個 commit 只動各自區段 |

---

## 5. 刪除／合併的執行步驟（E 系列）

> **E 系列不是獨立 commit**（00-R26）：每個 E 項都是某個 P 步驟的「刪除」那一半的檢視，commit 歸屬寫在各項的「步驟」欄（例如 E4＝P1.8 的一部分）。E4 的前置改為 **P1.7＋10-C5 處置**（不是 P3.6／P3.7，否則與 P1.8 互鎖，00-R19）。

> 每項皆含：檔案、行為、測試、驗收、commit 邊界、回滾。合併閘一律是 `npm run lint` ＋ `npm run test:changed`（送 felix），且 `closure-guard` = `0 in it`。

### E1 刪除 `bench/limits_plot.py`、`bench/oscillation.trajectory()`

- 前置：`git grep -n limits_plot` 為空；`trajectory` 與 `bench/lab_trajectory.py` 的 `reference` 數值逐點相等（先寫一次性比對）。
- 檔案：刪 `bench/limits_plot.py`；刪 `bench/oscillation.py:14-17`；`tests/test_bench_oscillation.py:10,15` 改匯 `reference`。
- 驗收：`bench/` 內 `rg "limits_plot|oscillation.trajectory"` 零命中；`test_bench_oscillation` 綠。
- commit：單一（P4.5 之一）；回滾：`git revert`。

### E2 搬移 `web/control/pace.js` → `tools/pace.js`

- 檔案：`tests/pace.test.mjs:4`、`tools/ghostlat.mjs:14` 改匯；`docs/architecture.md:126` 更新。
- 驗收：`sh tools/node-test.sh tests/pace.test.mjs` 綠；`web/control/` 內 `rg pace` 為零；`tests/web_imports.test.mjs` 綠。
- commit：單一；回滾：`git revert`。

### E3 刪除 `web/zmove*`（merge into control）

- 前置：P1.7 已加 `web/control/bench/{ztool,gauge}.js` 並通過 `tests/test_playground_emu.py`。
- 檔案：刪 `web/zmove.html`、`web/zmove/*`；`tests/test_real_move.py:50-56` 改為 control 頁測試。
- 驗收：`git grep zmove` 在 docs 以外為零；Z tool 在 emu 以 `move dry` → `move` 通過。
- commit：P1.8；回滾：`git revert`（但不可早於 felix 切換）。

### E4 刪除 legs daemon 家族

- 前置：P1.7（`host/crankrig/`）完成並通過 `tests/test_crankrig_emu.py`；`camd` 的 `legs_status` 刪除（10-C5）；`boardrun go`、`skipwatch check`、`skiplanding` 的網路路徑在本 commit 刪除，入口改為 `raise SystemExit("disabled until P3.6 (U14)")`（`P3.7` 同理）。**不**等 P3.6／P3.7（00-R19）。
- 檔案：刪 `host/legs/{daemon,page,ops,engine,run,safety,looptime}.py`、`host/realconsole.py`、`machsel.run_real`；刪 `tests/test_legs_emu.py`、`tests/test_legs_signals.py`、`tests/test_realsession_safety.py:79-140`、`tests/test_link_hostsafety.py:247-258`。
- 驗收：`git grep -nE "legs\.daemon|zmove|realconsole|run_real|:8740|ctl/status.txt" -- ':!docs'` 為空；`tests/test_real_no_sim_imports.py` 的 MODULES 已換成新模組並綠；closure 為 0。
- commit：P1.8（單一）；回滾：`git revert`，**且不得在 felix 切換（P1.10）之後才回滾而不重新評估**。

### E5 `host/legs/record.py`／`runstat.py` shim 移除

- 前置：`git grep "legs.record\|legs import record\|runstat"` 為零（除 shim 自己）。
- 驗收：同上 grep 為零；`tests/test_tape.py`、`tests/test_tapestat.py` 綠；`host.legs.gap` 輸出與 P4.3c 前的 golden 逐位元相同。
- commit：P4.5；回滾：`git revert`。

### E6 刪除 `ident/skiplanding.py`、`host/cal/skipwatch.py` 的 `grab/check/lg`

- 前置：`host/cal/skipmonitor.py`＋`host/cal/skiprule.py` 綠；felix 上 skiplanding 行程已由使用者停止。
- 驗收：`rg "skiplanding|def lg\(|--apply" ident/ host/` 為零；`tests/test_skipmonitor_emu.py::test_applies_with_apply_on_and_two_agreeing_stills` 綠；單一 still 永不寫入（`test_single_still_never_applies`）。
- commit：P3.7；回滾：`git revert`（felix 上可由 board-wt 暫時重啟舊行程，直到 E11）。

### E7 搬移 `ident/apply.py` → `host/applied.py`

- 檔案：六個 importer 同 commit 修改；不留 re-export。
- 驗收：`rg "ident.apply|from .apply"` 為零；`host/applied.py` 不 import mujoco（子行程測試）；`tests/test_ident_bringup.py` 綠。
- commit：P3.9；回滾：`git revert`。

### E8 校準寫入統一（`calib.save` shim、`CalFile.save` 刪除、`zero-unbounded.json` 刪除）

- 驗收：`grep -n "def save" ident/calfile.py` 為空；`grep -rn zero-unbounded host` 為零；`pop("signed_off"` 為零；`test_host_save_keeps_every_bringup_section` 綠（位元組逐一相同）。
- commit：P0.1／P0.2／P0.4／P0.5 分四個 commit；回滾：各自 `git revert`（store 寫出的檔案舊程式仍可讀）。
- **硬體前置 H0**：felix 上舊 daemon（pid 18708，pre-P0 的 `calib.save`）停止之前，任何新碼寫入者不得寫 felix 的現行檔。

### E9 刪除 `host/cal/calib.py` 的「寫 7 鍵」本體與 `TURN` 副本

- 驗收：`git grep -nE "^TURN = "` 於 `host ident vision tests` 僅一處（AST 掃描測試）。
- commit：P0.6；回滾：`git revert`。

### E10 felix 部署收斂

- 檔案：`deploy/*`（新增）；felix `~/deploy/sp2-live` → `sp2-56a183280000`＋`~/deploy/sim`；`com.stewart2.twin` → `com.stewart2.sim`。
- 驗收：`curl -s http://<felix>:8730/api/deploy | jq .git` 等於部署當下 `origin/main` 短 sha；`launchctl list | grep com.stewart2.sim` 有 pid、last-exit 0；`pcheck` 綠；第二次部署（資產可重用）≤ 5 分鐘。
- commit：P4.2a／P4.2b（repo）；P4.2c／P4.2d 為 felix 側動作（無 commit，記入 `~/sp2-state/deploy.log`）。
- 回滾：`sh deploy/deploy-felix.sh sim 56a18328`；最差：重新 `bootstrap` 保存的舊 plist。

### E11 felix 清理（需使用者在聊天中確認，U9）

- 順序：P1.10 切換穩定 7 天 → P4.4 複製＋sha 驗證＋冷藏碟歸檔（`.sha256` 側檔）→ 使用者說 yes → 刪 `~/tmp/sp2/{z-wt,board-wt,legsd*,bin/lg*,ctl*,runs-emu,data,scripts,proto,arms,run100*}`、`~/tmp/camsrv.*`、舊 plist 與 log。
- 驗收：`felix ps` 只剩一個相機行程（camd）、無 camsrv、無 skiplanding、無 legs daemon；`lsof -i :8750` 為空、`:8751` 僅綁 127.0.0.1；`/Volumes/TOSHIBA EXT/…/MANIFEST.sha256` 與來源相符。
- 回滾：從冷藏碟還原歸檔；刪除前不可逆，所以**一律先歸檔**。

### E12 刪除 `.claude/worktrees/vision-rehome`

- 前置：`git merge-base --is-ancestor skip-landing-rest main` 為真。
- 動作：`git worktree remove`；`git branch -d skip-landing-rest`；`git push origin --delete skip-landing-rest`（若遠端存在）。
- 驗收：`git worktree list` 只剩 main。
- 回滾：`git branch skip-landing-rest d4c6ee71` 可重建。

### E13 `web/replay/main.js` kind 登錄表

- 檔案：新增 `web/replay/kinds.js`、`compare.js`；`main.js` 瘦身至 ≤ 90 行。
- 驗收：`tests/replay_kinds.test.mjs`（未知 kind 不丟例外；缺 `meta.kind` 視為 `sim-ball`）、`tests/replay_compare.test.mjs`；10 個既有 sim run 播放不變（目視＋截圖存 `docs/process/`）。
- commit：P4.3f；回滾：`git revert`。

### E14 守衛類測試補強

- 檔案：`tests/test_repo_rules.py`（加 `.sh`）、`tests/test_closure_guard.py:125`（比對 `--count`）、`tests/test_real_no_sim_imports.py:10`（加模組）、`tests/test_entrypoints.py`（新）。
- 驗收：故意把某 `.sh` 加到 301 行會失敗；故意在 closure 內放一個新檔，`test_closure_guard` 會因計數變動而失敗。
- commit：P4.5；回滾：`git revert`。

---

## 6. 需要使用者決定（與處置相關）

| # | 決定 | 預設／建議 |
|---|---|---|
| U9 | 是否刪除 felix 原始檔（歸檔並驗 sha 之後） | 先歸檔；要你說 yes 才刪 |
| U10 | `com.butler.stewart`（1.0）與其 150 MB log | 不碰 |
| U13 | 現場平台是否已裝（決定 `--rig`） | 證據顯示已裝 |
| U2/U3/U12 | GUI 是否可奪取租約、force release 僅限人、agent 無人在場是否可駕駛實機 | U2＝可（兩段確認）、U3＝僅人（含簽核），2026-11-28 已定；U12 依 `04` §9 的預設 |
| U6 | camd 的 TCC：app bundle 或 Terminal 登入項目 | 先試 bundle，失敗退回 Terminal |

---

## 7. 尚未驗證（動工前的 gate）

| ID | 項目 | gate 位置 |
|---|---|---|
| G1 | felix 現行 `calibration.current.json` 是否已是 `CalFile` 豐富檔（決定 B1 是否已造成遺失）。**已驗證：它是平 7 鍵、`signed_off:true`，且 `meta.measured:false` 為 bool**；結論＝尚無豐富區段可遺失，但風險依然存在 | P0.7 |
| G2 | `host.served.realsession`／`host.served.reallive` 是否傳遞載入 mujoco | P1.8 `test_real_no_sim_imports` |
| G3 | `host.q` 在 pose 0 是否為 0（`theta_of_frame` 的前提） | P1.1／P1.8 |
| G4 | legs tape 繪製的曲柄角對映 vs `engine.theta()`（≤ 0.01°） | P4.3e |
| G5 | `bench/motor.html:38` 400 vs 500 Hz | P4.7 |
| G6 | launchd StandardOutPath 是否以 O_APPEND 開啟（影響 copy-then-truncate 輪替） | P4.2d |
| G7 | 相機 TCC：launchd＋ad-hoc 簽署 bundle 是否可行 | P3.10 |
| G8 | CONFIG 送往「開機中且已有驅動 ON」的 G474（韌體端是否真的接受） | P1.1 Q2 測試 |
| G9 | 曲柄長度：felix 校準 `meta` 寫 108.6 mm，`CLAUDE.md:8` 寫 68.8 mm，oscar `web/assets/rig.json` 為 68.8 且已過期 | P0.6（`geom` 戳記）；文件只指向 `cad/hardware.json:2` |
| G10 | 文件／設計表中標「（設計表）」的行號 | 動工前 `rg -n` 對一次 |

---

## 8. 本次驗證紀錄（唯讀）

- oscar：對本表所列約 200 個路徑跑 `ls`／`wc -l`；缺少者即 §0.3 所列。
- oscar：`git worktree list` → main 與 `.claude/worktrees/vision-rehome`（`d4c6ee71`，`[skip-landing-rest]`）。
- oscar：`git grep -nE "TURN = 2"`、`git grep limits_plot`、`git grep "^def calibration_sha"` → 確認 D8、孤兒 `limits_plot`、D16。
- felix：`ls ~/tmp/sp2`、`ls ~/tmp`、`ls ~/deploy`（僅 `sp2-live`）、`launchctl list | grep -i stewart`（只有 `com.stewart2.twin`，pid 52436，last-exit 1）、`ls ~/Library/LaunchAgents | grep -iE "stewart|butler"`（`com.stewart2.twin.plist`、`com.butler.stewart.plist`）。
- 未執行：任何測試、build、server、serial 操作；未改任何 repo 檔案（除本檔）。
