# 08 P5：真機上的模式（Balance 先，再 Catch／Return／Rally）

> **整合勘誤（2026-11-28，優先於本章其餘內容；見 [00-README](00-README.md)）**：readiness 格式（§4.3）從 P1.4 起就用，模組名 `host/safety/modegate.py`，重送動詞 `readiness.get`（00-R3、00-R23）；`ladder.status` 是 ws 動詞（00-R5）；所有列在 12 §3，硬依賴 P1.2（00-R4）；不寫 `host/client/modes.py`，CLI 自動產生（00-R5）；P5.8 的錄製動詞是 `calrun.record{step:"level"…}` 並已補可量測驗收（00-R13、00-R31）。

> 範圍：讓 Balance、Catch、Return、Rally 在真機（`--machine real:<dev>`）與 emu（`--machine emu`）上，經由**同一個擁有者（`RealLive`）、同一張動詞表、同一個就緒函式、同一個梯度（ladder）**啟動；真機上每個模式都是「有上限、有錄製的試驗（trial）」，通過的試驗是開啟下一階的證據。
> 基準：oscar `main` = `3ba6e417`（本章作者以 `git log --oneline -1` 確認）。本階段**代碼唯讀**：本章只描述要做什麼，除這份檔案外沒有改任何檔、沒有跑測試／建置／伺服器、沒有改 git 狀態；felix 只下了唯讀指令（`ls`、`head`、`python3 -c` 讀 JSON、`launchctl list`、`grep`）。
> 證據標記：行號 `path:line` 是本章作者本輪重讀程式所得；標「（沿用設計稿）」的是設計稿或 `02-architecture.md` 的說法，本輪沒有重讀（原因寫在旁邊）；`felix:` 開頭是 felix 唯讀指令的結果。
> 與設計稿、與程式不一致之處集中在 §10「與設計稿的差異」。

---

## 0. 目標、範圍／不做、前置依賴、完成定義

### 0.1 目標

今天真機**一個球模式都跑不起來**。擋住的有七件事（§1 逐一給出處）：

1. 閘門只放行 idle（`host/served/realcmd.py:72-76`）；`return`／`rally`／`ranges`／`sim`／`stream` 一律拒絕（`host/served/realcmd.py:85-86`）。
2. session 沒有建模式的材料：沒有感測器、球、aim、套用過的校準、規劃器（`host/served/reallive.py:48-67`、`host/automodes.py:22-41`）。
3. 真機 tick 從不輪詢感測器（`host/served/realrun.py:84-101`）；sim 在 `_post` 裡輪詢（`host/runner.py:85-90`）。
4. 相機壞掉會殺掉整個主機（`vision/sensor.py:73-76` 丟 `RuntimeError`；`host/served/realrun.py:70-75`、`103-110` 把任何例外變成 `_die`）。
5. **（theme 表沒有的新發現）離 tick 規劃器是同步的**：`OffTick._call` 在呼叫的執行緒上等 worker 回覆（`catching/offtick.py:95`），`reply` 最多等 10 s（`catching/offwire.py:29`、`197-205`）；Return 的接觸擬合也同步等（`host/retlearn.py:97`）。sim 的時鐘在 worker 跑時不動所以無害（`catching/offtick.py:15-18`），800 Hz 真機 tick 在 `runner.lock` 下，每次規劃（1–40 ms，`catching/offtick.py:3-4`）都會卡住整個 tick。需要真正非同步的 `"wall"` 模式。
6. **（新）校準的各段永遠到不了主機**：`Applied.load` 用 `CalFile(path, _kind(path))`，`_kind` 讀 `json["kind"]`（`ident/apply.py:58-60`、`146-148`），沒有 `steps` 的檔案會被 `CalFile` 拒絕（`ident/calfile.py:112-114`）。felix 現行檔是扁平的（`felix:` `~/tmp/sp2/calibration.current.json` 的 key 只有 `version, legmap, sign, turns, zero, current_ma, meta`；`meta` 有 `signed_off: true`、`measured: false`、note 寫 sign NOT measured）。
7. **（新）孿生的幾何與機器不符**：`cad/hardware.json:2` 曲柄 108.6 mm，`web/assets/rig.json` 的 `crank_len` 是 68.8（oscar 與 `felix:` `~/deploy/sp2-live/web/assets/rig.json` 都是 `68.80000000194211`）。在 68.8 的孿生上規劃的模式會用錯 Plant、動作空間與 IK。

P5 之後：sim 與真機共用一個建模式函式（`automodes.build(ctx, …)`）、一份模式登記（`modereg`）、一個就緒函式（`readiness`）、一個梯度（`ladder`）；agent（`host.client`）與 playground 送同一則 `{type:'mode', …}`，看同一份 `readiness`；真機上每個非 idle 模式都是一次有限時、被錄製的 trial，結束於 Hold；`ended: done` 且檢查通過的 trial 才是開啟下一階（S1→S5）的證據。

### 0.2 範圍

| 做 | 內容 |
|---|---|
| 一個建構器 | `host/modectx.py` 的 `ModeContext` + `automodes.build(ctx, mode, plan)`（P5.1） |
| 感測器進 tick | `host/served/realsensor.py`、`host/served/realrun.py` 輪詢，相機故障 → Hold 不 `_die`（P5.2） |
| emu 相機與球 | `host/emu/camwire.py`、`host/emucam.py`、emulator 的 `ball` 指令（P5.3） |
| 就緒／梯度／trial | `host/safety/modegate.py`、`host/safety/ladder.py`、`host/safety/trialmeter.py`、`host/served/realdrive.py`、`host/modeframe.py`（P5.4） |
| 真機 S1／S2 | `host/served/realmodes.py`、`host/aims.py`、`mode`／`return`／`rally`／`readiness.get`／`ladder.status` 動詞（12 §3）、`host.client` 子命令、playground 預飛卡（P5.5） |
| 非同步規劃 | `catching/offtick.py` 的 `"wall"` 模式、`offwire.call_async`、真機啟動規劃行程（P5.6） |
| 真機 S3–S5 | Catch、Return、Rally（P5.7） |
| 校準的 hold 輸出 | bring-up 的 level holds 由 Balance trial 產生（P5.8） |
| 文件 | 改既有文件，不新增文件檔（P5.9） |

| 不做 | 為什麼 |
|---|---|
| 不改 159 檔簽章 closure 內的任何檔 | `tools/closure-guard.py`（`tools/lint.sh` 第三步）會擋；§2.1 列出 P5 只呼叫不改的檔 |
| 不改 hwc schema | hello 的 `modes[]` 項目維持 `{name,label}`（`hw-console/hwc/wire.py:39`、`89-91`、`117-118`）；readiness 走新 key／新訊息，不需動 hw-console |
| 不啟動、不停止、不上電任何實機 | 全部實機步驟列在 §12，由使用者在場 |
| 不處理影子孿生（P2）、camd 傳輸本體（P3.2–P3.3）、tape 格式（P4.3）、部署樣板（P4.2） | P5 只定義對它們的需求（§8） |
| 不新增雲端、不換 RL | 與本工作流無關 |
| 不把 Return 的線上 level 學習持久化 | 屬 P3 的校準寫入權責（§11 風險表） |

### 0.3 前置依賴

| 依賴 | 來源 | P5 用它做什麼 | 若沒做到的處理 |
|---|---|---|---|
| P1.2 動詞表 `host/verbs.py`（目前不存在，由 04 章 P1.2 新增） | 04 章 P1.2 | `mode{secs,scale,record,base}`、`return`、`rally`、`readiness.get`、`ladder.status`、`script{record}` 的列（12 §3） | **無：硬依賴**（00-R4）；不直接改 `host/policy.py` |
| P1.3 租約與 `host/client/` 套件 | 04 章 P1.3 | CLI 子命令（由目錄自動產生，**沒有** `host/client/modes.py`，00-R5） | 硬依賴 |
| P1.4 模式登記單一化 + readiness 文件（本章 §4.3 的格式從 P1.4 起就用，10-C3） | 04 P1.4 | `modereg` 是 hello 的唯一模式清單；`host/safety/modegate.py` 已產出 `hello.readiness` | 硬依賴；P5.4 只填 `stage`、`tier`、`scale`、`tiltCapDeg` 等 P1 留 `null` 的欄位 |
| P1.8 刪 `realconsole` | 04 章 P1.8 | `Session.set_mode` 可以刪（`host/realconsole.py` 是它的呼叫者，`host/served/realsession.py:35`） | 未刪就保留 5 行轉接 |
| P1.10 單一擁有者切換 | 04 章 P1.10 | 任何 H-S 實機門檻之前必須完成 | 硬前置 |
| P0.4 sign-off 紀錄、P0.6 `rig_sha`／`crank_mm` 戳記 | 03 章 P0 | readiness 的 `signoff`、`rig` 列 | 舊扁平檔沒有戳記：readiness 直接比 `rig.json` 與 `cad/hardware.json`（§10 差異 5） |
| P0.1 `calstore` 的 `atomic_write` | 03 章 P0.1 | `ladder.json` 的原子寫入 | 沒有就在 `host/safety/ladder.py` 內先寫 8 行 `os.replace`，P0.1 落地後換成匯入 |
| P3.2 `camd:` 來源、P3.9 `host/applied.py`（目前不存在）、P3.5 `cal`／`calrun` 動詞（含 P3.5c `calrun.record`） | 06 章 P3 | 真機相機、`Applied` 載入、level hold 驅動 | P5.2 以 `video:`／`emu` 起步（`vision/cli.py:27-35` 現有的 spec）；真機一律 `camd:`，`usb:` 在 camd 活著時被 `camera.owner` 拒絕（00-R11），P5.5 以 `load_applied` 的空殼起步 |
| P4.1 `host/paths.py`（目前不存在）、P4.2 部署樣板、P4.3 tape | 07 章 P4 | `ladder.json` 路徑、`--stage-max` 部署旗標、trial 錄製檔 | 沒有就先用 `design/out/`（`host/served/realrecord.py:51` 使用的 `OUT`，自 `.record` 匯入，`host/served/realrecord.py:35`） |

### 0.4 完成定義（可量測）

1. `uv run python -m host.client mode balance --secs 10 --record NAME` 在 emu 上：trial `ended: done`，`ladder.emu.json` 有一筆 S1 證據；同一則訊息 playground 的預飛卡送出的內容逐位元相同（`tests/preflight.test.mjs`）。
2. emu + `--camera emu`：S2 Balance 在 30 s、scale 0.25 內把 (20, 0) mm 的球穩定在目標 `SETTLE_MM = 5.0` mm 內（`evals/scenarios.py:52`）；tick 逾時 < 1 %。
3. 相機通道被殺：≤ 2 tick 內轉 Hold，`runner.failed is None`，machine state 仍是 `on`，trial `ended: camera`。
4. `"wall"` 模式：`_call` 回傳 < 1 ms（stub worker 30 ms 後才回）；emu 的 Catch 5 次落球 ≥ 4 次接住且 3 s 內不掉（基準先在 sim 同樣落球量測，驗收為 emu ≥ sim − 1）。
5. sim 軌跡雜湊不變：`vision.simhash --mode {balance,catch,return,rally}` 四個摘要在 P5.0 與 P5.1 的 felix 結果逐位元相同。
6. 每個 commit：`npm run lint`、`npm run test:changed` 綠，`tools/closure-guard.py` 0 檔命中，每個 `.py`／`.js`／`.mjs` ≤ 300 行（`tests/test_repo_rules.py:3`、`18`），已 push。
7. 真機：H-S1 通過（使用者在場）才算 S1 完成；S2–S5 的真機門檻各自由使用者決定要不要做（U8），**程式完成不等於真機升階**。

---

## 1. 現況（本輪逐項重讀）

