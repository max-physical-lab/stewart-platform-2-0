# 01 — 現況盤點（Stewart 2.0 統一計劃，唯讀階段）

> **整合勘誤（2026-11-28，優先於本章其餘內容；見 [00-README](00-README.md)）**：本章是 `3ba6e417` 的**現況快照**，事實不改；設計結論以 00-README 與各章為準。後續變更：stamp-day 項（§19 H-6、§16 P5-3）併入 13 §C（00-R30）；plist 政策統一為 `KeepAlive{SuccessfulExit=false}`（00-R17）；環境變數與部署指令以 07 §8 為準（00-R21）；`legs-apart` 改名 `crank-level`、`tapstat` 統一為 `tapestat`（00-R22、00-R23）。

基準：oscar `main` = `3ba6e417`（2026-11-28）；felix 主 checkout `7fb8fb62`；felix `~/deploy/sp2-live`（playground）`56a18328`（2026-10-30，落後 308 commit）；felix `z-wt` `004825d7`（bench-108，已是 main 祖先）；felix `board-wt` `d4c6ee71`。本檔只盤點「使用者現在實際體驗到的系統」，每項附證據、重複、孤兒、bug、命運（keep / merge into / delete → 工作流 P0–P5）。

## 0. 閱讀方式

**證據標記**
- ✔ = 本階段我親自重讀程式碼／跑唯讀指令驗證。
- ◇ = 取自主題分析與事實查核（T1–T11、S1–S4），未重讀；行號可能差 1–3 行，動工前重核。
- 「未驗證」= 明確列在 §19，動工前必須先做的 spike。

**工作流（命運欄指向）**
| 代號 | 名稱 | 一句話 |
|---|---|---|
| P0 | 安全與資料遺失修補 | 不改架構的小 commit：現在就會傷人／毀資料的洞 |
| P1 | 擁有者、拓樸、部署 | 一台機器一個 serial 擁有者；埠／位址／狀態目錄單一來源；launchd + 部署腳本 |
| P2 | 單一指令層與安全權威 | 一份 verb 目錄、一份電源／release 規則、一套 lease、一套 mode 詞彙；legs 變成同一擁有者的 profile |
| P3 | playground 成為唯一 GUI | `web/control.html` 能真的操作實機、顯示身分／lease、收編 zmove 與 legs 面板 |
| P4 | 校準與視覺整合 | 一個校準檔一個寫入者；視覺結果進同一檔；camd 唯一相機擁有者；實機模式用校準 |
| P5 | 錄製、孿生對照、清理與文檔 | 一種 raw tape；shadow twin 並排；刪孤兒／重複；文件與測試衛生 |

**使用者六目標 → 現況判定**
| # | 目標 | 現況 | 主要阻擋（BUG 編號） | 工作流 |
|---|---|---|---|---|
| 1 | agent 能完整操作機器 | 部分：`host.client` 可 claim/power/mode(idle)/run/record，無 move、無校準、無 legs；實機真正被 legs daemon 驅動，agent 只有 `lg` 殘缺文字面 | BUG-02,04,07 | P2,P4 |
| 2 | 使用者用同一層、不同介面（GUI）操作 | **失敗**：playground 從不送 `claim`，實機上除 Stop 外全被拒 | BUG-01 | P3 |
| 3 | `control.html` 是最重要頁面 | 屬實但功能不足；五個平行操作面 | DUP-03 | P3 |
| 4 | sim/real 對應、清楚「連到實機」、並排對照 | 頁面不讀 `hello.machine`；並排只有離線 `gap.py` | BUG-09,10 | P3,P5 |
| 5 | 校準（含視覺）整合 | 兩種序列化器共檔、`calib.save` 窄寫、視覺結果靠人貼 `lg zero`、`Applied` 無 host 消費者 | BUG-03,05,06 | P0,P4 |
| 6 | 無孤兒、無重複、無「這裡定義那裡略不同」 | 本檔 §12–§13 共 DUP-01…26、ORP-01…24 | — | 全部 |

## 1. 一頁摘要（現況判斷）

1. ✔ 使用者主 GUI（`web/control/*`）沒有任何 `claim` 送出點（grep 僅命中 `pointer.js`／`drag.js`／`gesture.js` 裡無關的「指標擁有」函式）；唯一送 claim 的頁是 `web/zmove/main.js:47,149` ◇。`host/served/realcmd.py:36-38` ✔ 規定非 Stop 指令需 `lease.holder == page`，錯誤訊息為「this page is read-only until it claims the machine」(`realcmd.py:31-32` ✔)。
2. ◇ 今天實機由 felix 上手啟動的 `host.legs.daemon`（pid 18708，`z-wt`@`004825d7`，`--bind 100.118.39.104 --port 8740`，無 launchd、無認證、舊 build 沒有 SIGTERM 處理）持有 `/dev/cu.usbmodem11301`；它繞過 `Session.power` 的 release 守衛 (`host/legs/engine.py:129-156` ◇)。
3. ✔ 三個程序可搶同一顆 G474：`host.server --machine real`、`host.legs.daemon`、`bench.jog`（`linkio.py:72` `exclusive=True` ◇，僅靠 OS 鎖）。
4. ✔ 安全規則散在 6+ 處：release 守衛（姿態已知、qok、讀取新鮮度、傾角 ≤ 5°）只在 `Session` (`realsession.py:110-139`)；sim `commands.py` 與 legs engine 都沒有；`release_retry(force=True)` 預設 (`realsession.py:141` ✔) 讓兩個「出事時才用」的 bench 工具靜默跳過守衛。
5. ✔ 校準：`Calib.to_json()` 只輸出 7 鍵 (`host/cal/calib.py:81-83`)，`save()` 只寫這個 (`calib.py:162-177`)；`ident/calfile.py` 的 `CalFile` 寫 20+ 鍵。呼叫 `calib.save` 的是 `rezero.py:94`、`legs/ops.py:92,121` ✔。felix 現檔是窄格式 (◇ T10 親讀：7 鍵，`signed_off: True`)，所以**尚未遺失資料**，但 `CalFile.__init__` 對窄檔會 raise「not a bring-up calibration」——兩個方向都壞。
6. ✔ `ident/apply.py` 的 `Applied`（相機、延遲、球、牆、伺服）沒有任何 host 端 importer；實機 Balance 用名目 `Camera(p.rig)`+`KFSpec()`+`lag(ball)` (`realsession.py:195-211` ✔ 名目化部分)。
7. ✔ 模式詞彙四套：`modereg.MODES`（8 個）、`realframe.MODES`（idle/move/script，`realframe.py:25`）、`Session.MODES=('hold','balance')`、`trial.MODES`；`tests/test_real_live.py:45` ✔ 斷言 `['idle','script']`，與 `realframe.py:25` 的三項不符（疑似已失敗，未跑）。
8. ✔ 埠 8740 撞：`lab:15` 預設 8740、`bench/jog.py:272` 預設 8745、legs daemon 預設 8740。
9. ◇ 部署漂移：playground 落後 308 commit；CLAUDE.md 寫「twin 現在停著」但 launchd 在跑；`architecture.md:271` 寫的 `ExitTimeOut 60` plist 沒有。
10. ◇ 相機兩個擁有者同時活著（camd 8751 pid 94302、camsrv 8750 pid 65180），camd 在 `board-wt` 舊碼上。

## 2. 已替你決定（含一句理由）

| 決定 | 理由 |
|---|---|
| 唯一實機擁有者 = `host.server --machine real:<dev>`（hwc hub + `RealLive`）；legs daemon、`realsession` console、`machsel.run_real` 退役 | hub 已有 lease／gate／policy／認證／認證式 certify，agent 與 GUI 已走它；legs 是第二份較弱的同一件事 |
| felix 兩個 launchd 工作：`com.stewart2.twin`（sim，8730，不變）＋ 新 `com.stewart2.real`（real，**8731**） | 不用 runtime 開關：一個 sim session 不能離「已 enable 的實機」只差一條指令；兩個 job 失敗域分開，且 sim 可常駐。（T10 提「單一 8730 + host.env 切換」，T1 提「雙 job」；採雙 job，並排對照改由 real hub 的子行程 shadow twin 負責，不需要另一個 sim hub） |
| GUI 的 lease：**明確「接手控制」按鈕＋持有時自動續租**；hub 不做隱式 claim（不接受 `holder is None` 即放行） | 隱式 claim 會悄悄搶走 agent 或另一頁的控制權；T2 的隱式方案否決，T3/T7 的顯式方案採用 |
| `stopScript` 在實機改為人人可用（`REAL_POLICY.free` 加入）；`power stop` 永遠免 claim | 它只會減少運動；與 sim、頁面註解、`realcmd.py:3` 一致 |
| `claim` 在 sim 也回「claimed」（no-op），GUI 只有一條路徑 | 現在 sim 回 "unknown command"（◇ `policy.py:49-50` 註解、`commands.py:77-78`）；少一個 `if real` 分支 |
| 模式詞彙以 `modereg.MODES` 為唯一來源，`idle` 為名，`hold` 退為內部；hello 依 machine kind 過濾並附 `ready/missing` | 去掉三套詞彙；頁面不再硬編模式列 (`web/control/main.js:172-179` ✔) |
| 校準：一個檔、一個寫入 API（`CalStore`，read-modify-write＋flock＋歷史快照＋rev），`calib.save` 變薄殼；P0 先上最小版「保留未知鍵」 | 資料遺失修補不能等大改；歷史快照取代 felix 手動 `pre-*` |
| sign-off 改為顯式記錄（`signoff` 含 legmap/sign/turns 雜湊），`leg_map.confirmed` 為真才放行實機 | 現在 `legmap` 不加 `--confirm` 也會被當通過（◇ T4 B2） |
| 視覺零點套用＝擁有者的 lease 閘控指令 `cal.zero.apply`，用曲柄弧度真值走 `rezero`；`skipwatch --apply`／`skiplanding` 變成它的客戶端；不再印 `lg zero` 讓人貼 | 單一零點寫入者；移除第三份 `th_q` 與 ssh 跳板 |
| 相機：`vision.camd` 唯一擁有者，在 `~/deploy/sp2-live`／Terminal.app（或 app bundle）下跑；host 經 `RemoteSource` 讀它；`camsrv` 刪 | TCC 綁 Terminal；相機不放進 host.server（重啟會掉錄影、吃 CPU 預算） |
| 原始錄製 = F2 容器（JSONL tape）；`hwc.run/1` 只當衍生重播檔；ident `Run` 由 tape 建 | 不遷移 163 份不可再生的實機資料；JSONL 抗崩潰、已有非阻塞 writer |
| 在 felix 以 `~/sp2-state/`（`SP2_STATE_DIR`）取代 `~/tmp/sp2` 存放校準／runs／board／logs；`host/paths.py`＋`endpoints.json` 一處定義 IP／埠／路徑 | `~/tmp` 不是受管位置，卻放著活校準與唯一歷史 |
| `bench.jog` 保留為「LAB 工具」（橋接韌體，需重刷才與主韌體切換），不納入產品；修埠、Origin、`stop_all` | 韌體映像不同，不能熱切換 |
| 刪除 felix 的 `camsrv`、`legsd.py`、`legsd-old/`、`lg.proto`、`z-wt`、`board-wt`；資料先「複製不搬」 | 手工分支是漂移來源；兩 HEAD 已是 main 祖先 |
| 新模組一律放在 closure 之外（不動 `host/machine.py`、`plan.py`、`fwpower.py`、`rate.py` 等 23 個 host 檔） | `tools/closure-guard.py` 鐵律；需要改它們的項目標為「stamp day 才做」 |

## 3. 程序與服務清單（每台機器）

| ID | 機器 | 指令 / 入口 | 埠 | 擁有者 / 管理 | 狀態 | 證據 | 命運 |
|---|---|---|---|---|---|---|---|
| PR-01 | felix | `uv run --frozen python -m host.server 8730 100.118.39.104`（`SP2_ALLOW=100.79.106.79`，**無 `--machine` ⇒ sim**，`machsel.py:55` 預設） | 8730 | launchd `com.stewart2.twin`；`WorkingDirectory ~/deploy/sp2-live`@`56a18328`；KeepAlive、ThrottleInterval 10；last-exit=1 原因不明；pid 52436（T10）/52462（T9）兩處不一致 | 運行中，舊 build | ◇ T10 plist 親讀 | **keep** → P1（plist 進 repo、更新到 main、`ExitTimeOut`、日誌輪替） |
| PR-02 | felix | `host.legs.daemon --machine real:/dev/cu.usbmodem11301 --bind 100.118.39.104 --port 8740 --runs ~/tmp/sp2/runs --ctl ~/tmp/sp2/ctl`，由 `~/tmp/sp2/bin/lg start`（`cd z-wt && SP2_CALIBRATION=$SP/calibration.current.json nohup uv run …`） | 8740 | 手啟 `nohup`，無 launchd；pid 18708，持有序列埠 | 運行中，**實機唯一驅動者** | ◇ T1/T10（`lg:9-18` 親讀） | **merge into** PR-NEW-REAL（P2）→ **delete**（P5）；過渡期 P0 硬化＋人工從 main 重啟 |
| PR-03 | felix | `vision.camd`：`~/tmp/sp2/camd.command`（`zsh -l`，`cd board-wt && nice -n 19 uv run --frozen python -m vision.camd`），須在 Terminal.app 內開（相機 TCC） | 8751 | 手啟；pid 94302；讀 `~/tmp/sp2/ctl/status.txt`（`camd.py:42-43`）故耦合 legs 檔案格式 | 運行中 | ◇ | **keep** → P4（重寫在 `UsbSource` 上；從 `sp2-live` 跑；改讀 real hub `/ws`） |
| PR-04 | felix | `~/tmp/camsrv.py`（`camsrv.command`，`cd 主 checkout && exec nice -n 10 uv run --frozen python ~/tmp/camsrv.py`）原始 MJPEG | 8750 | 手啟；pid 65180；不在 repo | 運行中 | ◇ | **delete**（P4/P5；`camd` 已有 `/snap` `/frame`） |
| PR-05 | felix | `ident.skiplanding`（whole-tooth 跳齒偵測迴圈）；讀 `z-wt/web/assets/rig.json` 與 `board-wt` 程式 | — | 手啟；pid 93979 | 運行中 | ◇ | **merge into** owner 端 `host/cal/skipmonitor.py`（P4） |
| PR-06 | felix | `bench.jog`（`lab` 啟動器；bridge 韌體文字協定） | 8745（`lab` 誤設 8740） | 隨需 | 目前未跑 | ✔ `lab:15`、`bench/jog.py:272` | **keep（LAB）**＋P0 修埠／Origin／`stop_all` |
| PR-07 | felix | `com.butler.stewart`（Stewart 1.0 node） | 3000 | plist 在，未載入；`~/Library/Logs` 內 70–96 MB 日誌 | 休眠 | ◇ T10 | 使用者決定（不在本計劃範圍） |
| PR-08 | felix | `tools/run.sh` lane worktree `/private/tmp/sp2-run-*` | — | 工具 | `1cda97fb…-28194` 無活程序 | ◇ | **keep** 機制；P5 讓 `tools/felix-gc.sh` 清孤兒 |
| PR-09 | oscar | `uv run python -m host.server`（預設 8710，agent 預覽 `preview_start twin`） | 8710 | 隨需（agent 驗完即停） | — | ✔ `machsel.py:68` | **keep**（sim only） |
| PR-10 | 任一 | `host.served.realsession --machine …` stdin 主控台（無 lease；可 `mode balance`；stdin EOF = 停機） | — | 隨需 | — | ◇ `realconsole.py:33`、`realsession.py:257-269` | **delete**（P5）；功能由 hub + `host.client` 取代 |
| PR-11 | 任一 | `host.emulator`（子行程，pty 後面是 C 核心 `libg474sim`） | — | session 子行程 | — | ◇ `emulator.py:127-146` | **keep**（測試床；plant 預設在各呼叫者不一致見 DUP-12） |
| **PR-NEW-REAL** | felix | `com.stewart2.real`：`host.server --machine $SP2_MACHINE`（`real:/dev/cu.usbmodemXXXX`），同一 `sp2-live` | **8731** | launchd；`RunAtLoad`、`KeepAlive{SuccessfulExit=false}`、`ThrottleInterval 30`、`ExitTimeOut 60`；永不自動 enable（`linksup.py:120-130` 發現已通電 ⇒ stop ◇）；校準未簽或缺 ⇒ 啟動失敗並大聲報錯 | 新增 | 設計 | **P1** |
| PR-NEW-TWIN | felix | real hub 的子行程 `host.twin.shadow`（MuJoCo，nice 低，tick 遲到門檻暫停） | — | real hub | 新增 | 設計 | **P5** |

