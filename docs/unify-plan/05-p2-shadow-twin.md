# 05 — P2 Shadow twin：control.html 內即時的「模擬 vs 真機」並排

> **整合勘誤（2026-11-28，優先於本章其餘內容；見 [00-README](00-README.md)）**：`shadow.on`／`shadow.off` 列在 12 §3.1，硬依賴 P1.2，不再直接改 `policy.py`（00-R4）；`main.js` 的唯一預拆是 P1.0（00-R20）；P2.9 已補驗收與回退（00-R31）；校準後 plant 進影子是 P2.10（13 §A8，00-R14）；stamp-day 項移到 13 §C（00-R30）。

> 範圍：工作流 P2。HEAD `3ba6e417`。本章是**執行章**：每一步都列檔案、函式、行為、測試名稱、可量測的驗收、commit 邊界、回退。
> 本章產出時只讀程式碼（沒有改任何檔、沒有跑測試／建置、沒有動 git）。
> 引用格式 `path:line`＝本次在 HEAD 親自讀過的位置；「（設計稿）」＝設計稿的論斷、本次未逐行重驗；「（推導）」＝由已讀程式算出、未量測。
> 倉庫規則（每一步都要守）：每檔 ≤ 300 行（`tests/test_repo_rules.py:18,41-51`）；155 檔簽章 closure 不准動（`tools/closure-guard.py`，本次實測 closure ＝ **159 檔**）；hwc schema `hwc/1` 凍結、只加不改（先在 hw-console commit＋push，再升 pin）；每個 commit 立刻 `git push`；重運算只走 `sh tools/run.sh`（felix）；合併閘＝`npm run lint` ＋ `npm run test:changed` ＋ `uv run python tools/closure-guard.py`（0 個被碰的檔）。

---

## 1. 目標

在 playground（`web/control.html`）上，**真機（或 emu）執行時，同一份「真正送上線的位元組」同時餵給一個影子模擬器**，讓使用者即時看到：

1. **畫面**：真機模型（不透明）＋ 影子模擬的平台（半透明琥珀色第二個 ghost）；藍色的「目標 ghost」保留。
2. **數字**：每條腿的曲柄角殘差（真機編碼器讀值 − 影子在同一時刻的編碼器等效值）、平板姿態殘差（mm／°）、時間延遲（ms）、狀態晶片（`tracking／drift／lost／…`）。
3. **取代**：離線的 sim-vs-real 差距分析（`host/legs/gap.py` 那條「事後把兩個 run 檔排成表」的路）改為同一個統計函式 `host/tapes/tapestat.py` 的一個「視圖」；離線與即時共用同一個引擎（`host/shadow/engine.py`），離線只是把原始 raw log 重播進去。

一句話：**把「真實與模型差多少」從事後的報表，變成操作時看得見的第二台機器。**

## 2. 範圍／不做

**做**

- 真機 tap（唯讀、位元組層）、影子引擎（子行程）、殘差與狀態機、`frame.shadow`／`hello.shadow`、`shadow` 指令、Compare 視窗與晶片、tick 遲到閘（暫停）、離線重播、floor 資產、實機第一次 session 流程。
- 順手收斂兩處重複：`RealRunner.sent_log`（與 `Recorder` 重複）、`runstat` 統計（搬到 `host/tapes/tapestat.py`）。

**不做（明確排除，各有理由）**

| 不做 | 理由 |
|---|---|
| 不改 `host/machine.py`、`runner.py`、`host.py`、`hostfk.py`、`firmware.py`、`fwplay.py`、`usb.py`、`clocksync.py`、`plant/plant.py`、`balance/kin.py`、`host/dynamics.py`（皆在 closure，實測） | 動它們會讓 `law.json`／`delivery.json`／`joint_limits.json` 失效（`tools/closure-guard.py` 開頭說明）。影子只呼叫公開 API。 |
| 不新增「把 Plant 擺到指定曲柄向量」的 API | `Plant.restore()` 只適用驅動器停用（`plant/plant.py:276-283`），且 plant.py 在 closure。改用「servo pull」（P2.4b）。 |
| 不把影子的速度預設改成 3000 | `wired()` 預設送 `RPM_MAX`＝2500（`host/machine.py:196-203`、`plant/servo.py:39`）；真韌體是 3000（`firmware/g474/core/fw_cfg.h:116`）。machine.py 在 closure，改它要等 stamp day。影子**自己**傳 `speed=F5_RPM_MAX`。 |
| 不修 C 核心 vs Python 鏡像的差異（`FW_SLEW` 夾限等） | 超出 P2；只量測、標示為 unmodelled，`separable` 不成立時回報使用者（§5.5）。 |
| 不模擬球、手、線材 | 影子 plant 用 `Plant(None)`；球不在範圍。 |
| 不讓影子寫任何東西到 link | tap 唯讀；子行程沒有 link 的 handle。 |
| 不在 sim kind 開影子 | sim 本身就是模擬，沒有可比的真機；sim 的 `frame.shadow` 恆為 `null`。 |
| 腿台架（crank-level）上不開真機影子，直到 P2.8（受 U-P2-1 管） | 今天 felix 上的機器沒有平台掛在曲柄上，沒有任何 plant 模型這個構型（§3.6）。 |
| 不做拆分視窗（option C） | 渲染成本加倍、在 sim 無意義（§9）。 |
| 不改 hwc 必填 key | 只新增 consumer 自有的頂層 key `shadow`、`extra.shadow`、一個 CSS token。 |

## 3. 前置依賴

| 依賴 | 為何 | 沒到時的備案 |
|---|---|---|
| **P1.2 動詞表**（`host/verbs.py`） | `shadow` 指令的 safety 類別、kinds | **無：硬依賴**（00-R4）。不得直接改 `host/policy.py` 製造過渡期的第二個來源；`shadow.on`／`shadow.off` 列見 12 §3.1 |
| **P1.3 client 套件化**（`host/client.py` 現為 293 行，`main` 在 `:247-293`） | 加 `shadow` 子命令；單檔再加就超過 300 行 | **無：硬依賴**。子命令由目錄自動產生（12 §5），不寫 `host/shadow/cli.py` |
| **P1.4／P1.5** hello／frame 加 key、`test_real_live.py` 修正 | 該測試現況已與程式不一致（見 §6 D-5）；P2 要在其上加 `shadow` | P2.4c 自己補斷言，但不修 P1.4 的 mode 斷言 |
| **P1.6** `main.js` 瘦身（現為**剛好 300 行**）、`machinepill.js` | P2.5 要在 `main.js` 加幾行、晶片要靠 pill | **無備案**：`main.js` 的唯一預拆是 13 §A1 的 P1.0（M0，只搬、行為不變），P1.6 與 P2.1 都依賴它（00-R20）；本章原寫的另一套抽法作廢 |
| **P1.7** `host/served/realrig.py` 拆分、`SP2_RIG` | `reallive.py` 現 288 行，加 companions 鉤子會逼近 300；rig 偵測 | **硬依賴**（P2.4c 依賴 P1.7）：P1.7 提供 `companions` 掛鉤，`host/shadow/attach.py` 掛上去，`reallive.py` 只加 ≤4 行（§P2.4c）；rig 未知時 `enabled()` 預設關 |
| **P1.10** felix 切換擁有者 | P2.9 實機 | emu 驗收不需要 |
| **P0** `host.cal` 即真相（calstore） | 影子零點跟著 `host.cal` | 無（`realsession.py:53-54` 現有行為） |
| **P4.2** `~/sp2-state/env/<svc>.env`（放 `SP2_SHADOW`）、`--log` 目錄 | P2.9、P2.7 要有 raw log | 手動 export 與 `--log PATH` |
| hw-console | 新 CSS token `--stage-simghost` | 無；P2.5 先在 hw-console commit＋push |

P2.1、P2.2、P2.3、P2.4a、P2.4b **只依賴 HEAD**，可立刻開工。

## 4. 完成定義（Definition of Done）

全部成立才算 P2 完成；每條都有量測方式：

1. **emu**：開 `SP2_SHADOW=1` 的 hub，control 頁顯示第二個琥珀 ghost、Compare 視窗、狀態晶片；`host.client frame`（或 `watch`）的 `shadow` 區塊印出 state／why／rms／delay／coverage（影子狀態走 frame，目錄 12 §3.1 只有 `shadow on`／`shadow off`）。
2. **floor 已量測**並寫入 `web/assets/shadow_floor.json`；`separable == true`（crude plant 殘差 ≥ 2× 門檻）。
3. **故障偵測**：emu 注入 `trip／frozen_f5／mute` 後 ≤ **1.0 link-s** 晶片進 `drift`（mute 可 `lost`），且長條指名正確的腿。
4. **成本**：影子開啟時 felix emu 的 `frame.host.tick.p99_ms` 上升 ≤ **10 %**（ABAB 4×120 s）；`coverage ≥ 0.8`（scale 1）；子行程 RSS 已量測並記錄。
5. **安全**：tap 關閉（`shadow off`／暫停）後不再有任何成本；影子不寫 link；`tests/test_real_no_sim_imports.py` 涵蓋新增的 parent 模組且綠。
6. **離線**：`uv run python -m host.shadow.replay` 對 emu 錄的 raw log 重播，窗口指標與即時值差 ≤ 10 % rms；`host.legs.gap` 輸出與改動前 golden **逐位元相同**。
7. **repo 規則**：所有新檔 ≤ 300 行；`closure-guard` 0 檔；`npm run lint`、`npm run test:changed` 綠；每個 commit 已 push；`docs/process/NN-*.jpg` 與 README 行齊全。
8. **P2.9 實機**（使用者在場）：以平台構型（或 P2.8）跑 `excite` scale 0.25，tick p99 上升 ≤ 10 %，影子在跑；截圖入 `docs/process`。

