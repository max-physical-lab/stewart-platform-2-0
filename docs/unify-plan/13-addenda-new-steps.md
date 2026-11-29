# 13 — 增補步驟、bring-up 錄製路徑、stamp-day 待辦

> 交叉比對（00-README §5 的 31 個缺口）後新增、而 03–08 原本沒有的步驟卡，全部集中在本章，避免同一件事寫在兩章。每張卡沿用各 phase 的編號（例如 `P1.11` 屬 P1），在 00-README §7 的執行順序中排定。
> 每張卡＝一個 commit（除非另寫 a／b），合併閘同 00-README §8。證據 `路徑:行`，基準 `3ba6e417`。

---

## A. 新增步驟卡

### A1. P1.0 `web/control/main.js` 預拆（M0，只搬、行為不變）

- **為什麼**：`web/control/main.js` 剛好 300 行（`wc -l`），`tests/test_repo_rules.py:41-51` 會擋任何淨增。P1.6（modebar／lease 拆出）與 P2.1（+1 行）原本都要碰它，05 §3 還寫了另一套退路（把 `main.js:271-281` 抽到 `panels/instruments.js`），兩種拆法會互撞（00-R20）。
- **改**：只做一次搬移：`main.js:271-281`（儀表取樣區，`...disturbs.sample(f)` 所在）抽成 `web/control/panels/instruments.js`；`main.js` 降到 ≤ 285 行。不改任何行為、不改 DOM。
- **測試**：`sh tools/node-test.sh tests/control*.test.mjs` 綠；`tests/test_repo_rules.py` 綠；agent 頁與 playground 各截一張圖與拆前比對（鐵律 4，存 `docs/process/`）。
- **依賴／被依賴**：無依賴；**P1.6 與 P2.1 都依賴它**。05 §3 的退路刪除。
- **回退**：`git revert`。

### A2. P1.5b 真機 hub 不在行程內跑模擬器

- **現況**：`make_app` 對 real／emu 也無條件掛 `/api/simulate`（`host/server.py:114`）；`host/simulate.py:75` 在行程內建完整 MuJoCo `Live` 並跑 script，會與 800 Hz 的 `RealRunner` 搶 GIL，可能觸發 G474 的 250 ms 靜默 fault。`/api/inspect|report|joint|heat` 已在 worker 子行程（`host/inspect.py:111-115`）；`/api/place` 在行程內但只有約 0.1 ms（`host/place.py` docstring）。
- **改**：`host/server.py` `make_app`：`if not real: simulate.add_routes(app)`；路由清單改由 `host/routetable.py` 的 `kinds` 欄決定（12 §4）。
- **測試**：新增 `tests/test_real_hub_routes.py::test_real_hub_runs_no_inprocess_simulator`：`make_app(machine=emu)` 的 router 沒有 `/api/simulate`；以 emu hub 打一輪 `/api/place`、`/api/inspect` 後 `host.simulate` 的 `SIMULATOR` key 不存在於 app。
- **felix 量測（`sh tools/run.sh`，emu）**：tick p99 基線 vs 同時以 10 req/s 打 `/api/place` 與 `/api/inspect` 60 s：p99 增加 ≤ 10 %，否則 `/api/place` 也移進 worker。
- **依賴**：P1.2（routetable 與 verbtable 同期）。**回退**：`git revert`。

### A3. P1.9 擴充：序列埠的所有第二開啟者