| 項目 | 位置 | 現況 |
|---|---|---|
| 模式閘 | `host/served/realcmd.py:72-76` | `mode != "idle"` → `ValueError("the real machine holds (idle) for now")`；idle → `session.set_mode("hold")` + `live.hold()` |
| 其他動詞 | `host/served/realcmd.py:85-86` | 沒處理的 kind → `"{kind}: not on the real machine yet"` |
| 腳本錄製動詞 | `host/served/realcmd.py:81-82`、`89-97` | `{type:record, script, name}` → `realrecord.Recording` → `realscripts.start` |
| 租約 | `host/served/realcmd.py:36-38`、`64-69` | `leads`：free 動詞或 `lease.holder == page`；`run` 在命令執行緒再驗一次 |
| 真機 hello 模式 | `host/served/realframe.py:25`、`41-46` | `MODES = idle("Hold")/move/script`；hello 無 `ret`／`rally` 區塊 |
| 真機 frame | `host/served/realframe.py:49-76` | `hostframe.no_mode(script=, move=)`（`:75`）；沒有 est／cam／catch／ret／tiltMax |
| tilt cap（真機 hello） | `host/served/realframe.py:36-39` | `try: cap = spec.tilt_max if plant.tilt_cap is None else plant.tilt_cap` / `except RuntimeError: cap = 0.0` |
| Session 模式 | `host/served/realsession.py:46`、`159-169` | `MODES=("hold","balance")`；`set_mode`：`require_on` → `_balance()` → 鎖內裝 `new.approach = plan, runner.next` |
| 真機 Balance | `host/served/realsession.py:195-211` | `Balance(Balancer(ball.k, pivot(p), spec), …, Camera(p.rig), kf=KFSpec(), lag=lag(self.ball), base=p.home)`；`:206-207` tilt 夾到 `p.tilt_cap`，**沒有** RuntimeError 防護（與 `realframe.py:36-39` 不同） |
| 套用的校準 | `host/served/realsession.py:53-54` | 只有 `calib.zero_error` 進 `host.cal` |
| 球 | `host/served/realsession.py:50`、`60-61`、`73` | `ball="golf"` 預設；`twin_of(ball)` 在連線前建（G474 對靜默 250 ms 的主機報 fault） |
| `reallive.build` | `host/served/reallive.py:272-288` | `Session.open(spec, scale…, log_path=…)` **沒傳 ball 也沒傳 emu**；`RealLive(...)` 只在 `:283` 建構 |
| 驅動／保持 | `host/served/reallive.py:135-149`、`151-168` | `drive` 再驗 on／租約／無 Run／setpoint；`hold` 只有 `Run` 且 `over` 才當 done（`:156-158`） |
| 看門狗 | `host/served/reallive.py:253-269` | 租約丟了 → Hold；Run／Go 結束 → Hold；`except` → Hold |
| 幀執行緒死亡 | `host/served/reallive.py:204-206` | `runner.failed` 非空 → `_die` |
| 梯度 | `host/served/realscripts.py:36-37`、`55-57`、`136-138` | `FIRST_SCALE 0.25`、`RUNG 1.6`、`max_scale(done)`；`done` 存在 `live.completed`（`host/served/reallive.py:53`、`158`），重啟就歸零 |
| tick | `host/served/realrun.py:84-101` | status → `host.tick` → 跳動守衛 → send；**無感測器** |
| tick 死亡 | `host/served/realrun.py:70-75`、`103-110` | 任何 Exception → `_die` → `power("stop")`，`failed` 設值 |
| 跳動守衛 | `host/served/realrun.py:28-29`、`91-96` | `JUMP` 2°、`ENABLE_GAP` 3° |
| sim 感測器順序 | `host/runner.py:85-90` | `_post`：`machine.post_step()` → `for f in sensor.update(): host.frame(f)` |
| 建模式 | `host/automodes.py:22-41` | 讀 `live.plant`、`live.motion.planner`、`live.runner.next`、`live.sensor.cam`、`live.kf`、`live.lag`、`live.spec`、`live.ball`；`:18` `PLANNER = "model"` |
| Return 建構 | `host/returner.py:61-67` | `target_of(live.sensor.cam, …)`；`:66` glide lambda；`:83-84` base 必須等於 sheet 原點 |
| Rally 建構 | `host/rallylive.py:75-84` | `live.ball != "tennis"` 就拒絕（`:78-79`）；`:81` 同樣的 glide lambda（逐字重複） |
| Rally 牆 | `host/rallylive.py:46-50` | `live.plant.set_wall(...)`，用 `live.sensor.cam.center` |
| Rally 設定 | `host/rallylive.py:53-72` | 用 sim 專屬的 `live._set_mode`（`:67`）與 `live.certifier`（`:71`） |
| Aim 常數 | `host/returner.py:58`、`host/commands.py:81-97`、`host/rallylive.py:33-34` | 三個檔案各自定義範圍；`host/live.py:80` 與 `host/report.py:200-201` 讀它們 |
| KF 常數 | `host/live.py:54`、`host/served/realsession.py:210` | `KFSpec()` 定義兩次 |
| 登記 | `host/modereg.py:13-21` | `ModeSpec(label, homing)`，八個模式 |
| sim hello／frame | `host/report.py:189-206`、`208-246` | `ret`／`rally` 在 `:200-201`；est／catch／ret／cam／tiltMax 在 `:215-236` |
| frame 模式 key 集合 | `host/hostframe.py:83`、`86-96` | `MODE_KEYS` 九個；`mode_keys` 要求 key 集合完全相等；`no_mode` 預設全空 |
| sim 感測器建構 | `host/livestate.py:25-33`、`40-47` | `cli.sensor(live.camera, Camera(p.rig), clock=plant.t)`；`pick_camera` 把 `--camera` 從 argv 拿掉並 `cli.parse` |
| 相機 spec | `vision/cli.py:23-24`、`27-35` | `stamp_lag=0.0` 預設；`parse` 只接受 `sim`／`usb:<n>`／`video:<f>` |
| 伺服器入口 | `host/server.py:124-134` | `:125` `Live.pick_camera(sys.argv)` 先於 `:126` `server_cli`；`:129-131` 真機不啟動 `offwire.prestart()` |
| server CLI | `host/machsel.py:59-81` | `add_real_arguments` 只有 `--scale`、`--log`；沒有 `--ball`／`--camera`／`--stage-max` |
| 離 tick 規劃 | `catching/offtick.py:34`、`52-60`、`74-98` | `MODES = ("proc","model")`；`:77` 斷言只有一個執行緒呼叫規劃；`:95` `self._back(out, reply(o["conn"]))` 同步等 |
| 接觸擬合 | `host/retlearn.py:80-104` | `:97` `call(learned, args)` 同步等 |
| 模擬 emulator | `host/emulator.py:41`、`56-63`、`65-73`、`106-125` | `CHUNK = 0.004`；`_apply` 只認 `fault`／`reboot`；沒有相機或球通道 |
| emulator 的 plant | `host/emu/plants.py:59-65`、`host/emu/rig.py:59` | `rig.world.p` 是 `MujocoPlant` 包裝；真正的 `plant.plant.Plant` 在 `.plant`（`:65`） |
| 球動作 | `host/world.py:17`、`49`、`81` | `BALL_ACTIONS`；`ball(plant, runner, rng, act, msg)`；只有 `push` 用 `runner.at`（`:81`） |
| 腳本錄製 | `host/served/realrecord.py:45-75`、`144-156` | `Recording` 在 tick 鎖下 attach／detach，`detach` 彈掉 `host.tick`／`host.frame` 的實例屬性（`:73-74`）；`save_soon` 的 `told` 回呼（`:147-151`） |
| 測試（真機） | `tests/test_real_emu.py:81-94` | `set_mode("balance")` 後斷言 \|xyz − home\| < 1.0 mm、tilt < 0.3°（`:94`） |
| 測試（hello 模式） | `tests/test_real_live.py:45` | 斷言模式 == `['idle','script']`，但 `realframe.MODES` 有三個（`realframe.py:25`） |
| 測試（frame 差集） | `tests/test_real_live.py:89` | 斷言 real frame 的 `host` 比 sim 多出的 key == `{"joints","link","tick","failed"}` |
| 無 sim 匯入 | `tests/test_real_no_sim_imports.py:10` | 模組清單 `host.served.realrun`、`host.served.realmachine`、`host.host`、`host.legs.daemon` |
| felix | `felix:` `ls -d ~/sp2-state` | 不存在（P4.1 才建）；`launchctl list` 只有 `com.stewart2.twin`（pid 52436） |

---

## 2. 約束（P5 的每一步都要守）

### 2.1 簽章 closure：P5 只呼叫、不修改

`tools/closure-guard.py:19` 的 ROOTS 是 `rl/fit.py`、`host/delivery.py`、`space/limits.py`、`twin/build.py` 及其傳遞匯入；`tools/lint.sh` 把它當合併閘第三步（`tools/closure-guard.py:8`）。設計稿以 `closure()` 實測為 159 檔（本章作者**沒有**重跑這個匯入遍歷：它不是測試，但為了守住「唯讀、不建 venv」的規則而沿用設計稿的實測）。**每個 P5 commit 的驗收之一就是 `tools/closure-guard.py` 報 0 檔命中**，所以下面這個名單若有一檔被誤判，閘會在第一個 commit 就擋下，不會悄悄通過。

| closure 內（只能呼叫） | P5 怎麼用它 |
|---|---|
| `host/modes.py`（`Balance`） | 用同樣的引數建構（`host/automodes.py:35-36`） |
| `host/runner.py`（sim `Runner`） | 只讀；`_post` 的順序是參考（`:85-90`） |
| `host/host.py`（`Host.frame`、`:226-229` 的時間夾） | 照呼叫 |
| `host/plan.py`、`host/level.py` | 呼叫（Return 內部用 level） |
| `control/balancer.py`（`ControlSpec.tilt_max = 12.0`，`:81`）、`plant/sensor.py`、`plant/plant.py`（`tilt_cap` `:157-171`）、`plant/camera.py`、`control/estimator.py`、`plant/ball.py` | 建構、呼叫 |

可以改的（closure 外）：`host/automodes.py`、`modereg.py`、`returner.py`、`rallylive.py`、`rallier.py`、`catch.py`、`catchspec.py`、`returnbits.py`、`retlearn.py`、`host/real*.py`、`host/live.py`、`livestate.py`、`commands.py`、`report.py`、`hostframe.py`、`policy.py`、`server.py`、`certify.py`、`machsel.py`、`calib.py`、`client.py`、`world.py`、`motion.py`、`safety.py`、`host/emulator.py` 與 `host/emu/*`、`catching/offtick.py`、`offwire.py`、`filtered.py`、`vision/cli.py`、`sensor.py`、`simhash.py`、`ident/apply.py`、`calfile.py`、`log.py`（名單沿用設計稿與 02 章 D4；若某檔實際在 closure 內，lint 的閘會在該 commit 擋下，處理方式是把該改動搬到 closure 外的呼叫端，不是蓋章日）。

### 2.2 hwc/1 凍結

`wire.hello` 用 `dict(m)` 複製 modes 項目（`hw-console/hwc/wire.py:39`），`check` 只驗 `mode ∈ [m["name"] for m in modes]`（`:89-91`、`117-118`）。所以：

- hello 的 `modes[]` 項目維持 `{name, label}`；
- readiness 走三個**新增**的地方：hello 的頂層 key `readiness`、新訊息 `{type:'readiness'}`、frame 的 `host.readiness_rev`；
- 不需要改 hw-console，也不需要升 pin。**若實作時發現 hwc 的 `check_hello` 拒絕未知頂層 key（Q3，02 章 §11 的閘），要先在 hw-console 改、commit、push，再升 pin（`uv lock --upgrade-package hwc`）**；本章的 P5.4 把這件事設為該步驟的第一個動作。

### 2.3 其他規則

| 規則 | P5 怎麼守 |
|---|---|
| 真機路徑不 import mujoco／coal（`tests/test_real_no_sim_imports.py:10`） | 新的真機路徑模組（`realsensor`、`realdrive`、`realmodes`、`modectx`、`modegate`、`ladder`、`aims`、`modeframe`、`trialmeter`）頂層不 import 重東西；重 import 放函式內，並加進該測試的 `MODULES`。真機行程本來就會在執行期載入 MuJoCo（`host/served/realtwin.py:20-25` 經 `twin_of` 建 `plant.plant.Plant`），那是允許的 |
| 每檔 ≤ 300 行 | 目前 `host/served/reallive.py` 288、`host/live.py` 300、`host/returner.py` 296、`host/client.py` 293、`web/control/main.js` 300（`wc -l`）。每步都寫明新碼放哪；`reallive.py` 的 `drive`／`hold`／`_watch` 搬到 `host/served/realdrive.py` |
| 安全不變式 | Stop 免費且不排隊（`host/served/reallive.py:90-130`）；Release 不由看門狗發出；非 enable 的電源動作一律收在 Hold（`host/served/realcmd.py:51-61`）；跳動守衛不動（`host/served/realrun.py:28-29`）；先認證再動作；校準被拒就擋 `real:`（`host/machsel.py:84-97`）；租約丟了就 Hold（`host/served/reallive.py:253-269`）。**P5 的每個新程式路徑都必須有一條測試證明沒有削弱上面任何一條** |
| 重運算走 felix | 所有 pytest／emu／simhash 一律 `sh tools/run.sh [-m GB] <n> <cmd>`（CLAUDE.md〈運算資源〉）；oscar 只做 lint／tsc／小 node 測試 |
| 合併閘 | `npm run lint` + `npm run test:changed`；不跑 `npm test`；不跑 `ruff format`；新命中修掉不塞 baseline |
| 每個 commit 立刻 push | 新 worktree 從 origin/main 切；P5 的 commit 用 `git commit --only -- <paths>`（共用 index，記憶 shared-checkout-commit） |
| 重測不卡 oscar | `SP2_HEAVY_HERE` 不用 |

---

## 3. 設計決定（每項都是技術問題，各附一句理由）