## 4. 序列埠擁有者（同一時間只能一個）

| ID | 擁有者 | 入口 | 協定/韌體映像 | 生命週期 | 守衛/鎖 | 命運 |
|---|---|---|---|---|---|---|
| O-1 | `host.server --machine real` | `host/server.py:126`、`real_config` `:62-74`、`reallive.build` `reallive.py:272-288` ◇ | controller 映像、binary `wire.py`、800 Hz tick (`realrun.py`) | 目前未部署（felix 8730 是 sim） | lease、`REAL_POLICY`、release 守衛、認證式 certify | **keep（唯一擁有者）** |
| O-2 | `host.legs.daemon` | `daemon.py:171-205`；`Session.open(prepare=False)`→`runner.stop()`→直接 200 Hz 驅動 `session.machine` (`engine.py:26,35,129-156`) ◇ | 同上 | 手啟 pid 18708 | **無 lease、無 release 守衛、無 jump 守衛、無認證** | merge → delete |
| O-3 | `bench.jog` | `bench/jog.py:269-288`、`bridge.py:21` ◇ | **bridge 映像**（文字協定；換映像需 `flash.sh` 重刷 `platformio.ini:73-75`） | 隨需 | 單一 owner ticket | keep（LAB） |
| O-4 | `host.emulator` 子行程 | `emulator.py:127-146` | C 核心在 pty 後 | session 子行程 | — | keep |
| O-5 | `bench/recover.py`、`hang_hunt.py`、`fwlog.py` | `recover.py:31-32` | `Session.open(real:)` 自己開 | 隨需 | — | P0 改顯式 force；P2 改走 hub 客戶端或搬 `tools/` |
| O-6 | `realsession` console | 同 PR-10 | — | — | 無 lease | delete |
| O-7 | `ident/live.py record_can` | `live.py:38-48` ◇ | `machsel.open_machine` 直接開，無 `Session`/`gate` | 隨需 | — | P4 改走 hub（`record` verb）或 owner 鎖 |

**共同事實**：O-1/2/5/6/7 都經 `machsel.open_machine`→`SerialTransport(exclusive=True)`；輸家拿到 pyserial「exclusively lock」/EBUSY 文字，**沒有人知道誰持有**（BUG-08）。

## 5. 頁面與 UI

| ID | 頁面 | 路徑 | 擁有者/連線 | 功能 | 備註 | 命運 |
|---|---|---|---|---|---|---|
| UI-1 | playground / 使用者操作頁 | `web/control.html`、`web/control/main.js`（300 行，39 imports）、`link.js`、`bar.js`、`playout.js`、`power.js`、`status.js`、`scriptcard.js`、`panels/*`、`win/{desk,phone}.js`、`plan.js` | hub `/ws?progress=1`（felix 8730，將加 8731） | 目標／Move／Script／Balance/Catch/Return/Rally／Disturb／儀表窗 | **從不 claim**；實機判定 `real = !m.sim` (`main.js:214` ◇)；`hello.machine` 不讀；`real` 只鎖 Pitcher 卡 (`main.js:124-128` ◇)；模式列硬編 | **keep（唯一人類介面）** → P3 |
| UI-2 | agent 唯讀頁 | `web/index.html`、`web/main.js`（`hwc/web/agent.js`） | hub | `window.twin`、URL 參數 | `tests/test_repo_rules.py` 掃輸入事件、IK | **keep** |
| UI-3 | 回放頁 | `web/replay.html`、`web/replay/main.js`（100 行） | 讀 `/runs/*.json`（`hwc.run/1`） | 離線播放 | 只分 `script` 與其餘（假設是模擬球 run，`main.js:62,83-85` ◇ 缺 `metrics` 會 throw） | **keep** → P5 加 kind registry、`?vs=` 並排 |
| UI-4 | Z 小面板 | `web/zmove.html`、`web/zmove/{main,gauge}.js`、`zmove.css` | 自開 WS（`main.js:28` ◇），**唯一送 claim 的頁** | 單軸 Z、Enable/Release/Stop/Clear、dry-run 時間、gauge | 無任何頁連結；自帶 CAN 表 (`main.js:11`)、3 s 兩段 Release 武裝 | **merge into** UI-1（P3 Bench 工作區 Z 工具）→ delete |
| UI-5 | legs 頁 | `host/legs/page.py`（74 行）服務於 `:8740/` | legs daemon HTTP 輪詢 | run/traj/roundtrip、trim、current、pause/resume、zero；Release 4 s 兩段 | 驅動實機的唯一頁 | **merge into** UI-1（Bench「Legs」面板）→ delete |
| UI-6 | bench 單馬達頁 | `bench/{motor,fan,imu}.html`、`ui.js`、`group.js`、`oscillation.js`、`lab_history.js`（`jog_http.py` ROUTES） | bench.jog HTTP 輪詢 250 ms | 單馬達 lab | 無 Origin/Content-Type 檢查；文字「read 400 Hz」實為 500 | **keep（LAB）** |
| UI-7 | 雲端儀表 | `tools/clouddash` | — | 與機器無關 | — | 範圍外 |
| UI-8 | hwc operator shell | `hw-console/hwc/web/operator/{shell,bar,link,playout,keys,props,ground}.js` | duck-sim 用 | — | Stewart 不用（DUP-05） | 保留於 hw-console；Stewart 不採（決定見 §17） |

**Control 頁內部清單（P3 動刀點）**：入口 `start.js:14-53`、`link.js:25-90`（RETRY 1000、SILENT_MS 4000）；gate `status.js:116-125`（`gateFrom`/`whyNot`/`WHY.real`，`real` 不影響 `ok`）；送出 verb：`main.js:73 move`、`:82 ranges`、`:160 mode`、`:180 power stop`、`power.js:49`、`scriptcard.js:25,28`、`pause.js:45`、`bar.js:51`、`ret/*.js`、`catch/pitcher.js`、`disturb/*`；視窗表 `plan.js:4-19` 與 `win/phone.js:19-20` GROUPS 是兩份清單外加 `desk.js:152` 特例（DUP-17）；`ghost.js`（100 行，單例單色，callers `main.js:60`、`replay/main.js:33`）。

## 6. CLI／agent 介面

| ID | 介面 | 入口 | 動詞 | 注意 | 命運 |
|---|---|---|---|---|---|
| CL-01 | `host.client` | `host/client.py`（`RENEW=1.0`、`:28`） | CLI：`hello`、`frame`、`watch`、`wait`、`power <a> [--force]`、`mode <name>`、`run <script> k=v [--record NAME]`；Python-only：`stop_script`、`claim`、`wait_recorded` | 每個驅動類 CLI 先 `c.claim()` ✔（含 `power stop`，`client.py:281`）；無 `--leg`/`--timeout`；`_params` 對壞數字會 crash（◇）；**無 move、無校準、無 legs** | **keep（agent 唯一文字面）** → P0 修、P2 由 verb 目錄生成子指令 |
| CL-02 | `host.server` | `host/server.py`、`machsel.server_cli` | `[port] [addr] --machine sim\|emu\|real:<dev> [--scale] [--log]` | 預設 sim、8710；無 `SP2_MACHINE` env；無 `--check` | keep → P1 |
| CL-03 | `host.served.realsession` | `realsession.main`、`realconsole.py:31-55` | `status`、`power`、`mode hold\|balance`、`wait`、`quit` | EOF=停機；允許 `mode balance`（hub 拒絕，`realcmd.py:73-74`） | delete（P5） |
| CL-04 | `lg` + ctl 檔 | felix `~/tmp/sp2/bin/lg`（不在 repo）、`host/legs/ops.py:149-169` | `enable`(`on`)、`release`(`off`)、`stop`、`move`、`zero`、`quit`、`st`、`start` | 與 HTTP 動詞集不相交（DUP-07）；`start` 只能啟動 daemon | delete（P5），由 `host.client legs …` 取代 |
| CL-05 | legs HTTP | `host/legs/daemon.py`、`ops.py:36-72` | `start`、`pause`、`resume`、`stop`、`enable`、`release`、`trim`、`current`、`GET /api/status` | 無認證；逾時仍留佇列後執行 | merge → delete |
| CL-06 | `ident.bringup` | `ident/bringup.py` | `can|h5|legmap|homing|level|servo|latency|camera|level-final|ball|rally|validate`、`status`、`next`、`apply`、`runbook`、`--plan`、`--scale`、`--confirm`、`all --sim` | `--real` 直寫活檔、無暫存；`servo --scale 0.5` raise（DRY 只 0.25/0.4）；`dry_step` 繞過 `record` | keep → P4 |
| CL-07 | 視覺校準 CLI | `host/cal/boardcal.py`（`lens`、`turns`、`selfcal`）、`boardrun.py`（`plan`、`go`）、`boardhome.py`、`skipwatch.py`（`baseline`、`check [--apply]`）、`skiplanding.py` | — | 寫 `boardcal.json`／`zero.json`（無消費者），印 `lg zero`；`boardhome` rig 寫死 `ASSETS/rig.json:120` | merge into 擁有者 verb（P4） |
| CL-08 | 錄製/分析 | `host.record`、`host.client run --record`、`host.legs.{replay,gap,frf,protocol}`、`host/frf.py`、`ident/*`（`servo`、`latency` …） | — | 4 種格式（§8） | P5 |
| CL-09 | bench 腳本 | `bench/{recover,hang_hunt,suite,tune,multi_tune,limits,…}.py` | — | 無 `try/finally stop_all`（suite/tune/multi_tune/limits）；`limits.py:72` 空 `bus_states()` IndexError | LAB；P0 加 finally |
| CL-10 | 工具 | `tools/run.sh`（felix 優先）、`lane.sh`、`felix-run.sh`、`where.sh`、`closure-guard.py`、`lint.sh`、`test-changed.sh` | — | `run.sh:17-18` 註解與 `:125` 行為矛盾（BUG-27） | keep；P5 修註解與測試 |

## 7. 指令（verb）面對照

「面」：WS = hwc `/ws`（GUI、zmove、`host.client` 共用）；LEGS-H = legs HTTP；LEGS-C = ctl/`lg`；BENCH = `POST /api/cmd {op}`；CON = realconsole。

### 7.1 WS 指令（服務型機器）
| verb | 參數 | sim | real | 誰能送 | 差異/問題 |
|---|---|---|---|---|---|
| `claim` | — | **unknown command**（◇） | `"claimed"` no-op，lease 由 hub 在指令後取得 (`realcmd.py:29-30` ✔) | real：任何頁，hub 在他人 5 s 內持有時拒絕（`lease.py:37-46` ◇） | 只有 zmove、`host.client` 送 |
| `power enable/release/clear/stop` | `action`、`force?`（僅 release）、`leg?`（僅 reboot） | `commands.py:69-72` 直接 `machine.power(action)`，僅 `h.lost` 檢查，**無 release 守衛、`leg`/`force` 被丟** | `realcmd.py:51-61` → `Session.power` (`realsession.py:103-139`)，`finally: live.hold()`（非 enable 一律，即使被拒 ✔ BUG-18） | sim：stop/release/stopScript/ranges/preview/undisturb 免 lease (`policy.py:21-24` ◇)；real：只 Stop 免 (`policy.py:32-35` ✔) | 同一個「release」三種安全等級 |
| `power reboot` | `leg` 0–5 | Python 模型 raise (`fwpower.py:136-137` ◇) | C 韌體＋`realmachine.py:147` | lease | GUI 無入口；client 無 `--leg` |
| `mode` | name | 8 種（`modereg`） | **只接受 `idle`** (`realcmd.py:72-76` ✔)→`set_mode("hold")` | lease | hello 卻公告 idle/move/script (`realframe.py:25` ✔) |
| `stream` | pose[6] | `commands.py:28-39` | 排隊後拒「not on the real machine yet」(`realcmd.py:86`) | lease | sim only |
| `move` | target[6]、speed∈(0,1]、`dry?` | 需 mode move、無 `dry` (`commands.py:40-49`) | **不需 mode**、有 `dry`、跑 `certify`（`realmove.py:36-57`） | lease | 契約不同；control 的 Move 卡只在 mode move 出現 (`main.js:152`)，實機進不去 |
| `script` / `stopScript` | name、params | 需 mode script；7 個腳本 (`scripts.py:50-58`) | `realscripts` 只有 `excite`，scale 階梯＋雙重認證 | sim：stopScript 免 lease；**real：leader-only** (`policy.py:35` ✔) | 與 `realcmd.py:3`、`scriptcard.js:28` 註解矛盾 |
| `record` | script、name、params | unknown command | `realrecord` | lease | real/emu only |
| `ranges` | pose、box | 免 lease | 排隊後拒，**且需 lease**，頁面無 ROUTE ⇒ 每次拖 slider 進 Now 警示 (◇ `main.js:82`、`refusals.js:8-11`) | — | BUG-14 |
| `return`、`rally`、`sim.*`、`catch`、`balance` | — | 有 | 全拒 | — | sim only |
| hello/frame/planned/refused/recorded/error/warming | server→page | `report.hello/frame`（60 Hz，`sim{}`） | `realframe.hello/frame`（30 Hz，`machine=str(spec)`、`driver`） | 全部 | 兩個 frame 建構器只共用 `hostframe.block` |
| HTTP 問答 | `/api/inspect|report|joint|heat|place|simulate` | — | — | 開放讀取 | keep |