- **現況**：`bench/fwlog.py:17` 以一般 `serial.Serial` 開 G474（埠取 `recover.default_port()`，`bench/fwlog.py:12`），只靠 hub 的 `exclusive=True`（`host/linkio.py:72`）擋；`ident/live.py:48` 的 `record_can` 經 `machsel.open_machine` 自己開真機。04 P1.9 原本只替 `bench.jog` 加 owner 檢查。
- **改**：
  1. `bench/fwlog.py`、`bench/{gaps,load,protection}.py`（bridge 韌體，帶 `<port>` 參數）在開埠前 `owner.read()`；有活著的擁有者就 `SystemExit("serial owned by <svc> pid <n>: use host.client fw log")`。
  2. `ident/live.py` 的 `record_can` 刪除；`can` 的錄製改走 hub 動詞 `calrun.record{step:"can"}`（§B）。`ident.bringup --real --machine …` 的 `--machine` 參數（`ident/bringup.py:209-210`）刪除，`--real` 只做分析。
  3. 本卡只在程式內加 `owner.read()`；`deploy/entrypoints.json` 由 07 P4.5 建立（初值 11 §2.O），屆時每個條目宣告 `owner_check: true|false|"n/a"`，`tests/test_entrypoints.py::test_every_listener_is_registered` 斷言碰硬體的條目 `owner_check` 為 true（本卡的兩個 `test_serial_owner.py` 案例先守住行為）。
- **測試**：`tests/test_serial_owner.py` 加 `test_fwlog_refuses_when_owned`、`test_bench_bridge_refuses_when_owned`（假 owner 檔 + 假 pid）。
- **回退**：`git revert`。

### A4. P1.9b `fw.log` 動詞（hub 代讀 G474 診斷）

- **為什麼**：切換之後 `LOG!`／`TRC!` 只能停掉 hub 才讀得到（目標 1：agent 必須能診斷）。
- **改**：`host/realdiag.py`（新，≤ 120 行）：power off 時暫停狀態輪詢、經擁有的 `LinkIO` 寫 console word、收 ASCII `wait` 秒、恢復輪詢；回 `{text, word, wait}`。目錄列見 12 §3.6。
- **先查證（閘）**：在 emu（實機那份 C 韌體，`host/emulator.py`）上確認 C 韌體在 host session 開著時是否解析 console word。若否：`realdiag` 先送 session close，讀完再重新握手；兩種都要在 emu 測過。
- **測試**：`tests/test_real_diag_emu.py`（emu，lane n=1）：`fw log` 回傳文字含開機註記；power on 時被拒且訊息含 `power off first`。
- **依賴**：P1.2、P1.9。**回退**：`git revert`。

### A5. P1.11 `agentArm`：系統內的「agent 不在場不得驅動真機」閘

- **現況**：`claim.who` 是自報字串（04 §7.5、`hwc/serve/lease.py`），allow-list 上任何 oscar 行程都能對 8731 下 enable／move；「不在場不驅動」只靠 agent 自律（10 §11 U12、09 B1 規則 2）。
- **設計**：
  - hub 狀態 `agentArm = {until, by, page}`，只能由 GUI 連線設定：`agent.arm{minutes ≤ 30}`，頁面端二段確認且 `document.visibilityState == "visible"` 才送；hub 只收來自 `role: "gui"` 且帶同源 `Origin` 標頭的 ws 連線（瀏覽器必帶；`host.client` 不帶）。
  - 參與者角色由**伺服器依連線判定**：`host.client` 在握手送 `role:"agent"`，頁面送 `role:"gui"`；角色與 `Origin` 不一致時以 `agent` 計。不信 `who`。
  - kind=real 時，`agent` 角色的租約動詞（12 §3「agentArm＝需要」欄）在未武裝或已過期時拒絕，code `agent_not_armed`，訊息附剩餘時間或「ask the user to arm from the playground」。`power.stop`、`stopScript`、所有觀察類**永遠免**。sim 不啟用；emu 預設也不啟用（hello `agentArm: null`，讓 00 §9 第 3 項的 agent-only emu 序列不需人武裝），只有測試以 `make_app(machine=emu, agent_arm=True)` 建構參數開啟（不是 CLI 旗標、也不是環境變數，不違反 00-R21）。
  - 武裝、解除、過期寫進 tape `event`（`sp2.tape/1`，07 §8.3），frame 帶 `agentArm:{until,by}|null`，machine pill 顯示倒數。
  - **威脅模型寫明**：防的是誤用與未經同意的自動化，不是惡意偽造瀏覽器的程式；後者違反專案規則，且會在 tape 留下 `role` 與 `Origin` 紀錄。