## 5. 現況（影子要掛的位置，逐項引用）

### 5.1 線路層（tap 的掛點）

| 事實 | 證據 |
|---|---|
| 唯一寫出口 `LinkCore._write`：編碼、取 `wlock` 寫、釋放鎖後（含寫失敗）才呼叫 `self.log.raw.down(data)` | `host/link/linkcore.py:90-111`（`raw.down` 在 `:110-111`） |
| 唯一讀入口 `LinkCore._pump`：每個 pipe chunk 先 `raw.up(data)`（`:153-154`）再解碼，位於 `cond` 之外 | `host/link/linkcore.py:140-159` |
| `LinkCore.__init__` 的屬性區（`self.tp` 在 `:48`）；`LINK_TIMEOUT=0.05`、`REPLY_TIMEOUT=0.5` | `host/link/linkcore.py:21-22,48` |
| `RawLog.add`：以 `clock.now()` 蓋時間戳，`put_nowait`，滿了就 `dropped += 1`，永不阻塞 | `host/link/linklog.py:70-74`；`down/up` 在 `:99-103` |
| `read_raw`／`replay` 兩方向各用一個 `wire.Decoder` | `host/link/linklog.py:127-144` |
| `RealMachine.send`：qok 不全／link 斷／過期／config 不符時靜默丟棄並計數；on 且 q 壞才 raise | `host/served/realmachine.py:80-103` |

### 5.2 Tick 與錄製

| 事實 | 證據 |
|---|---|
| `RealRunner._tick`：status → `host.tick` → 跳變守衛（`JUMP`＝2°、`ENABLE_GAP`＝3°，`:28-29`）→ `machine.send(q, t)` → `sent_log.append` | `host/served/realrun.py:84-101` |
| `sent_log` 屬性與 append | `host/served/realrun.py:41,100-101` |
| `late[]` 環形緩衝 `KEEP=8192`（`:27,38,76`）；`jitter()` 取最後 KEEP 個 | `host/served/realrun.py:125-132` |
| tick thread 啟動時 `sys.setswitchinterval(5e-4)`——讀取執行緒要在 0.5 ms 內拿到 GIL | `host/served/realrun.py:46` |
| `Recorder.tick_` 存的 `(t, q, setpoint, status.t, theta, status.q)` 與 `host.tick` 回傳的 q 相同 | `host/tapes/runlog.py:134-136`；`Run.sent` 欄位 `:54` |
| `Recording.sent` 與 `runner.sent_log` 綁定；`document(..., sent=)` 與 `sent_mismatch` 分支 | `host/served/realrecord.py:55,67,77,84-111,123-135,154` |
| `certify.Walks.save_run(..., sent)` 轉手 | `host/safety/certify.py:123-125` |
| `Run.read_t = stamp − theta`（讀取時刻的唯一定義） | `host/tapes/runlog.py:66-69` |

### 5.3 Session／frame／hello

| 事實 | 證據 |
|---|---|
| `RealLive` 三條受保護執行緒（frames／commands／watch） | `host/served/reallive.py:65-67` |
| `start()`、`stop()`、`_shutdown()`（只關一次）、`build()` | `host/served/reallive.py:75-78,80-88,189-195,272-288`（全檔 **288 行**） |
| frame 以 `FRAME_HZ=30` 產生；產生失敗 12 次（`FRAME_FAILS`）放棄 | `host/served/realframe.py:24`；`host/served/reallive.py:37`（`FRAME_FAILS = 12`）、`host/served/reallive.py:198-222` |
| 真機 frame 的 `host{…, link, tick, failed, late_frames}`、`driver`；hello 的 `machine=str(spec)` | `host/served/realframe.py:43,72-76` |
| 模擬 frame 的 `sim{}` 與 `q` 的來源（`joints.rounded(p.d.qpos[drawn(p).adr])`）、`base.pose`＝`p.pose()` | `host/report.py:238,242,244`（sim frame 的 `world = p.pose()`、`q` 與 `sim{}`；`:49,53-57` 為模組 docstring，已更正） |
| `hostframe.block` 已帶 `qTarget`（`known(h.q)`）與 `q`（編碼器） | `host/hostframe.py:75-76` |
| `hostframe.drawn(plant)` 需要 plant（子行程內才呼叫） | `host/hostframe.py:59-63` |
| 真機 policy：`free` 只有 `("power","stop")`；`KINDS` 目前含 `claim`、`record` | `host/policy.py:35,49-50` |
| `realcmd.admit`／`leads`／`run` 的分派鏈 | `host/served/realcmd.py:21-33,36-38,64-86` |
| `with_action` 之外的類型，`Policy.key` 回 `(type, None)` | `../hw-console/hwc/serve/policy.py:30-33` |

### 5.4 時鐘與編碼器座標框

| 事實 | 證據 |
|---|---|
| `ClockSync.theta`＝G474 時間 − 主機時間；`theta = (off − up)/2`（假設上下行延遲對稱） | `host/link/clocksync.py:29,41` |
| `Host.sync = ClockSync()`；`host.tick` 先 `status.q + trim`；送出 `q − trim` | `host/host.py:126,136,179` |
| `trim`＝`cal`（＋ level 估計，僅 `trims` 模式）；`_retrim` | `host/host.py:127-128,205-218` |
| `host.cal = calib.zero_error`（開機）；rezero 替換 | `host/served/realsession.py:53-54`；`host/cal/rezero.py:97` |
| SimMachine：`crank = q + zero`；`set_zero()` 不移動任何東西 | `host/machine.py:23-25,114-124` |
| emu：`q = crank + err`、`zero = −err` | `host/emu/rig.py:65-67` |
| `Status.off`＝G474 s − host tag，G474 的最小 playout 偏移 | `host/machine.py:66` |

→ **座標框結論（Q8）**：影子的 `SimMachine.zero` 設成 `host.cal`，編碼器等效值 `q_enc = crank − zero`，與真機 STATUS.q 同號。仍用測試釘死（`test_sign_of_zero`）。

### 5.5 影子可用的模擬零件

| 事實 | 證據 |
|---|---|
| `Plant(ball=None, …, powered=True, abs0=…, clocks=…)` 可無球建構 | `plant/plant.py:87` |
| `wired(plant, tim, rng, **fw)`：`SimMachine(plant, **{"speed": RPM_MAX, **fw}, tim=tim)`＋`Link` | `host/machine.py:196-203`；`machine_clocks` 在 `:189-193` |
| `SimMachine.__init__` 簽名；booted（驅動器已啟用）才可 `zero=`，cold 要 `cal=` | `host/machine.py:88-100` |
| `Runner(host, machine, sensor=None, events=(), link=None)`；`on_tick` 鉤子；`link is None` 時 `m.send(host.tick(p.t, m.status()), p.t)` | `host/runner.py:25-36,56-76` |
| `advance` 批次推進 idle plant | `host/runner.py:92-105` |
| F5 速度：韌體 `FW_F5_RPM 3000`；C 核心 TARGET 轉速夾限 `FW_SLEW`＝2500 RPM 換成曲柄 rad/s；`fw_cfg_default` 設 `c->rpm = FW_F5_RPM` | `firmware/g474/core/fw_cfg.h:116,135-139`；`firmware/g474/core/fw_run.c:10` |
| `F5_RPM_MAX = 3000`、`RPM_MAX = 2500` | `plant/servo.py:33,39` |
| `SimMachine` 預設 `speed=SPEED_RPM=F5_RPM_MAX`（3000），`wired` 卻預設 2500 | `host/machine.py:52,88-90,196-203` |

### 5.6 今天 felix 上的機器是「腿台架」

`host/legs/__init__.py:1`（「no platform on the cranks」）；daemon 的 emu 模式用 `plant: crude, seed: 3`（`host/legs/daemon.py:165-167`）；`CrudePlant` 為每軸單位慣量，只驅動 C 世界（`host/emu/plants.py`，設計稿）。felix 的 `~/tmp/sp2/runs` 有 102 個 `link-*.jsonl`、78 個 `.raw.N` 片段、約 2.0 GB（設計稿，`felix ls/du` 實測）。

### 5.7 前端

| 事實 | 證據 |
|---|---|
| `makeGhost(app)` 單例：固定 `--stage-ghost`、`OPACITY=0.28`、group 名 `'ghost'`／`'ghost-legs'`、`renderOrder=2`、主題變更監聽 | `web/control/ghost.js:21,25,48-51,59,66` |
| `place(pose, joints)`＝同一輸入不重畫；`show`、`visible` | `web/control/ghost.js:82-99` |
| 目標 ghost 的放置：`ghost.place(host.target, host.targetJoints)` | `web/control/main.js:263` |
| `main.js` 全檔剛好 **300 行**；`makeGhost` 於 `:60`；`real = !m.sim` 於 `:214`；`feed.push({...disturbs.sample(f), …})`＝既有的「模組貢獻取樣」先例 | `web/control/main.js:60,214,271-274` |
| Tracking 面板「to target／lag」（mm、°），沒有逐腿 | `web/control/panels/drives.js:73-95` |
| 桌面版面 `PLAN`；手機的 `GROUPS` 另有一份重複清單 | `web/control/plan.js:4-19`；`web/control/win/phone.js:19-20` |
| `makeFeed()`／`timeChart` | `web/control/chart/timechart.js:22,47` |
| ghost 測試以 `scene.getObjectByName('ghost')` 取用 | `tests/control_ghost.test.mjs:28-29` |

### 5.8 Worker 與統計