| # | 決定 | 理由 |
|---|---|---|
| D1 | `ModeContext` 是 frozen dataclass，由 `from_live`（sim）或 `from_real`（real）建；`automodes.build(ctx, mode, plan)` 只讀 `ctx` | 一個建構器兩台機器；真機不繼承 sim `Live`（它拖著世界步進與時鐘） |
| D2 | 模式在 `runner.lock` **外**建，approach 的 t0 在安裝時於鎖內重設 | 建 Return／Rally（`fresh()`、`Planner(...)`，`host/returner.py:76-77`）可能數百 ms，鎖內會餓死 800 Hz tick；`host/served/realsession.py:164-166` 已是這個模式 |
| D3 | 新增離 tick 模式 `"wall"`：送出不等，每個 tick 以 `conn.poll(0)` 取回，沿用既有 late／stale 規則 | `proc`／`model` 在真機會讓每次規劃卡 tick 1–40 ms（`catching/offtick.py:95`）；規劃語意本來就容許延遲（`plan_delay`：Catch 10 ms `host/catchspec.py:18`，Return 15 ms `host/returnbits.py:32`；設計稿給的行號，本輪未重讀） |
| D4 | 相機 I/O 錯誤 → 主機 Hold，不 die；模式自己的例外維持 die | 相機是外部感測器；模式 bug 是主機 bug，`host/served/realrun.py:10-11` 的文件就是這樣定的 |
| D5 | 真機上每個非 idle 模式都是 trial：`secs` 必填、`0 < secs ≤ TRIAL_MAX = 300`，結束於 Hold，`ended: done` | 讓梯度有可量測的「完成」；真機不跑無界的東西。sim 接受同樣欄位（`secs` 可選），一個動詞 |
| D6 | 梯度證據存 `~/sp2-state/ladder.json`（P4.1 的 `host/paths.py`），以校準簽章為鍵；scripts 的梯度維持每個 server session 的記憶體版（同一個 `Ladder` 類，`store=None`） | 沒有持久化，每次重啟都得從 S1 重爬；excite 的 bring-up 梯度（bringup §3）本來就每次重做——一個機制兩種儲存，不是兩個機制 |
| D7 | 簽章涵蓋 `legmap`、`sign`、`turns`、`rig_sha`、camera delta、latency τ、ball／rally 擬合；**不含 `zero`** | `rezero` 常態性地重設零點（skip 處理），那不是模型變更；`turns` 變了（skip 修正）才重置證據 |
| D8 | 真機的球是 server 啟動選項 `--ball golf\|pingpong\|tennis`（預設 golf）；換球要驅動器關閉後重啟 | `twin_of(ball)`、`lag(ball)` 是數秒 CPU，必須在連線前做（`host/served/realsession.py:73`） |
| D9 | 真機 Rally 的 `set_wall` 是 `None`（牆是實體的）；`offset` 欄位在真機被拒 | `offset` 是「模擬世界自己的牆面」（`host/rallylive.py:46-50`、docs/rally） |
| D10 | aim 與範圍收進 `host/aims.py`；原來的三處改成 re-export | 今天三個檔定義（見 §1）；測試用 `rallylive.AIM`（`tests/test_host_rally_live.py:29`、`116`、`130`），所以保留名字 |
| D11 | 就緒是一個純函式：對一份快照回傳每個模式的 `{code, why, hint}` 清單，**絕不**是單一「已校準」旗標 | 02 章 ADR-11 的決策 |
| D12 | 伺服器旗標 `--stage-max S0..S5`（felix 部署範本預設 `S1`）是就緒之上的硬上限 | 操作員的回退槓桿，不改程式；U8 的落點 |
| D13 | `{type:'record', script}` 改成 `script`／`mode` 訊息上的 `record` 欄位；`KINDS` 刪 `record` | 錄製只有一種寫法 |
| D14 | emu 優先驗證：emulator 在自己的 plant 上跑 `Sensor.drawn`，把 `Frame` 串流出來，主機經同一個 `RealSensor` 接縫消費 | 沒有它，真機之前沒有任何東西能在真機程式路徑上練「有球」的 Balance／Catch |

---

## 4. 資料格式（全部新增、可加不改）

### 4.1 指令 `mode`（sim 與真機共用）

```json
{"type":"mode","mode":"balance|catch|return|rally|idle",
 "secs": 20.0,
 "scale": 0.25,
 "record": "name",
 "base": 3}
```

| 欄位 | 真機 | sim |
|---|---|---|
| `secs` | 必填，`0 < secs ≤ 300`（`TRIAL_MAX`） | 可選，到時回 Hold |
| `scale` | 可選，`≤ ladder.allowed(stage)`；預設 = allowed | 忽略（sim 不爬梯度） |
| `record` | 可選；沒有就沒有梯度證據 | 忽略 |
| `base` | 只給 balance，`host.cal.calibrate.PLAN` 的索引（`host/cal/calibrate.py:30-33`，14 個 base）| 拒絕 |

### 4.2 指令 `return`／`rally`（aim）

```json
{"type":"return","distance":1000,"azimuth":180,"height":0}
{"type":"rally","distance":300,"azimuth":270,"height":800}
```

真機拒絕 `offset`（D9）。範圍來自 `host/aims.py`（今天是 `host/commands.py:81`、`host/rallylive.py:34`）。

### 4.3 `readiness`（hello 頂層 key；變動時以 `{type:'readiness'}` 廣播；`{type:'readiness',action:'get'}` 要求重送，對每個頁面免費）

```json
{"rev": 17, "kind": "real", "stageMax": "S2", "ball": "golf", "rig": "platform",
 "camera": {"spec": "camd:http://127.0.0.1:8751", "state": "live|stale|dead|none",
            "age_ms": 9, "ready_minus_t_p95_ms": 24.1},
 "modes": {
   "balance": {"ok": true, "stage": "S2", "tier": "bring-up",
               "scale": {"done": 0.25, "allowed": 0.4}, "tiltCapDeg": 2.4, "missing": []},
   "catch":   {"ok": false, "stage": "S3", "tier": null, "scale": null, "tiltCapDeg": null,
               "missing": [{"code": "step", "step": "level-final",
                            "why": "calibration step level-final is not done",
                            "hint": "uv run python -m host.client --hub real cal record level-final --base 0"},
                           {"code": "ladder", "why": "S3 needs S2 passed at scale 1.0 (best so far 0.25)"}]}}}
```

frame 新增 `host.readiness_rev`（頁面漏了廣播就發 `readiness.get`）與 `host.trial`：

```json
{"mode":"balance","stage":"S2","t0":123.4,"secs":20,"elapsed":7.1,"scale":0.25,"record":"name|null"}
```

**`missing[].code` 一覽（全部來自 `host/safety/modegate.py` 的一張表）**

| code | 意義 |
|---|---|
| `rig` | 腿分開的 rig；`rig_mismatch`（曲柄長度 `rig.json` ≠ `cad/hardware.json`，或有戳記時 ≠ 校準戳記）；`rig_unstamped` |
| `power`、`pose`、`lease`、`busy` | 機器不是 on；姿態未知（`host.lost`）；頁面沒租約；Run／Go 正在跑 |
| `step:<id>` | `ident/calfile.py:32` 的 `STEPS` 之一未完成 |
| `camera` | 沒設定、停滯 > 0.25 s、死了、太慢（ready−t p95 > 30 ms） |
| `ball` | 球不對（例如 Rally 要 tennis，`host/rallylive.py:37`） |
| `tilt_cap` | `web/assets/motion_space.json`（建置產物，gitignored）沒有該球的 `home.balance`（`plant/plant.py:165-168`） |
| `ladder`、`planner`、`stage_max`、`lag` | 前一階沒過；規劃行程沒活或沒暖；超過 `--stage-max`；球的 lag 擬合失敗（`host/served/realtwin.py:27-30`） |

本表是 `missing[].code` 的**唯一**清單（04 P1.4 的 `needs` 只能用這些 code）。**沒有 `ext`**（00-R27）：外部三相機只存在於研究模型（`docs/hardware/extcam.md`、`plant/extcam.py`），沒有硬體、沒有擁有者（camd 只管一台）、沒有校準步驟。要上硬體時的閘：(1) 硬體存在；(2) camd 擴成多相機且每台寫 `camera.owner`；(3) 外參校準步驟加進 `ident/calfile.py:32` 的 `STEPS`；三者都成立才在本表加 `ext` code。每個 `hint` 必須能被 CLI parser 解析（`test_every_hint_parses`，12 §6）。

### 4.4 `~/sp2-state/ladder.json`（`sp2.ladder/1`，原子取代 + flock）

```json
{"schema":"sp2.ladder/1","entries":[
 {"stage":"S2","mode":"balance","machine":"real","scale":0.25,"secs":20.0,"ended":"done","ok":true,
  "checks":[{"name":"ball seen","value":0.97,"limit":">= 0.80","ok":true}],
  "run":"real-…-balance-1128-101500","sig":"9f2c…","rig_sha":"…","git":"3ba6e417","at":"2026-11-28T10:15:20Z"}]}
```

只有 `machine == "real"` 的條目開真機的階；emu 證據寫 `ladder.emu.json`，測試與空跑永遠不會開真機的階。

---

## 5. 階梯（`host/safety/ladder.py` 的 `STAGES` 一張表；門檻是**提案**，由 U8 確認，程式只從這一處讀）

| 階 | 模式 | 開啟條件 | tilt cap | scale 梯度 | trial 通過條件 |
|---|---|---|---|---|---|
| S0 | Hold、Move、Script | 今天的規則（租約、已認證） | — | Excite：`max_scale`，記憶體版 | （不變） |
| S1 | balance，無相機 | 已簽核；rig = platform；曲柄一致；`stage_max ≥ S1` | 不用（沒球、板面調平） | 一級 | `ended done`；`secs ≥ 10`；後半段 \|xyz − home\| ≤ 1.0 mm 且 \|roll\|、\|pitch\| ≤ 0.3°（`tests/test_real_emu.py:94` 的數字）；overrun ≤ 0.5 %；無 `host.lost` |
| S2 | balance，有相機 | S1 過；相機 live；ready−t p95 ≤ 30 ms（bringup §0.1 第 7 列的 τ ≤ 30 ms 當代理） | `scale × cap`，`cap = min(ControlSpec.tilt_max, p.tilt_cap)`；**bring-up tier**：`level-final` 完成前上限 `0.5 × cap` | 0.25 → 0.4 → 0.64 → 1.0（`RUNG 1.6`） | S1 的檢查，加：首次看到球之後 ≥ 80 % 的幀有看到；首次看到後沒有 LOST 重置（`host/modes.py:70-72`）；估計留在半徑 − 20 mm 內 |
| S3 | catch | S2 在**已校準 tier** 以 scale 1.0 過；步驟 `level-final`、`latency`、`camera` 完成；規劃行程暖；球 golf／pingpong | 同 S2（Catch 後面的 Balance，`host/catch.py:115-118`） | 0.25 → 1.0 | ≥ 1 次 hand-off（`Catch.handed`，`host/catch.py:92`）且球一直持到 trial 結束 |
| S4 | return | S3 過；此球的 `ball` 步驟完成 | 同 S3 | 一級 | ≥ 1 次擊球；主機預測落點在 300 mm 內（`retzone` 目標；**這是代理指標，不是量測**） |
| S5 | rally | S4 以 tennis 過；球 tennis；`rally` 步驟完成前走 **bring-up tier** | — | 一級 | streak ≥ 3（bring-up）或 ≥ 10（已校準） |

為什麼 S2、S5 要有 bring-up tier：校準的 `level`、`servo`、`latency`、`camera`（bringup §0.1 第 5–8 列）是「用真機上的 Balance hold 錄出來的」，`rally` 步驟是「用 Rally 錄出來的」（第 11 列：≥ 20 次彈跳）。要求這些步驟先完成才能開模式，是循環。每個 bring-up tier 有較低的 cap 與自己的標籤，不會被誤認成已校準 tier。

level hold（第 5 列，`ident/step_level.py:22-25`）是 `base ∈ calibrate.PLAN[:7]`（`level`）或 `PLAN[:14]`（`level-final`）的 Balance trial。

---

## 6. 步驟（每步一個 commit、立刻 push；P5.5 因為牽涉面大，內部再切 a／b／c／d 四個 commit）

> 對照 02 章的 P5.1–P5.4：本章的 P5.1 = 02 的 P5.1；P5.2 = 02 的 P5.2；P5.4＋P5.5 = 02 的 P5.3（梯度與就緒）；P5.6 = 02 的 P5.4（規劃器）；其餘（P5.0、P5.3、P5.7、P5.8、P5.9）是設計稿新增。

### P5.0 `vision/simhash.py --mode`：先有 A/B 工具

**為什麼放最前面**：鐵律 8 要求行為不變的改寫另比軌跡雜湊。今天 simhash 只涵蓋 Balance（`vision/simhash.py:23-47`）；選項必須先存在於**基準 commit**，P5.1 才有東西可比。