- **改**：`host/agentarm.py`（新，≤ 120 行）；`host/realcmd.py` 的 admit 路徑呼叫 `agentarm.check(live, page, verb)`；`web/control/lease/` 加武裝按鈕（`data-verb="agent.arm"`）。
- **測試**：`tests/test_agent_arm.py`（emu，`make_app(machine=emu, agent_arm=True)`）：未武裝 agent `power enable` 被拒且 code 為 `agent_not_armed`；`power stop` 通過；GUI 武裝 1 min 後 agent 通過；過期後再被拒；`Origin` 缺失的 `role:"gui"` 連線不能武裝。
- **依賴**：P1.3、P1.6。U12 的答案不變（建議「不可以」），本卡把它從自律變成系統閘。**回退**：`git revert`。

### A6. P1.12 host 致命錯誤的恢復與 launchd 政策（一種機制）

- **現況**：`real_config.build` 在 fatal 之後拒絕重建並說「restart the server」（`host/server.py:67-69`），但行程繼續活著，KeepAlive 不觸發；沒有任何動詞或 GUI 能重啟。plist 政策兩章矛盾：01（`01-inventory.md:80,415`）寫 `KeepAlive{SuccessfulExit=false}`、`ThrottleInterval 30`；07（P4.2b 範本表）寫 `KeepAlive=true`、`ThrottleInterval=10`。
- **定案**：fatal 後 hub 先完成「告知驅動器 stop」（現行行為），向所有頁面廣播 `{type:"fatal", why}`，然後 `os._exit(75)`（EX_TEMPFAIL）交給 launchd 重啟；重啟後一律從煞車狀態開始（`linksup` 發現已通電即 stop，`01-inventory.md:80` 引 `host/linksup.py:120-130`）。不新增 `hub.restart` 動詞（一種機制）。
  - **沒有裝置**（G474 不在、沒上電、重新列舉中）**不是 fatal**：hub 留著、frame `machine.link = "no_device"`，每 2 s 重試開啟（A7）。
- **plist（07 P4.2b 範本以此為準）**：sim／real／camd 一律 `KeepAlive {SuccessfulExit = false}`、`RunAtLoad true`、`ExitTimeOut 60`；`ThrottleInterval` real 30、sim 與 camd 10。
- **測試**：`tests/test_real_fatal_exit.py`（emu）：注入 fatal → 行程 exit code 75，頁面先收到 `fatal`；`tests/test_deploy_templates.py::test_keepalive_is_successful_exit_false` 掃三個範本。
- **依賴**：P1.1。**回退**：`git revert`；plist 由 P4.2b 範本回退。

### A7. P1.13 machine pill：連線生命週期、另一個 hub、版本

- **現況**：pill 只有 kind；G474 不在時 `reallive.build` 丟例外，頁面只看到錯誤；裝置路徑 `/dev/cu.usbmodem11301` 依 USB 埠位置而定（`host/machsel.py:41-51` `parse` 只收路徑）。
- **改**：
  1. `SP2_MACHINE` 新增值 `real:sn:<USB serial>`：`machsel.parse` 接受，`open_machine` 以 `serial.tools.list_ports` 的 `serial_number` 解析成當下的 `/dev/cu.*`；找不到即 `no_device`（不是 fatal）。部署一律寫 `real:sn:`（取代任務中提議的獨立變數 `SP2_DEVICE_SERIAL`：維持 00-R21「`machsel.server_cli` 只讀一個變數」）。
  2. frame `machine = {kind, link: "connected"|"link_down"|"no_device"|null, why, device, sn}`；pill 狀態字：`REAL · connected`／`REAL · link down (why)`／`REAL · no device`／`EMU`／`SIM`。
  3. pill 附「另一個 hub」連結與其 sha：端點讀 `/api/deploy`（07 §8.4）＋ `deploy/endpoints.json`；兩個 hub 的 `sha` 不同時標黃，並依 U16 的政策標紅。影子比較（05）的每個窗口記下兩邊 sha。