- `Worker(factory, *args, qos)`：spawn 子行程、以預設 QoS 建構、以 `qos` 跑 call；有 polled `gate` Flag；子行程死亡時下一次 call 自動重啟：`host/worker.py:22-31,91-100,120-131`（`Flag` 類在 `:67-90`，`wait` 輪詢在 `:83-88`；設計稿引用 `:83-90,92-100,124-130`）。
- `runstat.stat(t, cmd, read)`：以 0–60 ms、0.1 ms 解析度擬合延遲與剩餘誤差；`MIN_PEAK=10 deg/s`：`host/legs/runstat.py:8-35`。使用者：`host/legs/engine.py:21,117`、`host/legs/record.py:25,136-139`、`host/legs/gap.py:78`。
- 測試 `tests/test_real_no_sim_imports.py:10` 的 `MODULES` 目前只有四個模組。

## 6. 與設計稿的差異（以程式為準；逐條）

| # | 設計稿 | 程式實況 | 本章採用 |
|---|---|---|---|
| D-1（已被 12 §3.1 取代：`shadow` 進 `with_action`，列為 `shadow.on`／`shadow.off`） | 「`REAL_POLICY` free 加 `shadow`」暗示 `("shadow","on")`／`("shadow","off")` | `shadow` 不在 `with_action`（`policy.py:27`），`Policy.key` 對它回 `("shadow", None)`（`hwc/serve/policy.py:30-33`）；真機 `free` 目前**只有** `("power","stop")`（`policy.py:35`） | free 集合加 `("shadow", None)`；on／off 讀 `msg["action"]`（`realcmd.run` 內判斷） |
| D-2 | `host.client` 套件的子命令（P1.3） | `host/client.py` 現為單檔 **293 行**（`:247-293` 是 `main`），再加就破 300 行 | **硬依賴 P1.3**；子命令由 12 的目錄自動產生（00-R5），不寫 `host/shadow/cli.py`（舊備案作廢） |
| D-3 | `reallive` 鉤子「P1.7 未落地就放 `host/served/realrig.py`」 | `realrig.py` 是 P1.7 **新建**的檔（`02-architecture.md` P1.7 列），P1.7 沒落地時它不存在 | P1.7 一次建立 `companions: list` 掛鉤（10-C9、00 §7）；鉤子邏輯放 `host/shadow/attach.py`（`attach(live)`、`detach(live)`）並掛到 `companions`，`reallive.py` 只加 ≤4 行；P3.7 的 skip monitor 共用同一個掛鉤 |
| D-4 | `main.js` 「最多 3 行」 | `main.js` 現在已經 300 行（上限） | 硬依賴 P1.6，或先做抽取小 commit（§3） |
| D-5 | F11：`tests/test_real_live.py:45,89` 可能已過期 | 已驗：`:45` 斷言 modes `['idle','script']`，而 `realframe.py:25` 輸出三個（idle／move／script）；`:88-91` 的「real-only host key 集合」寫 `{"joints","link","tick","failed"}`，但 `realframe.py:74-76` 另外加了 `drawn`、`late_frames`（並有 `targetJoints`／`target` 的條件差異） | 與設計稿一致：這兩處屬 P1.4／P1.5 修；P2.4c 只**新增** `shadow` 斷言，不改既有斷言的語意 |
| D-6 | TapeHost「ZOH of last real Target.tag ≤ `t_plant + off − L_down`」 | `Target.tag` 在主機時鐘；`off` 是 G474 時鐘量。直接相加混了兩個時鐘 | 以主機時鐘定義：影子時間軸＝link 時間（tap 時間戳同一個 `Clock`：`linklog.py:72`）；`tick(t)` 取 `tag ≤ t − L_down − shift` 的最後一個 Target。其中 `L_down = off − θ`；因 `θ=(off−up)/2`（`clocksync.py:41`），`L_down = (off+up)/2`（推導：對稱假設下的單程延遲）。`shift` 見 §8.2 |
| D-7 | 缺 threshold 時「state reads uncalibrated」 | 設計稿的狀態列舉（`off｜warming｜tracking｜drift｜lost｜paused`）沒有此值 | 加第七個狀態 `uncal`（只顯示數字、不判決；晶片 `UNCAL`） |
| D-8 | 子行程的 `info.cal` 取 `host.cal` | 模式有 `trims` 時 `host.trim = cal + level.trim()`（`host.py:214`）；P1／P2 的真機模式（idle／move／script）不 trim | P2 取 `host.cal`；加註：P5 的 Balance 啟用 level trim 時，改為 `host.trim if host.trim is not None else host.cal`（登記為 P5 備忘，不在 P2 做） |
| D-9 | `coverage ≥ 0.8` 且 `rt ≥ 1.25` 兩個門檻並列 | 以 20 Hz 餵、每次 call 牆鐘預算 35 ms：50 ms link 時間要 35 ms 內算完才全覆蓋，需 rt ≥ 1.43；覆蓋率＝`0.7·rt`（推導）。另外每 2 s 一次 0.2 s 的 pull 會多花 10% 的 plant 時間（推導） | 驗收改寫為：離線 `--bench` 量到 rt，**即時**再量 coverage；`coverage ≥ 0.8` 對應 rt ≥ 1.14；`rt ≥ 1.25` 保留為離線門檻（餘裕）。窗口排程 `rt/1.15` 的 1.15＝1.1（pull 開銷）× 約 1.05（餘裕） |
| D-10 | 設計稿 F1 稱「binding 的 P2.3 文字寫反」 | 確認：`SimMachine` 預設 3000（`machine.py:52,88-90`）、`wired` 預設 2500（`:196-203`）、真韌體 3000（`fw_cfg.h:116`） | 採設計稿結論：P2.3 不新增 `host/assemble.py`；影子明傳 `speed=F5_RPM_MAX` |

其餘設計稿的事實（F2 `sent_log` 重複、F3 server 已 import MuJoCo、F4 命名衝突、F7 逐腿 lag 缺口、F8 無置放 API、F9 時鐘定義、F10 零點符號）在本次抽驗中與程式一致。

---

## 7. 命名（避免再多一個「twin」）

「twin」已有四義：`twin/`（CAD 套件）、`host/served/realtwin.py`、agent API `window.twin`、felix launchd 標籤 `com.stewart2.twin`（CLAUDE.md「即時 twin」）。所以：

| 用途 | 名稱 |
|---|---|
| Python 套件 | `host/shadow/` |
| hello／frame key | `hello.shadow`、`frame.shadow` |
| 指令 | `shadow` |
| 線路環形緩衝 | `host/shadow/wiretap.py`（`WireTap`）——不叫 tape，避免撞 P4.3 的 `host/tapes/tape.py`（sp2.tape/1） |
| CSS token | `--stage-simghost`——`--stage-shadow` 已是接觸陰影不透明度（hw-console `tokens.css:124`，設計稿） |
| 環境變數 | `SP2_SHADOW`（`"1"`／`"0"`，預設 `"0"` 直到 P2.9 簽核） |
| npm script | `shadowfloor` |

## 8. 架構與演算法

### 8.1 資料流

```
felix，hub 行程（host.server --machine emu|real:<dev>）                子行程（spawn；QoS utility→background，nice 10）
 tick thread ── LinkCore._write ─┬─ RawLog.down（不變）                 Shadow（host/shadow/engine.py）
                                 └─ WireTap.down ─┐                      ├─ Events：兩方向各一個 wire.Decoder
 reader ─────── LinkCore._pump ──┬─ RawLog.up      │                      ├─ Plant(None)＋wired(…, speed=F5_RPM_MAX)＋Runner(link=None)
                                 └─ WireTap.up ───┤                      ├─ TapeHost.tick：真機 TARGET 的 ZOH，平移 L_down
 shadow-feed thread（20 Hz）◄── drain ────────────┘                      ├─ 錨定排程（servo pull，每 2 s｜free）
   ＋ θ、host.cal、runner.recent() ── Worker.call("feed") ─────────────►├─ metrics（host/shadow/metrics.py；統計＝host/tapes/tapestat.py）
   ◄──────── 最新 shadow block（dict）◄───────────────────────────────── └─ 回傳 frame.shadow 區塊
 frame thread（30 Hz）：frame["shadow"] = feed.block()（永不等待）
```

- **輸入契約**：實際跨過線的位元組（兩方向），與 raw log 存的是同一份；所以即時與離線共用同一個引擎。
- **子行程的理由**：隔離 GIL 與 CPU（`realrun.py:46` 把 switchinterval 壓到 0.5 ms 就是因為讀取執行緒對 GIL 敏感）。**不是**因為「real 路徑不能 import mujoco」——server 行程本來就因 `realtwin.twin_of` 建 Plant 而 import 了（`realtwin.py:20-25` 的 `Plant` import；`realsession.py:38` 的 `twin_of` import）；`test_real_no_sim_imports.py:10` 只管四個模組。
- **引擎選擇**：`SimMachine`（Python 韌體鏡像）＝sim playground 跑的同一台模擬器。被否決的方案：把位元組餵給 C 核心 emu rig——比較的對象與使用者看的模擬器不同、速度未量測、CONFIG 與圈數要翻譯。

### 8.2 時間軸與錨定