| 項目 | 內容 |
|---|---|
| 改 | `vision/simhash.py`（59 行 → ≈ 90 行） |
| 函式 | `digest(camera=None, seconds=2.0, mode="balance") -> (hex16, n_frames)`；`main` 加 `--mode`（balance／catch／return／rally） |
| 行為 | `mode` 決定世界設定，全用既有 sim 動詞：balance：`{"type":"sim","action":"place"}`（與今天 `:38` 相同）；catch：`{"type":"sim","action":"drop"}`；return：`{"type":"sim","action":"throw"}`；rally：`{"type":"sim","action":"kind","kind":"tennis"}`（`host/commands.py:111-113` 的 `kind` 動作；`rallylive.of` 要 tennis，`host/rallylive.py:78-79`）→ `mode rally` → `drop`。秒數：catch 3、return 與 rally 4。**`balance` 路徑與今天逐位元相同**（摘要不變） |
| 測試 | 無（simhash 是 A/B 工具，不是 golden：`vision/simhash.py:1-8`、`tests/test_vision_live.py:14-24`）。`tests/test_repo_rules.py` 的 300 行規則自動涵蓋 |
| 驗收 | felix 上 `sh tools/run.sh -m 1 1 uv run python -m vision.simhash` 的 balance 摘要等於基準 commit 的；四個摘要寫進 commit message |
| **先查證**（動工第一件事） | 這三個非 balance 模式的家務 `live._apply` 是否同步：`_set_mode` 的 homing 路徑走 `_certified`（`host/live.py:225`、`:229`，定義在 `:265`；`_enter` 的 homing 分支在 `:242`），可能是 certifier 的非同步 job。若是，模式要在 `simhash` 迴圈裡等到 `live.mode == mode`（以 sim 時間為界，不用牆鐘）才放球，否則摘要不確定。查完在 commit message 寫結論 |
| commit 邊界 | 一個 commit，只動 `vision/simhash.py` |
| 回滾 | `git revert` |

### P5.1 `ModeContext` + `automodes.build(ctx, …)`：一個建構器

| 項目 | 內容 |
|---|---|
| 新增 | `host/modectx.py`（≈ 140 行，頂層只 import numpy／dataclasses／typing，其餘函式內 lazy） |
| 改 | `host/automodes.py`（51 行）、`host/returner.py`（296，不增）、`host/rallylive.py`（183，不增）、`host/live.py`（300，**淨變動 ≤ 0**）、`host/served/realsession.py`（刪 `MODES`、`set_mode`、`_balance`） |
| 刪 | `host/served/realsession.py:46` `MODES`、`:159-169` `set_mode`、`:195-211` `_balance`；`host/live.py:54` 的 `KF = KFSpec()` |

**`host/modectx.py`**

```python
KF = KFSpec()   # Balance 濾波器的唯一定義（從 host/live.py:54 搬來；live.py 改 import）

@dataclass(frozen=True)
class ModeContext:
    kind: str                         # "sim" | "real"
    home: np.ndarray                  # plant.home
    rig: dict
    ball_name: str
    ball: Ball                        # sim: p.ball；real: Applied.ball(BALLS[name])
    pivot: np.ndarray                 # control.balancer.pivot(plant)
    camera: Camera                    # sim: live.sensor.cam；real: Applied.camera(Camera(rig))
    kf: KFSpec
    lag: float                        # sim: live.lag；real: lag(ball, servo, j0)，開啟時擬合
    spec: ControlSpec                 # real: tilt_max 已 = min(cap) × 梯度 scale
    planner: object                   # Motion(rig, RATE).planner（plan_path 用）
    next_tick: Callable[[], float]
    return_aim: Mapping[str, float]
    rally_aim: Mapping[str, float]
    set_wall: Callable | None         # sim: plant.set_wall；real: None（D9）
    offtick: str                      # sim "model"；real "wall"
    warm: Callable[[], None] | None   # sim: lambda: p.visual.at(p.d)（automodes.py:24-25）；real: None
    def glide(self) -> Callable: ...  # 唯一一份 glide lambda（原 returner.py:66、rallylive.py:81）

def from_live(live) -> ModeContext          # 精確等於 automodes.py:22-41 原本讀的欄位
def from_real(live, scale: float) -> ModeContext
def tilt_cap(plant, spec) -> tuple[float, str | None]   # min(spec.tilt_max, cap)；RuntimeError → (0.0, 原因)
```

`tilt_cap` 統一今天兩個語意不同的實作：`host/served/realframe.py:36-39`（吞 RuntimeError 給 0.0）與 `host/served/realsession.py:206-207`（不吞，Balance 會直接丟 RuntimeError）。統一後：hello 顯示 0.0；`readiness` 把 `reason` 放進 `tilt_cap` 這個 missing code，使模式啟動被拒絕，而不是丟例外。

**`host/automodes.py`**

- `build(ctx, mode, plan)`：`there = (plan, ctx.next_tick())` 取代 `plan_path(live.motion.planner, …), live.runner.next`（`:26`）；sim 呼叫端改成 `automodes.build(modectx.from_live(self), mode, plan_path(self.motion.planner, RATE, home, 0.5))`（`host/live.py:243` 一行）。
- 所有 `live.*` 讀取變成 `ctx.*`：`Balancer(ctx.ball.k, ctx.pivot, ctx.spec)`、`ctx.ball.radius * 1e3`、`ctx.camera`、`kf=ctx.kf`、`lag=ctx.lag`、`base=ctx.home`（原 `:35-36`）；`LiveCatch(BALLS[ctx.ball_name], ctx.camera, bal, approach=there)`（原 `:39`）。
- `rally.offtick(ctx.offtick)`（原 `:29` 用模組常數 `PLANNER`）；`PLANNER` 留著當 `from_live` 的預設（`:18`）。
- `wall(ctx, mode)`：委派 `rallylive.wall(ctx, mode)`；`ctx.set_wall is None` 就直接返回。
- 新增 `rebase(mode, t0)`：`mode.approach` 非 None 時換成 `(mode.approach[0], t0)`。所有 homing 模式都有 `.approach`（`host/modes.py:46`、`host/returner.py:75`、`host/automodes.py:39`）。
- `p.visual.at(p.d)`（`:24-25`）改成 `if ctx.warm: ctx.warm()`。

**`host/returner.py`**：`of(ctx, approach, cls=None)`，用 `ctx.return_aim`、`ctx.camera`、`ctx.home`、`ctx.ball`、`ctx.glide()`（原 `:61-67`）。

**`host/rallylive.py`**：`of(ctx, approach)`（`ctx.ball_name != BALL` → ValueError，原 `:78-79`）；`wall(ctx, mode)`；`carry(keep, r)` 的 session 儲存改成 `keep: dict` 引數（原 `:95` 的 `live.__dict__.setdefault("rally_cam", {})`）——sim 傳 `live.__dict__.setdefault("rally_cam", {})`，真機傳 `live.rally_cam`。`configure`（`:53-72`）因為用 sim 專屬的 `live._set_mode`／`live.certifier`，P5.1 **不動**，真機的 aim 另走 `realmodes.aim`（P5.5）。

**`host/live.py`**：`from . import … modectx` 併進既有的 import 行（`:44`），不新增行；`KF`（`:54`）改 `from .modectx import KF`，同時刪掉不再用到的 `KFSpec` import；`_enter` 的 `:243` 改一行。**驗收時 `wc -l host/live.py` 必須 ≤ 300。**

**`host/served/realsession.py`**：刪 `MODES`、`set_mode`、`_balance`；`require_on`（`:171-176`）、`way_home`（`:178-187`）、`ready`（`:189-193`）保留。模組 docstring（`:6-11`，仍寫「no ball or camera here」）更新。若 P1.8 還沒刪 `host/realconsole.py`（它呼叫 `set_mode`，`host/served/realsession.py:35` 匯入它），則 `set_mode` 暫留成 5 行轉接到 `realmodes.start`，P1.8 一併刪。

**測試**

- 新增 `tests/test_modectx.py`（pytest，≈ 3 s，lane n=1）：
  - `test_from_live_fields_are_the_same_objects`：`live.sensor.cam is ctx.camera`、`ctx.lag == live.lag`、`ctx.spec is live.spec`；
  - `test_glide_equals_plan_path`：`ctx.glide()(sp)` 對 100 個點與 `plan_path(live.motion.planner, RATE, [sp, home], 0.5)` 逐點相等；
  - `test_tilt_cap_swallows_runtimeerror_with_reason`：`plant.tilt_cap` 丟 RuntimeError → `(0.0, reason)`；
  - `test_rebase_sets_t0_on_balance_catch_return`。
- 改 `tests/test_real_emu.py:81-94`：Balance 部分暫時改成 `automodes.build(modectx.from_real(...), "balance", plan)` + 鎖內安裝；數字不變（< 1.0 mm、< 0.3°）。P5.5 之後整段移到 `tests/test_real_modes_emu.py`。
- 既有 sim 測試（`test:changed` 距離 1 會選到）：`test_host_live`、`test_host_catch_live`、`test_host_rally_live`、`test_host_throw`、`test_offtick`、`test_return_offtick`、`test_rally_offtick`、`test_catch_filter`、`test_vision_live`——全部必須綠且不改。

**驗收**：四個 `simhash --mode` 摘要與 P5.0 在 felix 上逐位元相同；`test:changed` 綠；`grep -n "lambda sp: plan_path" host/` 恰一處（`modectx.py`）；`grep -rn "KFSpec()" host/` 恰一處。
**commit 邊界**：一個 commit（`automodes`／`modectx`／`returner`／`rallylive`／`live`／`realsession` 同時，因為簽名連動）。
**回滾**：`git revert`；沒有資料。

### P5.2 `RealSensor` + tick 上的相機，故障轉 Hold

| 項目 | 內容 |
|---|---|
| 新增 | `host/served/realsensor.py`（≈ 150 行） |
| 改 | `host/served/realdrive.py`（P1.7 已從 `reallive.py` 搬出，10-C9、00 §7）、`host/served/realrun.py`（132 → ≈ 150）、`host/served/reallive.py`、`host/served/realsession.py`（`open` 加 `camera`、`close` 關感測器）、`host/server.py`＋`host/machsel.py`（旗標，見下） |

**`host/served/realsensor.py`**

```python
STALE_S = 0.25      # s：這麼久沒有幀 = 相機停滯（readiness `camera`）
SLOW_MS = 30.0      # ms：ready − t 的 p95 超過它，球模式不放行（bringup 第 7 列的閘）

class RealSensor:
    """主機讀的相機，掛在 session 的 link clock 上；絕不把例外丟進 tick。"""
    def __init__(self, sensor, cam: Camera): ...   # sensor: VisionSensor | EmuCam | RemoteSensor（06 P3.3）
    cam: Camera
    state: str                      # "live" | "stale" | "dead"
    fault: str | None               # 第一個錯誤，保留
    def poll(self) -> list[Frame]   # tick 執行緒：包 try/except，出錯回 [] 並設 fault
    def age(self, now: float) -> float
    def report(self) -> dict        # readiness 的 camera 區塊
    def close(self) -> None

def open_sensor(spec: str, cam: Camera, clock, options: dict) -> RealSensor | None
    # "none" → None；usb:／video:／camd: 走 vision.cli.sensor；"emu" 走 host.emucam（P5.3）
```

**`host/served/realrun.py`**

- `RealRunner.__init__(…, sensor=None)`（原 `:33-43`）加 `self.sensor`、`self.sensor_fault: str | None`。
- `_tick`（原 `:84-101`）順序：`status` → `for f in self.sensor.poll(): self.host.frame(f)`（鎖已持有）→ `host.tick` → 跳動守衛 → send。**注意**：sim 的實際順序是 tick → plant 步進 → `_post` 的幀（`host/runner.py:85-90`）；真機把幀放在下一個 tick 之前處理，對模式而言等價（幀都在它下一次 `pose` 之前進來，且 `Host.frame` 會把 `t` 夾到 `ready`，`host/host.py:226-229`），但**不是**字面上的「同順序」，見 §10 差異 3。
- `poll()` 抓 I/O 錯誤。`fault` 第一次被設時，`_tick` 若目前模式有 `frame` 屬性（`getattr(self.host.mode, "frame", None) is not None`）就把 `self.host.mode = Hold(self.host.setpoint)`，並記 `self.sensor_fault = why`。
- `host.frame` 丟出的例外（模式 bug）**照舊**傳到 `_die`（`host/served/realrun.py:70-75`、`10-11`）。
- 錄製：`Recording.detach` 彈掉 `host.__dict__` 的 `tick`／`frame` 實例屬性（`host/served/realrecord.py:73-74`），而 `self.host.frame(f)` 是經實例屬性查找，所以錄製的 tap 會看到相機幀，不需要額外處理。

**`host/served/realdrive.py`（P1.7 已搬出）**