- **測試**：emu 加 `tests/test_machine_link_states.py`：關掉 pty → frame `link: "no_device"`，pill node 測試顯示 `no device`；重新開 pty → `connected`。`tests/test_machsel.py::test_sn_spec_resolves`（假 list_ports）。
- **依賴**：P1.6、P4.2a（版本那一半；未到時 pill 先只顯示連線狀態）。單網址或雙網址由 **U15** 決定（附 2–3 張草圖），未答前維持兩個網址（8730／8731）加互連連結。**回退**：`git revert`。

### A8. P2.10 校準後的 plant 回到模擬（影子與 sim hub）

- **現況**：bring-up 擬合出的 servo（kp、kv、td、J0）與相機只用在 `ident/sim.World`（`ident/apply.py:114-127` 的 `Applied.world()`／`Applied.plant()`）。影子的 `build_machine`（05 P2.3）只取校準的 zero 與 latency，plant 是標稱的；sim hub 永遠標稱。`ident/validate.py --real DIR`（現成的一鍵 sim-vs-real，容差 `ident/suite.py:20` `TOL`）沒有接到任何流程。
- **改**：
  1. `host/shadow/machine.py` 與 sim hub 的 `host/warming.py` 接受 `plant="nominal"|"calibrated"`；`calibrated` 以 `host/applied.py`（P3.9 搬入後）的 `Applied.plant(ball)` 建 plant。
  2. hello 加 `calibratedSim: {rev, servo_sha} | null`；影子 floor（`web/assets/shadow_floor.json`）的 `signature` 加入 plant 版本，floor 依 `nominal`／`calibrated` 分別記錄（05 §8.5）。
  3. `ident.validate --real` 定為**離線擬真度閘**：每次 bring-up 的 `validate` 步驟（`calfile.STEPS` 最後一項，`ident/calfile.py:32`）完成後由 `calrun.step.run{step:"validate"}` 呼叫；結果寫進 store 的 `validate` 段落，`cal.status` 顯示每個指標對 `TOL`。影子的線上殘差與它並列在 Compare 視窗（不是兩套判定：影子看即時漂移，validate 看擬合品質）。
- **測試**：`tests/test_shadow_plant_choice.py`：`calibrated` 的 plant signature ≠ `nominal`；floor 檔的 signature 隨之改變而被判過期。
- **依賴**：P3.9、P2.4c。11 §2.E 的 `ident/validate.py` 處置改為 **keep → 接進 `calrun.step.run`**。stamp-day 項 SD7（servo.json 以真機擬合重建）見 §C。**回退**：`git revert`；影子預設 `nominal`。

### A9. P3.2c 相機的唯一擁有者：`run/camera.owner`

- **現況**：「camd 是唯一相機擁有者」沒有強制機制：`usb:<i>` 選項仍在 `vision/cli.py` 與 `host/livestate.py`（`host/server.py:125` 的 `Live.pick_camera`）；`vision/snap.py`、`vision/latency.py flash --camera usb:0`（`vision/latency.py:3`）會直接開相機；06 P3.10 的量測步驟還要求與 camd 同時跑 `vision.snap --camera usb:0`，而 Q5（兩個行程能否同時開同一台相機）未答。
- **改**：
  1. 仿 `serial.owner`：camd 啟動時寫 `~/sp2-state/run/camera.owner`（pid、svc、裝置 index），結束時刪；`vision/cli.open_source("usb:…")` 先讀它，camd 活著就 `SystemExit("camera owned by camd pid <n>: use /api/camera/snap or the camd tap")`。
  2. `vision/snap.py`、`vision/latency.py` 標為 `lab`（11 §2.O），只在 camd 停止時可用。
  3. 07 P4.5 的 listener 註冊表測試（`tests/test_entrypoints.py::test_every_listener_is_registered`）regex 加 `UsbSource\(`、`cv2\.VideoCapture\(`；每個命中檔都必須在 `deploy/entrypoints.json` 宣告 `owner_check`。
  4. **06 P3.10 的延遲量測改為從 camd 的 tap 量 `ready − t`**（camd 已在 tap 上帶時間戳），不再同時開第二個相機行程。