- **影子時間軸**：影子 plant 時間 `t_p` ＝ link 時間 `t_link` ＋ `shift`（`shift` 起始 0）。tap 的時間戳是 link 時鐘（`linklog.py:72`），所以兩者可對。
- **TapeHost.tick(t_p, status)**：回傳「`tag ≤ (t_p − shift) − L_down` 的最後一個真機 TARGET」的 q（零階保持）。送進 `SimMachine.send(q, t_p)`（`runner.py:70-72`：以 plant 時間當 tag）。`L_down = off − θ`，以 10 s 滑動最小值平滑（`off`、`θ` 見 §5.4）。
- **錨定（servo pull）**：每 2 s（mode `window`）或只在開始／`lost` 後／電源轉換後（mode `free`）。
  - 條件：真機 `on`、影子 `on`、六腿 qok、`|q̇_real| < 0.5 rad/s`；不成立最多延後 2 s，之後強制並標 `moving=true`。
  - 動作：TapeHost 暫時回傳一條 min-jerk 軌跡（0.15 s）＋保持 0.05 s，從影子現在的編碼器等效值走到真機最近一次讀值（`q_enc → q_real`，換回曲柄座標：`+ zero`）。只用公開 `send()`；不寫 plant 內部。
  - pull 期間 plant 時間前進 0.2 s、link 時間凍結在 `t_a`；結束後 `shift += 0.2`。（推導：每 2 s 窗口多 0.2 s plant 時間＝+10% 開銷；覆蓋率分子只計 link 秒數。）
  - 啟動：真機 `on`→影子從 pose 0 pull；真機 off→影子 release，兩者都停在擋塊上（殘差遮罩理由 `off`）。
- **窗口排程**：`coverage ＝ 30 s 內已模擬 link 秒 / 經過 link 秒`。`rt < 1.15` 時只模擬每個 2 s 窗口的前 `rt/1.15`，其餘丟棄（遮罩理由 `behind`），下一窗口重新錨定。

### 8.3 殘差（在編碼器空間，於真機讀取時刻）

對每個 STATUS 事件、每條「stamp 有變動且 qok 該位為真」的腿：

1. `τ = stamp_i − θ`（`host/tapes/runlog.py:66-69` 的定義；θ 由 parent 在 feed 時給）。
2. `q_shadow_enc(τ) = crank_truth_i(τ) − zero_i`：`crank_truth` 是 `runner.on_tick` 鉤子記的 800 Hz 曲柄真值環形緩衝（無讀取相位雜訊），線性內插。
3. 殘差 `= q_real_i − q_shadow_enc(τ)`（真機 − 影子，rad）。
4. 平板姿態殘差：`Host(rig).fk(q_real + cal)` 對 `fk(crank_truth(τ))`，取 mm／°。
5. 延遲：`tapestat.stat(τ, shadow_deg, real_deg, min_peak=10)`（曲柄 deg／deg·s⁻¹）；`delay_ms` 為正＝真機落後影子；太慢回 `null`。

遮罩理由（計數入 `res.masked`）：`off`、`nan`、`lost`、`settle`（錨定後 0.1 s）、`behind`、`paused`。

視窗：滑動 0.25 s 給 `res.now`（每腿 rms）；最後一個 2.0 s 完成窗口給 `q／rms／max／bias／pose／delay_ms／n`。

### 8.4 狀態機（threshold 取自 floor 資產）

| 狀態 | 規則 |
|---|---|
| `warming` | 子行程建構／開機中，或錨定後不到 0.1 s |
| `off` | 真機不是 `on`（why：「machine off: nothing to compare」） |
| `lost` | 超過 0.05 s（`LINK_TIMEOUT`，`linkcore.py:21`）沒有 STATUS；或 0.5 s 內子行程沒回答；或影子落後 > 1.5 s；或子行程死亡 |
| `drift` | `max(res.now) > thr` 持續 ≥ 0.25 s（why 寫出腿與數值）；或真機與影子狀態不同 ≥ 0.1 s（why：「real fault, shadow on」）；或 Python 韌體拒絕了真韌體接受的動作 |
| `tracking` | 其餘 |
| `paused` | P2.6 設定（tick 遲到閘） |
| `uncal` | **（本章新增，D-7）** floor 資產缺或過期：照常顯示數字，不判 `drift` |

### 8.5 Schema（全部是 additive、consumer 自有 key；hwc/1 必填 key 不動）

**`hello.shadow`**（sim：`null`；真機／emu 但影子關閉：`null`）

```json
{"engine": "python-fw", "plant": "mujoco", "rig": "platform", "mode": "window", "anchorS": 2.0,
 "threshold": {"rms_rad": 0.0, "source": "web/assets/shadow_floor.json", "stale": false},
 "unmodelled": ["ball", "hand", "cables", "C-firmware vs Python mirror (tests/g474c)"]}
```

**`frame.shadow`**（頂層，不在 `sim` 或 `host` 之下；關閉時 `null`；sim frame 同 key 恆 `null`）

```json
{"state": "off|warming|tracking|drift|lost|paused|uncal", "why": "str|null",
 "t": 0.0, "lag_s": 0.0,
 "q": [36], "hidden": {"pose": [6]}, "pose": [6],
 "res": {"now": [6], "q": [6], "rms": 0.0, "max": 0.0, "bias": 0.0, "pose": [6],
         "delay_ms": null, "window_s": 2.0, "n": 0,
         "masked": {"off": 0, "nan": 0, "lost": 0, "settle": 0, "behind": 0, "paused": 0}},
 "anchor": {"t": 0.0, "age_s": 0.0, "mode": "window|free", "moving": false},
 "cost": {"rt": 0.0, "coverage": 0.0, "tick_p99_ms": 0.0, "tap_dropped": 0}}
```

欄位註：`q` 是影子 plant 的 36 個關節值（`frame.q` 順序，來源同 `report.py:242`），ghost 畫它；`hidden.pose` 是影子平板真實姿態（`plant.pose()`，同 `report.py:238`），ghost 放在那裡；`pose` 是影子編碼器等效讀值的 FK，可與 `host.pose` 比；`res.now` 單位 rad；`res.pose` 為 mm／°；`lag_s` ＝影子落後真機多久。

**指令**：`{"type":"shadow","action":"on|off"}`——觀察類、免租約，只限 emu／real；sim 回「the sim has no shadow」。

**子行程呼叫**：`Shadow.feed(call, records: list[tuple[float,int,bytes]], info: dict) -> dict`，`info = {"theta": float, "cal": [6]|None, "recent": {"p99_ms","max_ms","overruns"}, "paused": bool, "gap": bool}`。

**floor 資產** `web/assets/shadow_floor.json`（比照 `delivery.json`：`web/assets/delivery.json`；staleness 由簽章決定，`host/delivery.py:31,166-171` 先例）：

```
{"schema":"sp2.shadowfloor/1","platform","git","signature","measured_at","exercise","windows",
 "floor_rms_rad","floor_p95_rad","per_leg_p95_rad":[6],"threshold_rms_rad":(=3×p95),
 "crude_rms_rad","separable":bool}
```

`signature` ＝ sha256(`Plant.signature`、`FW_F5_RPM`、`host/shadow/{machine,engine,anchor,metrics}.py` 的原始碼、`firmware/g474/core` 的 hash)。任何一項變就視為過期（本章定義；設計稿只說「sources 變就過期」）。

**離線輸出**：`<raw-base>.shadow.json`＝`{"schema":"sp2.shadowreplay/1","windows":[…],"trace":{…}}`；`--run` 另寫 `extra.shadow = {"t","q36","pose","res_now"}` 進 hwc.run/1 文件（`extra` 為自由欄位；時間與文件的 `t` 對齊）。

---

## 9. 執行步驟（每步一個 commit，立刻 push）

> 每步的合併閘：`npm run lint`、`npm run test:changed`（`tools/run.sh` 送 felix）、`uv run python tools/closure-guard.py`（須回 0 檔）。新 pytest 檔只 import 被測模組，才會在距離 1 被 `test:changed` 選到。單檔 node 測試：`sh tools/node-test.sh tests/<檔>.test.mjs`。重測試：`sh tools/run.sh -m <GB> <n> uv run pytest <檔> -q`（GB 用 `/usr/bin/time -l` 量到的 RSS，見 CLAUDE.md 坑「lane -m」）。

### 依賴順序

```
P2.1 ─────────────────────────┐
P2.2 ──┐                        ├─► P2.5（也需 P1.6、hw-console token）
P2.3 ──┼─► P2.4b ─► P2.4c ──┬──┤
P2.4a ─┘                     ├─► P2.6
                             ├─► P2.7
                             └─► P2.9（需 P1.10、平台構型或 P2.8）
P2.8（受 U-P2-1 決定，大綱）
```

---

### P2.1 逐腿曲柄 lag、ghost 選項、單一版面來源（只動 web，不動 host）

**為什麼**：姿態層級的「指令 vs 量測」已畫好（目標 ghost 在 `main.js:263`；Tracking 面板 `drives.js:73-95`）；缺的只有逐腿曲柄 lag（`host.qTarget − host.q`，`hostframe.py:75`）。同時讓 `makeGhost` 能開出第二個實例。

**檔案**

| 動作 | 檔 | 內容 |
|---|---|---|
| 改 | `web/control/ghost.js`（100 行） | `makeGhost(app, { token = '--stage-ghost', opacity = OPACITY, name = 'ghost', order = 2 } = {})`：每個實例各自的 material（`:48-49`）、`root.name = name`、`legs.name = name + '-legs'`（`:51-52`）、`m.renderOrder = order`（`:59`）、主題監聽用自己的 token（`:66`）。預設值＝今日行為，一位元不變。 |
| 新增 | `web/control/panels/legbars.js`（≤ 90 行） | `legLag(host) -> {deg: number[6], rms: number} \| null`：`(qTarget[i] − q[i])·180/π`；任一側為 `null` 回 `null`。`legBars(container) -> {update(deg[6], scaleDeg)}`：六根條（P2.5 重用）。 |
| 改 | `web/control/panels/drives.js` `trackingPanel`（`:73-95`） | 僅 size m 增加一列六根條，標籤「crank lag ° (incl. drive delay)」；size s 不變。`update` 增一個可選參數 `legs`。 |
| 改 | `web/control/main.js` | 一行：`tracking.update(toGoal, lag, toDeg, lagDeg, legLag(host))`（`:279`）。`main.js` 現為 300 行；此行必須同時刪掉一行或先有 P1.6 的瘦身，否則 `test_files_are_at_most_300_lines` 失敗。 |
| 改 | `web/control/plan.js`、`web/control/win/phone.js` | 刪 `phone.js:19-20` 的 `GROUPS`；`plan.js` 新增 `export const phoneGroups = (plan) => ({ Control: plan.left, Monitor: [...plan.bottom, ...plan.right] })`；`phone.js` 匯入。副作用：手機 Monitor 順序變成 now、time、drives、tracking、ball、camera（今日是 tracking 在 drives 之前，`phone.js:20`）。Control 清單與 `plan.left` 逐項相同（已核對 `plan.js:4` 與 `phone.js:19`）。 |