- `drive`（原 `reallive.py:135-149`）、`hold`（`:151-168`）、`_watch`（`:253-269`）的本體已由 P1.7 一次搬進 `host/served/realdrive.py`（10-C9、00-README §7 的熱檔順序；`reallive` 保留三行轉接）。P5.2 不再搬，只在 `realdrive` 加下列行為。
- `RealLive.sensor`（RealSensor 或 None）。
- `_watch` 新增兩個檢查：(a) `runner.sensor_fault` 第一次出現 → `self.hold(f"camera: {why}")`，trial 以 `"camera"` 結束並廣播 readiness；(b) trial 的模式需要相機（catch／return／rally）且 `sensor.age(now) > STALE_S` → `hold("camera: no frame for N ms")`。Balance 交給自己的 LOST 0.5 s 行為（板面調平，`host/modes.py:70-72`），由 trial 檢查判失敗。

**`host/served/realsession.py`**：`Session.open` 加 `camera: str = "none"`。感測器在**連線與 tick 都跑起來之後**才建（開 UVC 可能數秒，是自己執行緒上的 I/O），以 `runner.sensor = s` 在鎖下掛上。`close()`（`:222-228`）加 `sensor.close()`。（`Session.open` 在例外路徑的洩漏已在 P1.1 處理，P5 不重複。）

**`host/server.py`／`host/machsel.py` 的旗標**（此處與設計稿不同，見 §10 差異 6）：
- `server.py:125` 的 `Live.pick_camera(sys.argv)` 在 `:126` 的 `server_cli` **之前**執行，並把 `--camera` 從 argv 刪掉，且 `cli.parse` 只認 `sim|usb|video`（`vision/cli.py:27-35`）。所以 `--camera emu`／`none`／`camd:` 會在啟動時被拒。
- 改法：`machsel.add_real_arguments` 註冊 `--camera`（預設 `None`）、`--ball`（預設 `golf`）、`--stage-max`（預設 `S1`）；`server_cli` 回傳 tuple 加尾端欄位，`server_args` 維持 `[:3]`（`host/machsel.py:82-84`；`tests/test_calib.py:86` 斷言 `server_args([]) == (8710, "127.0.0.1", MachineSpec("sim"))`，所以必須維持）；`server.py:main` 只在 `spec.kind == "sim"` 時才走 `Live.pick_camera`（保留它的現有 API，`tests/test_vision_live.py:57-60` 直接測它）。真機路徑把 `camera` 傳進 `reallive.build` → `Session.open`。
- `--camera emu` 只在 `--machine emu` 合法，否則 `ap.error`。`vision/cli.py:parse` 不改（P3.2 會加 `camd:`）。

**測試**

- 新增 `tests/test_realsensor.py`（pytest，< 2 s，不載模擬器）：
  - `test_poll_returns_frames_then_dead_without_raising`：假來源給 10 幀後丟例外 → `poll` 回幀，之後回 `[]`、`state == "dead"`、`fault` 有值，永不丟；
  - `test_age_grows_to_stale`；
  - `test_tick_with_dead_sensor_holds_same_tick`：stub host（模式有 `frame`）→ `RealRunner._tick` 同一 tick 就設 Hold，`failed is None`，下個 tick 送 Hold 的 setpoint，跳動守衛不觸發。
- 新增 `tests/test_real_camera_fault_emu.py`（emu，lane n=2，≈ 20 s）：**依賴 P5.3 的 `EmuCam`，所以這個測試放在 P5.3 的 commit**。內容：Balance trial 中殺掉相機通道 → ≤ 2 tick Hold；`runner.failed is None`；machine state 仍 `on`；readiness `camera.state == "dead"`；trial `ended == "camera"`。
- 改 `tests/test_real_no_sim_imports.py:10`：`MODULES` 加 `"host.served.realsensor"`（`host.served.realdrive` 由 P1.7 加入）。

**驗收（felix，emu，`--camera video:<clip>` 120 fps）**：開相機時 tick p99 逾時 ≤ 1.10 × 關相機；60 s 內 overrun ≤ 0.5 %（`RealRunner.jitter()`，`host/served/realrun.py:125-132`）。
**commit 邊界**：一個 commit：`realsensor`＋`realrun`＋`realdrive` 的相機檢查＋旗標（`reallive`→`realdrive` 的行為不變搬移已在 P1.7 單獨 commit）。
**回滾**：`git revert`；`--camera` 預設不給 = `none`，沒帶旗標的 server 完全不變。

### P5.3 emulator 的相機與球通道（emu 優先驗證）

| 項目 | 內容 |
|---|---|
| 新增 | `host/emu/camwire.py`（≈ 120 行，emulator 側）、`host/emucam.py`（≈ 90 行，主機側） |
| 改 | `host/emulator.py`（180 → ≈ 215）、`host/machsel.py` 的 `open_machine`（emu 分支，`:105-110`）、`host/served/reallive.py` 的 `build`（傳 `emu={"ball": …}`） |

**emulator 側（`camwire.py`）**
- `CamWire(plant, fd, seed)`：`plant` 必須是**內層的** `plant.plant.Plant`，也就是 `rig.world.p.plant`（`host/emu/plants.py:65`）——`rig.world.p` 是 `MujocoPlant` 包裝（`:59`），**不是** `Plant`，沒有 `.m`／`.visual`／`.rig`；`--plant crude` 時根本沒有內層 plant，所以 `--camera emu` 只在 mujoco plant 下合法（§10 差異 2）。
- 用 `plant.sensor.Sensor.drawn(plant, rng)`（`plant/sensor.py:68-72`，closure 內，照用）。`next_exposure()` = `sensor.idle_until()[0]`（`:90-93`）。`pump()` 呼叫 `sensor.update()`（`:95`），每幀寫一列 `struct "<5d"`：`(t_plant, ready_plant, u, v, d)`，沒偵測到用 NaN。
- `emulator._advance`（`:65-73`）改成 `w.advance(min(want, w.p.t + CHUNK, camwire.next_exposure()))`，之後呼叫 `camwire.pump()`。不切分的話，4 ms 的 chunk 會讓球在曝光時間戳之外最多 4 ms 取樣（飛行 3 m/s 約 12 mm）。
- `_apply`（`:56-63`）新增 `ball <act> [json]`：呼叫 `host.world.ball(plant, None, rng, act, msg)`（`host/world.py:49`），`plant` 同樣是內層。**只允許 `place`、`drop`、`throw`、`remove`**：`world.ball` 只有 `push` 動作用 `runner.at`（`host/world.py:81`），傳 `runner=None` 對這四個安全；`flick` 要先有球在板上（`:73-74`），也可用但不列入。**先查證**：`drop`／`throw` 經 `pitch.release(plant, msg)`、`_let_go`（`:26-46`）會呼叫 `plant.flush()` 與 `plant.release_ball`，確認這些在 emulator 的 plant（powered=False 的 `MujocoPlant`，`host/emu/plants.py:62-65`）上不依賴 sim 專屬屬性（`plant.placed`、`plant.table`）。查完把結果寫進 commit message。
- 新旗標 `--camera-fd N`；`EmuProcess.ball(act, **msg)` 寫 stdin 一行（`:111-116` 的 `command` 同樣機制）。
- 另一個測試專用旗標 `--camera-truth`（只寫真值列，供 `test_emucam` 對照）。

**主機側（`emucam.py`）**
- `EmuCam(fd, host)`：一條執行緒把列讀進有界 deque；`update()` 把時間映射成 `t_host = t_plant − host.sync.theta`（`host/link/clocksync.py:29` 的註解：`theta` = G474 時間 − 主機時間；`:45` `return t + self.theta`）。`ready` 夾到主機現在。具備 `VisionSensor` 的表面（`update`、`cam`、`error`、`report`、`close`，對照 `vision/sensor.py:73-90`），所以 `RealSensor` 原樣包裝。
- **先查證（未知 2）**：emulated G474 的時鐘是否就是 plant 時間（`host/emu/world.py` 的 `World.p.t` 與 `clocks`）；`test_emucam` 以「ready−t 中位數落在 25 ± 5 ms」量測，不是假設。

**`host/machsel.py` `open_machine`**：emu 分支把 `emu` dict 傳給 `launch(...)`（`:105-110`），`launch` 已有 `ball` 參數（`host/emulator.py:127`）；`reallive.build` 目前**沒有**傳 `emu`（`host/served/reallive.py:280`），所以要新增：`emu={"ball": ball}` 並在 `camera == "emu"` 時加 `camera_fd`。

**測試**

- 新增 `tests/test_emucam.py`（emu，lane n=2，≈ 25 s）：球放在 (20, 0) mm、板 Hold 住：幀率 120 ± 2 fps；`px` 反投影與 emulator 真值差 ≤ 1.0 mm；`ready − t` 中位數 25 ± 5 ms（`CameraSpec` 延遲 20 ms + ≤ 4 ms chunk，數字是設計稿的預期，要以量測為準）。
- 新增 `tests/test_real_camera_fault_emu.py`（見 P5.2）。

**驗收**：felix 上 `test_emucam` 綠；emulator 的 `behind_max`（`host/emulator.py:50` 初始化、`:81` 更新）在 30 s 有球的 Balance 內 ≤ 10 ms。
**commit 邊界**：兩個 commit：(a) emulator 側（`camwire`、`emulator`、`ball` 指令）＋`test_emucam` 的 emulator 半邊；(b) 主機側 `emucam` 與 `machsel`／`reallive.build` 的串接＋`test_real_camera_fault_emu`。
**回滾**：`git revert`；沒帶 `--camera-fd` 的 emulator 行為逐位元不變（`CHUNK` 切分只在有 `camwire` 時才啟用）。

### P5.4 就緒、梯度、trial

**硬前置**：P1.4、P0.4／P0.6、P3.6、P4.1（見 §0.3）。**第一個動作**：用 `hw-console/tests/test_schemas.py` 確認 hello 頂層未知 key 被接受（Q3）；不被接受就先去 hw-console 開 commit、push、升 pin，再回來。

**`host/modereg.py`（21 行 → ≈ 40 行）**

```python
@dataclass(frozen=True)
class ModeSpec:
    label: str
    homing: bool = False
    stage: str | None = None              # 真機上開啟它的梯度階（None：不是球模式）
    camera: bool = False                  # 需要幀（相機停滯就 Hold）
    needs: frozenset[str] = frozenset()   # 已校準 tier 要的校準步驟（ident/calfile.py:32 STEPS）
    balls: frozenset[str] | None = None   # None：任何球
MODES = {..., "balance": ModeSpec("Balance", True, "S1"),   # S1／S2 由有沒有設定相機決定
         "catch": ModeSpec("Catch", True, "S3", True, frozenset({"level-final","latency","camera"}), frozenset({"golf","pingpong"})),
         "return": ModeSpec("Return", True, "S4", True, frozenset({"level-final","latency","camera","ball"})),
         "rally": ModeSpec("Rally", True, "S5", True, frozenset({"level-final","latency","camera","rally"}), frozenset({"tennis"}))}
```

測試斷言 `needs ⊆ calfile.STEPS`，不留第二份清單。

**新增 `host/safety/ladder.py`（≈ 200 行）**
- `FIRST`、`RUNG`、`max_scale(done)` 從 `host/served/realscripts.py:36-37`、`55-57` 搬來；`realscripts` 改 import（`:136-138` 的訊息一起改）。`tests/test_real_scripts.py:38` 的 `ms = realscripts.max_scale` 要繼續可用，所以 `realscripts.max_scale` 保留為 re-export。
- `Stage` dataclass 與 `STAGES`（§5）；`Stage.checks(summary) -> list[Check]`，`Check` 重用 `ident/calfile.py:39-47` 的型別。
- `Ladder(store: Path | None, machine: str)`：`done(stage, sig) -> float`、`allowed(stage, sig) -> float`、`passed(stage, sig) -> bool`（在 top scale 過，或不分級的階 ≥ 1 次）、`add(Evidence)`；`fcntl.flock` + 原子取代（匯入 P0.1 的 `atomic_write`，不複製）。
- `signature(calib, applied, rig) -> str`（D7）：欄位的 canonical JSON 的 sha256 前 16 hex。

**新增 `host/safety/modegate.py`（≈ 220 行，純函式，無 I/O）**
- `Snapshot` dataclass（kind、rig_kind、rig_ok／why、signed_off、power、lost、lease_holder、page、busy、camera report、ball、applied.done、applied placeholders、tilt_cap、lag_ok、planner_ok、stage_max、ladder 視圖、sig）。
- `snapshot(live) -> Snapshot`（真機版與 sim 版）：sim 回 kind `"sim"`，只檢查 `ball`、`power`、`pose`、`busy`、`tilt_cap`、`planner`，跳過所有校準與梯度規則——**一張規則表，列依 kind 啟用**。
- `report(snap) -> dict`（§4.3）；`require(snap, mode, msg) -> (stage, tier, scale)`：丟 `ValueError`，文字列出**每一個**缺的東西（一行一項）與 hint。
- `rig` 列：比對 `rig.json` 的 `crank_len` 與 `cad/hardware.json:2`；有戳記時再比校準戳記（§10 差異 5）。