- **測試**：`tests/test_camera_owner.py`：假 owner 檔＋活 pid → `open_source("usb:0")` 拒絕且點名；owner 檔的 pid 已死 → 放行。
- **依賴**：P3.2a。**回退**：`git revert`。

### A10. P3.5c `calrun.record`：bring-up 的每一步都經 hub 錄製

完整對照見 §B。commit 邊界：(a) `host/calrecord.py`（`RECORDABLE` 表與分派，≤ 250 行）＋ `can`、`h5`、`homing`（不動平板或只放開）；(b) `servo`、`latency`（串 excite，用 RealLive 的 script 路徑）；(c) `legmap`、`camera`（需 camd tap）；(d) `level`、`level-final`、`ball`、`rally`、`validate`（需 P5.5 的 trial 與 `tier: bring-up`）。
- **依賴（硬）**：P4.3b（`host/tape.py`）與 P4.3d（`Run.from_tape`）**移到 P3.5 之前並放進關鍵路徑**（00 §7）；P3.5a；(d) 另需 P5.5b。
- **測試**：`tests/test_calrecord_emu.py`：每個 (a)–(c) 的 step 在 emu 錄出 tape，`Run.from_tape` 匯出的檔名與內容符合對應 `ident/step_*.py` 的 RECIPE，且 `ident.bringup <step> --real --dir <tmp>` 判定 `done`。
- **回退**：`git revert`；錄製失敗不影響已存在的校準 rev。

### A11. P4.2e `deploy/harvest-assets.sh`：收割 stamp-day lane 的產物

- **現況**：felix 正在跑 stamp-day lane（`felix ps`：pid 39508 `sh -c … felix-run /tmp/sp2-run-3ba6e417…`、pid 42291 `tools/stages.py run assets`，2026-11-28 查時已跑 1 h 55 m），快照在 `/tmp/sp2-run-3ba6e4174bd502e5b657d76932520cbc36bb47dd-45130`，產物是 crank 108.6 mm 的 `web/assets`，這是 P1.10（platform rig）的硬前置。07 §8.6 第 4 步卻從 `~/deploy/<svc>/web/assets` clone，沒有收割這份產物，等於再跑一次約 60 分鐘的 build；`tools/felix-gc.sh` 之後會清掉該快照目錄。
- **改**：`deploy/harvest-assets.sh <lane dir> <sha12>`：`cp -cR <lane dir>/web/assets ~/deploy/sp2-<sha12>/web/assets`（APFS clone），在目的地跑 `uv run python -c "from source import provenance; print(provenance.report())"`，有過期即 exit 4；成功寫 `deploy.log` `{"assets":"harvested","from":<lane dir>}`。`deploy-felix.sh` 第 4 步改為：有 `--assets-from <lane dir>` 時呼叫它，否則照舊 clone。
- **時限**：必須在下一次 `felix-gc` 之前跑（gc 前先 `ls` 確認快照仍在）；若已被清掉，退回 `--build-assets`。
- **測試**：`tests/test_deploy_scripts.py::test_harvest_refuses_stale`（假 provenance）。**回退**：刪 staging 目錄。

### A12. P4.5 進入點註冊表初始內容

見 11 §2.O（全部 189 個 `__main__` 入口，含角色、是否碰硬體、是否 owner 檢查）。`test_no_orphan_entrypoints` 以該表為初值上線。

---

## B. bring-up 錄製對照（步驟 → 錄製動詞 → 產出檔 → 分析器）