**測試（node，皆由 `test:changed` 執行）**

- `tests/control_ghost.test.mjs` 新增 `test('a second ghost has its own material, name and opacity; the defaults are unchanged')`：以 `{token:'--stage-simghost', opacity:0.22, name:'simghost', order:3}` 建第二個，斷言 `scene.getObjectByName('simghost')` 存在、兩個 material 不同物件、預設那個仍可由 `'ghost'` 取得且 opacity 0.28。
- 新 `tests/control_legbars.test.mjs`：弧度轉度、null 讀值不給條、sim 形與 real 形的 frame 結果相同。
- `tests/control_phone.test.mjs` 新增 `test('every desk window id is in exactly one phone group, and the groups cover the desk')`。

**驗收**：emu 與 sim 上條形每個 frame 都顯示，與 `qTarget − q` 差 ≤ 0.01°（人工瀏覽器檢查，截圖 `docs/process/NN-leg-lag.jpg`＋README 一行）；`control_ghost` 在預設參數下仍綠。

**commit 邊界**：`control: per-leg crank lag, ghost options, one phone/desk layout source`。**回退**：`git revert`（純 web）。

---

### P2.2 Wire tap，並刪除 `sent_log` 重複

**為什麼**：影子要吃「實際跨過線的位元組」。同時刪掉與 `Recorder` 重複的 `sent_log`（設計稿 F2；`Recorder` 已存同一份，`host/tapes/runlog.py:134-136`）。

**檔案**

| 動作 | 檔 | 內容 |
|---|---|---|
| 新增 | `host/shadow/__init__.py` | 只放 docstring：模組地圖。 |
| 新增 | `host/shadow/wiretap.py`（≤ 80 行，stdlib only） | `class WireTap`：`CAP=16384`（約 10 s；1600 筆/s）；`down(data)`、`up(data)`、`add(direction, data)`、`drain(max_n=None) -> list[(t, dir, bytes)]`、`dropped`、`taken`。`deque` 加大小檢查：滿了就計數並返回；**永不 raise**。時間戳用 link 時鐘。 |
| 改 | `host/link/linkcore.py` | `__init__` 加 `self.tap = None`（`:48` 旁）。`_write`：在 `self.log.raw.down(data)`（`:110-111`）之後 `if (tp := self.tap) is not None: tp.down(data)`；`_pump`：在 `self.log.raw.up(data)`（`:153-154`）之後同樣處理。兩處都在 `wlock`／`cond` 之外、與 raw log 同位置。約 4 行。 |
| 改 | `host/served/realrun.py` | 刪 `sent_log`（`:41`）與 `:100-101`；新增 `recent(n=800) -> {"p99_ms","max_ms","overruns"}`（對 `late` 環取最後 n 個，與 `jitter()` 同一環，`:125-132`）。 |
| 改 | `host/served/realrecord.py` | 刪 `Recording.sent`（`:55`）、`runner.sent_log` 的設定與重設（`:67,77`）、`document(..., sent=)` 參數與 `sent_mismatch` 分支（`:84-111`）、`make(..., sent)`（`:123-135`）、`save_soon` 傳 `rec.sent`（`:154`）。`extra.sent = round(run.sent[idx], 6)`（同樣的數字：F2）。`attach` 取 `machine.stats` 快照；`detach` 寫 `meta.wire = {"sent": Δ, "dropped": Δ, "dropped_qok": Δ, "bad_q": Δ}`（實際到達線路的紀錄）。 |
| 改 | `host/safety/certify.py:123-125` | `save_run(self, call, run, trim, name, label, meta, out)`（去掉 `sent`；certify.py 不在 closure；注意它已是 **300 行**，只減不增）。 |

**測試**

- 新 `tests/test_shadow_wiretap.py`（純）：`test_full_tap_drops_and_counts_never_raises`、`test_drain_order_and_stamps`。
- 新 `tests/test_link_tap.py`（用 `tests/linkkit.py` 的 `StubPipe`／`tests/test_link_safety.py` 的 fake G474 範式）：`test_tap_sees_exactly_the_raw_logs_bytes`（兩方向、順序、位元組相同，|Δt| < 1 ms）、`test_no_tap_is_free`（tap 為 None 時只多一次屬性載入）。
- `tests/test_real_scripts.py:116-119`（`extra.sent` 長度＝`t`）不變，另加 `m["wire"]["dropped"] >= 0 and "sent_mismatch" not in m`。

**驗收**：emu 錄製測試綠；felix emu 上 tap 掛上 vs 不掛的 tick p99 差 ≤ +2 %（ABAB 各 120 s，`host.client watch` 讀 `frame.host.tick`）。

**commit**：`link: read-only wire tap; drop RealRunner.sent_log (Recorder has it)`。**回退**：`git revert`。tap 要到 P2.4c 才會被接上，所以單做這步執行期不變。

---

### P2.3 影子機器工廠與速度守衛（縮小範圍：見 §6 D-10）

**檔案**

| 動作 | 檔 | 內容 |
|---|---|---|
| 新增 | `host/shadow/machine.py`（≤ 80 行；只被子行程 import） | `SHADOW_F5_RPM = F5_RPM_MAX  # = firmware/g474/core/fw_cfg.h:116 FW_F5_RPM`。`build(rng, *, cal) -> (Plant, SimMachine)`：`clocks, tim = machine_clocks(rng)`（`machine.py:189`）→ `Plant(None, clocks=clocks, abs0=rng.uniform(0, 2π, 6))`（powered：booted、on、pose 0）→ `machine, _ = wired(p, tim, rng, speed=SHADOW_F5_RPM)`（`machine.py:196-203`；其 `Link` 不使用）→ `cal` 給定時 `machine.set_zero(cal)`（`machine.py:114-124`）。 |

**刻意不做**：不新增 `host/assemble.py`、不動 Live。`wired` 已是唯一接線函式；包一層只多一層而沒少任何一份複製。`test_live_parity` 不受影響。

**測試**：新 `tests/test_shadow_speed.py`（lane n=1，建一個 Plant）：
- `test_shadow_speed_is_the_c_firmwares`：用 regex 從 `firmware/g474/core/fw_cfg.h` 解 `FW_F5_RPM`，斷言 `== SHADOW_F5_RPM`，且建出的 `SimMachine.fw` 速度等於它。
- `test_zero_frame_matches_host`：`set_zero(z)` 後編碼器 `q = crank − z`，對手算值。

**驗收**：兩測試綠、closure-guard 0 檔。**commit**：`shadow: machine factory pinned to the C firmware's F5 speed`。**回退**：`git revert`。

---

### P2.4a 純核心：events、metrics、tapestat（無模擬器）

**檔案**

| 動作 | 檔 | 內容 |
|---|---|---|
| 新增 | `host/shadow/events.py`（≤ 150 行；numpy＋`host.link.wire`） | `@dataclass(frozen=True)`：`Target(t_rx, tag, q)`、`Power(t, seq, action, leg)`、`Reply(t, seq, ok, text)`、`Origin(t, seq, turns)`、`Config(t, seq, crc)`、`Status(t_rx, seq, now, stamp[6], q[6], qok, state, drives, fault, off)`。`class Events: feed(records) -> list[Event]`，每方向一個 `wire.Decoder`（照 `linklog.replay` 的做法，`linklog.py:140-144`）；HEALTH 忽略。即時（子行程）與離線共用。 |
| 新增 | `host/tapes/tapestat.py` | `stat(t, cmd, read, *, min_peak=MIN_PEAK) -> dict`：從 `host/legs/runstat.py:12-35` **逐位元搬**（預設值不變）。 |
| 改 | `host/legs/runstat.py` | 變成 `from host.tapes.tapestat import MIN_PEAK, MAX_DELAY, stat  # shim until P4.5`。P4.3 擴充 tapestat，它是 run 統計的唯一家。 |
| 新增 | `host/shadow/metrics.py`（≤ 250 行；純 numpy） | `class Samples.add(status, theta, shadow_crank_at, cal, mask_reason)`：每條 stamp 有動的腿一個樣本，`τ = stamp − θ`；`class Window(t0, t1)`：每腿 rms／max／bias（rad）、`tapestat.stat(τ, shadow_deg, real_deg, min_peak=10)`、姿態 rms（`Host.fk`）；`Sliding(0.25)` 給 `now`；`class StateMachine(threshold)` 實作 §8.4。 |

**測試**

- 新 `tests/test_shadow_events.py`（純）：解 `tests/fixtures/wire_frames.json` 成型別事件；被切成兩個 chunk 的 frame 只解一次。
- 新 `tests/test_shadow_metrics.py`（純、合成資料）：τ 重建、遮罩依理由計數、stat 委派與 `tapestat.stat` 完全相同、每一個狀態轉換（含 `uncal`）。
- 新 `tests/test_tapestat.py`：`runstat.stat is tapestat.stat`；用 `tests/fixtures/legs_realrun.jsonl.gz` 時，引擎的 stat 與檔內存的 stat 行逐位元相同。