### 7.2 legs（LEGS-H / LEGS-C）
| verb | HTTP | ctl/`lg` | 守衛差異 |
|---|---|---|---|
| `start` {mode,to,peak,gate,traj,dt,cmd_sha1} | `ops.py:42-43` | 無 | run/ramp 進行中拒 |
| `pause`、`resume` | `:44-48` | 無 | 需 run |
| `stop` | `:69-71` | `:159-161` | 失敗只 log (`engine.py:138-146`) |
| `enable` | `:59-63`（state off/stopped） | `lg on` `:151-154` | 直接 `m.power`，繞過 `Session.power` |
| `release` | `:49-53`（on/stopped/fault；頁面兩段武裝） | `lg off` `:155-158`，**無狀態檢查** | 無傾角守衛 |
| `trim` {leg,delta} | `:64-68` `apply_trim` | 無 | on；run 中拒；無量級上限 |
| `current` {ma,legs} | `:54-58`（僅 off，100–3000） | 無 | — |
| `move` {legs,theta,peak} | 無 | `ops.py:162-163 _move` | **無 run/ramp 檢查**，覆蓋進行中 ramp (`ops.py:193`) |
| `zero` {legs,theta,turn?} | 無 | `:164-165 _zero` | 先 stop |
| `quit` | 無 | `:166-167` | 無前置條件 |
| ctl 解析 | — | `cid, verb, *args = line.split()` 在 `try` 外 (`ops.py:150` ✔) | 單 token 行 ⇒ ValueError ⇒ 迴圈死、daemon 結束；檔案已刪、後續行遺失 |

### 7.3 其他面
- BENCH：`scan`、`reconnect`、`clear_fault`、`osc_start/stop`、`stop_all`、`command_hz/read_hz/lead_ms/ff_ms2/move_rpm/spin_rpm/spin_s`、`group_start/stop`、`bus`、`fan`、`imu_zero/reset`、`act:{stop,enable,release,zero,vfoc,current_save,current,spin,goto,jog}`（◇）。
- CON：`status`、`power`、`mode hold|balance`、`wait`、`quit`。

## 8. 紀錄格式

| ID | 格式 | 寫入者 | 讀取者 | 位置 | 命運 |
|---|---|---|---|---|---|
| FM-1 | `hwc.run/1` 單一 JSON（t、q×36、base、meta、extra） | hw-console `hwc/run.py:129`（**非原子**寫，`:139`）；`host/record.py:89-105`（4 dp）；`host/served/realrecord.py:84-141`（t 5 dp、加 git+calibration_sha、`extra.sent`；`meta.hz` 與 `meta.rate` 同值兩名）；`rally/record.py:22` | `hwc/web/replay/*`、`web/replay/main.js`、`hwc run` | `design/out/runs/<name>.json`＋`index.json`（現僅 10 個 sim 檔） | keep（衍生重播檔）；P5 由 tape 轉出 |
| FM-2 | legs tape `run-<stamp>.jsonl`（header/tick/end/stat） | `host/legs/record.py:33 RunWriter`（queue 8192、drop 計數） | `host/legs/record.py:116 read`、`runstat`、`gap`、`frf`、`replay` | daemon `--runs`，felix `~/tmp/sp2/runs`（**163 份**不可再生＋link log，共 266 項）；repo 預設 `design/out/legs/runs` | **keep 為 raw tape 容器**（P5 升為 `sp2.tape/1`，舊檔視 `sp2.tape/0` 唯讀） |
| FM-3 | link log `link-<stamp>.jsonl`+`.raw.N` | `host/link/linklog.py`（雙向位元組；`linkcore._write` 呼叫 `RawLog.down`） | `linklog.replay` | 同 felix runs 目錄 | keep；與 tape 目錄並置 |
| FM-4 | ident `Run` npz（tick_t、sent、setpoint、stamp、theta、read_q、frames、`h_*`、meta） | `host/tapes/runlog.py:52,75`、`Recorder.attach/run` `:125-151` | `host/tapes/runlog.py:88`、servo/latency/tap/reads | sim dossier 目錄（可由 seed 重生） | merge：`Run.from_tape`；npz 留作 sim 舊讀 |
| FM-5 | bench-lab 實驗目錄（`manifest.json`、`events.jsonl.gz`、`raw/experiment.json.gz`） | `bench/lab_record.py:16-95` | `lab_runs`、`lab_analysis`、`suite_report`、`lab_history.js` | `design/out/bench-lab/<id>`（9 個） | keep（LAB；writer 類別改共用 tape 的 queue writer） |
| FM-6 | lab-group `.npz`+`.json` | `bench/lab_group.py:14,76-81` | — | `design/out/lab-group` | keep（LAB） |
| FM-7 | campaign raw gzip JSON | `bench/campaign.py:159-163` | `metrics*`、`plots*`、`report` | `bench/results/2026-10-17-*`（4 個） | **凍結**（僅重現；`bench/` 編號檔不改名） |
| FM-8 | limits／tune／multi-tune 輸出 | `bench/limits.py`、`tune.py`、`multi_tune.py` | `limits_plot`（無人用）、`tune_plot` | `design/out/bench-lab/limits-*.json`、`design/out/multi-tune` | keep；`limits_plot.py` delete |
| FM-9 | camd board 錄影 `rows.jsonl`+`info.json`+PNG | `vision/camd.py:17,122-136` | `boardcal.py`、`boardrun.py`；`info.json` 無讀者 | felix `~/tmp/sp2/board/<name>/` | keep；P4 搬 `~/sp2-state/board/` |
| FM-10 | ledger `legs-ledger.jsonl` | `gap.py:50-69` | `gap.append_ledger` | `--ledger` 無預設（`gap.py:75`），檔不存在 | P5 給預設路徑 |

另：`host/snapshot.py` 的快照寫入器、`ident.dossier`；`host/record.py` vs `realrecord.py` 的 rounding 與 provenance 不一致見 DUP-10。

## 9. 校準產物與位置

| ID | 產物 | 位置 | 寫入者 | 讀取者 | 內容/備註 | 命運 |
|---|---|---|---|---|---|---|
| CA-01 | repo 預設校準 | `design/out/calibration.json`（`calib.py:40 PATH`；env `SP2_CALIBRATION` `:142 default_path()` ✔） | 手寫 placeholder（oscar 現為 390 B（T4）/441 B（T10）兩處讀數不同；`meta.placeholder:true`，legmap `[1,2,3,4,6,5]`，無 `kind/steps/signed_off`） | `machsel.gate`（`machsel.py:88-98`）、`calib.load/validate/require_signed` | 實機拒 placeholder 或 identity | keep 路徑；內容由 bring-up 取代 |
| CA-02 | felix 活校準 | `~/tmp/sp2/calibration.current.json`（`lg start` 設 `SP2_CALIBRATION`） | 手工＋legs `trim/current`＋`rezero` | legs daemon | 僅 7 鍵 host 窄格式＋`meta`（`signed_off:True`、`measured:False`，note「crank 108.6 mm (bench-108)」）◇ | **merge** → `~/sp2-state/calibration.json`（複製不搬；舊檔轉 rev 0） |
| CA-03 | felix 手工快照 | `calibration.pre-board/pre-skiptest*.json`、`calibrations/`（15）、根目錄 3 份 | 手 `cp` | 無 | 無索引、無出處 | 匯入為 history rev 0 後刪 |
| CA-04 | bring-up sim 檔 | `design/out/bringup/sim/calibration.json`（`bringup.py:28,38`） | `CalFile.save` | bring-up | `kind: sim` | keep（kind 檢查防混用保留） |
| CA-05 | bring-up real | `calib.default_path()`（`bringup.py:39-41`） | `CalFile.save`（`calfile.py:118`） | host、Applied | **直寫活檔，無暫存** | P4 改「暫存 rev、signoff 才升格」 |
| CA-06 | bring-up runs / dry | `design/out/bringup/runs`、`<dir>/runs`、`design/out/bringup/dry`（`dryrun.py:189`） | ident | ident | 分析輸入 | keep |
| CA-07 | 視覺鏡頭 | `<camd rec>/intrinsics.json` | `boardcal lens`（`boardcal.py:132`） | `boardcal selfcal` | felix 上不存在；基線 lens rms 0.69 px > 0.3 px「good」門檻 (`intrinsics.py:10-11`) | **merge** 進 CalStore `lens` 節 |
| CA-08 | 視覺板校準 | `boardcal.json`（10 參數，**不含曲柄零點 z**）、`zero.json`（無消費者）（`boardcal.py:210,236-237`） | `boardcal selfcal` | 無 | 只印 `lg zero` 文字 | **merge** 進 `board` 節＋`cal.zero.apply` |
| CA-09 | 跳齒基線 | felix `board/skip-baseline.json`（38 stills、rms 0.646、cam turn_z −240°＝3 重對稱歧義） | `skipwatch baseline` | `skipwatch check`、`skiplanding` | `Baseline` 不存 target（用 `Target()` 14.6，其他處 14.625） | **merge**：sha 記入 `board.baseline_sha` |
| CA-10 | 跳齒日誌 | `skiplog.jsonl`、`skiplanding.out` | skiplanding | 人 | LIMIT 0.6°，唯一紀錄 0.549° | keep（P4 併入 history 事件） |
| CA-11 | 孤兒輸出 | `runs/zero-unbounded.json`（寫入 `ops.py:97-98` ✔、無讀者）、`design/out/bringup/up_reference.json`（無讀寫）、`boardrun-NAME.json`（寫在 CWD，`boardrun.py:173`） | — | — | — | delete / 改放 camd 錄影旁 |

**現況寫入路徑矩陣（目標：只剩一條）**
| 寫入者 | 目標檔 | 寫什麼 | 會丟什麼 |
|---|---|---|---|
| `calib.save`（`rezero.py:94`、`ops.py:92,121`） | 活檔 | 7 鍵 | 全部 bring-up 節（`kind/steps/seq/can/h5/leg_map/homing/level/zero_cov/servo*/latency/camera/ball/rally/validation`）— ✔ 讀碼；**未對真檔實跑** |
| `CalFile.save`（bring-up） | 活檔 | `data`＋`derive_host`（會**重算並覆蓋 `turns`**，`calfile.py:161-163`）| host rezero 剛寫的 turns；`_measured` 彈掉 `placeholder`/`signed_off` (`calfile.py:172-179`) |
| 手動編輯 | 活檔 | `signed_off`、`placeholder` | — |
| `rezero`（先 `m.origin(k_of)` `rezero.py:89`，之後才 `save` `:94`） | G474 ORIGIN＋活檔 | zero/turns | 若讀回不合、拋例外，G474 已重標而檔案未變（BUG-12） |

## 10. 相機服務

| ID | 服務 | 位置 | 擁有者 | 說明 | 命運 |
|---|---|---|---|---|---|
| CM-1 | `vision.camd` | `vision/camd.py`（217 行；`BIND/PORT` `:42`；抓取執行緒 `:83-87`；偵測 `:89-103`） | felix 8751 | `/status` `/frame` `/snap` `/record` `/stop`；ChArUco；1280×960@30 fps；`MAX_FPS=6`（legs 停 >250 ms 會 fault）；抓取執行緒無例外處理（`MAX_BAD=5` 後 `CameraError` 無聲殺死，`/status` 仍回舊偵測）；`rec` 在 HTTP 執行緒共享；`seconds` 可為 NaN；HTTP 一律 200 | keep → P4 重寫 |
| CM-2 | `camsrv.py` | felix `~/tmp/camsrv.py`（不在 repo） | felix 8750 | 原始 MJPEG；`cv2.VideoCapture(i)` 不協調 | delete |
| CM-3 | 球相機庫 | `vision/{cli,source,sensor,detect,ellipse,markers,synth}.py`；`host/live.py:172`、`host/livestate.py:25-33` | 僅 sim `Live` | `--camera sim\|usb:i\|video:f`；實機路徑完全沒有感測器 | merge：host 經 `RemoteSource`（`camd:<url>`）讀 camd |
| CM-4 | 板偵測器 `vision/target.py` | `Target()`：12×9、19.5 mm、marker 14.6 | camd、校準 | 與球偵測同名「detector」造成認知負擔 | 改名區分（`board`/`ball`），P4 |
| CM-5 | 啟動器 | felix `camd.command`（Terminal.app 內） | 手 | TCC：ssh 起的 job 開不了 | P4 spike：app bundle/launchd GUI domain；失敗則 Terminal login item |
| CM-6 | sim bring-up 相機堆疊 | `ident/{step_camera,extrinsics,marker,camera,latency}.py`、`ident/camlatency.py` | ident | 板外板件 resection＋延遲；latency 在兩處各估一次 | keep；P4 去重 |

## 11. 埠、位址、常數（單一來源缺失）