現況：12 個步驟（`ident/calfile.py:32` `STEPS`）的 recipe 都寫「由人或 console 錄」（`ident/live.py:1-3`、`ident/bringup.py:210` 的 help），但 P1.8 刪掉 console；`record_can` 自己開序列埠（`ident/live.py:48`）；06 §9 只涵蓋視覺步驟；`calrun.step.run` 只做分析。下表是切換之後**唯一**的錄製路徑：hub 經 `RealLive` 驅動、寫 `sp2.tape/1`，`Run.from_tape`（P4.3d）匯出 `ident` 分析器讀的檔，`calrun.step.run{step}` 分析並寫 store。

| step | 錄製動詞 | hub 做什麼 | 人做什麼 | 產出（`<cal dir>/runs/`） | 分析器 |
|---|---|---|---|---|---|
| `can` | `calrun.record{step:"can"}` | 唯讀輪詢 CAN（`poll_can`，原 `ident/live.py:38-` 的邏輯搬進 hub） | 供電、平板在 blocks | `can.json` | `ident/step_can.py:72` |
| `h5` | `calrun.record{step:"h5"}` ×10 | 每輪記 home 讀值，`power.release` 後記 landing | 每輪確認可以放開 | `h5.json`（`home_deg`、`landing_deg`） | `ident/step_can.py:129` |
| `legmap` | `calrun.record{step:"legmap"}` | 逐位址小角度移動，從 camd tap 平均 marker 像素 | 開 marker 相機 | `legmap.npz`（`px (6,4,5,2)`） | `ident/step_homing.py:61` |
| `homing` | `calrun.record{step:"homing"}` | drives off，從 blocks 開機記錄 | 從 blocks 開機 | `homing.json` | `ident/step_homing.py:125` |
| `level` | `calrun.record{step:"level", base:K}`，K＝`PLAN[:n]` | `realmodes.start(mode=balance, base=K, record=hold_level_K, tier=bring-up)`（P5.5） | 放球、放手 | `hold_level_<k>.npz`（`t`、`cmd`、`est_pos`、`est_vel`、`trim`） | `ident/step_level.py:53` |
| `servo` | `calrun.record{step:"servo", scale:s}`（dry 兩次後 scale 1） | 經 script 路徑串 `ident.servo.excite` | 手放電源旁；錘擊 tap | `servo_dry_<s>.npz`、`servo.npz`、`tap.npz` | `ident/step_drive.py:56,86-87` |
| `latency` | `calrun.record{step:"latency", k:1..3}` | 串 `ident.latency.excite` 5 s，同時從 camd tap 取像 | 開 marker | `latency.npz`、`latency_2.npz`、`latency_3.npz` | `ident/step_drive.py:127-129` |
| `camera` | `calrun.record{step:"camera"}` | 24 個 `CAM_POSES` 依序 hold，最後 home 靜止 ≥ 50 幀 | 開 marker | `camera_holds.npz`、`camera_still.npz` | `ident/step_camera.py:42-43` |
| `level-final` | `calrun.record{step:"level-final", base:K}` | 同 `level`，tag `final` | 同 `level` | `hold_final_<k>.npz` | `ident/step_level.py:53` |
| `ball` | `calrun.record{step:"ball", name:"golf"\|"tennis"}` | 平板 hold；camd tap 錄弧線 | 丟球 ≥ 每格最低數 | `ball_<b>.npz`（`v_in`、`v_out`） | `ident/step_ball.py:63` |
| `rally` | `calrun.record{step:"rally"}` | rally trial（P5.7）並存 host log | 對牆 | `rally.json` | `ident/step_ball.py:115` |
| `validate` | `calrun.record{step:"validate"}` | 串 `script_{heave,tilt,sway,fast,ring}`、3 個 balance、tap2 | 放球、錘擊 | `script_*.npz`、`balance_*.npz`、`tap2.npz` | `ident/step_validate.py:52`；之後 `ident.validate --real`（A8） |