**驗收**：純測試綠；`host.legs.gap` 對該 fixture 的輸出與改動前 golden（在測試內附上）逐位元相同。**commit**：`shadow: pure events/metrics; tapestat is the one run-statistics home`。**回退**：`git revert`（shim 保住舊 import）。

---

### P2.4b 子行程引擎：servo-pull 錨定，行程內執行（只有 sim，不含 emu）

**檔案**

| 動作 | 檔 | 內容 |
|---|---|---|
| 新增 | `host/shadow/engine.py`（≤ 280 行） | `class Shadow(rig_json, cal, opts)`（Worker 工廠）。`__init__`：`os.nice(10)`；`machine.build(np.random.default_rng(opts.seed), cal=cal)`；`TapeHost`；`Runner(TapeHost, machine, None, link=None)`（`runner.py:26`）；`runner.on_tick.append(record_truth)`（800 Hz 曲柄真值環）。`feed(call, records, info)`：解碼 → 事件屏障 → 推進到 `min(latest_t − 0.02, barrier)`（每次 call 牆鐘預算 35 ms）→ metrics → 回傳區塊。 |
| 內含 | `TapeHost`（engine.py 內） | `rate = RATE`（`host/rate.py`）；`tick(t_p, status)` 見 §8.2；pull 期間回 pull 軌跡。 |
| 事件規則 | Power／frame | `Power` 在其 `Reply.ok` 已知後才於命令時間套用；屏障最多等 `REPLY_TIMEOUT`（0.5 s，`linkcore.py:22`）；被拒的命令略過；沒回覆就以真機 STATUS 的 state 變化為準。`SimMachine.power` 丟 `ValueError`→`drift`（「python fw refused」）。`info.cal` 變（rezero／ORIGIN，`rezero.py:97`）→ `machine.set_zero(cal)`（不移動任何東西），遮罩到下一次錨定。`reboot` 略過並記錄。 |
| 新增 | `host/shadow/anchor.py`（≤ 150 行） | `class Anchors(mode='window', every=2.0)`；`pull(q_from, q_to)`：min-jerk 0.15 s＋保持 0.05 s；條件與延後規則見 §8.2。 |
| 內含 | 窗口排程 | §8.2。 |

**測試**：新 `tests/test_shadow_engine.py`（lane n=2；行程內驅動 Shadow，用第二個「不含 Live」的 `SimMachine` 跑出的 `wire.Target`／`StatusMsg` 編碼成 records，**不需要 emulator**）：
- `test_pull_converges`：pull 後 0.2 s plant 時間內編碼器誤差 ≤ 0.05°。
- `test_identical_machine_residual_near_zero`：「真機」用相同 seed 與設定 → rms < 1e-4 rad（引擎自我檢查）。
- `test_reply_barrier`：被拒的 enable 不被套用。
- `test_zero_change_moves_nothing`。
- `test_sign_of_zero`（Q8）：cal 取反後殘差 > 10×。

**驗收**：felix 上經 `tools/run.sh` 綠；子行程 RSS 以 `/usr/bin/time -l` 量測並記錄（供 `lane.sh -m`）。**commit**：`shadow: child-process engine with servo-pull anchors (in-process tested)`。**回退**：`git revert`（hub 還沒用到它）。

---

### P2.4c parent feed、frame、動詞；emu 驗收與 floor（依賴 P1.2、P1.5、P1.7）

**檔案**

| 動作 | 檔 | 內容 |
|---|---|---|
| 新增 | `host/shadow/feed.py`（≤ 200 行；**不得 import mujoco／coal**） | `class ShadowFeed(live)`：`start()`、`close()`、`set(on)`、`block() -> dict\|None`、`hello()`。`shadow-feed` 執行緒 20 Hz：`WireTap.drain` → 讀 `live.session.host.sync.theta` 與 `host.cal`（不取 `runner.lock`：theta 是 float、`cal` 是整個替換，不會原地改）→ `runner.recent()` → `Worker("host.shadow.engine:Shadow", rig, cal, opts, qos=SHADOW_QOS).call("feed", …)`。同時只有一個 call 在飛；積壓上限 4 s，超過丟最舊並設 `gap`（子行程進 `lost` 並重新錨定）。快取區塊超過 0.5 s 沒更新，`block()` 回 `lost`（why「no answer from the shadow」）。`enabled(spec, rig)`：`SP2_SHADOW ∈ {"1","0"}`，預設 `"0"`；sim kind 與 crank-level（P2.8 前）永不啟用。`SHADOW_QOS = 0x11`（utility），`0x09`（background，只用 E 核）由 Q7 量測決定。 |
| 新增 | `host/shadow/attach.py`（≤ 60 行） | `attach(live)`：啟用時建 `ShadowFeed`、把 `WireTap` 設到 `live.session.machine.tap`、`live.shadow = feed`、`feed.start()`；`detach(live)`：先摘 tap 再關 Worker。D-3 的備案載體。 |
| 改 | `host/served/reallive.py`（288 行） | `__init__` 加 `self.shadow = None`；`build()`（`:272-288`）成功後 `attach(live)`；`_shutdown()`（`:189-195`）在 `session.close` 之前 `detach(live)`。≤ 4 行（上限 300；若 P1.x 已吃掉餘裕就改走 P1.7 的 `realrig.py` 通用 `companions` 鉤子）。 |
| 改 | `host/served/realframe.py` | `frame()`（`:72-76`）加 `"shadow": live.shadow.block() if live.shadow else None`；`hello()`（`:41-46`）加 `shadow=feed.hello()`（無則 `None`）。 |
| 改 | `host/report.py` | sim 的 hello（`_hello` 的 `sim` 鍵，`:197-207`）與 sim frame（`:242` 的 return）都加 `"shadow": None`，同一套詞彙。 |
| 改 | `host/verbtable.py`（P1.2；不碰 `host/policy.py`） | 加 12 §3.1 的 `shadow.on`、`shadow.off` 兩列（free、kinds emu／real）；`shadow` 加進 `with_action`，所以不需要 D-1 的 `("shadow", None)` 繞法。 |
| 改 | `host/served/realcmd.py` | `run()`（`:64-86`）加 `elif kind == "shadow": live.shadow_cmd(msg["action"] == "on")`（action 只接受 `on`／`off`，否則 `ValueError`）；`live` 無影子（未啟用）時回拒「shadow disabled: SP2_SHADOW=0」。關閉＝摘 tap＋關 Worker gate，不再有成本。sim 端由 `host/commands.py:78` 的未知類型分支回拒（訊息改為 "the sim has no shadow"，另加測試）。 |
| 改 | （無檔案改動） | `shadow on`／`shadow off` 由 `host/client/cli.py` 從目錄產生；狀態用 `host.client frame` 讀 `frame.shadow`（不另立 `status` 子命令）。 |
| 新增 | `host/shadow/floor.py` | `measure(exercise, seconds) -> dict`：起一個 booted emu hub，跑 `excite` scale 0.25／0.5／1.0、10 s 保持、Enable／Stop／Release 循環，蒐集 ≥ 60 個窗口，寫 `web/assets/shadow_floor.json`。`package.json` 加 `"shadowfloor": "sh tools/run.sh 4 uv run python -m host.shadow.floor"`。 |
| 改 | `tests/test_real_no_sim_imports.py:10` | `MODULES` 加 `host.shadow.feed`、`host.shadow.wiretap`、`host.shadow.events`、`host.shadow.metrics`。 |

**測試**：新 `tests/test_shadow_emu.py`（lane n=3；用 `tests/realws.emu_server(booted=True)`、`SP2_SHADOW=1`；floor 測試標 `timing`）：
- `test_null_residual_within_floor`：窗口 p95 ≤ 資產門檻；**資產缺少＝失敗，不 skip**。
- `test_crude_plant_exceeds_threshold`：emu `--plant crude` 下 ≥ 90 % 運動窗口超過門檻。
- `test_fault_drift_or_lost[trip|frozen_f5|mute]`：用 `session.emulator.command("fault 2 …")`；trip、frozen_f5→`drift`，mute→`drift` 或 `lost`，皆 ≤ 1.0 link-s。
- `test_rezero_no_false_drift`、`test_shadow_off_detaches_tap`。
- `tests/test_real_live.py` 的 key 對照：`shadow` 同時在兩邊的 frame 與 hello，差集不變；`wire.check(hello, frame, robot) == []` 仍成立（這一條就是驗 hwc 接受新頂層 key，Q3）。
- 另加 `test_shadow_verb_refused_on_sim`、`test_shadow_verb_is_lease_free_on_real`。

**驗收（量化）**

1. floor 已量測並寫入；門檻＝floor 的 p95 × 3。
2. `separable`：crude 殘差 ≥ 2× 門檻。否則把 C／Python 鏡像差異項回報使用者，**不去調參數蓋掉**。
3. 故障到晶片 ≤ 1.0 link-s。
4. 影子開啟 vs 關閉，felix emu scale 1.0：`frame.host.tick.p99_ms` 上升 ≤ 10 %（ABAB 4×120 s）。
5. `coverage ≥ 0.8`（scale 1）；或離線 `--bench` rt ≥ 1.25（P2.7）。
6. 子行程 RSS 已記錄。

**commit**：`shadow: live feed, frame.shadow, shadow verb, floor measurement`（若 diff 過大拆成「feed＋frame」與「verb＋floor」兩個）。**回退**：重啟時 `SP2_SHADOW=0`，或執行期 `shadow off`；否則 `git revert`。