| 項目 | 現況散佈（✔ 為本次驗證） | 命運 |
|---|---|---|
| 8730 playground | 只在 felix plist（外部）＋`README.md:24`、`tools/pgperf.mjs:5`、`tests/startup.test.mjs:108,116`、`tests/test_host_access.py:41-78` 字面 | `endpoints.json`（P1） |
| 8710 預設 | `machsel.py:68` ✔ | 同上 |
| 8740 | `lab:15` ✔、`host/legs/daemon.py:41,176`、`host/cal/boardrun.py:31`、`host/cal/skipwatch.py:51` | legs 退役後釋放；`lab` 改 8745 |
| 8745 | `bench/jog.py:272` ✔、`bench/LAB.md`、`.claude/launch.json:27-29` | `endpoints.json` |
| 8750/8751 | `camsrv`、`vision/camd.py:42`、`host/cal/boardrun.py:31`、`host/cal/skipwatch.py:51` | 同上 |
| felix/oscar IP | `100.118.39.104`：`tools/where.sh:11`、`felix-lib.sh:5`、`plat.sh:101`、`pgperf.mjs:5`、`camd.py:42`、`boardrun.py:31`、`skipwatch.py:51`、`README.md:24`；`100.79.106.79`：`where.sh:11`、`felix-lib.sh:6`、`host/server.py:5` | 同上 |
| 序列裝置名 | `/dev/cu.usbmodem11301`（`lg`、daemon doc）、`usbmodem1101`（`tests/test_calib.py:54`、`realsession.py:4` doc）、7 個 bench 腳本各自 glob（`limits.py:125` 無後備） | `SP2_MACHINE` 單一 env；bench 共用 `bench/lab_connection.py` |
| 800 Hz | `host/rate.py:5 RATE=800.0`（closure 內）；字面散在 `fwsend.py:52`、`catching/filtered.py:32`、`catching/steer.py:55`、`emu/rig.py:32`、`emu/applib.py:121`、`emu/lib.py:171`、`hostfk.py:18` | 非 closure 檔改 `from host.rate import RATE`（P5，逐檔判斷） |
| `POLICY_HZ=100` | `rl/env.py:48`、`excite.py:20`、`rl/tilt.py:52`、`catchenv.py:50`、`overshoot.py:37`（rl 在 closure 內，**stamp day 才動**） | 暫列；不動 |
| 相機 fps 120／延遲 0.02 | `twin/camera.py:25`→`rig.json`（`plant/sensor.py:31-39` 讀它，正確）；字面：`returning/prior.py:65`、`early.py:27`、`host/wallearn.py:150`、`vision/cli.py:23`、`ident/apply.py:24 TAU_NOMINAL` | 改讀 `plant.sensor.camera_fps()`（P4） |
| LEASE=5.0 / RENEW=1.0 / CLAIM_MS=1000 | hw-console `lease.py:17`；`client.py:28`；`web/zmove/main.js:13` | `hello.lease={ttl,renew}` 公告，client/page 讀它（P2/P3） |
| `SILENT_MS=4000` | `web/control/link.js:26`、`hwc/web/operator/link.js:8` | 見 DUP-05 |
| `Q_MAX=3.0`、`MAX_TURNS=40`、`MAX_ZERO=0.2`、`JUMP 2°`、`ENABLE_GAP 3°` | `linkcore.py:23`、`calib.py:41-42`、`realrun.py:28-29` ✔（部分） | 單一模組 `host/limits_real.py`（P2）彙整並加交叉測試 |
| `TURN = 2π/16` | `rezero.py:29`、`emu/rig.py:26`、`boardhome.py:43`、`tests/test_g474c_app.py:22` | 單一定義（P4） |
| `CURRENT_MIN/MAX/DEFAULT` | `host/link/wiremsg.py:24`（單一，正確） | keep |
| 校準路徑 | `calib.py:40,142`（單一，正確）；文件寫了不存在的 `calibration/calibration.json`（`ident/apply.py:3`；原列 `bringup.md:24` 經核無此路徑，已刪引用） | 改文件 |

## 12. 重複定義（DUP）

| ID | 概念 | A | B（/C…） | 差異 | 命運 |
|---|---|---|---|---|---|
| DUP-01 | enable/release/stop 前置條件 | `fwpower.py:84-133`（狀態機）、`Session.power` (`realsession.py:103-139`) | `legs/engine.py:129-156`、`legs/ops.py:49-63,155-158`、`realmachine.py:143-159`、`commands.py:70-72`、JS `power.js:10-17`、`zmove/main.js:11`、`status.js:153-160` | 6+ 份手抄；訊息不同；JS 只鏡像 enable/release；`CAN.clear` 死碼 | P2 `powerrules.py` 單一權威 + `hello.power_rules`/每幀 `host.power.can` |
| DUP-02 | release 守衛 | `Session._release_guard`（pose、qok、讀齡 ≤0.25 s、傾角 ≤5°） | sim 無、legs 無、bench 無、`release_retry(force=True)` 預設跳過 | 同一個手勢四種安全等級 | P0 預設翻轉；P2 統一 |
| DUP-03 | 操作面 | `web/control` | `web/zmove`、`host/legs/page.py`、`bench/motor.html`、`host.client`、`realconsole` | 5–6 個面、4 種傳輸（WS hub、裸 WS、HTTP 輪詢 ×2）、預設不同（速度 60 vs 20）、Release 武裝只 zmove/legs 有 | P3 收編 |
| DUP-04 | lease 續租 | `web/zmove/main.js:13,47,149`（1 s） | `host/client.py:28,138-152,233-234,281`（1.0 s）、`realcmd.py:29-30`（no-op） | 常數與 LEASE 無綁定；control 無實作 | P2 `hello.lease`；P3 `web/control/lease.js` |
| DUP-05 | operator 層 | `web/control/{bar,link,playout}.js`（238/90/52 行） | `hwc/web/operator/{bar,link,playout}.js`（52/50/58） | 同名匯出、不同簽名；Stewart 不用 `startOperator` | 決定：Stewart 保留自己的（已大幅客製）；hw-console 不動；不在本計劃合併 |
| DUP-06 | 政策表 | `hwc/serve/policy.py:36-44 HWC`（`_STOPS`） | `host/policy.py:21-50`（`POLICY`/`REAL_POLICY`/`TAKEN`/`KINDS`）；`realcmd.py:18 ACTIONS` = `wiremsg.py:22 ACTIONS` | `_STOPS` 兩份；`KINDS` 手寫含實機跑不了的 verb | P2 `verbs.py` 衍生 |
| DUP-07 | legs 兩扇門 | HTTP：start/pause/resume/stop/enable/release/trim/current | ctl：enable/release/stop/move/zero/quit | 動詞集不相交；release 實作兩份（`engine.do_release` vs `ops.command` 內嵌） | merge → delete |
| DUP-08 | 模式詞彙 | `modereg.py:19-21`（8） | `realframe.py:25`（idle「Hold」/move/script）、`realsession.py:46`（hold/balance）、`trial.py:29`、`main.js:172-179` 硬編 | 四套；hello 公告 hub 拒絕的模式 | P2 單一 |
| DUP-09 | move/Go | `commands.py:40-49`（sim，需 mode move） | `realmove.py:36-57`（real，無 mode、有 dry、certify）；legs min-jerk (`ops.py:192`) | 三個規劃器；契約不同 | P2：real 契約為標準，sim 補 `dry`，Z 工具走同一 verb |
| DUP-10 | 錄製寫入 | `hwc/run.py:129`、`record.py`、`realrecord.py`、`legs/record.py`、bench `lab_record.py` | — | 4 格式；provenance（git/`calibration_sha`/fw/cfg）組裝兩次；rounding 4 dp vs 5 dp；`meta.hz`/`meta.rate` | P5 |
| DUP-11 | 校準序列化 | `Calib.to_json`（`calib.py:81-83`）＋`calib.save`（`:162-177`） | `CalFile`（`calfile.py:107-128`）；原子寫碼兩份、皆無鎖 | 7 鍵 vs 20+；兩個 loader、兩個 validator（`ident/live.py:33` 略 meta ⇒ placeholder 檢查被跳過）；`turns` 語意兩種（`rezero.py:44-45` vs `derive_host` `calfile.py:161-163`） | P0 最小修；P4 `CalStore` |
| DUP-12 | `emu` plant 預設 | `host.emulator`/`launch()`：mujoco | legs daemon、多個測試：crude seed 3 (`daemon.py:167`) | 同名「emu」不同物理 | P5 明確化：參數必須顯式 |
| DUP-13 | Session 建構配方 | `realsession.serve`、`reallive.build`、`legs/daemon.open_session`、`bench/recover.py:32`、`hang_hunt.py:37` | — | kwargs 不同；`scale if emu else 1.0` 重複 | P1 抽 `Session.open_for(profile, …)` |
| DUP-14 | Balance 建構 | `automodes.build`（live 的感測器/KF/lag） | `Session._balance`（`realsession.py:195-211` 名目） | 實機忽略校準；tilt cap 守衛不同（`realframe.py:36-40` vs `_balance`） | P4 `ModeContext` |
| DUP-15 | 校準套用 | host 只套 legmap/zero | `Applied`（camera/latency/ball/wall/servo）無 host 消費者 | `latency` 結果需人工抄進 `--stamp-lag` | P4 |
| DUP-16 | 零點寫入來源 | `boardcal.zero_commands`＋`th_q`（`boardcal.py:48-50,193`）、`skipwatch`/`skiplanding` 經 ssh `lg`、`rezero`、`ident/step_level` | 權威 `legs/safety.py:36-41 th_q`；`boardrun.py:61-63 theta_of` 第三份 | 4 條零點路徑、3 份 θ↔曲柄映射 | P4 `cal.zero.apply` |
| DUP-17 | 視窗 id 清單 | `plan.js:4-19 PLAN` | `phone.js:19-20 GROUPS`、`desk.js:152` 特例 | 新面板要登記兩處 | P3 GROUPS 衍生自 PLAN |
| DUP-18 | min-jerk | `host/plan.py:50`（clamp，closure 內） | `host/returnbits.py:19,22`（clamp、自己的 T 公式 `1.875·|d|/150`）、`legs/safety.py:44`（**不 clamp**）、`rl/impactfull.py:34`（np.clip） | clamp 契約不同 | P5：非 closure 副本改 import `plan.min_jerk`（`plan.py` 不動；rl 在 closure 不動） |
| DUP-19 | smoothstep | `scripts.py:27`（分支 clamp；`realscripts.py:31` 重用） | `rl/catchres.py:110`；`host/profiles.py` 文件說 smoothstep、實作 raised-cosine（`:44-49`） | — | P5 修文件，其餘註記 |
| DUP-20 | 統計 | `legs/runstat.py:12` | `mech/servo_score.py:63`、`perfab.py:157`、`streamlat.py:71`、`delivery.py:147`、`tapreport.py:38` | 不同量、同名「delay/rms」 | P5 `tapestat` 只收 legs/tape；其餘註記 |
| DUP-21 | FRF | `host/legs/frf.py`（Welch/CSD、0.9 coherence） | `host/frf.py`（log-band H1） | 不同演算法 | P5：同模組兩個命名估計器，先 A/B |
| DUP-22 | HTTP mini-server | `legs/daemon.py:128-163`、`vision/camd.py:171-197`、`clouddash/server.py:203-232`、`bench/jog_http.py:42-91` | — | 各自 send／404；camd 永遠 200 | legs 刪；camd 修；其餘不動 |
| DUP-23 | 相機擁有者 | camd | camsrv | 兩個 VideoCapture 無協調 | P4 刪 camsrv |
| DUP-24 | 目標標記尺寸 | `Target()` 14.6 | `0.75*square`=14.625（`boardcal.py:207`、`camd.py:211`、`backing.py:118`）；`skipwatch.py:85,131` 忽略 `--square` | 0.025 mm | P4 `Baseline` 存 target |
| DUP-25 | 校準姿態表 | `host.cal.calibrate.CAM_POSES`（24，sim） | `boardrun.design`（21，實機） | `boardfit.py:13-14` 文件指錯 | P4 修文件 |
| DUP-26 | 其餘小重複 | `TURN`（4 處）、`host/safety/guard.py` vs `host/legs/safety.py` 同名、`MAX_ZERO` 註解 11.25° vs 0.2 rad=11.46°、測試 helper（`until` ×3、fake_g474 ×2） | — | — | P4/P5 |

## 13. 孤兒（ORP）

| ID | 項目 | 證據 | 命運 |
|---|---|---|---|
| ORP-01 | `machsel.run_real`（`machsel.py:125-129`）；felix 部署 `server.py:96-97` 還在呼叫它 | 無 main 呼叫者 | delete（P1 隨部署更新消失） |
| ORP-02 | felix `~/tmp/camsrv.py`、`camsrv.command` | 無 repo 消費者 | delete（P4） |
| ORP-03 | felix `legsd.py`（629 行）、`legsd-old/`、`lg.proto`、`lge`、`legsd.log` | 無程序引用 | delete（P5） |
| ORP-04 | felix `z-wt`（bench-108）、`board-wt`（d4c6ee71）：卻在服務類生產程序 | 兩 HEAD 已是 main 祖先 | delete（P5，程序遷完後 `git worktree remove`） |
| ORP-05 | `/private/tmp/sp2-run-1cda97fb…-28194` | 無活程序 | delete（P5 `felix-gc.sh`） |
| ORP-06 | `runs/zero-unbounded.json` 寫入端（`ops.py:97-98` ✔） | 無讀者 | delete（P4 隨 trim 重寫） |
| ORP-07 | `com.butler.stewart` plist＋150 MB 日誌 | 未載入 | 使用者決定 |
| ORP-08 | `bench/oscillation.trajectory()`（`oscillation.py:14-17`） | 僅測試 | delete（測試改 `lab_trajectory`） |
| ORP-09 | `~/tmp/sp2/{ctl-emu,runs-emu,data(613),scripts,proto,arms,run100*.json(22 MB 各)}`、15+3 份校準副本 | 無引用 | 歸檔冷藏碟後刪（P5） |
| ORP-10 | `web/control/pace.js` | 僅 `tests/pace.test.mjs:4`、`tools/ghostlat.mjs:14` | move → `tools/`（P3） |
| ORP-11 | `web/zmove.html`+`web/zmove/*` | 無頁連結、有測試 `test_real_move.py:53` | merge → delete（P3） |
| ORP-12 | `host/legs/page.py`＋legs 兩扇門 | 見 UI-5 | merge → delete |
| ORP-13 | `host/realconsole.py`＋`realsession.main` | 見 PR-10 | delete（P5） |
| ORP-14 | `bench/limits_plot.py`、`balance/sweep.py` | S1：零引用（`rally/sweep.sh` 是同名誤報） | delete（P5） |
| ORP-15 | `bench/{suite,multi_tune}.py` | 只有自身 docstring；是活的 LAB 工具 | keep；P0 加 `try/finally` |
| ORP-16 | `ident/boardfit.fit`（只有測試）、`ident/turns.py`（與 `boardhome.legs` 重複，未接線）、`ident/camera.pose_rows`、`Run.stale`/`follow_stalls`、`extrinsics.solve_ext`、`vision/boardsynth.py`、`vision/validate.py` | 僅測試 | keep（測試夾具）；`turns.py` 若 P4 後仍無讀者則刪 |
| ORP-17 | `.claude/worktrees/vision-rehome`（分支 `skip-landing-rest`，`d4c6ee71`）：整棵複本 | `git worktree list` ✔ | 先確認分支工作已合併或封存，再移除（P5） |
| ORP-18 | `design/out/bringup/up_reference.json`、`zero.json`、`camd info.json` | 無讀者 | delete（P4） |
| ORP-19 | felix `~/deploy/sp2-live` 舊 build（308 commit） | — | P1 更新 |
| ORP-20 | `hello.machine`（real hello 送出，無人讀 `realframe.py:43`） | — | P3 使用 |
| ORP-21 | `RealRunner.sent_log`（只服務 `Recording`） | `realrun.py:48,100` | P5 被 wiretap 取代 |
| ORP-22 | `host/streamlat.py` docstring 叫人在 oscar 跑（違反重運算規則） | — | P5 改文字 |
| ORP-23 | `web/control/win/desk.js:12` 未用 import `M` | — | P3 |
| ORP-24 | `ident/apply.py::Applied` 的 host 端消費者（缺） | — | P4 補 |