- 檔名與內容的格式**沿用各 `ident/step_*.py` 的 RECIPE**（不另訂）；`tests/test_calrecord_emu.py` 以 recipe 的 `ctx.need(...)` 名稱逐一斷言。
- 就緒條件：S3 需要 `latency`、`camera`、`level-final`（08 §4.3 的 `step:<id>`），所以 P4.3b／P4.3d → P3.5c 在關鍵路徑上（00 §7）。
- `missing[].hint` 寫錄製指令，例如 `uv run python -m host.client --hub real cal record level-final --base 0`；分析指令是 `cal step level-final`（`test_every_hint_parses`）。
- 舊稿引用的 `ident.bringup <step> --real --analyse` 不存在；實際旗標只有 `--real`（`ident/bringup.py:207`）。

---

## C. stamp-day 待辦（簽章 closure 內，只能在 stamp day 做）

**觸發條件**：下一個 stamp day（使用者宣布；`uv run python tools/closure-guard.py --stamp-day`）。**擁有者**：當天的實作 session（Sonnet），組織者驗收。**每項驗收**：`closure-guard --stamp-day` 後重戳的雜湊、`vision.simhash --mode {balance,catch,return,rally}` 的四個 digest（變化必須逐項列出理由）、受影響測試綠。

| # | 項目 | 現況證據 | 改法 | 驗收雜湊／數字 | 來源章 |
|---|---|---|---|---|---|
| SD1 | `wired` 速度預設 `RPM_MAX` 2500 → `F5_RPM_MAX` 3000 | `host/machine.py:52,88-90,196-203`、`balance/servo.py:33,39`、韌體 `fw_cfg.h:116` | `wired()` 預設改 `F5_RPM_MAX` | sim digest 變化（預期），影子 floor 重量 | 01 P5-3、05 §13 |
| SD2 | `FW_SLEW` 夾限移植到 Python 鏡像 | `firmware/g474/core/fw_cfg.h:135-139` | 鏡像加同一夾限 | `tests/g474c` 對照：C 與 Python 軌跡差 ≤ 1 LSB | 05 §13 |
| SD3 | `fwpower` 的 reboot／qok／release-confirm 模型 | `host/fwpower.py`（closure） | sim 模型對齊韌體 | `test_host_release` 新案例 | 01 H-6（`01-inventory.md:557`） |
| SD4 | `Machine` Protocol 補 `leg`／`origin` | `host/machine.py` | Protocol 加屬性 | basedpyright 綠 | 01 H-6 |
| SD5 | `rl/` 的 `POLICY_HZ=100` ×5 去重 | `rl/*`（11 §2.G） | 一個常數 | rl digest 不變 | 11 §2.G |
| SD6 | 操作誤差 E 加入歸零殘差 | `space/error.py` `ERR`（CLAUDE.md 待決項） | 待真機 `level-final` 殘差出來後由使用者決定數值 | `motion_space.json` 重算、`SEARCH` 加一 | CLAUDE.md |
| SD7 | `servo.json` 以真機 servo 擬合重建 | `npm run servo`（bench 數據 → servo.json）；真機擬合在 store（A8） | 改用 store 的擬合 | `rl.fit` 的 sysid 輸入檢查（擬合輸入一變就拒跑） | 本章 A8 |
| SD8 | `host/plan.py` 的 min-jerk 副本（`rl/impactfull.py`） | 11 §3 D13 | `rl/` 改呼叫 `host.plan` | rl digest 不變 | 11 §3 |
| SD9 | no-reply fault 清 qok（`fw_q_forget`，turn-continuity session 的韌體修正，branch `worktree-turn-continuity-fix`） | 真機在 silence fault 後 6 腿都可 reboot、enable／release 皆 `qok_bad`；`host/fwpower.py` 沒有 qok，sim 不會 | `fwpower` 與 `host/firmware.py`（Python 韌體 spec，兩者皆在 closure）加 qok、no-reply 只清沉默腿、reboot 以 q_ref 選整圈（含 0.25 圈模糊帶拒絕）；加 R38 重啟偵測（0x31 跳變超出 FW_SLEW 界／OFF 下的靜止漂移、持握中 0x3A=0 → 忘角並 fault，與 C `fw_restart_seen` 一致），與 SD3 一起做 | `tests/test_g474c_cosim.py` mute-drive 情境恢復事後 `release` 並與 C 一致 | 2026-11-28 turn-continuity |
| SD10 | 真機路徑的 hostframe 經 `host/plan.py` → dynamics 載入 MuJoCo（Lane A 2026-11-29 回報）。import 時已乾淨（reallive／realframe／realrig／realdrive／realstops／realcmd／realsession 已在 MODULES，hostframe 不在）；**執行時仍載入**：`Session.open` → `realtwin.twin_of` 以 `prepare=True` 建 `balance.plant.Plant`，`realframe.frame` → `hostframe.drawn` → plan → dynamics。在 SD10 之前，平台 rig 的真機行程開啟時會載入 MuJoCo（只建模型、不跑模擬，與 P1.5b「不跑模擬器」相容），crank-level rig 不受影響 | `host/plan.py`、dynamics 鏈（皆在 closure） | 把 plan 的純運動學與 MuJoCo dynamics 拆成兩個模組，hostframe 只 import 前者；twin_of 改成只建 FK／渲染需要的部分（不建 Plant）；拆完把 `host.hostframe`、`reallive`、`realframe`、`realrig` 加進 `tests/test_real_no_sim_imports.py` MODULES | `test_real_no_sim_imports` 綠，並新增執行時檢查：emu 平台 rig `Session.open` 與一個 frame 之後 `sys.modules` 沒有 `mujoco`；sim digest 不變（只搬 import） | 2026-11-29 Lane A；下一個 stamp day（不併入 j6） |
| SD11 | X13：`npm run assets` 約 200 分，`space` 155 分。**實測根因（Lane E 08:1x）**：行程池已存在（`space/pipeline.py`），平行段 ~390 s 就結束；尾巴是 reseed 第 2 輪**單一**種子行走（j6.log:532，crank 3 from crank 0 via mirror 120°，4467 s），其餘 23 worker 閒置——加 worker 無效 | **① 已結案、不做（08:4x 剖析）**：py-spy 於 box（替身行走 241.6 s）：網格探測 71.3%（`Probe._first` numba 核心 56.5%）、運動學 9.7%；全平行上限約 3.2×，達不到目標；硬體幾何已定（使用者 10-25），space 只在 CAD 變時重跑，不值得在 closure 內做逐位元重寫。改做：space 簽章相等即重用已發佈的 space 輸出（stage runner，closure 外）。原提案：`space/space.py` `_walk` 內的網格探測平行（取樣點只依運動學、不依探測判定；`space/probe.py` 回報 pair 順序中第一個停止）＝closure 內重構；**先剖析**該行走的運動學 vs 探測時間（py-spy 取樣、單核，在雲端 box 跑，不佔 felix、不受上電規則限制），數據定案後再動工。② **建置產物以輸入定址的快取**（不改 `mesh_key` 定義：它在 `space_signature` 內，改了簽章就變）：key＝STEP sha＋建置程式版本（**不含平台**——產物建一次、各處共用同一份位元組，j6 那種「felix 與 box 浮點末位不同→簽章不等→整段重跑」即消失），存 S3 artifact store（`tools/cloud-publish.sh`／`cloud-pull.sh`）；快取層放 closure 外（包住建置的入口），簽章照舊由內容導出 | ①：`space.wallab` A/B 判定雜湊與 `motion_space.json` 與 j6（7b27f22c）逐位元相同、`SEARCH` 不加；②：同 STEP 在 felix 與 box 各「建」一次得到同一 `space_signature`（第二次是快取命中），不需 stamp day 若未碰 closure | 2026-11-29 Lane E；① 在 `stamp-x13-space`、下個 stamp day；② 可先合 |

這張表是 stamp-day 待辦的**唯一**清單；01 H-6、05 §13、11 §2.G 改為指向本節。