---

### P2.5 畫出影子、晶片、Compare 視窗（U11 草圖先行）

**動工前**：三張 mockup JPG 存 `docs/process/NN-shadow-{A,B,C}.jpg` 並在 `docs/process/README.md` 加行（鐵律 5）；使用者從 A／B／C 擇一（§11；推薦 A）。

**檔案**

| 動作 | 檔 | 內容 |
|---|---|---|
| 先 commit＋push（hw-console） | `hwc/web/look/tokens.css` | 三個主題區塊各加 `--stage-simghost`（亮 `#f0a35e`、暗 `#e39b5c`；與 `--stage-ghost` 同位置：`tokens.css:126,173,216`）。然後本倉 `uv lock --upgrade-package hwc`（pin 現為 `950c360b…`，`pyproject.toml:100`）。若 `tests/css_tokens.test.mjs` 列出 token 清單就一併更新。 |
| 新增 | `web/control/compare/shadow.js`（≤ 150 行） | `makeShadow(app, desk)`：只在 `hello.shadow` 非 null 時才建第二個 ghost（sim 頁面零成本）：`makeGhost(app, {token:'--stage-simghost', opacity:0.22, name:'simghost', order:3})`。`frame(f)`：`ghost.place(f.shadow.hidden.pose, byLeg(f.shadow.q, 6))`；`lag_s > 0.1` 變淡、`lost` 隱藏。 |
| 新增 | `web/control/compare/window.js`（≤ 200 行） | 桌面視窗 `compare`（儀表面板，sizes s／m）。s：狀態晶片、rms（°）、延遲（ms）。m：逐腿 `res.now` 條形（重用 `legbars.js`）、窗口 rms／max／bias、姿態 rms（mm／°）、錨定年齡、coverage／lag、開關（送 `shadow` 指令）、unmodelled 清單；10 s 圖用既有 `chart/timechart.js`。無影子時視窗隱藏（同 `script.win.show` 的做法）。取樣用 `...compare.sample(f)` 併入 `feed.push`（先例：`...disturbs.sample(f)`，`main.js:271`），key：`shadowRms`、`cmdLagRms`。 |
| 晶片 | 在 P1.6 `machinepill` 旁 | 同視窗的狀態色；`uncal` 顯示 `UNCAL`。 |
| 改 | `web/control/plan.js` | `compare` 進 `PLAN.right`、`sizes`、`shrink`、`strip`；手機群組由 P2.1 的 `phoneGroups` 自動帶入。 |
| 改 | `web/control/main.js` | ≤ 3 行：建構、`hello`、`frame`（先決條件見 §3）。 |

**測試（node）**：新 `tests/control_shadow.test.mjs`：null 影子不建任何東西；`place` 以 `(hidden.pose, byLeg(q))` 呼叫；過期隱藏；各狀態的文字與 class。`tests/control_phone.test.mjs`、`tests/control_layout.test.mjs` 納入 `compare`。

**驗收**：emu 注入故障後晶片 ≤ 1 s 轉 `drift`，條形指名正確的腿（截圖入 `docs/process`）；第二個 ghost 僅在有影子的頁面多一次 merge/simplify＋37 個 draw call；felix 上服務的頁面 frame time 比基線至多 +2 ms（Performance 面板，記錄）。

**commit**：hw-console 一個（token）；本倉兩個（`compare window + chip`、`second ghost`）。**回退**：本倉 `git revert`；hw-console 的 token 是 additive，保留。

---

### P2.6 Tick 遲到閘

**檔案**：改 `host/shadow/feed.py`。

**行為**（X78：G474 報 `off` 時不設閘，`Lateness.disarm`）：attach 時、spawn 子行程**之前**取 `baseline = runner.recent(8000)`。`recent().p99_ms > max(1.5 × baseline, baseline + 0.1)` 連續 2 s、或任何新 overrun → 暫停：摘 tap、清 Worker gate（子行程在下次 call 前停住，零 CPU；`worker.py` 的 gate 以輪詢 `Flag.wait` 實作，`:83-88`）、狀態 `paused`＋why。低於 1.2× 基線連續 10 s 才恢復並重新錨定。**不用 SIGSTOP**（子行程可能持鎖時被停）。

**測試**：`tests/test_realrun_recent.py`（純、合成 `late` 環）；`tests/test_shadow_emu.py::test_pauses_on_tick_lateness`：monkeypatch `runner.recent` 回報 p99 5 ms，2.5 s 內 `paused`，之後恢復並重新錨定。

**驗收**：P2.4c 驗收期間從未觸發（正常操作不會撞閘）；注入過載後 2 s 內暫停。**commit**：`shadow: pause on tick lateness`。**回退**：`git revert`。

---

### P2.7 離線重播，gap 變成視圖

**檔案**

| 動作 | 檔 | 內容 |
|---|---|---|
| 新增 | `host/shadow/replay.py`（≤ 200 行） | `uv run python -m host.shadow.replay <raw-log-base> [--run hwc.json] [--bench] [--mode window\|free]`：行程內跑同一個 `Shadow`；θ 由 STATUS 的 `off` 與到達時間以 `ClockSync` 規則重建（`clocksync.py:26-41`；離線用到達時間而非 tick 時間，差 ≤ 一個 tick 週期）；`cal` 由事件日誌的 `config`／origin 事件取得；輸出 `<base>.shadow.json`（`--run` 另寫 `extra.shadow`）；`--bench` 印 rt。**必須**經 `tools/run.sh` 跑（重）。 |
| 改 | `host/legs/gap.py`（92 行） | 統計來源走 `tapestat.stat`（經 `record.stat_of`，`record.py:136-139`）；表格程式（`_vals`、`table`、`append_ledger`）不動；另外接受 `*.shadow.json` 的窗口當列（machine 欄 "shadow"）。它是唯一的統計視圖。 |

**測試**：新 `tests/test_shadow_replay.py`（emu，n=3）：錄 20 s（`--log`），離線窗口指標與即時值差 ≤ 10 % rms（即時可能漏窗）；`test_gap_table_byte_identical`（用 P2.4a 的 golden）。

**驗收**：gap 輸出逐位元相同；平台構型的 felix raw log 可重播；腿台架 log 需 P2.8。**commit**：`shadow: offline replay of raw logs; gap reads the shared stat`。**回退**：`git revert`。

---

### P2.8（受 U-P2-1 決定；只有大綱，使用者決定前不 commit）腿台架的影子 plant

新增 `host/shadow/legsplant.py`（不在 closure）：實作 Plant 介面的物件：`DriveBank`＋`plant/servo.load` 的 `servo_p`；每條腿的曲柄慣量取自 MJCF 曲柄 body ＋ **實測**的懸掛質量；有重力；`batches = False`（Python 逐步，離線速度優先）。需要使用者描述並秤出每條曲柄上掛的東西。解鎖：重播 felix 上 102 個 `link-*.jsonl`，以及今日硬體上的即時影子。

### P2.9 第一次實機 session（硬體；使用者在場）

前提：P1.10 完成；P2.4c–P2.6 在 emu 驗收；平台構型（或 P2.8）；驅動器關閉。步驟見最後一節「需要使用者在場的實機步驟」。

- **驗收**：60 s 的 `excite` scale 0.25 期間 `frame.shadow.state == "tracking"` 的窗口 ≥ 90 %；`res.rms` ≤ floor 的 `threshold_rms_rad`（05 §8.5）；tick p99 增加 ≤ 10 %（P2.6 的閘）；每個窗口記下兩個 hub 的 sha（13 §A7）。
- **回退**：(1) 頁面或 client 送 `shadow off`（12 §3.1，免租約）；(2) 若仍有 tick 遲到：`~/sp2-state/env/real.env` 設 `SP2_SHADOW=0`，在驅動器關閉時 `launchctl kickstart -k gui/$(id -u)/com.stewart2.real`；(3) 程式層 `git revert` ＋ `deploy-felix.sh real <prev>`。影子不寫校準、不驅動，所以沒有資料層回退。
- **校準後的 plant**：P2.10（13 §A8）在 P3.9 之後讓影子可選 `calibrated` plant，floor 依 plant 版本分別記錄。

---

## 10. 對 closure、hwc 凍結與其他硬約束的對照

| 約束 | 禁止什麼 | 本章作法 |
|---|---|---|
| closure（實測 159 檔，含 `machine.py`、`runner.py`、`host.py`、`hostfk.py`、`firmware.py`、`fwplay.py`、`usb.py`、`clocksync.py`、`plant/plant.py`、`balance/kin.py`、`dynamics.py`、`plant/servo.py`、`host/rate.py`；**不含** `linkcore.py`、`realrun.py`、`realframe.py`、`reallive.py`、`report.py`、`hostframe.py`、`worker.py`、`wire.py`、`calib.py`、`linkio.py`、`host/tapes/runlog.py`、`host/legs/runstat.py`、`realrecord.py`、`certify.py`、`linklog.py`、`realmachine.py`、`host/emu/*`） | 動 closure 內任一檔 | 影子只 import／呼叫公開 API：`wired(speed=…)`、`set_zero`、`send`、`power`、`Runner.on_tick`；錨定用 servo pull；Live 的 2500 留到 stamp day（§13） |
| hwc/1 凍結 | 改必填 key 或型別 | 新頂層 `shadow`（hello、frame）、`extra.shadow`、新 CSS token——token 先在 hw-console commit＋push 再升 pin |
| 鐵律 6（頁面不跑 IK） | 頁面解影子的關節 | 子行程送 `q`（36 數字）與 `hidden.pose`，頁面只放網格 |
| 300 行上限 | — | `host/shadow/` 拆 7 個小模組；`reallive.py` 只加 ≤ 4 行；`main.js` ≤ 3 行（依賴 P1.6） |
| oscar 輕量 | 在 oscar 跑影子 | hub 與子行程都在 felix；測試走 `tools/run.sh` |
| real 路徑 no-sim import | — | parent 模組加進 `test_real_no_sim_imports` 的 `MODULES`；模擬器只在子行程 import |