**非孤兒（誤報澄清）**：`ident/step_ball.py`、`ident/step_validate.py`（`ident/steps.py:80` `importlib` 字串派發）；`bench/*.html`（`jog_http.py` ROUTES）；hw-console `operator/{shell,keys,props}.js`（duck-sim 使用）；`vision/simhash.py`（`docs/hardware/camera.md:42,77`）；九個僅手動 CLI 的模組（`mrvalidate`、`oracle`、`fwlog`、`load_fit`、`plots4`、`report`、`tune_plot`、`streamlat`、`tapline`，皆有文件入口）。

## 14. Bug 清單（嚴重度：C 嚴重／H 高／M 中／L 低）

| ID | 級 | 描述 | 證據 | 修在 |
|---|---|---|---|---|
| BUG-01 | C | playground 無法操作實機：從不 `claim` | ✔ `web/control` grep；`realcmd.py:31-38`；`test_real_live.py:63-67` 斷言此拒絕 | P3-1 |
| BUG-02 | C | 實機由無管理、無認證、舊 build 的 legs daemon 驅動；tailnet 綁定可被任何到 8740 者 POST enable/release/current/trim；舊 build 無 SIGTERM 處理，`kill` 不煞車，只剩韌體 250 ms 靜默 fault 當後盾 | ◇ T1/T3/T10；`lg:14` | P0-4、P1、P2 |
| BUG-03 | H（潛伏） | `calib.save` 丟掉所有 bring-up 節；`CalFile.__init__` 對窄檔 raise；`derive_host` 會回頭覆蓋 `turns`；無鎖，跨程序 lost update | ✔ `calib.py:81-83,162-177`；◇ `calfile.py:113-116,161-163`；felix 現檔為窄格式故尚未實損 | P0-1、P4-1 |
| BUG-04 | H | legs engine 繞過 `Session.power`：無 pose/qok/讀齡/傾角守衛、stop 失敗只 log | ◇ `engine.py:129-156` | P2-4 |
| BUG-05 | H | 實機 Balance 用名目相機/KF/lag，`Applied` 不被讀 | ✔ `realsession.py:195-211`、`Applied` 無 host importer（grep） | P4-5 |
| BUG-06 | H | 視覺結果不整合：`boardcal.json` 無 z、`zero.json` 無讀者、靠人貼 `lg zero`；felix 根本沒有這三個檔 | ◇ T4/T5 | P4-3 |
| BUG-07 | H | `release_retry` 預設 `force=True` 跳過傾角守衛，被 `recover.py:37`、`hang_hunt.py:41,80` 靜默使用；`force` 由任何 lease 持有者送出無二次確認 | ✔ `realsession.py:141`；`realcmd.py:58` | P0-2、P2-1 |
| BUG-08 | M | 三程序爭一埠，輸家只見 pyserial 文字，無人知持有者 | ✔ `linkio.py:72`◇ | P1-3 |
| BUG-09 | H | 頁面不顯示「連到實機」：`hello.machine` 不被讀；`real` 只鎖 Pitcher 卡，其餘卡可按、事後被拒 | ✔ `realframe.py:43`；◇ `status.js:116-122`、`main.js:124-128` | P3-2 |
| BUG-10 | H | lease 不可見（無持有者、無接手/釋放、「another page has control」落入 Now 警示） | ◇ `refusals.js`、`main.js:226-283` | P3-1 |
| BUG-11 | H | 模式列說謊：hello 給 move/script 模式，`mode` 只收 idle；Move 卡只在 mode move 出現，實機進不去；測試斷言與程式不符 | ✔ `realframe.py:25`、`realcmd.py:72-76`、`test_real_live.py:45` | P2-3、P3-3 |
| BUG-12 | H | `rezero` 先 `m.origin()` 後 `save`，失敗留下已重標的 G474＋未變檔案；docstring「the machine, then, is as it was」不實 | ✔ `rezero.py:89,94`（◇ 行號） | P4-1 |
| BUG-13 | H | 校準 sign-off 缺口：`legmap` 不加 `--confirm` 也通過；`_measured` 彈掉 placeholder/signed_off；`require_signed` 只看 placeholder/identity | ◇ `calfile.py:61-62,172-179`、`calib.py:130-138`、`step_homing.py:85-91` | P4-1 |
| BUG-14 | M | `ranges` 在實機需 lease，無 ROUTE ⇒ 每次拖 slider 進警示；`claim` 亦無 ROUTE | ◇ | P3-3 |
| BUG-15 | H | `skipwatch check --apply` 單一 still 即對所有非 ok 腳（含「MOVED」非整齒）下 `lg zero`；`skiplanding` 要求第二張一致＋整齒 | ◇ `skipwatch.py:195-236`、`skiplanding.py:52-68` | P4-3 |
| BUG-16 | H | legs ctl：單 token 行殺死 daemon；`move` 覆蓋進行中 run/ramp；`release` 無狀態檢查；HTTP 逾時仍留佇列後執行 | ✔（解析在 try 外、release 無檢查）◇ 其餘 `ops.py:149-158,193`、`daemon.py:156-159` | P0-4 |
| BUG-17 | M | `power('enable')` 在 runner 已死後仍被接受（只查 `h.lost`） | ✔ `realsession.py:108-109`；`runner.failed` 只在 `report()` ◇ | P0-2 |
| BUG-18 | M | 被拒的 power 動作（非 enable）仍終止執行中腳本（`finally: live.hold()`） | ✔ `realcmd.py:57-61` | P0-3 |
| BUG-19 | M | `stopScript` 實機 leader-only | ✔ `policy.py:32-35` | P0-3 |
| BUG-20 | M | `host.client power stop` 先 claim ⇒ 他人持有時 Stop 被拒（違背「Stop is every page's」）；sim 上 `claim`/`record` 皆失敗且被拒的 claim 仍取 lease | ✔ `client.py:281`；◇ T2 | P0-3 |
| BUG-21 | M | `Session.open` 在 `cls()` 失敗時洩漏 machine/emulator child/log | ◇ `realsession.py:71-78` | P0-2 |
| BUG-22 | M | emu 校準錯配：session 存 IDENTITY，machine 用 emulator 自己的；legs run header 的 zero/turns 記錯 | ◇ `machsel.py:108-115`、`realsession.py:67,78` | P2-4 |
| BUG-23 | M | 未驗證韌體面：BOOTING 的 G474 且某 drive 已 ON 時 host 可能送 CONFIG（host 只看狀態標籤，韌體 drive 檢查需 `cal_valid`，MCU reset 後為假） | ◇ `linksup.py:108-113`、`fw_config.c:57-64`、`fw_run.c:21-30` | **spike S-5**，須韌體讀碼或 emu 重現 |
| BUG-24 | M | Stop 發生在 move 規劃期間不取消待決計畫；規劃（≤120 s）回來前再 Enable，Go 仍安裝 | ◇ `realmove.py:46-54`、`reallive.py:139-149` | P2-3 |
| BUG-25 | M | bench：`POST /api/cmd` 無 Origin/Content-Type 檢查；`stop_all` 遇第一個失敗 drive 即中止（後面 drive 未煞車）；`lab` 埠 8740 vs 8745；文字 400 vs `READ_HZ=500`；suite/tune/multi_tune/limits 無 `try/finally`；`limits.py:72` IndexError | ◇ `jog_http.py:91-101`、`jog.py:234-238`；✔ 埠 | P0-5 |
| BUG-26 | M | 重播誤標：legs replay 以原始 hash 標記，實際送的是重採樣後的執行路徑；`command()` 取 running tick、`stat_of` 取全部有指令 tick、`np.arange` 丟最後樣本；`dropped` 無分析讀取 | ◇ `host/legs/replay.py:29-30`、`host/legs/record.py:138,144,148` | P5-1 |
| BUG-27 | M | 測試/文檔腐敗：`test_real_move.py:39` 運算子優先序錯 `(A and B) or C`（`dry is False` 在預期路徑上永不被強制）；`tools/run.sh:17-18`/`lane-pin.sh:4` 註解與 `run.sh:125` 行為矛盾；`tests/test_lane_place.py:44` 設 `SP2_HEAVY_HERE=1` 沒走預設路徑；`test_real_no_sim_imports` 只覆蓋 4 模組；real 路徑 emu 測試無 `slow` 標記 | ◇ T11（讀碼）；✔ `test_real_live.py:45` | P0-6、P5-6 |
| BUG-28 | M | 並排對照缺位：real 與 sim 只能離線比（`gap.py`，且吃 legs 格式）；real 的 raw `Run` 不落地（只存衍生 F1）⇒ 實機腳本 run 無法餵 ident servo/latency | ◇ `realrecord.py:123-135` | P5-1/2 |
| BUG-29 | M | 部署：playground 落後 308 commit；`kickstart -k` 對持有實機的 owner 送 SIGTERM（stop 但可能 drives on）無「非 off 不重啟」閘；camd 只能從已登入 Terminal 啟動 | ◇ T10 | P1-4 |
| BUG-30 | M | camd 抓取執行緒死亡無訊號；`self.rec` 競態；`/record` seconds NaN；HTTP 永遠 200；`NICE=10` 疊在 `nice -n 19` | ◇ `camd.py:83-109,122-192` | P4-4 |
| BUG-31 | M | 視覺品質：lens rms 0.69 px（>0.3）；姿態落在 3 重對稱歧義；`LIMIT=0.6°` 與唯一記錄 0.549° 邊際薄；`latency.estimate` 用未套 zero/trim 的 `read_q` FK（偏差量級未測） | ◇ T4/T5 | P4-6 |
| BUG-32 | L | `ident.bringup`：`servo --scale 0.5` raise；`dry_step` 寫 `servo_dry` 不經 `record`；`validate` DEPENDS 缺 `camera`；`apply` 接受粗 level zero；`can` 步驟會對未通電 G474 送 CONFIG、TEC/REC 為 None | ◇ T4 | P4-6 |
| BUG-33 | L | `hwc.run.write` 非原子；`write_index` 接受任何 dict；`unique()` 與建構式不一致（拒絕 vs 改名 `name-2`）；`Run.load` 無條件要求 `frame_truth_t` | ◇ | P5-1 |
| BUG-34 | L | 其他：`SIGHUP` 只為 real 註冊（`server.py:110-111`）；emulator stdin 錯誤殺 emulator、`reboot` 每次洩漏 ≈448 KiB；`livestate.pick_camera` 缺參數 IndexError (`livestate.py:42-46`)；`Machine` Protocol 缺 `leg`/`origin`（`machine.py:69-78`，closure 內）；`ACTIONS` 兩份；`realsession.py` docstring 過時；`MODES` 缺 move/script 標籤 | ◇ | 分散於 P0/P2/P5 |
| BUG-35 | L | 幾何出處不明：felix 校準 meta「crank 108.6 mm（bench-108）」vs CLAUDE.md 68.8 mm；無任何校準欄位記 rig 身分 | ◇ T4/T10 | 使用者確認＋P4-1 `rig_sha` |

## 15. 命運總表（每個項目 → 工作流）

| 範圍 | keep | merge into（目標） | delete | 工作流 |
|---|---|---|---|---|
| 擁有者 | `host.server`（O-1）、`bench.jog`（LAB）、emulator | legs daemon→O-1 profile；`recover/hang_hunt`→hub 客戶端或 `tools/` | `realsession` console、`run_real` | P1,P2,P5 |
| 部署 | PR-01（改 plist 進 repo）、PR-08 | z-wt/board-wt 功能→`sp2-live` | camsrv、legsd*、z-wt、board-wt、orphan lane | P1,P4,P5 |
| 頁面 | UI-1、UI-2、UI-3、UI-6 | UI-4（zmove）、UI-5（legs 頁）→UI-1 | 兩頁本體 | P3,P5 |
| 指令 | verb 目錄、`host.client` | `lg`、ctl、legs HTTP→`host.client legs …`＋hub verb | `lg`、ctl 目錄、`page.py` | P2,P5 |
| 安全規則 | `Session.power` 邏輯 | 抽到 `powerrules.py`；sim/legs 共用 | JS CAN 表、`CAN.clear`、ctl inline release | P2 |
| 校準 | `calib.load/validate/require_signed` | `calib.save`＋`CalFile.save`＋`rezero` 寫入→`CalStore` | `zero-unbounded.json`、`zero.json`、`up_reference.json`、手工快照 | P0,P4 |
| 視覺 | camd、ChArUco 流程、skiplanding 邏輯 | `skipwatch --apply`／`skiplanding`→`cal.zero.apply`＋`skipmonitor`；`boardcal.json`→`board` 節 | camsrv | P4 |
| 錄製 | FM-2 容器、FM-1 重播檔 | FM-4→`Run.from_tape`；writers→`tape.py` | `runstat.py` 殼、`sent_log` | P5 |
| 並排 | `ghost.js`、`replay` | — | `gap.py` 孤兒化後 | P3,P5 |
| 模式 | `modereg.MODES` | `realframe/realsession/trial` MODES→它 | 頁面硬編列 | P2,P3,P4 |