**新增 `host/safety/trialmeter.py`（≈ 120 行）**：在看門狗執行緒、`runner.lock` 下以 20 Hz 取樣（姿態、Balance est ok／pos、已看到的幀數、Catch `handed`、Return 擊球與預測落點、Rally 計數），**不在每個 tick 取樣**；`summary() -> dict` 餵 `Stage.checks`。**注意**：取樣只讀欄位，**不得呼叫會規劃的方法**——`catching/offtick.py:76-77` 斷言只有一個執行緒呼叫規劃，看門狗執行緒碰到就會斷言失敗。

**改 `host/served/realdrive.py`（P1.7 搬出來的）**
- `RealLive.trial: Trial | None`；`Trial(mode, stage, tier, scale, t0, secs, record, meter)`。
- `_watch`：`over |= trial is not None and h.t >= trial.t0 + trial.secs`。
- `hold(why)`：`done` 涵蓋腳本情況（如原本）或 trial 到時；有 trial 且有 record 時，`ev = Evidence(… ok = all(c.ok for c in stage.checks(meter.summary())))` → `live.ladder.add(ev)` → 廣播 `{type:'trial', …}` 與 `readiness`。
- **證據只在錄製檔寫完之後才加**：`host/served/realrecord.py:144-156` 的 `save_soon` 加 keyword 參數 `on_saved: Callable[[dict], None] | None`，在 `told`（`:147-151`）成功取得 `f.result()` 後呼叫；這樣證據一定指向存在的 run。`realrecord.py` 在 closure 外，156 行，加完仍 ≤ 300。
- **先查證**：`Recording` 的 `document(...)` 把 `meta.kind` 寫成 `"script"`（`host/served/realrecord.py:104` 附近），`hwcrun.write` 會用 robot 文件驗證。trial 的錄製要把 `meta.kind` 改成可帶 `"trial"`，並確認 `hwc.run/1` 檢查不拒絕。若 hwc 拒絕，沿用 `"script"` 並把 `meta.trial` 放進 `meta`（`meta` 是自由欄位）。

**改 `host/served/realframe.py`（81 行 → ≈ 100）**
- hello：`modes=[{name,label} for … in modereg.MODES]`（P1.4）＋ `readiness=modegate.report(...)`。
- frame：`host.readiness_rev`、`host.trial`，與新 helper `host/modeframe.py` 的 `mode_keys(h, spec)` → est／catch／ret／cam／tiltMax（搬自 `host/report.py:214-238`，`report.frame` 也呼叫它）。
- `modeframe` 以 `sys.modules.get("host.catch")` 等解析模式類別；沒 import 過的模組不可能有實例，所以 realframe 不引入重 import。`hostframe.mode_keys` 要求 key 集合完全等於 `MODE_KEYS`（`host/hostframe.py:86-91`），所以 est／catch／ret 走 `no_mode(**running)`（`:94-96`）；`cam`、`tiltMax` 不在 `MODE_KEYS`，直接加進 `out`（像 `host/report.py:232-236`）。

**sim 對等（`host/live.py`／`host/commands.py`）**：sim 的 `mode` 動詞接受 `secs`、`record`；`secs`：session 在 `t0 + secs` 回 Hold（`commands.power` 附近一個檢查，`host/commands.py:146` 設計稿給的行號，本輪未重讀）；sim 也廣播 `readiness`。

**測試**

- 新增 `tests/test_modegate.py`（< 1 s，表驅動，不載模擬器），列：
  1. 扁平 felix 式校準（無 steps）→ 沒相機時 balance 只開 S1；catch 的 missing 含 `step:level-final`、`step:latency`、`step:camera`、`ladder`；
  2. crank-level rig → 每個 homing 模式都缺 `rig`；
  3. `crank_len` 108.6 對 rig 68.8 → `rig_mismatch`；
  4. 相機停滯或慢 → 球模式缺 `camera`；
  5. 球 golf → rally 缺 `ball`；
  6. `stage_max S1` → S2+ 缺 `stage_max`；
  7. sim kind → 無校準與梯度列；
  8. `modereg` 的 `needs ⊆ calfile.STEPS`。
- 新增 `tests/test_ladder.py`（< 1 s）：`max_scale` 與舊值相同（0 → 0.25、0.25 → 0.4、0.4 → 0.64、0.64 → 1.0）；證據跨 `Ladder` 實例保存（tmp_path）；簽章變了舊證據看不到；emu 證據永不開真機階；兩個行程同時 `add` 都保留（flock）。
- 改 `tests/test_real_scripts.py`：從 `ladder` 匯入（保留 `realscripts.max_scale`）。
- 新增 `tests/test_modeframe.py`：sim `report.frame` 的模式 key 在每個模式跑 2 s 後與搬移前的 dict 相同（用 simhash 的 session 建構）。
- **改 `tests/test_real_live.py:45`**（模式清單改成與 `modereg`／hello 一致）與 **`:89`**（real frame 多出的 `host` key 集合現在多了 `readiness_rev`、`trial`，期望集合要改；**本輪沒有跑，無法確認這條斷言今天是否通過**，這是 Q12）。

**驗收**：`grep -rn "FIRST_SCALE\|RUNG =" host/` 恰一個定義；emu 伺服器上 `uv run python -m host.client hello | jq .readiness` 顯示 S1、S2 列；frame 位元率增加 ≤ 5 %（readiness 不在 frame 裡）。
**commit 邊界**：三個 commit：(a) `modereg`＋`ladder`＋測試（無行為變化）；(b) `readiness`＋`modeframe`＋`realframe`／`report` 的 hello／frame 變更＋測試；(c) `trialmeter`＋`realdrive` 的 trial＋`realrecord.save_soon`。
**回滾**：`git revert`；`ladder.json` 是加法，刪檔或忽略即可。

### P5.5 真機 S1 與 S2：經擁有者與動詞表

**新增 `host/served/realmodes.py`（≈ 200 行）**

```python
def start(live, page, msg: dict) -> None:
    """{type: mode, mode, secs, scale?, record?, base?}：除非 readiness 說 ok，否則拒絕（ValueError，什麼都沒改）。"""
    # 1 idle → live.hold(); return
    # 2 Run／Go 正在跑 → 拒絕（"Stop it first"）；球模式之間可互換（都繞 home、都已認證）
    # 3 stage, tier, scale = modegate.require(modegate.snapshot(live), mode, msg)
    # 4 secs 必填且 0 < secs ≤ TRIAL_MAX；base 只給 balance；record 名稱驗證（realrecord.NAME，realrecord.py:49）
    # 5 target = PLAN[base] 或 p.home；way = s.way_home(certified worker plan)（如 realscripts.start，host/served/realscripts.py:144）
    # 6 ctx = modectx.from_real(live, scale)；new = automodes.build(ctx, mode, way)    # 在鎖外
    #   base != home 時 ctx 以 replace(home=target)
    # 7 rec = Recording(...) if msg.record；realdrive.drive(live, page, new, rec, since, rebase=True, trial=Trial(...))
    # 8 s.mode = mode；s.log.add("mode", mode=…, stage=…, scale=…, secs=…)
def aim(live, msg: dict) -> None   # {type: return|rally}：aims.return_aim／rally_aim（真機拒 offset）；執行中的模式經 start() 重進
```

`Return` 與 `Rally` 的 `base` 必須等於 sheet 原點（`host/returner.py:83-84`），所以 `base` 選項**只對 balance**，其他模式永遠用 home。

**新增 `host/aims.py`（≈ 80 行）**：`RETURN_AIM`／`RETURN_RANGE`、`RALLY_AIM`／`RALLY_RANGE`（搬自 `host/returner.py:58`、`host/commands.py:81`、`host/rallylive.py:33-34`）；`return_aim(old, msg) -> dict`、`rally_aim(old, msg, *, offset_allowed) -> dict`。`host/commands.py:aim`（`:84-97`）、`host/rallylive.py:configure`（`:56-62` 的驗證迴圈）改呼叫它；`host/report.py:200-201` 讀它。**舊名稱保留 re-export**（`returner.AIM`、`rallylive.AIM`、`rallylive.RANGE`、`commands.AIM_RANGE`），因為 `host/live.py:80`、`tests/test_host_rally_live.py:29`、`116`、`130`、`host/report.py:200-201` 與 `web/control/ret/card.js:41` 的註解都用這些名字。

**改 `host/served/realcmd.py`**（97 行）
- `mode` 分支（`:72-76`）改呼叫 `realmodes.start(live, page, msg)`；新增 `return`／`rally` 分支呼叫 `realmodes.aim`；新增 `readiness.get`（免費，回 readiness 給該頁）與 `ladder.status`（免費，hub 讀 `ladder.json` 回傳；client 不讀檔）。
- 刪 `record` 分支與 `record()`（`:81-82`、`89-97`，D13）；`script` 接受 `record` 欄位（`realscripts.start(..., recording)`，`host/served/realscripts.py:125-146` 已支援）。
- `host/policy.py`：`KINDS` 刪 `record`（`:49`）、`REAL_POLICY.drives` 的 `| {"record"}`（`:35`）刪除，加 `readiness`、`ladder` 列（在 `host/verbtable.py` 做，不碰 `policy.py`）。`host/client.py:194-196` 的 `Client.record` 刪除，`tests/test_real_scripts.py:97-108` 的 `cl.record(...)` 測試改成 `script` + `record` 欄位。

**改 `host/served/realframe.py`**：hello 加 `ret`／`rally` 區塊（共用 `aims`，對照 `host/report.py:200-201`）。

**改 `host/served/reallive.py` 與 `host/served/realsession.Session.open`**
- `RealLive` 新增 `applied`（P3.6 的 `load_applied(calib_path)`；扁平檔回空 `Applied` 且 `legacy=True`——**不得**走 `ident/apply.py:58-60` 的 `_kind(path)`，那會在扁平檔上丟 `KeyError`，§10 差異 1）、`ladder`、`return_aim`、`rally_aim`、`rally_cam`、`motion_planner`（`Motion(rig, RATE).planner`，在 `build()` 中、`start()` 之前建，仿 `host/served/realtwin.py:home_plan` 的做法）、`stage_max`。
- `Session.open(prepare=True)` 在連線前擬合 `lag(ball, applied.servo, applied.j0)`（簽名 `evals/scenarios.py:84`）。

**client**（子命令由 12 的目錄自動產生，**不新增 `host/client/modes.py`**；00-R5）

```
uv run python -m host.client --hub real mode balance --secs 20 [--scale 0.25] [--record NAME] [--base K]
uv run python -m host.client --hub real readiness [MODE]   # 與頁面同一份文件（readiness.get）
uv run python -m host.client --hub real ladder             # ladder.status：各階證據、簽章、allowed scale（hub 讀檔）
uv run python -m host.client --hub real return --distance 1000 --azimuth 180 [--height 0]
```

**頁面**（`web/control/modebar.js` 來自 P1.6；新增 `web/control/preflight.js`，≈ 160 行）：見 §7。推薦選項 C：在真機／emu 上按模式 → 開預飛卡，逐字顯示 `readiness.modes[m]`（缺項、階、tier、允許的 scale、tilt cap）＋ secs／scale／record 輸入＋ Start；Start 送 `mode` 訊息。卡片本身**沒有任何規則**。sim 上按下去立即送，如今天。`web/control/main.js` 已滿 300 行，所以 P1.6 的 `modebar.js` 抽出是前置；沒做完 P1.6 就不動頁面（P5.5d 後移）。

**測試**

- 新增 `tests/test_real_modes_emu.py`（emu，lane n=2，≈ 60 s），經 `RealLive` 與測試用 emit（與頁面同一路徑）：
  1. `test_mode_without_secs_refused`：訊息含 "secs"；
  2. `test_s1_trial_done_writes_evidence`：10 s trial + record → `ended done`、證據 ok、tmp 的 `ladder.emu.json` 有 S1 條目；姿態在 home 的 1.0 mm／0.3° 內（舊 `test_real_emu` 的數字）；
  3. `test_s2_ball_held`：EmuCam，球放 (20, 0) mm → 5 s 內估計在 `SETTLE_MM` 5.0 mm 內，並維持到 30 s trial 結束（scale 0.25）；有看到的幀 ≥ 95 %；tick overrun < 1 %；
  4. `test_scale_above_allowed_refused`：已完成 0.25 時要 0.64 → 拒絕，訊息含 allowed scale；
  5. `test_lease_lost_holds_no_evidence`：另一頁取走租約 → Hold，trial `ended` ≠ done，無證據；
  6. `test_stop_ends_trial_stopped`。