## 11. UI 方案（U11；P2.5 前出草圖）

| 方案 | 內容 | 優點 | 缺點 |
|---|---|---|---|
| **A 疊加模擬 ghost（推薦）** | 真機模型不透明；目標 ghost 維持藍色；影子是半透明琥珀第二台機器；Compare 視窗放數字，晶片在機器 pill 旁 | 差異就在眼睛看的位置；重用 `ghost.js`；只有影子頁面多一個 ghost | 同時三台機器重疊；用 View 切換目標 ghost 緩解 |
| B 真機模型殘差著色 | 不加第二個 ghost：每條真機腿依 `res.now` 著色（colorize 風格） | 最乾淨、不加網格 | 看不到「模型會在哪」，只看到差多少 |
| C 分割視窗（Real \| Sim） | 兩個同步視圖 | 並排最清楚 | felix 與手機的渲染成本加倍；純 sim 無意義；與桌面版面衝突；至多當 U7 方案 B 的 Compare 工作區模式 |

建議 A；B 只在使用者要求時作為後續切換。若 U7 選工作區（方案 B），Compare 視窗升為 Compare 工作區，晶片留在常駐列。

## 12. 與 P0–P5 的接點

- **P0**：影子讀即時的 `host.cal`，不讀校準檔，與 calstore 無衝突；floor 資產不是校準資料。
- **P1**：P1.2 加 `shadow` 動詞（觀察類）；P1.3 加 client 子命令；P1.5 提供 `hello.kind`（pill）與 frame key，P2 在旁加 `shadow`，`test_real_live.py:45,88-91` 的過期斷言由 P1.4／P1.5 修；P1.6：`main.js` 行數預算、晶片放 machinepill 旁；P1.7：`companions` 鉤子（`realrig.py`）；P1.10 是 P2.9 的前提。
- **P3**：不依賴「Applied latency」；以 `off − θ`（`clocksync.py:41`）取代；P3.7 的 skip monitor 可共用 companions 鉤子。
- **P4**：P4.1 路徑（`web/assets`）；P4.2 `SP2_SHADOW` 進 `env/<svc>.env`，且真機 hub 必須帶 `--log ~/sp2-state/logs`（raw log 餵 P2.7）；P4.3 擴充 `host/tapes/tapestat.py`，其 replay kinds 畫 `extra.shadow`；P4.5 刪 `host/legs/runstat.py` shim；P4.6 把 floor、狀態、unmodelled 寫進 `docs/simulation.md`。
- **P5**：真機階梯期間顯示影子狀態，不作為閘。Balance 啟用 level trim 時，影子零點改跟 `host.trim`（D-8）。

## 13. stamp day 備忘（不屬於 P2）

已併入唯一的 stamp-day 清單 13 §C（SD1 `RPM_MAX`、SD2 `FW_SLEW`）。在那之前，floor 測試就是在量這個落差。

**已知未建模差（SD9，2026-11-28）**：真機 silence fault 後 G474 清全部 qok（`fw_q_forget`），之後 6 腿都可 reboot、enable／release 回 `qok_bad`；影子（Python `fwpower`）沒有 qok，不會出現這組拒絕。影子殘差在 fault 後到 reboot 完成之間不計分，frame 標 `shadow.unmodeled: "qok_forget"`。

## 14. 量測計畫（設計稿標「未驗證」者，各有關卡）

| 項 | 內容 | 關卡 |
|---|---|---|
| Q7 影子成本 | rt、coverage、tick p99、RSS | P2.4b／P2.4c 量測 |
| floor 大小與 `separable` | 3× p95 門檻能否分開 crude | P2.4c `floor.py` |
| hwc `wire.check` 是否接受新頂層 key | — | `tests/test_real_live.py:44` 既有斷言 |
| Python `fw.power` 語意（release 後 enable、clear-wait） | — | `tests/test_shadow_engine.py` |
| `L_down = off − θ` 是否等於 playout 延遲 | — | null 測試的 `delay_ms` 在 ±0.5 ms 內 |
| Q8 零點符號 | §5.4 已推導 | `test_sign_of_zero` |
| `test_real_live.py:45,88-91` 是否目前就失敗 | 本次讀碼認定不一致（D-5），未執行 | P1.4／P1.5 |
| 覆蓋率算術 | `coverage = 0.7·rt`、pull 開銷 +10 %（本章推導） | P2.4c 即時量測 |

## 15. 使用者決定（只有這些）

- **U-P2-1**：腿台架上：(a) 平台裝回去後才開真機影子（推薦），或 (b) 做 P2.8（需要你描述並秤出每條曲柄上掛的東西）？
- **U11／U7**：從草圖 A／B／C 擇一（推薦 A）。
- **U-P2-2**：P2.9 後是否在真機 hub 預設開影子（推薦：是，並帶 P2.6 的閘）；或維持 opt-in。

**已替你決定（各一句理由）**：引擎＝SimMachine（使用者看的就是它）；QoS 預設 utility、E 核夠就改 background；影子 plant 無球（成本低）；20 Hz 餵、同時一個 call、35 ms 牆鐘預算（lag ≈ 0.1 s 且 CPU 有硬上限）；floor 放 `web/assets/shadow_floor.json` 並帶簽章（過期就拒絕、不猜）；手機 Monitor 順序跟桌面（刪掉重複清單，代價是一次對調）；`shadow on|off` 免租約（不碰機器，且執行期可關）；第二個 ghost 只在 `hello.shadow` 存在時建（sim 頁面零成本）；新增 `uncal` 狀態（D-7）；`info.cal` 取 `host.cal`（D-8）。

**Deviations（偏離設計稿處）**：D-1 至 D-10（§6）。

## 16. 風險與回退

| 嚴重度 | 風險 | 緩解 | 回退 |
|---|---|---|---|
| 高 | 影子與 800 Hz tick 搶 felix 核心 | 子行程 utility（Q7 後可降 background）＋ nice 10；P2.6 閘；暫停／關閉時摘 tap；驗收 p99 ≤ +10 % | `shadow off`（立即）、`SP2_SHADOW=0`（重啟）、`git revert` |
| 高 | Python 韌體鏡像不是 C 核心：floor 含速度欄位（F1）、`FW_SLEW`、送達樣式差異 | 量測並標示 unmodelled；`separable` 必須成立；P2 不修（超出範圍）；stamp day 補（§13） | 不成立就停在 emu、回報使用者，不上真機 |
| 高 | 今日機器是腿台架（§5.6） | 真機啟用受 U-P2-1／P2.8 閘住；先 emu 與平台構型 | `enabled()` 預設關 |
| 中 | 影子比真時間慢 | 窗口占空比排程；`coverage` 顯示；離線重播永遠完整 | 降低 `anchorS` 或改 `free` 模式 |
| 中 | 真機在動時 pull 錨定造成暫態 | 靜止條件、`moving=true` 標記、0.1 s settle 遮罩 | 改 `free` 模式（只在開始／lost／電源轉換時錨定） |
| 中 | Python 韌體拒絕真韌體接受的動作 | 報為 drift 並附 why | — |
| 中 | `main.js`／`reallive.py`／`client.py` 已貼近 300 行上限 | §3 的前置（P1.0 預拆 `main.js`、P1.7 拆 `reallive.py`、P1.3 拆 `client.py`；`attach.py`） | 先拆再加 |
| 低 | ghost 比真機模型晚 `lag_s` | 殘差本身對時；> 0.1 s 變淡 | — |
| 低 | 子行程記憶體（Plant 網格） | P2.4b 量 RSS，lane 宣告跟著改 | — |

**各步回退一覽**：P2.1、P2.2、P2.3、P2.4a、P2.4b、P2.6、P2.7＝`git revert` 單一 commit（舊 import 由 shim 保住）；P2.4c＝先 `shadow off`／`SP2_SHADOW=0`，再必要時 `git revert`；P2.5＝本倉 `git revert`，hw-console token 保留；P2.8＝未 commit 前無回退成本；P2.9＝`shadow off`，影子不寫 link，所以不需要對機器做任何動作。

## 17. 需要使用者在場的實機步驟

前提：P1.10 已完成、P2.4c–P2.6 已在 emu 驗收、構型是平台（或 P2.8）、**驅動器關閉**。agent 不碰實機；以下標「使用者」的步驟都由你做或在對話中明確同意。

1. **（使用者）** 在 felix 的 `~/sp2-state/env/<svc>.env` 設 `SP2_SHADOW=1`，跑部署腳本（內含驅動器關閉閘，P4.2）。agent 僅在 felix 唯讀確認（`felix launchctl list`、`felix curl`）。
2. agent 執行 `host.client hello`：確認 `shadow` 非 null、`kind` 是 real、`rig` 不是 crank-level。
3. **（使用者）** 在 playground 按 Claim → Enable，執行 `excite` scale 0.25。
4. agent 觀察 `frame.host.tick.p99_ms` 對無影子基線；上升 > 10 % 立刻 `host.client shadow off`（不需重啟 hub，不影響機器）。
5. 記錄 `docs/process/NN-shadow-real.jpg` 截圖與 README 行。
6. **（使用者）** 判讀晶片與條形是否合理；任何疑慮 → `shadow off`，Stop 仍是任何頁面都可按的（`policy.py:35`）。

影子從頭到尾不寫 link：tap 唯讀、子行程沒有 link 的 handle。