## 16. 可執行步驟

**通用規則（每步都適用，不再逐步重述）**：檔案 ≤ 300 行；Python 一律 `uv run`；重運算與 pytest 走 `sh tools/run.sh`（felix）；合併閘 = `npm run lint` + `npm run test:changed`（不跑全套）；動 `rl/fit`、`host/delivery`、`space/limits`、`twin/build` 及其 import 閉包前先跑 `uv run python tools/closure-guard.py`；hw-console 的 schema 凍結（只加不改；要改先在 hw-console commit+push 再升 pin）；每個 commit 立刻 `git push`；回滾 = `git revert <該 commit>`（每步獨立 commit，非破壞）。需要接觸實機或 felix 的步驟標「人工」：agent 不碰序列裝置、不替使用者重啟 felix 服務（見 §19）。

### P0 安全與資料遺失修補（互相獨立，可並行；皆在 closure 外，除非另註）

**P0-1 校準保存不丟節（BUG-03 最小修）**
- 檔案：改 `host/cal/calib.py`；新增 `tests/test_calib_preserve.py`。
- 函式：`Calib` 增 `extra: dict`（`load` 讀入所有非 host 頂層鍵，`to_json` 輸出 host 7 鍵＋extra）；`save()` 改為「讀現有檔→只覆寫 host 擁有的 7 鍵→原子替換」，加 `fcntl.flock` 側檔 `.lock`，寫前複製舊檔到 `calibration.history/<utc>-<actor>.json`（`save(..., actor="host")` 新參數預設 `"host"`）。`validate()` 不變。
- 行為：富檔經 `rezero`／`apply_trim`／`apply_current` 後，所有非 host 鍵逐位元組不變；舊 7 鍵檔行為不變；`calibration_sha` 以標準化 JSON 計。
- 測試：`test_save_keeps_bringup_sections`（造含 `kind/steps/camera/ball` 的檔→`rezero`/`ops.apply_trim`/`apply_current`→斷言非 host 鍵相同）、`test_save_writes_history_snapshot`、`test_save_two_writers_serialize`（兩執行緒）、`test_narrow_file_roundtrip`、既有 `tests/test_calib.py`、`test_rezero*.py` 保持綠。
- 驗收：上述測試全綠；`closure-guard` 通過（先確認 `host/cal/calib.py` 不在 closure，spike S-1）。
- commit 邊界：1 個（calib.py＋測試）。回滾：revert。注意：`CalFile.__init__` 對窄檔仍 raise，屬 P4。

**P0-2 Session 安全小修（BUG-07、17、21）**
- 檔案：`host/served/realsession.py`、`bench/recover.py`、`bench/hang_hunt.py`、`tests/test_realsession_safety.py`。
- 函式：`Session.power`：enable 在 `self.runner.failed` 時 `ValueError("not while the host loop has died: …")`；`release_retry(force=False)`；`Session.open` 把 `cls(...)` 納入既有 try/finally（關 machine、emulator child、log）；`recover.py:37`、`hang_hunt.py:41,80` 明確傳 `force=True` 並印警告「人手扶板」。
- 測試：`test_enable_refused_after_runner_failed`、`test_release_retry_default_guarded`、`test_open_failure_closes_machine`（`cls` 拋例外後 fake machine 已 close）。
- 驗收：三測試綠；`grep -n "release_retry(" -r` 全數顯式參數。commit：1。回滾：revert。

**P0-3 lease／政策小修（BUG-18、19、20）**
- 檔案：`host/policy.py`（`REAL_POLICY.free` 加 `("stopScript", None)`——先核對 `REAL_POLICY.key(msg)` 的 action 為 None 的鍵形）、`host/served/realcmd.py`（修 docstring `:3`；`power()`：僅 `ValueError` 型的**前置守衛拒絕**且 action≠stop 時不 `hold()`，其餘（含 stop 任何失敗、link 錯誤）仍 `hold()`）、`host/client.py`（`power stop` 與 `status` 類不 `claim`；`_params` 捕 ValueError/TypeError 轉乾淨訊息；加 `--leg`、`--timeout`）、`web/control/scriptcard.js:28` 註解對齊。
- 測試：`tests/test_real_live.py::test_stopscript_free_for_non_leader`、`test_refused_release_does_not_end_script`、`test_stop_failure_still_holds`；`tests/test_real_client.py::test_power_stop_does_not_claim`、`test_params_error_clean`。
- 驗收：測試綠；手動（emu）非 leader 頁 `stopScript` 被接受。commit：1–2。回滾：revert。

**P0-4 legs daemon 硬化（BUG-02、16）——過渡，P2 後整體刪除**
- 檔案：`host/legs/ops.py`、`host/legs/daemon.py`、`host/legs/engine.py`、`tests/test_legs_pure.py`/`test_legs_emu.py`/`test_legs_signals.py`。
- 函式：`ops.command`：`line.split()` 與解析移入 `try`，壞行回報而非拋出；ctl `release` 改呼叫與 HTTP 相同的 `eng.do_release`（單一實作、含狀態檢查）；ctl `move`：run 或 ramp 進行中拒絕；HTTP 逾時（`daemon.py:156-159`）從佇列撤回該請求；daemon HTTP 加入 allow-list（重用 `hwc.serve.access` 或 `SP2_ALLOW`）；確認 SIGTERM/SIGHUP→`eng.shutdown`+`session.close`（repo build 已有 `daemon.py:76-79`）。
- 測試：`test_ctl_malformed_line_does_not_kill`、`test_ctl_release_state_checked`、`test_ctl_move_refused_during_run`、`test_http_timeout_dequeues`、`test_daemon_rejects_unlisted_peer`、`test_sigterm_brakes`（emu）。
- 驗收：測試綠。**人工**（§19 H-1）：使用者在 drives 為 off 的時段，從含此 commit 的 main 衍生 worktree 重啟 felix daemon（`lg start` 指向新 worktree），取代 `z-wt`。commit：1。回滾：revert＋使用者改回舊 worktree。

**P0-5 bench LAB 修補（BUG-25）**
- 檔案：`lab`（`HTTP_PORT` 預設 8745）、`bench/jog_http.py`（拒絕非 `application/json` 與非本機 Origin）、`bench/jog.py:234-242`（`stop_all` 逐 drive `try`，一律清 `synced`）、`bench/motor.html`（400→500 Hz 字樣）、`bench/{suite,tune,multi_tune,limits}.py`（`try/finally rig.stop_all()`；`limits.py:72` 空 `bus_states()` 防呆）、`tests/test_bench_jog_exit.py`、`tests/test_bench_oscillation.py`。
- 測試：`test_stop_all_continues_after_failure`、`test_post_rejects_foreign_origin`、`test_limits_empty_bus_states`。
- 驗收：測試綠；`lab` 開在 8745。commit：1。回滾：revert。

**P0-6 測試腐敗修補（BUG-11、27 的測試部分）**
- 檔案：`tests/test_real_live.py:45`（對齊實際 hello：暫以 `['idle','move','script']`，P2-3 會再改）、`tests/test_real_move.py:39`（改為 `p["dry"] is False and (isclose(T, Tmin/0.5) or abs(T-2*Tmin)<1e-6)`）、`tests/test_real_no_sim_imports.py`（先 spike S-4：確認 `host.served.realsession`、`host.served.reallive` 無 mujoco/coal；是才加入 `MODULES`）。
- 驗收：三檔經 `sh tools/run.sh 2 uv run pytest …` 全綠。commit：1。回滾：revert。

### P1 擁有者、拓樸、部署

**P1-1 `host/paths.py` ＋ `deploy/endpoints.json`（單一位址來源）**
- 新增：`host/paths.py`（`state_dir()`（env `SP2_STATE_DIR`，預設 repo 內 `design/out`）、`calibration_path()`（仍尊重 `SP2_CALIBRATION`）、`runs_dir()`、`board_dir()`、`endpoints()`）、`deploy/endpoints.json`（`felix`、`oscar` IP；埠 `sim:8730`、`real:8731`、`bench:8745`、`camd:8751`、`preview:8710`）；shell（`tools/where.sh`、`felix-lib.sh`、`plat.sh`）與 node（`tools/pgperf.mjs`）讀同一 JSON。
- 改：`vision/camd.py:42-43`、`host/cal/boardrun.py:31`、`host/cal/skipwatch.py:51`、`host/legs/daemon.py:41,176`、`host/machsel.py:68`、`README.md:24`、`lab`。
- 測試：`tests/test_paths.py`（env 覆寫、預設不變、JSON 欄位齊全）、`tests/test_endpoints_single_source.py`（grep 禁止字面 IP/埠於清單外檔案）。
- 驗收：grep `100\.118\.39\.104|8751|8740` 於程式碼只剩 `endpoints.json` 與測試；舊預設在 oscar 行為不變。commit：2（paths＋測試；字面替換）。回滾：revert。

**P1-2 `host.server` 可由 env 選機器 ＋ `--check` ＋ `/api/deploy`**
- 改：`host/machsel.py`（`server_cli` 讀 `SP2_MACHINE`，預設 sim；不自動偵測裝置）、`host/server.py`（`--check`：載入校準、assets、import 後即退；`GET /api/deploy` 回 `{sha, dirty, uptime, machine:{kind,spec}, calibration_sha, state_dir}`）、`host/served/realframe.py`、`host/hostframe.py:machine_hello`（hello 之 `machine` 改為 dict `{kind, spec, calibration_sha, signed_off}`；sim 也送 `kind:"sim"`；舊字串形保留一版以免舊頁壞）。
- 測試：`tests/test_server_check.py`（`--check` 在缺校準的 real 退出非零且訊息清楚）、`tests/test_real_live.py::test_hello_machine_dict`、`tests/test_deploy_endpoint.py`。
- 驗收：測試綠；`hello.machine.kind ∈ {sim,emu,real}`；hwc schema 只加不改（`tests/test_schemas.py` 綠）。commit：2。回滾：revert。

**P1-3 序列埠擁有者鎖（BUG-08）**
- 新增：`host/serialowner.py`：`claim(dev, who)`（`flock` 於 state 目錄 `serial-<dev>.owner`，內寫 pid/cmd/commit/start）、`holder(dev)`；在 `machsel.open_machine` 與 `bench/jog.py` 開埠前呼叫；輸家得訊息「<dev> 由 pid N（cmd，commit，已跑 X）持有」。
- 測試：`tests/test_serialowner.py`（雙開第二者得到點名第一者的訊息；崩潰後鎖自動釋放）。
- 驗收：測試綠；真實 `exclusive=True` 仍是最後防線。commit：1。回滾：revert。

**P1-4 部署腳本與 plist（BUG-29）**
- 新增：`deploy/launchd/com.stewart2.twin.plist.in`、`com.stewart2.real.plist.in`（`RunAtLoad`、`KeepAlive{SuccessfulExit=false}`、`ThrottleInterval 30`、`ExitTimeOut 60`、env `SP2_MACHINE`、`SP2_ALLOW`、`SP2_STATE_DIR`、日誌至 `~/sp2-state/logs`）、`deploy/install.sh`（冪等 `launchctl bootout/bootstrap`）、`deploy/deploy-felix.sh <sha|main>`（步驟：`git fetch`→讀 `host.client hello`：real hub 非 off ⇒ 拒絕（`--force` 為人旗標）→暫存 worktree、`uv sync --frozen`、`web/assets` 經 `tools/run.sh` 背景建置→`host.server --check`→切換→`kickstart -k`→append `~/sp2-state/deploy.log {sha,time,prev}`；回滾＝以前一 sha 再跑）、`deploy/newsyslog.conf`。
- 測試：`tests/test_deploy_gate.py`（對 fake hello 驗閘；腳本以 `--dry`）。
- 驗收：`sh deploy/deploy-felix.sh --dry main` 印出計畫與閘結果。**人工**：實際在 felix 執行、載入 `com.stewart2.real`（H-2）。commit：2。回滾：revert＋`deploy-felix.sh <prev>`。

**P1-5 felix 狀態目錄遷移（人工）**：把 `~/tmp/sp2/{calibration.current.json,calibrations,runs,board}` **複製**（不搬）到 `~/sp2-state/`，核對數量與 sha256；舊檔留到 P5 驗證後歸檔。agent 提供 `deploy/migrate-state.sh --dry`（只列清單與雜湊）。驗收：計數 266 runs、15+3 校準、`board/` 相符。回滾：舊路徑原封。

### P2 單一指令層與安全權威

**P2-1 `host/safety/powerrules.py`（純函式權威）**
- 新增：`Verdict(ok, code, message, hint)`、`verdict(action, status, ctx, *, force=False, leg=None)`、`can_all(status, ctx)->dict`、`TABLE`（狀態集合資料）；code：`pose_unknown, qok_bad, reads_stale, tilted, host_dead, state_not_allowed, needs_lease, needs_confirm`。涵蓋 R1–R9、R28。
- 改：`host/served/realsession.py:power()` 委派；`host/commands.py:69-72` sim power 委派（模擬輸入守衛參數，使 sim 拒絕實機會拒絕的 release）；`host/served/realframe.py`/`hostframe.py`：hello 加 `power_rules`，每幀 `host.power.can`（加欄位，不改既有鍵）。**不改 `fwpower.py`/`machine.py`（closure）**；reboot/qok/release-confirm 的 sim 模型對齊與 `Machine` Protocol 補 `leg`/`origin` 列為 stamp-day 項（§19 H-6）。
- 測試：`tests/test_powerrules.py`（表驅動：同一批案例對 `Session`、`commands`、legs 呼叫）、`tests/test_fw_constants_pin.py`（把 `REST/SETTLE/USB_FAULT/RELEASE_AFTER/RECHECK/CHECK_FOR/CLEAR_QUIET/ENABLE_TRIES/CLEAR_WAIT` 對 `fw_cfg.h` 釘住；記錄 `SILENCE` 0.3026 vs `FW_SILENCE_MS 300`）。
- 驗收：sim 與 real 對同一 `(status, ctx)` 回同 verdict；`test_live_parity.py` 位元一致保持綠。commit：2。回滾：revert。