- 新增 `tests/test_aims.py`：只有一張範圍表；真機拒 `offset`；sim hello 的範圍等於 `aims`。
- 改 `tests/test_real_live.py`：hello 有 `readiness`、`ret`／`rally`（`:90` 的 `set(sh) - set(rh) == {"ret","rally","sim"}` 要改成 `{"sim"}`）。
- 新增 node 測試 `tests/preflight.test.mjs`（`sh tools/node-test.sh tests/preflight.test.mjs`）：缺項依主機順序、用主機的文字渲染；`ok:false` 時 Start 停用；送出的訊息等於 `{type:'mode', mode, secs, scale, record}`；模組內沒有規則常數（對 0.25、1.6、300 的 grep 是一條測試斷言）。
- 刪：`tests/test_real_scripts.py` 內舊 `record` 訊息的測試（改成 `script` + `record`）。

**emu 優先驗收**（任何實機之前）：上列測試在 felix 綠；同一個 S1→S2 序列用 `host.client` 對 `host.server --machine emu --camera emu` 手動跑一次，playground 同時觀看；頁面與 client 看到同一個 readiness rev。

**commit 邊界**：(a) `aims`＋re-export＋`test_aims`；(b) `realmodes`＋`realcmd`＋`reallive`／`realsession` 欄位＋`host/verbtable.py` 的 `mode` 欄位、`readiness.get`、`ladder.status` 列＋`test_real_modes_emu`（CLI 隨列自動出現）；(c) 頁面 `preflight.js`＋`tests/preflight.test.mjs`（原 (d)；原 (c) 的手寫 client 作廢）。
**回滾**：`git revert`；營運上把 `--stage-max` 降到 S0（見 §11）。

**實機門檻 H-S1、H-S2：見 §12。**

### P5.6 `"wall"` 離 tick 模式，與真機規劃器

| 項目 | 內容 |
|---|---|
| 改 | `catching/offtick.py`（214 → ≈ 250）、`catching/offwire.py`（293，**加完要拆**）、`host/retlearn.py`（170）、`host/server.py`、`host/modectx.py` |
| 新增 | `catching/offasync.py`（把 `call_async`／`Pending` 放這，避免 `offwire.py` 超過 300 行） |

**`catching/offtick.py`**
- `MODES = ("proc", "model", "wall")`（原 `:34`）；`offtick(mode)` 的驗證（`:53-54`）自動涵蓋。
- `wall` 下 `_call`（`:74-98`）：送出並記下 `out`，**不呼叫 `reply`**（略過 `:95` 與 `:96` 的 `o["waited"] += out["rtt"]`，因為 `out["rtt"]` 要到 `_back`（`:100-104`）才有——這是 `wall` 必須特別處理的 KeyError 風險）；`waited` 維持 0。
- `_take(t)`（`:106-130`）在 `wall` 下先做：`if out["msg"] is None: if not o["conn"].poll(0): return; self._back(out, o["conn"].recv())`，然後沿用既有的 late（`t > due`，`:116`）與 stale（`gen` 或被取代的欄位，`:120-130`）規則。`model` 專用的 `t < out["at"] + out["rtt"]`（`:112`）不套用到 `wall`。
- worker 死亡：`poll`／`recv` 的 `EOFError`／`OSError` → `_lost("dead")`，下一次 `_call` 由 `worker()` 重新啟動（`:86-88`）；**永不丟進 tick**。

**`host/retlearn.py:80-104`**：`wall` 下改用 `offasync.call_async(learned, args) -> Pending`，`_learnt` 輪詢 `Pending.ready()`；規則與規劃相同（late／stale）。

**`host/server.py:129-131`**：`offwire.prestart()` 也在真機啟動，條件是有任何球模式可用（`--camera` 不是 none）；`modegate.planner` 在 "plan" worker 回應過暖機呼叫後才 ok。

**`host/modectx.from_real`**：`offtick = "wall"`。

**測試**

- 新增 `tests/test_offtick_wall.py`（pytest，≈ 5 s，不載模擬器），stub worker 30 ms 後才回：`test_call_returns_in_under_1ms`、`test_result_applied_at_first_take_before_due`、`test_arrival_after_due_counted_late_not_applied`、`test_rearm_between_call_and_arrival_counted_stale`、`test_killed_worker_is_lost_dead_no_exception`。
- 新增 `tests/test_real_catch_emu.py`（emu，lane n=2，≈ 90 s）：EmuCam、Catch trial、5 次 `ball drop`（高 200 mm，隨機 ±30 mm，seed 1）：接住並持 3 s 的次數 ≥ 4；基準先量 sim 同樣落球，驗收為 emu ≥ sim − 1；tick p99 ≤ 1.5 × S1 trial 的；late + stale ≤ 15 % 的規劃。

**驗收（felix，emu）**：以上；另量 `_call` 送出成本（`Wire.dumps(state)` 的 pickle，`catching/offtick.py:91`，在 tick 執行緒上）p99 < 0.3 ms；**若 ≥ 0.3 ms，送出改到 helper 執行緒**——這是**驗證閘**，今天沒有量測。
**commit 邊界**：(a) `wall` 模式＋`offasync`＋`test_offtick_wall`（sim 行為不變，`test_offtick`／`test_return_offtick`／`test_rally_offtick` 綠）；(b) `server.py`＋`modectx`＋`test_real_catch_emu`。
**回滾**：`git revert`；`proc`、`model` 沒動，sim 仍用 `model`。

**實機門檻 H-S3：見 §12。**

### P5.7 真機的 Return 與 Rally（S4、S5）

| 項目 | 內容 |
|---|---|
| 改 | `host/served/realmodes.py`、`host/rallylive.py`（`carry` 用 `live.rally_cam`）、`host/served/realframe.py`／`host/modeframe.py`（frame 的 ret／rally 狀態） |
| 新增 | `tests/test_real_return_emu.py`、`tests/test_real_rally_emu.py` |

- `return`、`rally` 經 `start`；`aim` 以同一個 trial 的剩餘 `secs` 重進執行中的 return／rally，並用已認證的 way home（如 sim 的 `configure`，`host/rallylive.py:63-72`，但不走 `live._set_mode`／`live.certifier`）。
- 真機 Rally：`ctx.set_wall = None`（D9）；belief 用 `rallylive.setup(rally_aim)`（`host/rallylive.py:41-43`）＝使用者貼好的牆（rally 步驟的輸入）。
- **測試**
  - `tests/test_real_return_emu.py`（emu，lane n=2，≈ 120 s）：`ball throw` 5 次（預設 throw）→ ≥ 3 次擊球且主機預測落點在 300 mm 內；先量 sim 基準，驗收為相對值。
  - `tests/test_real_rally_emu.py`：**先查證**——emulator 的 plant 沒有牆，除非在 emulator 行程內呼叫 `plant.set_wall`（`plant/plant` 的方法，sim 用法見 `host/rallylive.py:49`）。做法：emulator stdin 新增 `ball wall <distance> <azimuth>`（只在 emulator 行程內設牆）；主機側 ctx 維持 `set_wall=None`。驗收：emu + tennis 的 streak ≥ 3。
- **commit 邊界**：(a) Return；(b) Rally。
- **回滾**：`git revert`，或降低階上限。

**實機門檻 H-S4、H-S5：見 §12。**

### P5.8 bring-up 的 hold 餵校準步驟

與 P3.4、P4.3 協調，不新增機制：

- `ident/step_level.py:22-25` 的 RECIPE 期待 `<dir>/runs/hold_{tag}_<k>.npz`，內含 `t`（從放球算起的秒）、`cmd`（n×6 setpoint）、`est_pos`、`est_vel`（n×2）、`trim`（6）。P4.3 的 `tape_export` 加 `hold`（從 `base = k` 的 balance trial 的 tape 匯出）。
- **錄製動詞是 `calrun.record{step:"level"|"level-final", base:K}`**（P3.5c，13 §B；舊稿的「P3.4 的 `cal.level record K`」不存在於目錄，作廢），它呼叫 `realmodes.start(mode=balance, base=K, record=hold_<tag>_K, tier=bring-up)`。
- **先查證**：RECIPE 說 `t` 是「從放球算起」；真機上「放球」不可直接觀察。提案：`t0` 取第一個「看到球且 |v| < 20 mm/s」的幀；使用前先對照 sim 的 `hold_job`（`ident/step_level.py:28-32`）與 `ident` 分析容忍度。
- 測試：新增 `tests/test_hold_export.py`：sim 的 base 3 Balance trial tape 匯出的 npz，`step_level` 讀出的檢查與 sim `hold_job` 輸出相同，`cmd` 差 ≤ 1e-6。
- **驗收（可量測）**：(1) emu：`cal record level --base 0..n-1` 全部錄完後 `cal step level` 判定 `done`，且每個 base 的 `est_pos` 收斂 rms 與 sim `hold_job` 同 base 的結果差 ≤ 0.5 mm；(2) 真機（H-S2 之後、使用者在場）：同樣流程由 tape 匯出的 hold npz 讓 `step_level` 判定 `done`，擬合的 trim 與 sim 擬合的差在 `ident/step_level.py` 的容差內，並把兩組數字寫進 `docs/bringup.md`。
- 回滾：`git revert`；錄製失敗不改 store（`calrun.step.run` 才寫）。

### P5.9 文件（不新增檔案）

- 重寫 `docs/bringup.md` 的真機章節：S1–S5、trial 動詞、`ladder.json`、`--stage-max`。
- `docs/entrypoints.md`：`host.client mode／ready／ladder／aim` 列。
- `CLAUDE.md` 指令表：各一列；`docs/architecture.md`：`ModeContext` 接縫。
- 驗收：P4.5 的 `test_no_orphan_entrypoints` 通過。

---

## 7. playground 版面選項（U7 的一部分；展示草圖，由使用者挑）

三個選項都只渲染 `readiness`、只送共用的 `mode` 訊息，差別在 trial 參數與缺項清單放哪裡。

| 選項 | 長相 | 優點 | 缺點 |
|---|---|---|---|
| A 灰掉的藥丸＋提示 | 既有 mode 列；`ok:false` 的模式灰掉，hover／長按顯示 `missing[]`；secs／scale／record 在列下的小排 | 改動最小 | 手機上 tooltip 很差（phoneShell）；trial 輸入與模式分離 |
| B 階梯條 | 模式列旁邊 S1–S5 晶片（已過／目前／鎖住），各自顯示最佳 scale 與次數；點晶片看證據與缺項；模式藥丸跟著晶片 | 一眼看出進度；符合「階」的心智模型 | 占螢幕；與藥丸列語意重複 |
| **C 預飛卡（推薦）** | 真機／emu 上按模式 → 開卡：檢查清單（每個缺項用主機的話與 hint）、階與 tier、允許的 scale、tilt cap（度）、secs／scale／record 輸入（預設值來自 readiness）、Start；機器藥丸裡有一個階晶片（P1.6）。sim 上按下去直接動作 | 每次真機啟動都是刻意、有界的 trial；卡片就是 `host.client readiness`＋`mode` 的 GUI（`readiness.get`，12 §3.1）；手機可用 | 真機上多一次點擊（刻意的） |

---

## 8. 與其他工作流的介面

| 工作流 | P5 需要它什麼／給它什麼 |
|---|---|
| P0 | P0.4 sign-off 紀錄（`signoff` 列）；P0.6 戳記（`rig` 列）；P0.1 的 atomic write + flock（`ladder` 重用） |
| P1 | P1.2 動詞表列（12 §3）：`mode{secs,scale,record,base}`、`return`、`rally`、`readiness.get`、`script{record}`，移除 `record`（`ladder.status` 由 P5.4 加）；P1.3 租約與 client 套件；P1.4 modereg 單一清單＋readiness 骨架（P5.4 擴充）；P1.5 hello `kind`；P1.6 `modebar.js`、機器藥丸；P1.7 `--rig`（crank-level 的拒絕）；P1.8 移除 `realconsole`（`Session.set_mode` 可刪）；P1.10 單一擁有者，**任何 H-S 門檻之前必須完成** |
| P2 | 影子孿生比對指令與量測的動作；有球時影子沒有球（P2 不涵蓋）。P2 殘差在試驗卡片可顯示，但**不是**本設計的通過標準（日後可加進 `STAGES.checks`） |
| P3 | P3.3 `camd:` `RemoteSensor`（`vision/remote.py`；傳輸必須達到 ready−t p95 ≤ 30 ms，否則 readiness 說 `camera slow`）；P3.9 `host/applied.py`：`load_applied(path)`（扁平 → 空殼、`legacy`）、`sensor_options()`（`stamp_lag` 取自 latency 步驟，今天 `vision/cli.py:24` 預設 0）、`camera(Camera)`、`ball(b)`、`servo`／`j0`；P3.5c `calrun.record{step:"level"|"level-final"}` 呼叫 `realmodes.start` 做 hold（13 §B） |
| P4 | P4.1 `paths.state("ladder.json")`（felix 上 `~/sp2-state` 今天不存在）；P4.2 部署樣板帶 `--stage-max`、`--camera`、`--ball`；P4.3 帶幀的 tape（證據指向 tape）與 `tape_export hold` |

---

## 9. 未知項與閘（每項都有動工前要做的事）