**P2-2 `host/verbs.py` 目錄**
- 新增：`Verb(name, args, pre, safety, kinds, lease, urgent, widget, cli)` 凍結表；`policy.py` 的 `POLICY/REAL_POLICY/TAKEN/KINDS`、`ACTIONS`（取代 `realcmd.py:18`，改 `from wire import ACTIONS`）全由它衍生；hello 加 `verbs`（只加）；`host/client.py` 子指令由 `hello.verbs` 生成，保留既有 CLI 形狀；新增 `host.client claim|move [--dry]|legs …|cal …` 在各自 P 完成後出現。
- 測試：`tests/test_gate_kinds.py` 改雙向（目錄 ↔ dispatcher）、`tests/test_verbs_catalog.py`（每個 verb 有 GUI widget 或明載無 GUI 的理由；每個 widget verb 有 CLI）。
- 驗收：刪除手寫 `KINDS` 後既有 policy 測試全綠。commit：2。回滾：revert。

**P2-3 模式詞彙與 real move/script 契約（BUG-11、24）**
- 改：`host/modereg.py`（加 `needs`、`kinds`）；`realframe.py`、`realsession.py`、`trial.py` 刪私有 MODES；real hello 發 `modereg.MODES` 過濾後的清單附 `ready/missing`；`Session` 內部標籤 `hold`→`idle`；`realmove.py`/`realscripts.py` 以「動作」而非「模式」呈現（hello `actions`）；`realmove.drive()` 加 Stop-epoch 檢查（Stop 後作廢待決計畫）；sim `commands.py` 補 `move` 的 `dry`，並允許與 real 相同的無 mode 呼叫（既有 mode move 流程保留相容）。
- 測試：`test_real_live.py` 對齊；`tests/test_real_move.py::test_stop_during_planning_cancels_go`；`tests/test_sim_move_dry.py`。
- 驗收：頁面不再收到會被拒的模式；`test_page_contract.py` 綠。commit：2。回滾：revert。

**P2-4 legs 變成同一擁有者的 profile**（先 spike S-2：確認 `Host` 能否直接給曲柄角；不行則 profile 內保留 200 Hz 自有路徑）
- 新增：`host/legs_mode.py`（或 `RealLive` 的 profile）：verbs `legs.start/pause/resume/stop`、`cal.trim`、`cal.zero`、`cal.current`、`legs.move`，皆經 `powerrules` 與 lease；`--profile legs`（env `SP2_PROFILE`）= 平台未裝：只放寬傾角守衛並在 run header 記錄 `profile`，其餘守衛不變；從 `host/legs/{safety,run,record,engine}.py` 搬入並改名 `host/legs/safety.py`→`limits.py`（消除與 `host/safety/guard.py` 同名，DUP-26）。emu 校準取自 machine（BUG-22）。
- 刪除（延到 P5-4，待 parity）：`daemon.py`、`ops.py` 兩扇門、`page.py`。
- 測試：`tests/test_legs_profile.py`（emu：run/trim/current/zero 經 hub；非 leader 被拒；sim 無此 verb）、`test_legs_pure.py` 搬遷、`test_legs_emu.py` 對應。
- 驗收：原 legs 全部動詞在 hub 上有對應；run 檔格式仍可被 `gap/frf/runstat` 讀。commit：3。回滾：revert（daemon 尚在）。

**P2-5 sim 回應 `claim`**：`host/commands.py:77-78` 加分支回「claimed」；`hwc` 側不動。測試 `tests/test_sim_claim.py`。commit：1。

### P3 playground 成為唯一 GUI

**P3-1 lease 與接手控制（BUG-01、10）**
- 新增：`web/control/lease.js`（`makeLease(link)`：`claim()`、持有時每 1 s 續租（讀 `hello.lease.renew`，無則 1 s）、解析 `frame.driver`、暴露 `state ∈ {you, other, free}`）；`web/control/bar.js` 加 lease chip＋「接手控制」鈕；`web/control/refusals.js` 加 `claim`、`ranges` ROUTE；slider `ranges` 詢問僅在 `state==='you'` 或 sim 時送（`main.js:82`）。
- 測試：`tests/lease.test.mjs`（續租節奏、他人持有時狀態、過期後可接手）、`tests/realws.py` 加 playground claim 流程、`tests/control_*.test.mjs` 既有保持。
- 驗收：emu 上開 `control.html` 按「接手控制」後 Enable/Move/Script 可用；他頁持有時顯示 `other` 且僅 Stop 可用。commit：2。回滾：revert。

**P3-2 機器身分與統一 gate（BUG-09）**
- 改：`web/control/status.js`（`gateFrom` 納入 `kind`、`lease state`、`hello.verbs`/`caps`，`whyNot` 去 `sim` 特例）、`web/control/main.js:124-128,214`（以 `hello.machine.kind` 取代 `!m.sim`）、`web/control/bar.js` 頂欄永久徽章 `SIM | EMU | REAL <device>`＋文件標題；錄製中橫幅。
- 測試：`tests/control_gate.test.mjs`（real/無 lease 時各卡鎖與理由）。
- 驗收：實機頁面任何時刻可見「REAL」；鎖定的控制附原因；不再有「點了才被拒」。commit：1–2。

**P3-3 模式列與 ROUTE（BUG-11、14）**：`web/control/main.js:172-179` 改由 `hello.modes` 建；`ready:false` 者停用並以 `missing[]` 當 tooltip。測試 `control_modes.test.mjs`。commit：1。

**P3-4 單一電源卡**：刪 `power.js` 的 `CAN` 表與死碼；按鈕狀態讀每幀 `host.power.can`（P2-1）；加共用兩段 Release 武裝（3 s，取自 `zmove/main.js:98-102`）；`force` 僅在 `hello.verbs.power.force==='human'` 時以第二確認出現。測試 `control_power.test.mjs`。commit：1。

**P3-5 收編 zmove 為 Bench 工作區 Z 工具**：新增 `web/control/bench/ztool.js`＋搬 `gauge.js`；dry-run 走同一 `move {dry:true}`；刪 `web/zmove.html`、`web/zmove/*`；`tests/test_real_move.py:50-56` 改測 control 頁面；`docs/entrypoints.md` 更新。驗收：Z 小面板所有行為（含 Space=Stop 不重複觸發、規劃中 socket 斷線重置、輸入中不被覆寫）在 control 內以測試覆蓋。commit：2。回滾：revert（zmove 在歷史中）。

**P3-6 工作區（Operate／Bench／Calibrate／Compare）**：`web/control/plan.js` 改為 `{workspace: [...]}`，`win/phone.js` GROUPS 由 PLAN 衍生、刪 `desk.js:152` 特例；新增 `workspace.js`；`pace.js` 移 `tools/`；`desk.js:12` 刪未用 import。測試 `control_workspace.test.mjs`、`web_imports.test.mjs`。commit：2。安全列（Power/E-STOP/身分/lease）在所有工作區常駐。

**P3-7 Legs 面板（依賴 P2-4）**：`web/control/bench/legs.js`（trim、current、zero、run/traj/roundtrip、pause/resume）全走 hub verb。commit：1。

### P4 校準與視覺整合

**P4-1 `CalStore`＋sign-off＋rezero 日誌（BUG-03、12、13、35）**
- 新增 `host/cal/calstore.py`：`update(actor, reason, fn, expect_rev=None)`（flock→讀→`fn`→`calib.validate`→歷史快照 `history/NNNN-<utc>-<actor>.json`＋`index.jsonl`→`os.replace`，`rev`+1）、`Conflict`、`begin/commit`（日誌式）、`history/diff/restore`、`signoff` 記錄 `{by,at,rev,hash(legmap,sign,turns),confirmed}`、`meta.rig_sha/crank_mm` 與 `rig.json` 比對。`calib.save` 變薄殼（P0-1 的保留鍵邏輯併入）；`ident/calfile.py` 的 `CalFile` 改為 store 的客戶端（刪其原子寫與 loader、刪 `_measured` 彈 `signed_off`）；`derive_host` 僅在 store `rev` 與步驟輸入 rev 相符時執行，rezero 令相依步驟（`homing/level/level-final`）標 `stale` 而非被回寫覆蓋。
- `host/cal/rezero.py`：`begin("rezero")`→`m.origin(k_of)`→讀回驗證→`commit`；失敗/例外試 `origin(舊 k_of)` 並清標記；啟動時有未決標記→擁有者強制比對 STATUS q 與 CONFIG hash 才可 enable（spike S-3：ORIGIN 是否易失）。
- `host/cal/calib.py:require_signed`：需 `signoff` 且雜湊吻合且 `leg_map.confirmed`；舊檔相容（`signed_off` 仍讀）。
- 測試：`tests/test_calstore.py`（B1 回歸、並發 Conflict、history/restore、legmap 變動使 signoff 失效、`confirmed:false` 實機拒絕、rezero 日誌與回滾用 fake machine、舊窄檔載入）、`tests/test_real_no_sim_imports.py` 保持。
- 驗收：上列全綠；felix 窄檔經 `CalStore` 載入無損並產生 rev 0。commit：3（store；rezero；signoff）。回滾：revert（`calib.save` 舊行為在 P0-1 已安全）。

**P4-2 `cal.*` verbs 與 UI**：`host/calverbs.py`（`cal.status|next|plan|history|diff` 免 lease；`cal.zero.apply|trim|current|signoff|restore|step.run|upload` 需 lease、machine off/stopped 守衛）；`host.client cal …`；`web/control/calibrate/*.js`（面板：出處標頭〔路徑/sha/年齡/各步驟/rig 一致性〕、每腿 Trim/Fold/Zero、current、legmap/sign、Level、Camera、Latency）。測試 `tests/test_calverbs.py`、`control_calibrate.test.mjs`。驗收：agent 與 GUI 同一 verb 完成「查狀態→套用→簽核」。commit：3。

**P4-3 視覺進同一檔，`cal.zero.apply`（BUG-06、15）**：`host/cal/boardcal.py` 經 store 寫 `lens`、`board`（10 參數＋sd＋rms＋z 提案＋`rig_sha`＋target 規格）；`cal.zero.apply(source="board", legs, rev)` 直接 `rezero(session, 曲柄弧度真值)`（只讀 `boardhome.legs` 的曲柄值，刪 `boardcal.th_q`/`zero_commands`/`lg zero` 與 `host/cal/boardrun.py:61-63 theta_of`）；規則：機器 off/stopped、靜止、1° 容差、**第二張一致＋整齒**、`LIMIT`/`TRUST_PX` 閘；新 `host/cal/skipmonitor.py`（owner 端定期檢查）取代 `skiplanding` 程序；`skipwatch check --apply` 刪除或只呼叫同一函式；`Baseline` 存 `target`。測試 `tests/test_ident_skipwatch.py` 改、`test_skipmonitor.py`、`test_boardcal_store.py`。驗收：沒有任何程式碼路徑在單一 still 上對非整齒腳施零；`grep -r "lg zero"` 無結果。commit：3。

**P4-4 camd 唯一相機擁有者（BUG-30）**：`vision/camd_core.py`（≤300 行，建在 `UsbSource`；兩個 head：ChArUco、球）、`vision/remote.py:RemoteSource`（實作 `Source` 經 HTTP）、`vision/cli.py` 加 `--camera camd:<url>`；supervision：抓取例外記入 `/status{camera:"dead"}` 並非零退出；`rec` 加鎖；`seconds` 有限；HTTP 真狀態碼；`NICE`/`MAX_FPS` 保留；改讀 real hub `/ws` 取代 `ctl/status.txt`；`host/livestate.py:42-46` 修 IndexError；刪 camsrv。**人工**（H-3）：camera TCC 授權與 launchd GUI domain／app bundle spike；失敗退守 Terminal login item。測試 `tests/test_camd_core.py`（假 Source）、`test_remote_source.py`。commit：3。

**P4-5 實機模式（BUG-05、DUP-14/15）**：`host/modectx.py`（`ModeContext`；`from_live`／`from_real`）、`host/applied.py`（host 端載入 `Applied`，`Session.open` 載一次）、`host/safety/modegate.py`（`readiness(live, mode)->{ok,missing[]}`，檢：校準簽核、機器 on、姿態已知、lease、`Applied` 步驟 done、相機 0.25 s 內有幀、球、牆、offtick 規劃器）、`host/served/realsensor.py`（包 `vision.cli.sensor`；相機錯誤→Hold＋事件，**不** `_die`）、`host/served/realrun.py`（可選 sensor 輪詢，鏡射 `runner.py:88-90`）、`host/automodes.py`（`build(ctx,…)`）、`host/safety/ladder.py`（自 `realscripts.max_scale` 抽出的 scale 階梯）。階段：S0=P3；S1 Balance 無球（`needs={}`、降傾角）；S2 有球 bring-up（level/servo/latency/camera/level-final）；S3 Catch；S4 Return；S5 Rally；每階段以前階段「一次 done 的記錄 run」晉級。測試 `test_modectx.py`、`test_readiness.py`、`test_real_modes_emu.py`（假 Source）、`test_real_camera_fault_holds.py`。**人工**：每一階段首次實機執行由使用者決定（§19 H-4）。commit：5+。注意 `host/modes.py`、`level.py` 在 closure：只加 hook、不改。

**P4-6 ident 修正**：`dry_step` 經 `record`；`--scale` 以 `choices=DRY` exit 2；`DEPENDS(validate)` 加 `camera`；`boardhome --rig`；`latency.track` 套 zero/trim 或記錄偏差上限（先實測量級）；`TURN` 單一；`docs/bringup.md`/`apply.py:3` 路徑更正；`bringup --real` 寫暫存 rev，signoff 後升格。測試對應各檔。commit：2。

### P5 錄製、孿生、清理、文件