| # | 未知項 | 影響步驟 | 動工前的查證 |
|---|---|---|---|
| 1 | `host.world.ball` 在 emulator 內（`runner=None`、內層 plant、powered=False）是否可用 | P5.3 | 讀 `host/world.py:26-46`、`host/pitch.py`，在 emu 上手動 `ball drop` 驗證，結果寫進 commit message |
| 2 | emulated G474 時鐘與 plant 時間的關係，與 θ 映射 | P5.3 | `test_emucam` 量 `ready − t`（1 ms 內） |
| 3 | `OffTick._call` 在 felix 上的送出成本 | P5.6 | 量 p99；≥ 0.3 ms 就改 helper 執行緒 |
| 4 | level hold 的「放球」t0 | P5.8 | 對照 `ident/step_level.py:28-32` |
| 5 | 動作空間是否認證 Balance 在非 home 的 base 上的傾斜 | P5.5 | 否的話，`PLAN[k]` 的 hold 用 `min(cap_home, BRINGUP)`，並在 `space/` 加檢查 |
| 6 | 那顆 UVC 相機是否就是裝在板下那顆 | P3、P5 | **實體確認，使用者**。`felix: system_profiler SPCameraDataType` 只列出一顆 UVC（"DECXIN CAMERA"，設計稿的結果；本輪沒有重跑，標為沿用設計稿） |
| 7 | 真機上有沒有模式讀 `p.visual`（sim 的暖機 `automodes.py:24-25`） | P5.1 | 真機 `ctx.warm = None`；grep 確認沒有模式在真機讀 `p.visual` |
| 8 | `Recording` 的 `meta.kind` 與 hwc.run/1 檢查 | P5.4 | 見 P5.4 的先查證 |
| 9 | simhash 的非 balance 模式是否同步建好 | P5.0 | 見 P5.0 的先查證 |
| 10 | hwc 是否接受未知頂層 hello key（Q3） | P5.4 | `hw-console/tests/test_schemas.py` |
| 11 | `tests/test_real_live.py:45`、`:89` 今天是否通過（Q12） | P5.4 | P5.4 本來就要改；先在 felix 以 lane 跑一次單檔看基準 |

---

## 10. 與設計稿的差異（以程式為準）

1. **扁平校準檔在 `Applied.load` 更早就炸**。設計稿說 `calfile.py:54-55` 在缺 `steps` 時丟例外；實際 `ident/calfile.py:54-55` 是 `Outcome` 的欄位定義（docstring 在 `:52-53`），與拒絕無關。實際：`ident/apply.py:146-148` 的 `_kind` 做 `json.loads(...)["kind"]`，扁平檔**先在這裡 `KeyError`**，到不了 `CalFile`；`CalFile` 自己的拒絕在 `ident/calfile.py:112-114`。結論不變（主機端載入器要把扁平檔對映成「沒有擬合」），但載入器不能重用 `Applied.load` 的前兩行。
2. **emulator 的 `rig.world.p` 是 `MujocoPlant` 包裝，不是 `plant.plant.Plant`**（`host/emu/plants.py:59-65`，`host/emu/rig.py:59`）。`Sensor.drawn`（`plant/sensor.py:68`）與 `world.ball` 要的是內層 `.plant`；`--plant crude`（`host/emulator.py:152`）沒有內層。設計稿的 `CamWire(plant, …)` 沒說清楚。
3. **幀的順序不是字面上的「與 sim 相同」**。sim：tick → plant 步進 → `_post` 的幀（`host/runner.py:85-90`）；真機設計：status → poll → `host.frame` → `host.tick`。對模式等價（幀都在下一次 `pose` 前處理，`Host.frame` 夾時間，`host/host.py:226-229`），但文字上不能寫成鏡射。
4. **`host/served/realframe.py:25` 有三個模式（idle／move／script），`tests/test_real_live.py:45` 斷言兩個**——設計稿已指出；我多找到 `tests/test_real_live.py:89` 的 frame 差集斷言，P5.4 加 `host.readiness_rev`／`host.trial` 會讓它斷掉，要一起改。
5. **曲柄不一致的解法是「重建」，不是「重匯 STEP」**。`twin/build.py:129-131` 在建置時用 `cad/hardware.json` 的 `crank_len` 加長曲柄（`twin/crank.py:3-15`），`web/assets/rig.json`（mtime 11-27 00:19）早於 `cad/hardware.json` 的最後一次 commit（11-27 13:01），所以是 stale 的建置產物；oscar 與 `felix:` `~/deploy/sp2-live` 都是 68.8。設計稿的 U4／U5「STEP 重匯或重建」中，**重建（`npm run build`，felix 用 `sh tools/run.sh`）就夠**，STEP 重匯是日後刪掉 `crank_len` 的事。另外 felix 的校準檔 `meta` 只有 `signed_off`／`measured`／`note`／`reference`，**沒有機器可讀的 `crank_mm`／`rig_sha`**（`felix:` 讀到的 key），P0.6 規定舊檔沒有戳記只發警告，所以 readiness 的 `rig` 列要直接比 `rig.json` 與 `cad/hardware.json`，不能只靠戳記。
6. **`--camera` 在真機上今天不可用**。設計稿說「`--camera` is honoured on real（today `Live.pick_camera` takes it for the sim only）」，實際更糟：`pick_camera` 在 `server_cli` 之前把 `--camera` 從 argv 刪掉並用只認 `sim|usb|video` 的 `cli.parse` 檢查（`host/server.py:125`、`host/livestate.py:40-47`、`vision/cli.py:27-35`），所以真機帶 `--camera emu`／`none` 會直接被拒。P5.2 的旗標改法見該步驟。`tests/test_calib.py:86`、`tests/test_vision_live.py:57-60` 限制了 `server_args` 與 `pick_camera` 的簽名。
7. **`reallive.build` 沒傳 `ball` 也沒傳 `emu`**（`host/served/reallive.py:280`）。D8 的 `--ball` 需要 `server_cli` → `build` → `Session.open(ball=…)` ＋ emu 的 `launch(ball=…)` 一路貫通；設計稿只寫了旗標。
8. **`offtick` 的 `_call` 在 `wall` 模式有一個潛伏的 KeyError**：`catching/offtick.py:96` 的 `out["rtt"]` 在 `_back`（`:100-104`）之前不存在；設計稿的「`waited` stays 0」要明確跳過那一行。另外 `:77` 的單執行緒斷言會在 `trialmeter` 從看門狗執行緒呼叫規劃方法時失敗（P5.4 已加規則）。
9. **`offwire.py` 已 293 行**（`wc -l`），設計稿把 `call_async` 加在其中會超過 300；改放 `catching/offasync.py`。
10. **設計稿的 `commands.power` 的 `secs` 檢查行號（`host/commands.py:146`）與 `plan_delay` 的行號（`host/catchspec.py:18`、`host/returnbits.py:32`）本輪沒有重讀**，標在對應步驟裡；實作時以實際位置為準。
11. **closure 為 159 檔**：本章作者沒有重跑 `closure()`（理由見 §2.1）；每個 commit 的 lint 會驗。

---

## 11. 風險與回退

| 風險 | 影響 | 緩解 | 回退 |
|---|---|---|---|
| 離 tick 送出（pickle）佔 tick 執行緒數 ms | tick 逾時、G474 對靜默 250 ms 報 fault | P5.6 量測（p99 < 0.3 ms 閘）；否則 helper 執行緒 | `--camera none`＝沒有球模式，不會觸發規劃；或 `--stage-max S1` |
| 相機傳輸太慢 | 球模式不能用 | readiness `camera slow` 擋 S2+；以量測為準，不假設 | 不給 `--camera` |
| emulator 相機與真相機不同（沒有影像路徑） | emu 綠但真機視覺有問題 | P5.3 只驗控制時序與邏輯；視覺在 P3（`test_vision_live`、latency 步驟）驗 | — |
| 梯度門檻沒有資料 | 太鬆或太緊 | 標為提案（U8）；一張表；`--stage-max` 為硬上限 | 調表即可，不改邏輯 |
| Return 在真機上線上調 host trim（level 學習） | 真機 trim 被動態改 | 屬模式自己的行為（`host/level.py` 在 closure 內，不動）；不持久化；P3 負責校準寫入 | 離開 Return 即停止 |
| 每次校準變動都使證據失效 | 重爬梯度 | 簽章排除 `zero`（D7）；梯度視圖把舊證據灰顯並標「sig changed」 | — |
| 一個 server 一種球，S5 不方便 | 換球要重啟 | D8：驅動器關閉後以 `--ball tennis` 重啟；替代方案（開啟時準備多顆球）成本未量 | — |
| `realdrive` 搬移造成看門狗行為改變 | 安全函式出錯 | 搬移在 P1.7 是單獨一個行為不變的 commit（10-C9），`test_real_live`、`test_real_scripts`、`test_real_emu` 全綠才進後續；P5.2 只加檢查 | `git revert` |
| `host/live.py` 300 行貼頂 | 超行數被 `test_repo_rules` 擋 | 淨變動 ≤ 0 的寫法（P5.1）；驗收含 `wc -l` | — |
| closure 檔被誤改 | 簽章作廢（`tools/closure-guard.py:1-8`） | 每個 commit 的 lint 第三步 | `git revert`；絕不在非蓋章日加 `--stamp-day` |
| 實機誤升階 | 掉球、撞擊 | `--stage-max`（部署預設 S1）＋預飛卡＋每階由使用者執行 | 把 `--stage-max` 降回 S0 並重啟（驅動器關閉） |

**營運上的總回退順序**：(1) 把 `--stage-max` 降到 S0 → 模式動詞全被 `readiness` 拒絕，等同今天的「只有 idle」；(2) 不給 `--camera`；(3) `git revert` 對應步驟的 commit（每步獨立，P5.1 是最底層，P5.2 以後依賴它，依相反順序 revert）；(4) 刪 `~/sp2-state/ladder.json`（或忽略）。

---

## 12. 需要使用者在場的實機步驟

> agent 不下單、不碰實機、不上電。以下每一步都是使用者的行動；agent 只負責在 felix 上做唯讀確認與讀回結果。**任何 H-S 門檻之前，P1.10（單一擁有者 `com.stewart2.real`）必須已完成。**

| 門檻 | 前置條件 | 使用者做什麼 | agent 做什麼（唯讀） | 通過標準 | 通過後 |
|---|---|---|---|---|---|
| **H-S1**（Balance，無球、無相機） | P5.1–P5.5 在 emu 全綠；平台已組裝（rig `platform`，不是 crank-level）；`npm run build` 後 `rig.json` 的 `crank_len` 與 `cad/hardware.json:2` 一致（U4／U5）；sign 已實體量測並簽核（今天 felix 檔案寫著 sign NOT measured）；供電手在位；部署帶 `--stage-max S1` | ① Enable；② 下 `host.client mode balance --secs 10 --record h-s1-1`（或在預飛卡按 Start）；③ 看板面先到 home 再調平；④ Hold；⑤ 讀 `host.client ladder` | `felix:` 讀 `~/sp2-state/ladder.json`、錄製檔、`launchctl list` 確認只有一個擁有者 | S1 的檢查全過（§5） | 部署升到 `--stage-max S2` **只憑使用者的一句話** |
| **H-S2**（Balance 有球） | H-S1 通過；P3 的 `camd:`相機可用；readiness 顯示相機 live 且 ready−t p95 ≤ 30 ms；`level-final` 未完成時走 bring-up tier（上限 0.5 × cap） | 手放球；scale 0.25、20 s；再看 `ladder`；level hold 用 `cal record level --base K`（`calrun.record{step:"level",base:K}`，P3.5c，13 §B；內部即 `mode balance --base K --secs 3.4 --record hold_level_K`，驅動七次） | 讀證據與 tape | S2 的檢查全過 | 依 `RUNG 1.6` 逐級加 scale |
| **H-S3**（Catch） | S2 在已校準 tier 以 1.0 通過；規劃行程暖；球 golf／pingpong | 手投落球，**先 100 mm 再 200 mm**，scale 0.25 | 讀 `late`／`stale`、tick p99 | ≥ 1 次 hand-off 且持到結束 | 使用者決定是否進 S4 |
| **H-S4**（Return） | S3 過；`ball` 校準步驟完成；擋網就位 | 使用者的投球裝置；第一次 trial 60 s | 讀預測落點 vs 實際 | ≥ 1 次擊球、預測落點 300 mm 內（**代理指標**） | 使用者決定是否進 S5 |
| **H-S5**（Rally） | S4 以 tennis 過；`--ball tennis` 重啟（驅動器關閉）；貼好牆（±5 mm，bringup 第 11 列） | 擋網、貼牆、投球 | 讀 streak | streak ≥ 3（bring-up tier）或 ≥ 10（已校準） | — |

另外兩件**純使用者決定、不屬於程式**的事：U7（§7 的頁面版面）與 U8（S2–S5 的 tilt cap 與何時開始，門檻是提案）。其餘技術選型本章已定。