**P5-1 raw tape 統一（BUG-26、28、33）**：`host/tapes/tape.py`（由 `host/legs/record.py` 搬出：`RunWriter`、`read`、`Recording`、`append_stat`、單一 `provenance()`〔git/calibration_sha/fw/cfg/machine/scale〕、header 加 `schema:"sp2.tape/1"`、`kind`、`channels`；舊檔無 `schema` 視 `sp2.tape/0`）；`host/tapes/tapestat.py`（`stat/command/command_hash/recording_hash/lossy`，統一「哪些 tick 算」，修最後樣本、以實送位元組重算 hash 並加 `replay_of`）；`host/tapes/tape_export.py`（tape→`hwc.run/1`，重用 `realrecord.document`）；`host/served/realrecord.py` 同步寫 tape（sink）、移除 `meta.hz/meta.rate` 重複、`unique()` 與建構一致；`host/tapes/runlog.py: Run.from_tape`；`web/replay/kinds.js`（kind registry，未知 kind 走通用視圖不 throw）＋`?vs=` 並排；`host/legs/record.py` 留一版轉出殼；共用常數 `DT/HOME/HZ/FPS`。felix 的 163 份 tape 以 `deploy/migrate-state.sh` **複製**到 `~/sp2-state/tapes/` 並核對雜湊。測試：`test_tape_*`（`test_unknown_header_and_end_keys_are_ignored` 保持）、`test_replay_hash_matches_bytes_sent`、`replay_kinds.test.mjs`。commit：4。

**P5-2 wire tap ＋ shadow twin ＋ Compare 工作區**：`host/link/linkcore.py`（`_write`/`_on` 呼叫可選 listener，≈6 行；非 closure）、`host/wiretap.py`（記憶體 ring；**與 P5-1 的 `tape.py` 不同名**，避免 T6/T8 同名衝突）、`host/twin/{shadow,metrics,replay}.py`（子行程，QoS 低；`TapeHost` 以零階保持重放送出的 q；`set_zero` 取自校準；兩種殘差：自由／每 N s 重新錨定；遮罩 NaN／非 on／link-lost／qok 不全；狀態 `off|warming|tracking|drift|lost`）；`host/assemble.py`（自 `Live._assemble` 抽出，供 Live／shadow／`ident/sim.py`，須 `tests/test_live_parity.py` 位元一致；`host/live.py` 在 closure 閉包外？先 spike S-1）；frame 加頂層 `twin{state,t,lag_s,q,pose,res{…},anchor,hidden,cost}`；`web/control/ghost.js` 參數化（`{token,opacity,name}`）；`web/control/compare/*.js` 殘差視窗＋頂欄晶片。安全：real tick 遲到超門檻即暫停 shadow；shadow 不在 real 行程內 import mujoco。測試：emu 三測試——null（mujoco 同校準，殘差在計時雜訊底）、crude plant（殘差超門檻）、故障注入（`trip|frozen_f5|mute`→`drift|lost`）；`tests/test_real_no_sim_imports.py` 保持。驗收：emu 上 Compare 視窗並排顯示 real 與 twin，殘差指標與 `gap.py` 定義一致。commit：5。

**P5-3 sim 保真小項**：`SimMachine` 預設 RPM_MAX 3000 vs `wired` 2500（`machine.py:52,88,202`，closure 內 ⇒ stamp day；暫以呼叫端必傳）；`ident/sim.py:108` 顯式傳；`host/emulator.py` plant 預設顯式參數（DUP-12）。

**P5-4 刪除與退役**：legs `daemon.py`、`ops.py` 兩扇門、`page.py`、`lg`、ctl 目錄支援、`realconsole.py`、`realsession.main`、`machsel.run_real`、`zero-unbounded` 寫入、`bench/limits_plot.py`、`balance/sweep.py`、`oscillation.trajectory()`、JS 死碼；**人工**：felix 停舊 daemon／相機程序、移除 `camsrv*`、`legsd*`、`lg.proto`、`lge`、`z-wt`、`board-wt`（`git worktree remove`）、孤兒 lane worktree；`~/tmp/sp2/data`、`scripts`、`proto`、`arms`、`run100*.json` 先歸檔冷藏碟再刪；`.claude/worktrees/vision-rehome` 先確認 `skip-landing-rest` 已合併或封存。驗收：`grep -r "lg zero\|legsd\|camsrv\|zmove\|run_real"` 於程式碼為零；`pcheck`/`xwhere` 乾淨。

**P5-5 既有文件更新（不新增文件，除非使用者要求）**：`CLAUDE.md`（刪「twin 現在停著」；deploy 一行指向 `deploy/deploy-felix.sh`；加 8731 real 與 `~/sp2-state`）、`docs/entrypoints.md`（單一擁有者、服務表、埠由 `endpoints.json`）、`docs/architecture.md`（`host/gate.py`→`hwc.serve.gate`、`ExitTimeOut` 現已實作、模式數 8）、`docs/bringup.md`（§1.2 `current_ma`、校準歷史、signoff 規則、homing C 的板管線）、`docs/workflow.md`（部署與回滾）、`README.md:24`。

**P5-6 測試衛生**：`tests/test_repo_rules.py` 延伸 300 行規則到 `.sh`；`tests/test_closure_guard.py:125` 斷言實際數量範圍（現 159）；`tests/helpers.py` 單一 `until`／console fixture；real 路徑 emu 測試加 `pytest.mark.slow` 或在 `docs/workflow.md` 註明 lane；`tests/test_lane_place.py` 加不帶 `SP2_HEAVY_HERE=1` 的案例並修 `tools/run.sh:17-18`、`lane-pin.sh:4` 註解；`control_sync.test.mjs:77` 的原始碼正則測試換行為測試；`tools/test-changed.sh:55` 修 `<$>`。

## 17. 跨主題衝突與裁決

| 衝突 | 各方 | 裁決 |
|---|---|---|
| real hub 埠與數量 | T1：新 8731 雙 job；T10：單 `com.stewart2.host` 8730 + `host.env` 切換 | 雙 job（見 §2）。T10 的 `deploy.log`／`/api/deploy`／`SP2_STATE_DIR`／部署閘照採 |
| lease 取得 | T2：`holder is None` 即隱式取得；T3/T7：顯式 | 顯式（§2） |
| 兩個「Tape」 | T6 `host/tapes/tape.py`（檔案 writer）vs T8 `host/twin/tape.py`（記憶體 ring） | 改名：檔案 = `host/tapes/tape.py`；記憶體 = `host/wiretap.py` |
| legs 併入形式 | T1 `RealLive` 內 profile；T2 `--profile legs`；T3/T7 session 內動詞／bench machine | `SP2_PROFILE=legs` 的同一擁有者，verb 名 `legs.*`/`cal.*`；P2-4 先 spike |
| 校準寫入器 | T4 `CalStore`；T5 `calib.py` 加 `extra`；T10 `calib.save` 保留鍵＋歷史 | P0-1 做最小版（T5/T10），P4-1 在其上建 `CalStore`（T4）；`calib.save` 永遠是薄殼 |
| `force` | T2 不改語意；T3 confirm token＋`--i-have-a-hand-on-the-plate` | P0 先翻預設；P2-1 在 `powerrules` 加 `needs_confirm`；CLI 旗標採 T3；token 僅為提議（未實作前不宣稱） |
| GUI lease 模組位置 | T3：hw-console `hwc/operator/lease.js`；T7：repo 內 | 先在 repo（`web/control/lease.js`），zmove 刪除後只剩一份；日後 hw-console 有第二消費者再上移 |
| operator 層重複 | T7：Stewart 採 `startOperator` 或 hw-console 刪未用 | 本計劃不處理（DUP-05）；列觀察項 |
| felix 狀態目錄 | T10 `~/sp2-state`；T6 `SP2_RUNS`；T5 `host/endpoints.py` | 一個 `host/paths.py`＋`deploy/endpoints.json`；`SP2_RUNS` 取消，tapes 在 `state_dir()/tapes` |
| 實機並排 | T7 兩步式（先指令 vs 量測重影，再 shadow）；T8 shadow twin | 兩階段皆採：P3 先做「setpoint vs 量測」重影（零 host 改動），P5-2 做 shadow |

## 18. 必須遵守的約束（彙整）

1. **closure**：`tools/closure-guard.py` 的閉包（根 `rl/fit.py`、`host/delivery.py`、`space/limits.py`、`twin/build.py`；T11 數 159、CLAUDE.md 寫 155）內的 host 檔：`__init__ clocksync delivery dynamics firmware fwbase fwboot fwkernel fwplay fwpower fwreads fwsend fwslots host hostfk level machine modes plan rate runner usb usbring`（◇）。**一律不動**；需要動者列 stamp-day（§19 H-6）。`host/cal/calib.py`、`server.py`、`machsel.py`、`policy.py`、`commands.py`、`realcmd.py`、`reallive.py`、`legs/*`、`ident/*`、`vision/*`、`web/*`、`bench/*` 在閉包外（◇，先 S-1 確認）。
2. hwc `hwc/1` 凍結，只加不改；要改先 hw-console。
3. agent 頁唯讀（`tests/test_repo_rules.py`）；頁面不跑 IK；控制只在 `host/`。
4. `tests/test_real_no_sim_imports.py`：real 路徑不得 import mujoco／coal；shadow 是獨立行程。
5. 每檔 ≤ 300 行；`web/assets` 與 STEP 不手改。
6. 一台 G474 一個擁有者；韌體映像（controller／bridge）互斥，切換需重刷。
7. Stop 永遠免 lease、不排隊、不降級為 release；link 遺失／退出／訊號＝stop（煞車保持），絕不 release；發現已通電＝煞車、不續跑；CONFIG 不在通電時改。
8. G474 韌體是最後防線（250 ms 靜默 fault、admit/slew、release confirm、enable 需 qok）；Python 規則是更早的禮貌與模型，須釘住常數。
9. real 拒絕 placeholder／未簽校準；放寬不得弱化。
10. 重運算只在 felix（`sh tools/run.sh`）；oscar 只做秒級輕檢查。
11. agent 不碰實機、不替使用者啟停 felix 服務；首次實機執行、camera TCC、舊 daemon 切換皆人工。
12. 每個 commit 立刻 push；委派 agent 一律 Sonnet／Haiku。

## 19. 未驗證事項與人工門檻

**動工前 spike（唯讀即可完成，結果決定步驟細節）**
| ID | 問題 | 影響 |
|---|---|---|
| S-1 | `host/cal/calib.py`、`policy.py`、`commands.py`、`realcmd.py`、`live.py` 是否在 closure（跑 `closure-guard` 乾跑／列表） | P0-1、P2、P5-2 |
| S-2 | `Host` 是否支援直接曲柄角模式（legs run 所需）；`Session` 能否在平台未裝下共用 | P2-4 形態 |
| S-3 | G474 ORIGIN 是否 reset 後易失、能否回滾（`realmachine.origin`、`test_g474c_origin.py`） | P4-1 rezero 日誌 |
| S-4 | `host.served.realsession`／`host.served.reallive` 傳遞 import 鏈是否無 mujoco/coal | P0-6 |
| S-5 | BUG-23（BOOTING＋drive ON 時送 CONFIG）的韌體反應（`fw_config.c:57-64`、`fw_run.c:21-30`、`fw_boot.c:188`）；emu 重現 | 安全；可能追加 host 閘 |
| S-6 | felix 活校準檔的完整鍵列表（`felix cat … | jq keys`）與 crank 108.6 vs 68.8 mm 出處 | BUG-03、35 |
| S-7 | `launchctl` last-exit=1 原因；`host.server` 在 launchd 環境（`uv run --frozen`）下 `SP2_MACHINE=real:` 是否能起（`--check`） | P1 |
| S-8 | camd 與 camsrv 同機開同一鏡頭是否衝突；球相機與板相機是否同一實體；launchd GUI domain／app bundle 能否持有相機 TCC | P4-4 |
| S-9 | `ranges` 與 `claim` 的 hwc 排序（refuses→command→take）與 sim claim 實際回應（跑一次 `host.server`＋`host.client claim`） | P2-5、P3-1 |
| S-10 | `Plant` 是否可置於任意曲柄向量；`Calib.zero` 與 `SimMachine.set_zero` 符號/單位；shadow 每步成本與對 tick 遲到影響（實測） | P5-2 |
| S-11 | `vision.source` 讀 camd HTTP 串流；FRF A/B 數值等價；tape 在 200 Hz＋相機幀下的大小 | P4-4、P5-1 |

**使用者專屬決定／人工操作（其餘一律已由計劃自行裁決）**
| ID | 項目 | 為何屬於使用者 |
|---|---|---|
| H-1 | 在 drives 為 off 時，以 P0-4 之後的 main 重啟 felix legs daemon，之後（P2-4 完成並 parity）切換為 hub real job、停舊 daemon | 觸及實機 |
| H-2 | 載入 `com.stewart2.real`、決定 real hub 要不要 `RunAtLoad`（預設 true；若不想常駐持埠改手動） | 持有序列埠 24/7 影響 LAB 使用 |
| H-3 | camera TCC 授權（一次性點擊） | agent 不得代按 |
| H-4 | 每一實機模式階段（S1–S5）的首次執行與傾角上限起點 | 實機安全，無實測依據 |
| H-5 | 幾何：crank 108.6 mm（bench-108）或 68.8 mm 何者為現行實機；是否保留 bench-108 rig 專用資料 | 事實只有使用者知道 |
| H-6 | stamp day 才能做的項：`fwpower.py` 的 reboot/qok/release-confirm 模型、`Machine` Protocol 補 `leg/origin`、`SimMachine` RPM 預設、`rl/` 的 `POLICY_HZ` 去重、`host/plan.py` 變動 | 動 closure 簽章 |
| H-7 | 認證模型：`SP2_ALLOW`（IP 白名單）是否足夠，或實機寫入需 token | 政策選擇 |
| H-8 | `com.butler.stewart`（1.0）plist 與 150 MB 日誌的去留 | 範圍外資產 |

## 20. 依賴與關鍵路徑

```
P0-1..6（並行）──┬─> P1-1,2,3 ──> P1-4 ──> [H-2] ──> P2-4 ──> P3-7 ──> P5-4（刪 legs）
                 │                    └───────────────> P3-1,2,3,4 ──> P3-5,6
                 └─> P2-1 ──> P2-2 ──> P2-3 ──> P3-3,4
P4-1 ──> P4-2 ──> P4-3 ──> P4-5(S1..S5)        P4-4 ──> P4-3(視覺 apply)、P4-5(感測器)
P5-1 ──> P5-2（需 P3-6 的 Compare 工作區、P1-2 的 hello.machine）
```
最短可見成果（使用者目標 2）：P0-3 → P1-2 → P3-1 → P3-2：在 emu 上，playground 按「接手控制」即可操作，且永遠顯示 REAL/EMU/SIM 與 lease 狀態。最短安全成果：P0-1、P0-2、P0-4。
