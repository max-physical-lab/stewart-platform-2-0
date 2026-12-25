# 架構：CAD → 數位分身與主機

本文件是系統結構與擁有權的真相（SoT）。細節各有擁有者：幾何與關節拓撲 → [`mechanism.md`](mechanism.md)；齒輪與伺服 → [`mechanics.md`](mechanics.md)；MuJoCo 模型 → [`simulation.md`](simulation.md)；指令與推送閘 → [`workflow.md`](workflow.md)；行程、頁面、埠 → [`entrypoints.md`](entrypoints.md)；決策與理由 → [`decisions.md`](decisions.md)；實機 → [`bringup.md`](bringup.md)；算力 → [`compute.md`](compute.md)；坑 → [`pitfalls.md`](pitfalls.md)。

> 舊的 Python runner 已刪除（#1303）；歷史見 git tag `retired/python-runner`。本文件的主機路徑只描述 daemon 路徑（`sp2-daemon` ＋ `host/rtclient/` ＋ `host/served/rtrun.py`）。

## 系統結構

三層、一個控制器。所有控制都經主機 `host/`（800 Hz 即時執行在 `sp2-daemon`）；頁面與腳本只看與問。

```
cad/*.step（Shapr3D 重匯，不手改）
   │ twin/  STEP → 零件、關節軸、CAD 色、MJCF、GLB、碰撞網格        （twin/build.py，npm run build）
   ▼
web/assets/（生成物）：model.glb · model_display.glb（頁面用的簡化模型，`npm run display`，#488） · rig.json · stewart.xml · catalog.json · collision.npz
   │ space/  姿態 ↔ 曲柄角（IK）、零件碰撞、動作空間（npm run space）→ motion_space.json 等
   ▼
host.server（一個行程擁有機器）──── /ws（hwc/1）· /api/* · /runs/
   │ verbs → modes → safety（運動空間認證）→ Host（IK、分支、曲柄角 800 Hz）
   │ --machine（host/session/machsel.py）
   ├─ emu    RealLive + RtMachine ─── sp2-daemon ─── host/emu/emulator.py 子行程 ─── firmware/g474 C 核心（libg474sim）+ host/emu/
   └─ real   RealLive + RtMachine ─── sp2-daemon ─── serial/CDC ─── 實機 G474（firmware/g474/）
介面：web/control.html（playground）· web/agent.html（agent 唯讀）· web/replay.html（回放）· web/script.html（Routine 規劃）· host.client（腳本、代理）
相機：camd（vision/camd.py，felix 常駐）─ host/camera/camproxy.py ─ /api/camera/*
```

- **分層**（`pyproject.toml` `[tool.importlinter]`，`npm run lint` 強制）：`core`、`kin` → `twin` → `hw` → `space` → `plant` → `control` → `vision` → `host` → `ident` → `evals`，低層不 import 高層。`hw/` 擁有實體機器的事實：SERVO42D 模型與驅動（`hw/servo.py`、`hw/drive.py`、`hw/motor_dq.py`、`hw/can.py`、`hw/params.py`）、相機針孔（`hw/camera.py`、`hw/camkernel.py`）、球的規格（`hw/ball.py`）、飛行律（`hw/flight.py`）、落球判定（`hw/drop.py`）。`plant/` 只留 MuJoCo 世界（球的剛體 `plant/ballbody.py`、視線遮擋 `plant/sightline.py`）；積分器數值與新鮮度依據在 `source/terms.py`。實機路徑的模組不直接 import `plant`、`mujoco`、`coal`（契約）；經惰性 import 的間接載入由 `tests/test_real_no_sim_imports.py` 在行程中檢查。實機路徑惰性載入 MuJoCo 模型做規劃（`Plant`、`Dynamics`），但不步進任何模擬機器；球的預設 lag 讀建置產物 web/assets/ball_lag.json（`npm run lag`，`host/machine/balllag.py`），不在執行時擬合。
- **host/ 套件地圖**（`[[tool.importlinter.contracts]]` `host is layered`，低層不 import 高層；頂層只剩 `server.py`）：
  - `base/`：葉模組（速率、拒絕、執行緒、電流、worker、位姿 I/O、build id、進度、rig 數據、事件與原始位元組記錄 eventlog）。
  - `link/`：只剩線上格式與故障現場（`wire.py` 位元組格式、`linkwatch.py`）。串列埠、握手、看門狗、loss 與重連由 daemon 擁有（`rtcore/crates/sp2-daemon/src/serial_io.rs`、`serial_handshake.rs`）。
  - `machine/`：機器狀態與時鐘（`machine.py` 的 `MachineView`、`absent`、`timing`）。`rtclient/`：硬即時 Rust 控制守護行程 `sp2-daemon`（`rtcore/`）的唯一接配層 `RtMachine`（透過本機 Unix 網域通訊端傳遞 50 Hz 遙測、800 Hz tape 樣本與控制 RPC；格式版本見 [`protocol.py`](../host/rtclient/protocol.py)，tape 每筆帶控制引擎的 f64 姿態設定值（保護機制仍可能阻止送出））；`host/served/rtrun.py` 的 `RtRunner` 只掛在 daemon 上。`emu/`：模擬器子行程與其幾何（emulator、world、geomsim）；`sense/`：相機、IMU、板幾何；`world/`：球、擾動、讀出。
  - `cal/`：純校正模型（store、擬合、幾何求解、跳過規則）；`safety/`：安全閘；`rules/`：規劃數學（plan、setpoint、stream budget、dynamics、admit）；`contract/`：動詞表（`verbtable.py`、`verbs.py`）與模式註冊表（`modereg.py`）；`tapes/`：錄製格式。
  - `session/`：模式機與腳本（host、modes、scripts、runner、leasing、policy、modegate）；`calrun/`：校正工作（zero、homing、skips、boards）；`served/`：實機與 emu 的 session；`camera/`、`shadow/`。
  - `routines/`：軌跡規劃器的核心（純函式，在 session 之上、served 之下）：生成器＋參數 → 編譯成不可變的 Routine（整數微單位取樣表＋id）→ 存取（`store.py` 是唯一知道檔案怎麼放的模組，`SP2_ROUTINES_DIR`）；`generators/` 加一個檔＋清單一行即新增一種生成器。
  - `client/`、`analysis/`、`tools/`（hubs、routetable、deploygate、deployinfo、preflight、inspect、busload、calcli、assetspair）：服務層（其中 hubs、deploygate、deployinfo、preflight 的通用部分在 hw-console `hwc.ops`／`hwc.serve`，這裡是薄轉接）。
- **介面**
  - `web/control.html`（playground，使用者操作頁）：操作面板，不是控制器。經 `/ws` 送命令、畫主機回報的 frame。
  - `web/agent.html`（agent 頁）：純觀看，沒有互動元件；只經 `window.twin` 與 URL 操作，只問主機（`/api/place`、`/api/report`、`/api/simulate`）。
  - `web/script.html`（Routine 規劃頁，程式在 `web/control/script/`）：選生成器與參數、看主機編譯出的預覽與曲柄檢查、存檔、看該動作的 run；**只規劃、編譯、存檔與讀紀錄，不下令給機器**：執行在 control.html 的 Script 卡（選已存的 Routine、Run／Stop，沒有參數；顯示該動作編譯時的條件；`web/control/scriptcard.js`）；與 control.html 共用同一條線路與動詞列（`routines`、`runs`；皆免租約、不看電源），兩台 hub 的 run 另由 `/api/runs`（`host/tools/runsinfo.py`）列出、跨 hub 讀取（`web/control/script/hubdata.js`），頁面不跑 IK。
  - `web/replay.html`：回放 hwc.run/1 錄製檔（`host/served/tape_export.py` 匯出；實機與 emu 的錄製為 `host/served/realrecord.py`，先寫 sp2.tape/1（MCAP）再匯出）。control.html 的 Recorder 不再嵌它：Play 是頁內回放（「4D 影片」，`web/control/playback/`）。主機把 run 的 hwc.run/1 文件組成與即時 frame 同信封的 frames（`host/served/playframe.py`，`GET /api/runs/{name}/frames`，CLI `runs frames NAME [--t T] [--t0 A --t1 B] [--full]`：預設只印每幀的時間與命令／量測姿態，`--full` 印與頁面同一份的整幀），頁面的 hwc 播放器依時間走，每個 frame 交給 bus 的 view 步驟（`kin` 板、`ball`、`readouts` 讀數與時間圖：與即時 frame 同一條管線，只換來源；電源、租約、gate 仍跟即時 host）；播放中 `gate` 的 `playback` 事實鎖住所有指令，只留 stop 與 `data` 列（`routines.*`、`runs.*`），在 `web/control/gate/gate.js` 一處決定。run 只由同種機器的 hub 播（SIM 播 emu、REAL 播 real，主機拒絕另一種，`wrong_kind`）。`/replay.html` 保留僅供它獨有的用途：`?vs=` 比較、evals 試驗、legs-run、離線檔。
  - `host.client`（`host/client/`）：腳本與代理的同步 API 與 CLI，就是一個頁面的客戶端，沒有旁路。`python -m host.client verbs` 列出這個 hub 接受的動詞。
  - 控制頁的控件由 hwc 的 ui kit 建（`hwc/web/ui/`：el、button、toggle、seg、slider、table、meter、format；`web/control/ui.js` 轉出它，另加 tag／settled／shut 與 band 滑桿）；禁手寫按鈕、輸入、選項、`.disabled`／`.title`（含 setAttribute、el() 的 disabled／title 鍵）與 toFixed；手刻的可點節點（`onclick`／`onkeydown` 等鍵、`.onclick =`、`addEventListener` 的 click／dblclick／keydown／keyup／keypress）、`role`（控件角色與 `tabindex`）、鎖的繞過（`aria-disabled`、`inert`、`pointer-events: none`）、以及 kit 控件 `attrs` 內的禁用鍵，皆在守則內。指標拖曳、滾輪、輸入、變更、焦點、失焦的監聽器不在禁止之列；守則與機械檢查見 `tests/control_kit_ast.test.mjs`（acorn AST 掃描，掃描器 `tests/control_kit_scan.mjs`，同 `web_reach` 的解析）。例外在 `tests/control_kit_allow.mjs`，逐 (檔, 種類, 該節點的原文) 記一筆並附理由：改了的行是新命中而失敗，無對應命中的舊項目是失效而失敗。可例外的種類：`title write`（文字節點、連結的 title）、`attr key`（el() 的 disabled／title 鍵，用於非控件的 span、i、div 與拖曳把手）、`on-class`（hwc desk.css 的 toast 狀態）、`clickable`（鍵盤快捷鍵與面板的全域監聽、調色盤的 Escape／↑↓Enter 路徑、遮罩點擊關閉、hub 切換連結的同頁換線，各附理由）、`role`（3D 方塊的鍵盤焦點停靠）、`lock-bypass`（目前無）；按鈕、輸入、disabled 寫入、kit 控件的 `attrs` 禁用鍵等不可例外。已知限制（掃描器只讀字面名稱）：動態標籤 `el(kind, …)`、展開的屬性 `{...attrs}`、解構寫入與解構的內建方法（`const {toFixed} = Number.prototype`）、變數名的鍵、變數裡的 role／style／監聽事件名、變數裡的 `attrs` 物件、`innerHTML = html`。
  - 瀏覽器模組（three.js viewer、FK、服務骨架、run 格式、軌道相機）在 hw-console（uv 套件 `hwc`，hw-console repo 的 `hwc/web/`，importmap `hwc/`）；本 repo 只留 Stewart 專屬部分。
- **主機 `host.server`**（`host/server.py`）
  - 唯一控制器。行程擁有機器；頁面與腳本都是它的 `/ws` 客戶端，所有人看同一份 frame；lease（`hwc.serve.lease`）決定誰能下指令。指令分類見 `host/session/policy.py`。
  - 動詞：`host/contract/verbtable.py` 是唯一的表（一列一動詞）；`host/contract/verbs.py` 由它派生 policy、型別、`hello.verbs`、允許與界線檢查。
  - 頁面閘門（`web/control/gate/gate.js`）只讀 `hello.verbs` 的列欄位：`lease`、`pausedOk`、`stop`（主機的停止列）、`power`（`any`／`on`／`off`／`off-or-stopped`／`on-or-stopped`；未知的需求鎖住，fail closed）。順序同主機：link → lease → pause → 機器狀態；停止（列的 `stop`）永不鎖（DV8：E-stop 永不停用）。修正後的行為：page 已知 link 斷線時在原處拒絕（「not connected to the host: not sent」，不排隊）；否則送出。成功由 frame 確認（`power.stop`：power 狀態非 on／enabling；`stopScript`：無腳本且無 `certifying`；取消中的認證在 worker 返回前仍見 `certifying`，此時等待延長至 `planning`）。只有 ask 等待（2 s）內既無 frame 也無回應，才在獨立的 `role=alert` 節點顯示「sent — no answer from the host」（靜默的死 socket 只能如此偵測）；之後 frame 顯示已停止即清除。`tests/control_gate_table.test.mjs` 由這些欄位派生期望，漂移測試確保閘門不讀未發布的欄位；`power` 由 `tests/test_gate_rows.py` 對主機 handler 探測。
  - 模式：`host/contract/modereg.py` 是唯一註冊表（hello 發布，頁面讀）；實作在 `host/session/host.py`（Hold／Follow、`Host`）、`host/session/modes.py`（Balance）、`host/rules/plan.py`（Move 規劃）、`host/session/scenarios.py`。
  - 安全：`host/safety/guard.py`（目標先在運動空間內認證才執行；串流的牆由 `host/safety/wallgate.py` 的執行緒算（本行程唯一的 collider 的一條 lane，不佔 GIL））、`host/safety/certify.py`（運動空間外的脫困路徑，在 `host/safety/planner.py` 的規劃執行緒認證（同一個 collider 的另一條 lane））、`host/safety/powerrules.py`（電源規則，三種機器共用）、`host/safety/accel.py`（實機加速度界）、`host/safety/admission.py`（一個運動請求的判定：腳本的運動空間與 k、move 的加速度；served 與行程內模擬共用，見〈行程內的同一台機器〉）。
  - 影子（離線）：`host/shadow/`，模擬器吃一份原始連線記錄（`python -m host.shadow.replay <catalog 的 rel>`，兩顆碟都讀），比對殘差並印記分卡（每腿殘差、姿態誤差、延遲）；用紀錄自己的校正 rev（`calibration` 事件，主機每次換 rev 寫一筆，重放在該連線時間換 zero）與 rig（`session` 事件的 `rig_sha`），找不到就拒絕、要給檔案；不在任何頁面上。
  - 校正：`host/cal/calstore.py` 是校正檔唯一寫入者；`host/cal/calib.py` 讀；`host/session/machsel.py` 的閘門沒有合法校正檔就拒絕啟動 real。
  - 時鐘：`host/served/rtrun.py` 的 `RtRunner`（牆鐘 800 Hz 由 daemon 的 `rt-tick` 執行，`host/base/rate.py`）；emu 的暫停與倍速作用在連線時鐘（`host/emu/emutime.py`，模擬器行程同讀）。
- **機器**（`host/session/machsel.py` 依 `--machine` 選；細節見〈實機與模擬機〉）
  - `emu`（預設）：與 real 同一條路（`host/served/reallive.py` 的 `RealLive` 包 `host/served/realsession.py` 的 `Session` + `host/rtclient/machine.py` 的 `RtMachine`），接子行程 `host/emu/emulator.py` 的 pty；另一端是實機同一份 C 韌體（`firmware/g474/core`，`host/emu/lib.py` 按需 `make` 出 `libg474sim`）加 plant（`plant/plant.py`，MuJoCo `stewart.xml`，伺服換成擬合模型）與六顆驅動器模型（`host/emu/`）；世界與擾動走 `host/emu/worldwire.py`，手與相機走 `host/emu/camwire.py`。研究與 agent 頁的模擬（`host/session/simulate.py`、`host/session/simtrial.py`、測試的 `tests/simworld.py`）在行程內組同一台機器（`host/session/siminproc.py` `assemble`）。
  - `real`：`host/served/reallive.py` 的 `RealLive`（包 `realsession.Session`）+ `host/rtclient/machine.py` 的 `RtMachine` 經 `sp2-daemon` 接 serial/CDC 上的實機 G474（`firmware/g474/`）。
  - 只有一個 session 類別（`RealLive`）：emu 與 real 共用動詞表（`host/served/realcmd.py`）、frame（`host/served/realframe.py`）與安全。
- **camd**（`vision/camd.py`）：板上相機的常駐 daemon，在 felix 上由人在 Terminal 啟動一次（macOS 的相機權限只給人允許的行程）。`vision/` 的偵測與 tap 經 camd 的 HTTP 與 socket 提供給主機。主機的相機來源由 `--camera none|emu|emu-marks|usb:<n>|video:<file>|camd` 選（`host/served/realsensor.py`、`vision/cli.py`）；emu 的相機是模擬器行程的 sensor，沒有 camd。
- **控制模型**：`control/balancer.py`（積分器鏈 LQR，傾斜繞「不拋球」的支點）、`control/estimator.py` + `hw/camera.py` + `host/session/simtrial.py`（觀測與濾波）、`control/envelope.py`（傾斜包絡 → `motion_space.json` 的 `home.balance`）、`kin/crank.py`（姿態 ↔ 曲柄）、`hw/servo.py`（擬合伺服）。
- **模型建造**：`twin/`（STEP → 資產與 MJCF）、`space/`（資產 → 動作空間與碰撞）、`mech/`（傳動與剛體模型；伺服擬合 `mech/servo_fit.py` → web/assets/servo.json）、`design/motion/`（軌跡研究，唯一留下的 `design/` 內容）。
- **仍待使用者決定**：操作誤差 `ERR`（`space/error.py` e 1.5 mm、ρ 150，取模擬追蹤誤差；實機要加歸零殘差）、任務工作空間大小、CAN 位址與腿的對應（校正流程，見 bringup）。

## 真相源（SoT）

| 東西 | 唯一真相源 | 注意 |
|---|---|---|
| 幾何、顏色 | `cad/simplified.step`（Shapr3D 原檔在使用者手上） | 只能重新匯出，不手改 |
| 配件 STEP | `twin/model.py` 的 `ACCESSORIES` | 必須與主 CAD 同座標系（名稱＋體積＋bbox 對得上）；< 0.01 mm³ 碎片載入時丟棄 |
| 零件分類 | `twin/catalog.py`（`ARM_RULES`、`SUPPORT_RULES`、`MOTOR_PARTS`、`CAMERA_RULES`） | 子組件名 + 體積指紋（±1%）；每個 solid 必須恰好命中一條規則，否則 build 失敗 |
| 關節軸、RUS 幾何 | `twin/rig.py`（從 CAD 量） → `rig.json` | JS 不寫死任何幾何常數 |
| 運動學 | `space/ik.py`、`space/tracked_platform.py`（IK、分支追蹤）；頁面 `web/shared/kin/` 只有 FK | 性質測試 `tests/test_space_tracked_platform.py`；頁面 FK 對 Python 1e-9（`tests/test_web_fk.py`） |
| 物理模型 | `twin/mjcf.py`（拓撲、伺服、阻尼）、`twin/mass.py`、`twin/proxies.py` | `stewart.xml` 是生成物；細節 [`simulation.md`](simulation.md) |
| 主機 | `host/`（唯一控制器）；機器經 `host/machine/machine.py` 的 `Machine` 介面 | `tests/test_host.py`、`test_wire*.py`、`test_real_emu.py`（daemon 側對應測試見 #1561） |
| 頂板設計 | `cad/plate_design.json`（r、β、曲柄延伸 e、半徑）；`rig.json` 的 `platform.pairs`（由 CAD 頂板量出） | 頂板半徑是規格 Ø280，build 量出寫進 `rig.json` `platform.radius`；`design/` 的 e 是總延伸 |
| 實作零件 | `cad/arm.step`（hub `主體 125 (2)`、外殼 `主體 206 (1)`）；`twin/arm.py` 依重疊體積判定取代哪個零件 | hub 以旋轉複製到 6 腿；外殼取代 `drive/motor_block`（奇數腿鏡像） |
| 齒輪箱 | `cad/full_gearbox.step`（使用者設計圖） | 齒數、比、軸、軸承由它量；`rig.json` 的 `gearbox` 與 `legs[i].drive` |
| 軸承 | `cad/608zz.step`（供應商模型）、`twin/bearings.py` | 座孔由 CAD 量；質量以規格 12 g 核對 |
| 伺服 | web/assets/servo.json（`npm run servo`，資料來自 `bench/results/`） | `hw/servo.py` 與 `mech/servo_fit.py` 同一組方程（1e-9 測試）；JS 軌跡對照讀凍結檔 `tests/fixtures/js/` |
| 密度、效率 | `twin/materials.json`（唯一讀取者 `twin/materials.py`） | 列印件填充 0.5 是假設值；換量測值見 [`mechanics.md`](mechanics.md) |
| 轉子慣量 J0 | `servo.json` `fixed.j0` = `twin/massmodel.py` `ASSUMED.rotor_inertia`（測試核對） | 實測範圍 80–165 g·cm² |
| 關節極限 | web/assets/joint_limits.json（`npm run limits`） | `table` 依腿部 CAD（`space/limits.py` 的 `leg_signature(rig)`，JSON 鍵 `signature`）；`partners` 依頂板、頂座與參與碰撞零件的簽章；不符即拒用 |
| 二維間隙表 | `web/assets/clearance.npz`（`npm run clearance`） | 簽章不符或無檔即拒絕（`space/cleartables.py require()`），修法 `npm run clearance` |
| 碰撞網格 | `web/assets/collision.npz`（`twin/deflection.py`） | 判定用它；`model.glb` 是 0.1 mm 弦差的顯示網格。戳記（`GENERATOR`、OCCT 版本）不符即拒用；網格不變的改動用 `python -m twin.restamp` |
| 動作空間極值 | web/assets/motion_space.json（`npm run space`） | 各軸極值、腿的曲柄包絡（MJCF `ctrlrange`）、`home`、`home.balance`；`spaceSignature` 過期由 `tests/test_space_assets.py` 擋 |
| 產物來源 | web/assets/provenance.json（`source/provenance.py`） | 生成器寫產物時記程式閉包與輸入雜湊；`Plant` 拒用過期的 build |
| 表面處理 | `twin/catalog.py` 的 `FINISHES` | 顏色一律取 CAD；body 名含 `(transparent)` → `clear` |

## CAD → 資產管線（`twin/`）

```
cad/simplified.step ─ twin/step_parts.py  OCAF 直讀（不用 import_step：丟顏色、弄亂名稱）
  → twin/model.py（主 STEP + 配件）→ twin/features.py（圓柱群組 = 關節證據）→ twin/catalog.py（分類、階層名）
  → twin/rig.py（關節軸、lower/upper、曲柄/連桿長、剛體歸屬、home）→ twin/mating.py（頂座↔頂板螺栓鎖合）
  → twin/plate.py（依 plate_design.json 重佈頂板；twin/drawing.py 出 1:1 切割圖）
  → twin/gearbox.py + drive.py（齒輪箱裝到每腿）→ twin/extension.py（曲柄延伸）→ twin/arm.py + housing.py + hub.py
  → twin/bearings.py（608ZZ 進座孔，collide: false）→ twin/camera.py（針孔、折射視野）→ twin/home.py
  → twin/mass.py（體積 × 材料密度）→ twin/mjcf.py（MuJoCo；`space/constrain.py` 加 range／ctrlrange）
  → twin/glb.py（OCCT 網格 → 一個 GLB，一個 node 一個 part id）→ twin/deflection.py（碰撞網格與憑證網格）
  → twin/build.py（全部算完才寫檔；MJCF 在暫存目錄編譯並驗閉合）
```

`npm run space` 接在 build 之後：`space limits` → `joint_limits.json`；`space clearance` → `clearance.npz`；`space space` → `motion_space.json`（含 `home`、`home.balance`）；`space/constrain.py` 寫回 `stewart.xml` 的 range；`evals/contacts.py` 加接觸代理對（放開測試選出）。

## 頁面不跑 IK（主機給關節向量）

IK 只在主機（`space/ik.py`、`space/tracked_platform.py`）。頁面畫機台只用主機給的關節向量（6×6 rad，`[leg][A, Rc, R1, Rr, R2, R3]`），經 `web/shared/kin/placement.js` 的 `jointState` 組 FK：頂板 = poseT(pose)·home，每個剛體在自己的鏈上。沒有 IK 的頁面不會與主機的解分歧。

| 來源 | 關節 | 實作 |
|---|---|---|
| 即時 frame（`q`，hwc/1 頂層，36 個 leg-major） | MuJoCo qpos 直讀（`twin/mjcf.py` 的 `ref` 讓 qpos 就是 rig 的 q）；迴路柔性與塌陷照實畫 | `plant/joints.py`、`host/served/realframe.py` |
| ghost（Idle、Script、Balance） | `host.targetJoints`：主機對 `host.target` 的完整 IK，每個 plant 一個 Platform 逐 frame 追蹤分支 | `host/served/realframe.py` |
| agent 頁 `twin.setPose` | `POST /api/place` | `host/rules/place.py` |
| agent 頁 `?sim=` | `/api/simulate` 每幀的 `joints` | `host/session/simulate.py` |
| 回放頁 | hwc.run/1 錄製檔：`q`、`base[].pose`、`extra.setpoint_joints`（主機沿整段 run 追蹤分支解、unwrap，頁面內插）；session 錄製另帶 `meta.events`（事件日誌，頁面在播放頭旁列出） | `host/served/tape_export.py`、`host/served/realrecord.py`、`host/served/realsessionrec.py` |

- `/api/place` 的分支追蹤無狀態：請求帶 `from`（頁面上一個答案），主機 `Platform.restore` 到那裡再走；沒有 `from` 就從零位。主機不存每頁狀態，重啟不丟。每個答案都驗閉合。
- ws 契約是 hw-console 的 `hwc/schema/wire.schema.json`：hello 必備 `proto robot robot_hash rate joints q_home scene mode modes …`；frame 必備 `t w q base.pose mode paused k rt`。本機的 `host{}`／`sim{}` 原樣在旁邊。`host/rules/robotjson.py` 把 rig.json 讀成 hwc.robot/1。
- **控制頁的 ghost**（`web/control/target.js`）：拖 Target 滑桿時，頂板與頂座由姿態直接擺（`web/shared/kin/placement.js` `bolted`，不需 IK），在輸入的同一個 animation frame 畫出；腿等主機的 `/api/place`。目標與判定狀態的完整規則寫在 `target.js` 檔頭，由 `tests/control_target.test.mjs`（3000 個隨機事件序列）守住。
- **牆是可達性的充分保證**（`web/control/wall.js`）：主機的 ranges（`space/project.py` FAST 牆）認證每軸的整段區間，所以只差一軸、落在新鮮區間內的姿態一定可行。不涵蓋的情形（兩軸以上離牆、沒牆、adopted 的目標、Home）交給主機回答。

## 頁面的幾何問題（`host/tools/inspect.py`，Python 回答）

頁面不跑碰撞器。碰撞報告、單獨轉一個關節都問主機（`web/shared/inspect.js` 的 `ask`），由 `space/` 的精確網格碰撞器與關節表回答，頁面只畫。全部在一個 worker 行程（`host/base/worker.py` 的 lazy worker：第一個問題才啟動，`IDLE_S` 內沒有問題就結束、省下它的記憶體，下一個問題再啟動並付一次 `START_S`）依序回答，不與即時 session 的執行緒共用 GIL：放在它旁邊的執行緒上，一份報告就把 tick 的 p99.9 從 0.2 ms 拉到 0.7 ms（12-10 oscar 量測）。

| 路由 | 回答 | 實作 |
|---|---|---|
| `GET /api/inspect` | `{margin, zone, limits, stale}`：假設（間隙、軸承區、關節表是否在、過期原因） | `space/report.py` `Inspector.hello` |
| `POST /api/report {pose}` | 自己的 IK → `{ok, minClearance, collisions, near, contacts, place}` 或 `{ok: false, unreachable}` | `Inspector.report` |
| `POST /api/joint {leg, joint, qDeg}` | 從 CAD 擺位單獨轉一個關節，只查它的兩個剛體（關節表掃的就是這個） | `Inspector.joint` |
| `POST /api/place {pose, from?}` | 主機 IK → `{ok, joints, failed, why}` | `host/rules/place.py` |
| `GET /api/robot` | `{id, robot_hash}`：rig 的 hwc.robot/1 id 與雜湊（錄製檔與 hello 帶同一個） | `host/rules/robotjson.py`、`host/server.py` |
| `GET`／`POST /api/simulate {scenario}` | 腳本清單；在模擬機器上跑腳本，回 60 fps 取樣 `{name, label, T, fps, frames:[{t, pose, joints, setpoint, q, qTarget, qd, load}]}` | `host/session/simulate.py` |
| `POST /api/simulate {predict: {gen, params}}` | 一支 routine 的預測追蹤誤差：同一台模擬機器跑它，照錄影的算法評分，全程與每段（waypoint 的 move＋dwell）；`routines compile` 的 `predicted` 由此來；每一種 hub 都提供，實機 hub 只答 `predict`（子行程 utility QoS、閒置即結束，不放場景、不動機器），並回 `allow_mm`（實機錄影比預測多讀的 95 百分位，`holds` 用它相加；模擬 hub 是預測 × 1.22） | `host/routines/predict.py` |

## 動作空間的 Python 實作（`space/`）

主機的安全閘（`host/safety/guard.py`，經 `space/runtime.py`）、資產（`npm run limits`、`space`）、`npm run reach`／`collide` 與設計研究（`design/motion/`）都走這一份。Python 是唯一判定；頁面只畫結果。

### 定義

可行 = IK 在追蹤的分支上閉合（不跳分支）∧ 每個關節在掃出的範圍內 ∧ 每個夥伴範圍成立 ∧ 沒有軸承區外的接觸 ∧ 非同腿零件間隙 ≥ `CLEAR`（1.5 mm，`space/collide.py`）。便宜的先判（IK、查表：µs），網格最後（ms）。平台物件 `space/tracked_platform.py` 帶 IK 分支，每個查詢從它的姿態沿連續路徑走過去。**判定不依查詢歷史**：探針的記憶只用來省工，每條捷徑都能推得「重算也會通過」（`tests/test_space_history.py`），所以結果可重現。

零件對依**相對自由度**（兩剛體間最短路徑上的關節數；靜止件合為 S、頂板與頂座合為 P，`space/pairs.py`）決定由誰判：

| 相對自由度 | 零件對 | 判定 |
|---|---|---|
| 0 | 頂座 ↔ 頂座（鎖在頂板上） | 鎖合位置算一次 |
| 1 | 相鄰剛體；夥伴：曲柄 ↔ 靜止件（A）、叉 ↔ 頂板或頂座（R3） | 一維表 `joint_limits.json` |
| 2 | 同腿隔一關節、crank_yoke ↔ 機架、rod_yoke ↔ 頂板與頂座、跨腿曲柄、跨腿叉 | 二維間隙表 `clearance.npz`（`space/clearance.py`、`nbclear.py`） |
| ≥ 2 | 其餘 | 網格 `probe`（`space/probe.py`）：布林查詢、第一個違規即停；同腿問接觸段（軸承區內的接觸不算） |

- **二維間隙表**：格子中心兩件相距 ≥ base + 損失就整格 CLEAR（網格距離對移動 1-Lipschitz）。四分樹蓋 [−π, π)²：可達盒內細到 `DEPTH` 12（0.088°），盒外 `OUTER` 5。建表 3507 張、約 1.07 M 節點（felix 6 workers，約 5 min）。主機與設計搜尋沒有表或表過期就拒絕（`cleartables.require`）。
- **網格判定**：每個零件各自細分的三角網格（`COLLIDE` 0.08 mm 起），每片三角形的 slack（離真實曲面的距離）是量出來的並以證明涵蓋細三角形內部（`twin/deflection.py`、`nbcover.py`、`nbpieces.py`）；跨件對以 CLEAR 加兩件 slack 之和判（上限 `SLACK` 0.08 mm）。coal（外部套件，hpp-fcl 的後繼）用 OBBRSS BVH；接觸段在 `space/tritri.py`。
- **為何需要網格牆**：只靠運動學表會放行連桿穿入馬達座 2.7 mm（`host/safety/guard.py`）。FAST 牆（`space/project.py`、`space/nbprobe.py`）只用下界判（整件包圍球加位移、沿 Gilbert 軸的 slab、凸包與三角形樹），不讀記憶，判定只依姿態；它放行的姿態網格測試必放行（`tests/test_wall.py`）。

### 操作誤差

實機姿態與指令最多差 e 的零件位移（|Δc| + ρ·θ，`ERR` = {e 1.5 mm, ρ 150}，`space/error.py`）。姿態可行 ⇔ 它周圍整顆球裡每個姿態都設計可行：在 27 個狀態（12 個極點 + 15 個兩軸混合，都在球面上）讀出斜率與曲率（`space/nbfall.py`），過二階的項由比值 r 的等比級數上界（`FORM` (κ, λ) = (4.2, 7.2)，reach 餘量 `FORM_REACH` = (2.4, 5.8)；`space/calibrate.py` 校準，取樣覆蓋每個超出量 3 倍）。取最小值的量逐項讀（每個頂點、每片三角形、每條腿各自的變化）再取最小。靠近奇異（比值 ≥ 1）就停（`singular`）。主機與 `motion_space.json` 用它；設計研究不用（`err: null`）。`python -m space.calibrate` 的預設是現行空間的路徑、`evals/carried.json`、每題終點 1.5 倍的直線、每姿態 612 個真實球面取樣；零件對只取上列幾類，不是 probe 讀的每一對。

### 走法、切片、極值

- `walk(P, to)` / `segment`：先運動學找根（2 mm / 1° 前進 + 二分），再在網格上每步讓移動零件的包圍球位移 ≤ `step` = margin / 2 驗證；第一個違規二分到 0.01 mm / 0.005°。回傳 `{pose, u, stop}`，中途丟棄時回到起點。
- `slice(P, axis, sign)`：沿一軸的連通可行區間（運動學 → 網格 4 mm → 網格認證步長）。
- `path(P, poses)` / `certify`：折線逐段走，回傳停在哪一段。
- `ranges(P, pose, box)`：每軸在其他五軸固定時包含 pose 的連通區間（兩方向各走一次，永不跳牆）；`climb` 由粗到細，球半徑依 `LADDER` 加倍（`space/project.py`），對 walk 的每點 e 球覆蓋論證同一條。
- **停止原因** `stop`：`reach | branch {legs} | joint {leg, joint, qDeg, limitDeg, slackDeg, a, b} | collision | clearance {kind, a, b, need} | singular {moved}`；`space/stops.py` `stop_text` 給一行文字。
- **極值**（`space/extent.py`、`pipeline.py`、`reseed.py`）：最大化某軸或某腿曲柄角，沿梯度推到邊界，對每座標 ± 滑動再推，取最好；卡住就橫移同時往目標反方向退；h 減半。每步都是 walk，所以極值從零位連續可達。區域最佳 → 再以隨機樹（`explore.py`）與對稱像（`symmetry.py`，至多 6 個）當種子重爬，得到全域的下界。
- **home**（`space/home.py`）：(0, 0, z0) 中傾斜錐最寬的那個（沿 24 個 (roll, pitch) 方向走，取錐最寬、0.1° 內面積最大）。`home.balance`（`control/envelope.py`）是球在 home 繞樞軸平衡時的傾斜上限。
- **版本**：`space/space.py` 的 `SEARCH` 只要對相同輸入的結果改變就加一，然後重跑 `npm run space`。

### 曲柄包絡與 `motion_space.json` 的意義

`motion_space.json` 的各軸極值是「任一題認證到的最遠姿態」，每腿曲柄包絡是認證姿態與隨機樹節點上的曲柄角（取機器的對稱像，± 10°），所以等價腿範圍相同。這是**包絡**，不是可行判定：可行判定永遠是上面的 `space/` 判定。

## Part id 與名稱

- **id**（`0-0-5-1-1#2`）= 組件樹的子索引路徑 + leaf 內 solid 索引。build 合成零件用保留前綴：齒輪箱 `100+腿號-…`、曲柄延伸墊片 `200-腿號#0`（只有設計 e 時才有）。換上的 hub 沿用原 hub 的 id，換上的外殼沿用馬達座的 id。它是 GLB node 名，也是所有資產之間的鍵。用 `-`／`#` 因為 GLTFLoader 會刪掉 `. [ ] : /` 與空白。
- **name**（`legs/leg_0/rod/end_plate_a`）= 人與 agent 用的階層名，由 `catalog.json` 生成。成對零件用 `_a`／`_b`（沿 A 軸由內而外），頂座用 `plate_lower`／`plate_upper`，同類多個用 `_0.._n`。階層名只放 catalog，不放 id。
- 配件 id 帶命名空間前綴（`cam-0-0#27`），不會撞到主 STEP。
- 組織：`frame/…`、`legs/leg_i/drive/{motor/…, motor_block, gearbox/<零件>}`、`frame/camera/…`、`legs/leg_i/{crank, crank_yoke, rod, rod_yoke, fork, mount}/…`、`platform/moving_plate`、`frame/cover`。腿底下的群組即運動學剛體；`drive/` 內的輸出輪隨曲柄轉，馬達輪與中間軸依 `legs[i].drive.groups` 以 16×、4× 曲柄角轉動（`web/shared/kin/placement.js`）。

## Viewer（唯讀，由 agent 操作）

agent 頁（`web/agent.html`）**畫面純觀看，沒有任何 UI 互動**，所有操作由 agent 透過 `window.twin` 或 URL 參數完成。使用者操作與回放各有自己的頁，各頁各一份場景。

- URL：`?pose=x,y,z,r,p,y&view=az,el,dist&iso=<pattern>&collide=1&sim=<情境>&playback=0.25&eye`
- `await twin.setPose([x,y,z,roll,pitch,yaw])` → `{ok, crankDeg[6], failed[], why, stale?}`：從上一個畫出的姿態走過去，走不過去就從零位解。失敗保持原狀；被之後的操作超過的答案不畫（`stale: true`）。
- `await twin.inspect(pose, {ghost})` → `{collisions, near, minClearance, contacts, place}`：碰撞零件紅、近距離琥珀，畫交線。`await twin.inspectJoint(leg, 'R2', 128)` 單獨轉一個關節看它撞到什麼。`twin.clearCollision()`。
- `await twin.simulate('sway', {playback, loop})`：主機在模擬機器上跑情境（`host/session/scenarios.py`，清單 `GET /api/simulate`），回 60 fps 取樣後播放。`twin.simFrame(res, t)` 定格；`twin.stopSim()`。
- `twin.eye()`：從相機看出去（`rig.camera`，針孔、4:3 letterbox，不畫折射）；`twin.view()` 回一般視角；`twin.view(az, el, dist, [tx,ty,tz])`（az 從 +X 往 +Y 量，度；dist mm）。
- 零件選取（glob：`*` 不跨 `/`、`**` 跨層）：`find`、`isolate(pattern, ghost)`、`colorize(pattern, ghost)`、`style(pattern, {color, opacity, visible, finish})`、`reset()`、`tree()`。pattern 連同整棵子樹比對，`legs/leg_0/rod` 即整個 rod 剛體。
- 也暴露 `catalog`、`rig`、`kin`、`scene`、`camera`、`target`。直接改 `twin.scene` 或零件之後要呼叫 `twin.moved()` 再 `twin.render()`，否則陰影是舊的（API 呼叫自己處理）。API 細節以 hw-console 的 `hwc/web/shared/parts.js` 與 `web/main.js` 檔頭為準。

## 使用者操作頁（control.html）

頁面是操作面板，不是控制器：唯一的控制器是主機 hub（`host/server.py`；800 Hz 即時迴圈在 `sp2-daemon`）。頁面經 `/ws` 送命令、畫主機回報的 frame；協議見 `host/served/realframe.py` 與 `host/session/hostframe.py` 檔頭，`readiness` 廣播在 `host/served/readypush.py`。所有頁面看同一台機器；命令的回覆（`refused`、`planned`）只回發命令的頁，錯誤、`trial`、`recorded` 每頁都收到。斷線重撥見 `web/control/link.js`。

### 每個職責一個擁有者

| 職責 | 擁有者（檔） | 唯一做的事 |
|---|---|---|
| 送出 | `web/control/proto/cmd.js`（`cmd.run`） | 唯一的送出路徑。訊息由 verb row 建（`verbmsg.js`，args／bounds／defaults）；建不出或值越界就是本地拒絕，形狀同主機的 refusal |
| 進行中 | `web/control/proto/inflight.js`（表在 `web/control/proto/confirm.js`） | 每個命令 `asking → shown｜refused｜timeout`；同一命令同值不重送 |
| 閘門 | `web/control/gate/gate.js`（控件綁定 `web/control/gate/bind.js`） | `why(key)`：link、lease、power、paused、readiness、verb 列是否存在；鎖定理由只從這裡來 |
| 通知 | `notice/`（`index.js` 列五形式；`role.js` 是唯一寫回饋 live region（role `status`／`alert`、aria-live）的地方；其餘靜態 role（`dialog`、`group`、`img`）由各模組設定，不是回饋（守門：`control_notice_ast.test.mjs` 第 1 點）） | 所有回饋的政策（見〈通知〉） |
| 視窗 | `web/control/window/registry.js`（宣告）、`web/control/window/defineWindow.js`（契約、`route`）、`web/control/window/card.js`（卡片骨架） | 視窗只宣告一次；拒絕路由、bus、版面都由 registry 衍生 |
| 頁面狀態 | `web/control/state/pageState.js`（store）、`web/control/state/modeController.js`、`web/control/state/targetController.js` | 跨窗口共享的值只在 store；模式與目標的副作用各有一個 owner |
| 時間 | `policy.js` | 時間常數一張表；計時器呼叫只在 `policy.js`（`after`／`every`） |
| 樣式 | `style.js`（`setVar`，唯一的 inline 寫入）、`web/look/geometry.css` | 動態值走 custom property；狀態走 class 或 hidden |
| 組裝 | `main.js`（9 行）→ `start.js` → `page.js` `build()` | `build()` 接線各窗口；只留 late-bound 的 handle（`ALLOW_BUILD`，見〈守衛〉） |

控件本身由 hwc 的 ui kit 建（見上〈系統結構〉）；`web/control/ui.js` 轉出並加 `tag`：經它綁定的控件帶 `data-verb`、`data-widget`，調色盤靠它找控件。

### 機器狀態：主機、CLI、頁面

狀態只有一個來源：主機的 `host/safety/boardstate.py`（`STATES`、`classify`），每幀送在 `frame.board`。CLI 與頁面都不自己判斷，只是說法不同：

- **CLI（給代理）**：`status` 的 `state` 就是主機的狀態名；機器不能用時另有 `means`（意思）與 `state_why`（連線或馬達沒回應的原因）；`next` 是現在可下的命令（`host/safety/powerrules.py` `next_steps`）。
- **頁面（給人）**：`web/control/gate/boardstate.js` 每個狀態一列：Machine 視窗的一個字、一行警示、一個按鈕。「馬達的字」＝這個狀態不說馬達在做什麼，字照馬達的實際狀態（off、stopped, motors on…），警示另列一行。
- **機器開著時**，主機的狀態維持 `on`／`running`；拒絕動作的理由在 `host.power.held`（CLI 的 `held`），代號就是下表的狀態名，頁面用同一列的警示與按鈕，字是 holding。模式在跑時的字更細（moving、going home、balancing…，`web/control/status.js`）。

<!-- board-states -->
| 主機＝CLI 的 `state` | 意思 | CLI 的 `next` | 頁面的字 | 頁面警示 | 頁面的出路 |
|---|---|---|---|---|---|
| `host_dead` | 主機的控制迴圈停了 | （重啟主機） | controller stopped | — | — |
| `no_board` | 控制板沒插 | （插上，自動接回） | not plugged in | — | — |
| `port_held` | 別的程式佔著控制板 | （自動重試） | in use elsewhere | — | — |
| `refused` | 韌體或校正檔不符，主機不肯驅動 | （看 `state_why`） | setup problem | — | — |
| `restarting` | 主機正在重開機器 | （等待） | restarting | — | — |
| `no_answer` | 控制板沒有回應 | （重置控制板） | not responding | — | — |
| `link_down` | 連線中斷，自動重連 | （自動重連） | disconnected | — | — |
| `no_motor_power` | 六腿都讀不到 | `power motor on` | 馬達的字 | Motors not responding | — |
| `legs_unread` | 有幾腿讀不到 | （查接線） | 馬達的字 | Leg N not responding | — |
| `booting` | 馬達啟動中 | （等待） | starting | — | — |
| `fault` | 韌體安全停止 | `power clear`／`enable`／`release` | safety stop | Safety stop | — |
| `enabling` | 正在上電，接著頂板來回動約 3 mm，檢查每條腿的馬達都跟得上 | （等待） | turning on | — | — |
| `clearing` | 正在清除跳脫 | （等待） | clearing | — | — |
| `pose_unknown` | 角度湊不出姿態 | `cal vision-apply` | 馬達的字 | Position unknown | Calibrate（模擬機：Restart） |
| `position_lost` | 有腿重置後失去位置 | `power release`、`power reboot N` | 馬達的字 | Leg N position lost | Calibrate（模擬機：Restart） |
| `turn_doubt` | 某腿可能差一整圈 | `cal vision-apply`（模擬機：`sim reset`） | 馬達的字 | Position not confirmed | Calibrate（模擬機：Restart） |
| `rotation_alarm` | 底座被轉動，或有腿滑齒 | `cal recalibrate`／`cal dismiss` | 馬達的字 | Machine turned, or a leg slipped | × |
| `cal_pending` | 校正寫入結果不明 | （重啟主機） | 馬達的字 | Controller needs a restart | — |
| `off` | 馬達關、檢查都過 | `power enable` | off | — | — |
| `tripped` | 執行期守衛煞住並保持 | `power enable` | safety stop | Safety stop | — |
| `stopped` | 按停，煞住並保持 | `power enable` | stopped | — | — |
| `on` | 上電、原地保持 | （選模式） | on | — | — |
| `running` | 上電、有模式在驅動 | — | running | — | — |
<!-- /board-states -->

守門：`tests/test_boardstate.py`（主機狀態、CLI 逐一說出）產生 `tests/board_states.json`，`tests/control_boardstate.test.mjs` 以它核對頁面的表與本表。

### 一次按下的資料流

```
控件 ─▶ cmd.run(send, type, action, values, how)
          ├ build：verbmsg(rowOf(type, action))
          │   失敗 → refusalOf → 拒絕路由（見下）
          ├ inflight.begin(key, values, ask)   ask：遞增序號，主機拒絕時原樣帶回
          └ send({...msg, ask}) ─/ws─▶ host
              （link 斷線 → send 回 false → inflight.drop＋本地拒絕「not connected…」）

host 回應
  frame    → inflight.frame：confirm 表的 shown(frame, values)；只認送出之後才到的幀（link.js 戳記）
  reply    → inflight.reply（confirm 為 reply 的命令）
  refused  → refusals.refused → inflight.refuse（只結束它點名的那個 ask）→ 拒絕路由
  無回應   → policy.inflight 的等待到期（ask 2 s；reboot 27 s；Run／Go 的規劃 120 s）→ timeout

狀態變了 → gate.on 重綁控件；卡片的 note、進度列、理由行、notice 依〈通知〉顯示
```

### 拒絕路由

- **擁有者**：`route(re, action, widget)`（`web/control/window/defineWindow.js`）先比 widget 前綴（`power.reboot` 屬 `power.`），再比 `type.action`，再比 `type`；宣告在 `web/control/window/registry.js` 的 `owns`。
- **顯示**（`refusals.js`）：擁有者的 `refused(text)` 把字句放在它的卡片 note（tone bad，即 role=alert）；擁有者不在桌面上、或無擁有者，字句同時進 Now 面板的 alarm（assertive）。擁有者也會記下，它之後出現時仍在。
- **模式被拒**：只在 Now 說一次（`consoleRefusal`）；頂列只保留模式鎖的狀態（polite）。
- **串流被拒**：下一幀再判（頁面已離開 Stream，或剛有模式被拒，就不說）；沒有幀（暫停中）則 `policy.refusals.late`（300 ms）後判。

### Stop 與 E-stop

- **主機入口（E-stop 的呼叫路徑，頁面 → 主機）**：停止列送 `{type: power, action: stop}`，動詞列是 `host/contract/verbtable.py` 的 `_power("stop", …, stop=True)`（`stopScript` 另列，停腳本）。路徑：`host.server` 的 ws → `RealLive.command`（`host/served/reallive.py`；準入在 `host/served/stopadmission.py`，Stop 走兩條路：經 `StopAdmission.submit_stop` 入列 `StopQueue.submit` 立即執行；同一則也放進 inbox，只為丟掉排在它前面的驅動命令，命令執行緒見到 `_stopped_here` 的記號就跳過，不執行第二次）→ `real-stop` 執行緒（`host/served/realstops.py` `StopQueue._loop`）→ `StopAdmission.run_stop` → `RealLive.run_command` → `host/served/realcmd.py` 的 `REAL_HANDLERS["power"]` → **`host/session/powerverb.py` `power`** → `_platform_stop` → `Session.drive_power("stop")`（`host/served/realsession.py`）→ `RtMachine.power`（`host/rtclient/machine.py`）→ IPC（`rtcore/crates/sp2-daemon/src/ipc.rs`）→ daemon。安全性質：`_platform_stop` 先通知機器、才取任何鎖（`drive_power` 對 stop 不做 powerrules 檢查，Stop 不被拒）；之後的 hold（`hold_locked`）在 runner 鎖下、最多等 `STOP_WAIT_S`，拿不到鎖就交給 `platform-stop-hold` 執行緒，且 Stop 的 token 保留到 hold 套用完畢才歸還。曲柄平台的 Stop 走同一檔的 `_stop_state`（`crank-stop-state` 執行緒）。
- **永不鎖**：停止列（主機 verb row 的 `stop: true`）不因 link、lease、狀態、暫停而鎖（`web/control/gate/gate.js` 的 `STOP_ROW`；`tests/control_gate_table.test.mjs` 釘住每一列）。只有 link 已知斷線時在本地拒絕，否則照送。
- **連按**：同一個 Stop 在 `policy.inflight.stopRepeat`（250 ms）內重按，視為同一次按壓，不重送。
- **未回應的 cue**：超過 ask 等待仍沒有答覆，電源窗的 cue 區出現一條 sticky、assertive 的字句（`stopcue.js`；字句「sent — no answer from the host」）。主機拒絕或沒送出，也留下原因。
- **清除**：只有「已顯示」的答覆清除 cue：幀顯示機器已停（`STOPPED_STATES`：off、stopped、fault），或遲到的已顯示幀（`inflight.frame`）。re-press 不清，模式切換不碰 cue（cue 不屬於任何卡）。

### 不存在的列

主機沒有某條 verb 列（此 rig 或 kind 沒有該動作）→ 控件 `hidden`（`data-absent`）且不鎖，理由是 `WHY.absent`「Not available on this rig」；理由行略過它（`bindLock`、`reasonSlot`）。停止列即使沒有列，仍以 `STOP_ROW` 送出。

### 詞彙

- **Drag**：工具（指標的一種，拖曳頂板的姿態把手；`pointer.js`，✥）。**Disturb**：工具（對頂板、球、桌面施力；✋）。`M`／`D` 切換，按住暫借。
- **Move**：模式（主機的 `move`：Go 送目標，認證整條直線後規劃移動），不是工具。**Stream**、**Script**、**Balance** 也是模式。
- **Drag／Rotate／Hit**：Disturb 工具的三個動作（`web/control/disturb/gmodel.js` `ACTIONS`）：拖（對頂板或球施一個持續的力，沿手的方向）、轉（對頂板繞中心施力矩）、打（衝量，按越久越重）。投球另有 Push 動作（只在 sim）。
- 拖與轉在手放開（或 1 s 沒有串流）時結束，沒有常駐的負載，所以沒有「End loads」。
- 工具與模式不混用：Drag、Disturb 指工具；Move、Stream、Script、Balance 指模式與它的指令。

### 通知（五形式，`web/control/notice/`）

| 形式 | 檔 | 用途 | 播報 |
|---|---|---|---|
| 1 note | `note.js` | 卡片一行：最近一次命令的字句；tone bad＝拒絕 | bad 為 role=alert，其餘不播報 |
| 2 progress | `progress.js` | 主機工作的進度（Run 的規劃） | 預設不播報；只有里程碑才 live |
| 3 state | `state.js` | 忙碌標籤、狀態字 | busy 的開始與結束各播報一次（`busyAnnounce`） |
| 4 notice | `notice.js` | 暫時訊息（時長在 `policy.notice`）；Machine 視窗的警示、桌面 toast 屬此 | polite 或 assertive；`ms: 0` 持有到下一次 show |
| 5 reason | `reason.js` | 每個視窗一行，說明為何某控件在等 | 不播報（鎖定理由同時只在 disabled 與 title） |

- **理由行一行一窗**：卡片依在視窗上的順序取 lane（rank 小者在上）；只有「在畫面上」且持有理由的 lane 會說話，取最上面的那條。
- **Target 視窗（Pose control）的 lane**：0 Stream 姿態、1 Move 的 Go、2 Script、3 Auto（Balance）、4 模式鈕的 readiness 鎖（`page.js`、`posecontrol.js`）。卡片自己的拒絕與結果是 note（form 1），不是理由行。

### 窗口與版面

- **桌面**：卡片與面板都是可移動的視窗，右上握把拖曳，Shift 吸附。版面由 `web/control/window/registry.js` 的 `layout`（欄、尺寸、最小尺寸、收縮順序）排出（`web/control/win/desk.js`、`web/control/win/geometry.js`、`plan.js` 只排欄位），使用者動過就記住（localStorage）；Reset layout 回計畫。≤ 640 px 或高 ≤ 520 px 為手機（`web/control/win/phone.js`），以分組的 sheet 呈現。
- **元件三類**（`hwc/web/look/kinds.css` 在 hw-console 的 hwc 套件內）：控制（淺色卡：Power、Pose control（含 Script）、Disturb、Pitcher、Legs）、觀測（深色儀表：Now、Pose · Cranks、Drives、Tracking、Ball、Camera）、系統（頂列、Show、視角方塊、零件卡）。

### 其餘行為（主機事實，細節在各檔）

- **啟動條**（`loader.js`、`startup.js`）：只依真實訊號前進（頁面程式 → 資產下載 → 解析 GLB → 建場景 → 主機 session 的 `warming` 進度 → 第一幀）。
- **機台**：實體 = 機器回報的位置（模擬時 `base.pose` 與 `q` 真值；實機是編碼器 FK 與 `host.joints`），半透明 ghost = 目標（`ghost.js`）。同剛體零件合併成一個 mesh。
- **時間圖表**（`web/control/chart/timechart.js`）：Pose、Cranks、Drives、Tracking、Ball 共用同一份歷史、同一時鐘與時間窗（WINDOW 滑桿，1–60 s，`policy.chart`）。
- **倍速**（頂部 SIM）：模擬時間 ÷ 真實時間，log2 滑桿到 `hello.sim.kMax`；超過這台電腦的 `rtMax` 只標示、不擋（`web/control/console/rate.js`；`host/emu/emutime.py`、`host/emu/emuworld.py`）。
- **Now／Pose · Cranks**：Now 是一個字加一圈，顏色依狀態類別（`web/control/gate/powerstate.js` 的 `stateOf`；`page.js` 與 `web/control/proto/confirm.js` 引用）。Pose 是相對 home 的六軸；Cranks 是六腿曲柄角（`host.q` 實際、`host.qTarget` 指令），極限來自 `hello.crank`，JS 不寫死。
- **電源**（`power.js`，Power 視窗，每個模式都在）：冷開機（躺在擋塊上）→ Enable（就地致能）→ 主機以量到的姿態 Hold → 再選模式；Release（靜止時才收）、Stop（E-stop：F7 煞住保持）、Clear。按鈕依韌體狀態啟用（`host/safety/powerrules.py`），每腿一個狀態標，故障訊息照 `host.power.fault`。
- **模式**（頂部列；Auto = Balance ┆ Manual = Script、Move、Stream）。只有一個 home（`hello.home`）。**換模式本身不動機器**：Balance、Script 先由主機認證並規劃回 home；Stream、Move 不送目標，滑桿採用主機的 `host.target`（`sync.js`）。
  - **Script**：選主機的腳本，Run 後主機 min-jerk 回 home 再照軌跡串流；Stop 停在原處。
  - **Stream**：滑桿即時送 `stream` 列（pose）；主機在運動空間裡從上一個認證點走向它，被牆擋時沿牆滑（`space/project.py` `slide`）；每段是認證點；走不動就停在可達處，frame `host.limit` 說原因，狀態顯示 at the limit。`host/rules/setpoint.py` 臨界阻尼濾波（彈簧拉向的是目標晚 D 回放的折線，不是最新目標本身：`host/rules/playout.py`，#390），`StreamBudget` 約束關節空間加速度與速度；800 Hz 曲柄角送給機器。
  - **拖曳頂板**（`drag.js`、`dragmath.js`，Drag 工具；Stream 與 Move 模式）：水平面上滑，Shift 升降，Alt 繞中心轉 yaw；指標下的姿態成為目標。Stream 裡即時串流（每個目標帶 follow 旋鈕的 `omega`，`follow.js`；執行中的濾波器在 frame 的 `host.stream`：target（最新收到的目標，不是回放中的點）、moving、omega），放開後等主機走完（`host.walking` false）再接手主機停的那一點。Move 裡放開是 `set`（設目標、問牆）。
  - **Move**：滑桿只移 ghost；Go 直接送 `move` 列（target、speed）。主機以 FAST 牆認證整條直線（離開運動空間就 refused 並說走得到哪裡），`host/rules/plan.py` 規劃直線 min-jerk 移動（唯一參數「速度」= T_min／T；T_min 由轉速 `hw/servo.py` `RPM_MAX` 2500 與轉矩求得）。
  - **Balance**：主機自己平衡（相機 → 濾波 → 平衡器，`host/session/modes.py`），沒有操作平台的輸入。頁面依投球判斷 falling → bouncing → catching → settling → caught／lost（`web/control/catch/track.js`，與 `evals/scenarios.py` 同門檻；主機不判定接球）。
- **球**（`web/control/catch/pitcher.js`、`web/control/catch/throwspec.js`，Pitcher 視窗，每個模式都在）：模擬世界的「手」（`host/world/pitch.py`）：預設投法、墊子、高度與距離、發射、自轉；每次改動向主機要預覽（弧線、落點、撞擊速度、標籤「verified for Balance／beyond」）。主機不擋物理上可行的投法；只有非物理的輸入會被拒。Place、Flick、Push、Remove 只在 sim 可用。球不是控制模式，任何模式都照物理滾。
- **擾動**（`disturb/`，Disturb 視窗，每個模式都在；`host/world/disturb.py`、`kinds.py`）：只有三個動作——拖（頂板／球）、轉（頂板）、打（頂板／球），`web/control/disturb/guia.js` 的 Action 三選一加 More（力道百分比）；3D 內畫力箭頭、扭轉弧與蓄力環，每個事件的回應（峰值、settle、轉矩、球、是否離開動作空間）列在卡片下方。線上格式 `{type: sim, action: disturb, kind: drag|rotate|hit, target?, size?, point?, dir?}` 與 `{action: stream, vec, end?}`；擾動只在 sim（實機上它們是人手做的）。
- **視角**：OrbitControls；右下角視角方塊（由 `hwc/web/operator/viewcube.js` 實作，控制與回放共用）點面、邊、角轉到 26 個視角之一；Tab 後方向鍵可走；Home 回起始視角。
- **點零件**（`pick.js`）：拖曳不算點擊；卡片列出 catalog 名稱、id、體積；Isolate 經 Show 只留該零件。
- **主題**：頂部列 Dark 切換，跟隨系統為預設。全頁英文，字體 JetBrains Mono，CDN 釘版本。


## 控制頁守衛（AST）

守衛都在 `tests/`，用 acorn 讀 `web/control/**/*.js` 的語法樹，不是 grep。每條規則的「禁止」與「不查」寫在各檔檔頭；這裡只列索引。例外（allow-list）每筆都要有理由；它們的位置與規則如下表。

| 守衛（檔） | 禁止 | allow-list：位置與規則 | OUT_OF_SCOPE（刻意不抓） | 新增一項 |
|---|---|---|---|---|
| `control_cmd_ast.test.mjs` | 頁面模組手寫主機訊息（物件的 `type` 鍵、`.type` 賦值、pair、JSON 字串，含動態鍵） | `TYPE_ALLOW`（同檔，只有 `verbmsg.js` 一項）；`DYNAMIC_ALLOW`（同檔，依檔＋精確原始碼，理由 ≥ 40 字；過期項失敗） | 檔頭「Out of scope BY DESIGN」：data: URL 的 import、字串拼接的成員名、`Object.fromEntries(keys.map…)`、變數裡的計時器字串 | 在 `DYNAMIC_ALLOW` 該檔下加一筆 `'原始碼': '理由'`；訊息仍走 `cmd.run` |
| `control_inline_style_ast.test.mjs` | 寫 element 的 `style`（賦值、`setProperty`／`removeProperty`、`setAttribute('style')`、別名、builder 的 `style` 屬性、`attributeStyleMap`、`delete`） | `ALLOW`（同檔 line 23，2 項，皆在 `style.js`）；不查過期項 | `OUT_OF_SCOPE`（同檔 line 165，4 項）：經參數傳遞的 style 物件 | 原則上不加；動態值改 `setVar` 的 custom property，狀態改 class／hidden |
| `control_kit_ast.test.mjs`（掃描 `control_kit_scan.mjs`） | 手寫 hwc ui kit 已取代的控件形式（標題寫入、屬性鍵、on-class、可點擊 div、role、繞過鎖） | `control_kit_allow.mjs` 的 `ALLOW`（24 項，依檔＋kind＋精確文字；行改了是新命中，行不見了是過期項，皆失敗） | 檔頭「Known limits」：動態 tag、spread 屬性、解構寫入、變數裡的 role／style | 在該檔陣列加 `{ kind, text, why }`，`why` 寫成這個節點是什麼（非 kit 控件的理由） |
| `control_lets_ast.test.mjs` | 模組頂層的 `let`（`ALLOW_MODULE` 為空 Map，0 項） | `ALLOW_BUILD`（同檔 line 17，12 個名稱，各附理由，只給 `page.js` 的 `build()`）；不查過期項 | 無 | 不加模組層 `let`；共享狀態進 store（`web/control/state/pageState.js`）或具名 controller 物件 |
| `control_timing_ast.test.mjs` | 字面延遲（`setTimeout(fn, 500)`）；計時常數不在 `policy.js`；`window.setTimeout` 當值用 | `ALLOW`（同檔 line 31，5 項，依檔＋名稱＋理由，理由寫明「不是時間」，如 `GAP` 是寬度比例）；不查過期項 | 檔頭「Limits」：經三層 helper 傳遞的延遲不追蹤 | 時間一律加進 `policy.js` 並附理由；非時間的大寫常數才進 `ALLOW` |
| `control_notice_ast.test.mjs`（walker `control_notice_walk.mjs`） | `notice/` 以外的 role／aria-live、kit 的 note／progressRow、文字寫入、計時器與延遲回呼寫訊息 | `ALLOW_TIMERS`（18 項，分在 14 個檔，依檔＋函式＋用途，同檔 `const ALLOW_TIMERS`）；`ALLOW_TEXT`（51 項，分在 26 個檔，依函式＋目標表達式，同檔 `const ALLOW_TEXT`，換目標即失敗）；`ALLOW_DEFERRED`（1 項，同檔 `const ALLOW_DEFERRED`）；過期或未登記都失敗 | `OUT_OF_SCOPE`（`control_notice_walk.mjs` line 240，6 項）：刻意的規避（`Reflect.set`、`classList`、`dataset` 等） | 訊息改走 `notice/` 五形式；確有非訊息的文字寫入，在 `ALLOW_TEXT` 登記函式與目標並寫用途 |
| `knip`（`tools/lint.sh` 的 `knip` 步驟；`knip.json` 的 entries；knip 6.45.1 pinned） | 無任何 import 的 export（`web/`、`tests/`、`tools/`），含 re-export 鏈（#139）；已查：depcruise 無 unused-export 規則，knip 為社群維護的標準工具 | 無 allow 清單；豁免須在 `knip.json` 寫明 | `web/` 內僅被 HTML 載入的入口，列入 entries | 刪 export 或補 importer；行內不留死碼 |

- 這些守衛只看字面與已知形式；它們擋的是**意外**的手寫，不是蓄意繞過（每張表的 OUT_OF_SCOPE 都明寫）。
- `control_window_api.mjs` 是 build() 的測試裝置（實際執行 `page.js` 的 build，讓測試讀到各窗口），不是守衛；`control_golden_*.mjs` 是控件送出訊息的 golden：改了訊息要更新 golden，不是加 allow。


## 實機與模擬機（`--machine`）

主機只認 `host/machine/machine.py` 的 `MachineView`（`send(q, t)`、`status()`、`power(action)`，加上 `qok`、`lost`、`hold_enable`、`has_firmware`、`health()`）。換的是這條線，不是主機。

| `--machine` | 實作 | 用途 |
|---|---|---|
| `emu`（預設） | `RtMachine` 經 `sp2-daemon` 接 `host/emu/emulator.py` 的 pty；另一端是實機同一份 C 韌體（`firmware/g474/core`）加 plant 與六顆驅動器模型（`host/emu/`），說 G474 USB 協定；可注入故障 | playground（felix SIM hub）、沒有硬體時把實機路徑從頭測到尾 |
| `real:<device>` | `RtMachine`（`host/rtclient/machine.py`）經 `sp2-daemon` 寫到真的串列／CDC（`rtcore/crates/sp2-daemon/src/serial_port.rs`，flock＋TIOCEXCL），讀 G474 的 STATUS | 實機 |

- **行程內的同一台機器**：研究與批次（`host/session/simulate.py`、`host/session/simtrial.py`、`tests/simworld.py`）不開 hub，用 `host/session/siminproc.py` `assemble` 在行程內組 `CMachine`（同一份 C 韌體＋六顆驅動器與 CAN 匯流排＋plant，經 `host/link/usb.py` 的模擬 USB：延遲、遲到、掉幀、tick 抖動），用自己的時間。不經判定的：`ident/sim.py` 與 `host/session/delivery.py` 的原始階躍／掃掠（量測本身即實驗，理由寫在各檔），`host/shadow/` 只重放真機已准入的位元組。Balance 的準入（`modegate`）需要真機的狀態與階梯證據，行程內沒有，不在此判定。

  運動請求的判定與 served 共用同一套規則（`host/safety/admission.py`）：腳本的拒絕條件與 k 減速相同（上限是主機的曲柄速度與加速度），`simulate` 依 k 把同一條路徑放慢。但結果不等於 served：`host/session/scenarios.py` 的 `SCENARIOS`（heave、tilt、sway、fast、hold、push…）只在行程內跑，served hub 從不執行它們；served 只跑已存的 Routine（`host/routines/generators` 生成，`host/served/realscripts.py` 起跑；served 不放慢，超限就拒絕）。`simtrial` 的底座移動過加速度界。
- **線上格式只有一份**：`host/link/wire.py`（COBS 分幀 + CRC-16、小端；TARGET／POWER／CONFIG 向下，STATUS／REPLY 向上）。行程內 `CMachine` 的下行是 wire 位元組（`CMachine.send` 把 TARGET 編好交給 C 的 app，`host/link/usb.py` 只排時間），上行直接讀核心的狀態。
- **主機端時間**：800 Hz 的 tick 在 daemon 的 `rt-tick` 執行緒上跑（`rtcore/crates/sp2-daemon/src/rt_loop.rs`，Mach time-constraint 見 `os_rt.rs`；頻率 `host/base/rate.py` `HOST_HZ`），`host/served/rtrun.py` 的 `RtRunner` 把 host 的模式轉給 daemon（`_forward_mode`）。tick 標籤即 TARGET 的時間（G474 依標籤播放，見 [`hardware/g474-delivery.md`](hardware/g474-delivery.md)）。`host/base/clock.py` 的 `Clock` 可縮放：emu 用 `scale` < 1 讓忙碌的電腦跟得上，實機恆為 1。
  - **時間上限（emu）**：模擬器把自己世界的連線時間發布到共用時鐘檔（`Clock.publish`）；主機的連線時間不超過 `世界 + AHEAD`，模擬器靜默超過 `EMU_HANG`（8 s 牆鐘）後上限解除，連線判定失聯（daemon 的 `serial-io` 執行緒，`rtcore/crates/sp2-daemon/src/serial_io.rs`）。解除後的連線時間就是線段本身，主機與 daemon 從同一份檔算出同一個值；只存在單一行程裡的時間（主機上次讀到的扣住值）不進線段，否則其他讀者會領先主機，daemon 的 tick 會停到主機追上為止（#1841）。模擬器本身依未上限的線段走（`Clock.linear`），所以被扣住的世界仍朝線段追，不追自己的進度。
  - **推導**：`AHEAD` = 0.002 link s：主機從被扣住的世界拿到的每個讀值與影格比標示的時間舊這麼多，指令也晚這麼多到 plant；實機沒有這種領先（物理不等 CPU），所以只留模擬器自己步長的量級。實測（2026-12-13，#897，z 6 mm 掃到 2.6 Hz，模擬器每 150 ms 停 30 ms）：20 ms 時追蹤誤差隨主機負載變大（rms 0.41–0.42 對 0.34 mm、峰值 1.7–1.8 對 0.9）、4800 個 tick 有 75–82 個晚；2 ms 時誤差與無負載相同、晚 13–20 個；無負載時兩者都是 0–5。`EMU_HANG` = 8 s：最大 pass 間隔 2.49 s（過載的 felix 上的一次）、8 個空轉時 110 ms、無負載 15.6 ms；8 s 約為最差間隔的 3.2 倍，向上取整。**量測當時的負載平均值沒有記錄**：要在註明負載下重新推導（`host/emu/timing.py` 的 `PassTiming.report()` 可量），不得只憑一次量測定值。
  - **跟不上時降速**（`host/served/emurate.py` `RateGovernor`，#653）：多數時刻被上限扣住時，扣住的時鐘只在模擬器的步伐上前進（tick 晚一個週期、影格時戳早 `AHEAD`），所以把 scale 降到模擬器回報能力（`Clock.capacity`）的 0.9 倍；能力回升再加回 `Clock.k`。`sim.timescale` 設定與回報的仍是 `k`，世界實際速度本來就由模擬器決定。實測（2026-12-13，16 核 Linux、相機開、balance 20 s、scale 1.0）：被扣住的 tick 100 % → 0.8 %，overrun 4.85 % → 0.11 %，牆鐘 76 → 88 s。閒置 `IDLE_S` 後降到 `IDLE_K` 也由它負責。
  - **與實機的差異**：模擬器停住（餓死、SIGSTOP）時，整個模擬系統的時間停在世界 + `AHEAD`，主機的時鐘不跑；實機的 G474 不會凍結，它的 250 ms 安全計時照自己的時鐘走，所以模擬器的停頓不能代表實機的時間行為。
- **連線監督與安全停機**（daemon 的 `rtcore/crates/sp2-daemon/src/serial_io.rs`（連線、監督、重連）、`serial_handshake.rs`（握手）、`stop_owed.rs`（欠的停止）；host 端 `host/rtclient/machine.py` 的 `RtMachine` 只讀 daemon 的事件；對照 [`hardware/controller-g474.md`](hardware/controller-g474.md) §5–6）：
  - **握手**：先等第一個 STATUS 才決定送什麼，絕不對狀態未知的機器送東西。韌體 hash 不符校正檔 `meta.fw` → 拒絕。`cfg` 不符且機器 off／booting → 送 CONFIG；已通電（on／enabling／stopped／fault）→ `LinkError` 拒絕連線（通電時改腿↔位址、方向、圈數，下一個 TARGET 會讓曲柄跳 22.5°；G474 端對非 off／booting 的 CONFIG 也回 ok=0）。連上時若機器是 on／enabling，送 `stop`，絕不接手續跑。
  - **斷線判定**：`LINK_TIMEOUT` 50 ms（STATUS 固定 800 Hz，任何狀態）沒有 STATUS、讀寫錯誤（`WRITE_TIMEOUT` 5 ms）、串流無法解析、讀取執行緒例外、`trouble`（deaf、foreign firmware）= 斷線。判定在把管子讀乾淨之後、用新的 `now`。
  - **deaf**：STATUS 帶 `tgt`（G474 已套用的 TARGET 數）與 `ack`（最後處理的 POWER/CONFIG seq）。寫了 TARGET 而 `tgt` 停住 → deaf，視同斷線。
  - **斷線處置**：(1) 管子還能寫就送 `stop`（F7 煞停保持；**絕不 `release`**，會讓平台掉下去）；(2) `state=fault, fault="link lost: …"`，`Host` 不再驅動、改跟編碼器；(3) 斷線、STATUS 過期或 `cfg` 不符期間不寫任何 TARGET；(4) 關管子，退避（0.25 → 2 s）重連；(5) **絕不自己 enable**。
  - **qok**：STATUS 的 `qok`（bit i = 第 i 腿的 q 有效）不全為 1 時，無效腿的 q 是 NaN，不寫任何 TARGET；`power enable` 被拒，點名哪幾腿；`power reboot <leg>`（只在 off／fault，而且那顆驅動器要有回應：沒回應的重啟了也沒用，主機直接拒絕）重啟那顆驅動器。
  - **記錄**：`EventLog`（環 + JSONL）；有 `--log` 時另寫原始位元組分段檔 `<log>.raw.<n>.gz`（寫入中為 `.part`）（寫入端 `rtcore/crates/sp2-daemon/src/rawlog.rs`；`host/base/eventlog.py` `read_raw` 讀回）。
- **校正閘**（`host/cal/calib.py`、`host/session/machsel.py`、`host/cal/calstore.py`）：`real:` 沒有合法的 `calibration.json`（路徑規則見 `workflow.md`〈球平衡與錄製〉）就拒絕啟動；幾何戳記與 rig.json 不符也拒絕（`host/link/calgeom.py`）。檔案欄位：`legmap`（每腿 CAN 位址）、`sign`（±1）、`turns`（整圈數）、`zero`（編碼器零位誤差，曲柄 rad）；前三者在連線時以 CONFIG 送 G474（它回報持有的 CRC，不符不驅動），`zero` 進 `Host.cal`。`emu` 不需檔案（identity）。寫入一律經 `host/cal/calstore.py`（flock、新 rev、gzip 快照）。
- **emulator**（`host/emu/emulator.py`）：子行程，pty 上說 wire；`host/emu/world.py` 的 `World` 是 C 核心 + plant 轉接（`MujocoPlant`／`CrudePlant`）+ 驅動器故障轉接 + CAN 匯流排（`hw/can.py`）。故障注入：SIGUSR1 靜音上行、SIGUSR2 聾掉下行；stdin 指令 `fault <leg> mute|frozen_f5|trip|lose_enable`、`fault <leg> one_phase <n>`（之後 n 次致能只有一相出力，`hw/drive.py` `phase_off`）、`reboot <cause>`。不建模 USB 匯流排的延遲或掉幀。**與實機的差異**：模擬器停住時，它的時間與主機共用的時鐘一起停在上限（見上節「主機端時間」）；實機的 G474 不會凍結。
  - 已知韌體缺口（未修，`fw_reads.c` follow_check；改韌體會換 binary，列 controller-g474 §10）：靜止的驅動器遇到一步跳 > 2° 的目標，可能被判「does not follow F5」。主機的 Follow 從現在位置連續起步時不發生。
- **入口**：`uv run python -m host.server [port] [addr] --machine emu|real:<dev> [--scale S] [--log PATH]`。一個行程擁有機器，所有人都能看，lease 決定誰能下指令。`RealLive` 不 park（G474 對靜默 250 ms 會 fault，`RealGate` 恆開）。Stop 永遠可送且不排隊；Release 與其他驅動指令只收 lease 持有者的。看門狗（20 Hz）：沒有 lease 的非 Hold 頁 → 換成 `Hold(setpoint)`，絕不 Release。每條執行緒有兜底：任一條死亡、連續 12 個 frame 失敗 → 對頁面發 fatal error、立刻 `close(stop=True)`，不自動重建。
- **腳本與起跑**（`host/served/realscripts.py`、`host/routines/compiled.py`）：Routine 是**已編譯的可執行檔**（像 G-code：切片時決定，機器照跑）。`{type: script, name: "routine", routine, record?}` 起跑時**不走表**，只做幾個毫秒的檢查（戳記條件不同時例外，見下）：機器 `on`、位姿已知（不在 ladder 上：ladder 只管 Balance 試驗，bringup §3）、零點通過、沒有別的腳本在跑；Routine 的戳記與本機條件相同（`compiled.stands`）就用戳記的判定，不同（部署換了 judge 原始碼、重擬合驅動…）就由 certify worker 把存下的表重走一遍、用這次的判定（`_judged` → `script_check`，每個 hub 行程每張表一次；存檔不改、id 不變、不必重新編譯，#1812）；判定是通過且 k=1（`routinerun.refuse`，不放慢）。然後主機自己回 home：不在 home 時由 certify worker 規劃認證過的路（`_way_home` → `plan_home`，與 Balance 試驗同一條；規劃中 frame 說 `certifying`），接著播表，兩段是同一個 `ScriptRun`、同一份錄製（`script_t0` 是表的起點，`host.script.elapsed` 在回 home 時為負），途中按 Stop 就整個結束；回 home 排在上述檢查之後，所以不能跑的 Routine 不會讓平台動。跑完時 `ScriptRun.outcome` 判主機的指令有沒有跟著要求走（每個 tick 的 setpoint 要在最近 0.1 s 要求過的某個位姿的誤差球 E 內），沒有就不記 `done`，`ended` 寫「off its path by X mm, first Y s in」（#1811）。安裝時 tick 的鎖內再驗一次機器狀態與 lease（`drive`），否則拒絕。**平常走表的是編譯**（`host/served/realroutines.py` → certify 規劃執行緒（`host/safety/planner.py`）的 `routine_compile`）：它算出戳記，編譯就是新的 Routine（id 涵蓋戳記），從不覆蓋舊的。戳記的條件（每項各有一個字）：動作空間簽章（走表問的空間）、rig 與驅動擬合的雜湊（速度規則讀驅動上限）、tick 率（取樣點）、home（偏移加在它上面）、加速度上限、judge 原始碼雜湊（一改，舊戳記不再算數，下次 Run 重判）。`tests/test_routine_emu.py` 釘住：每個 tick 的 setpoint 與編譯走的表逐位相同，曲柄角＝同一個 IK 減去驅動的 trim（`sent = q − trim`，一次減法，差 ≤ 1e-12 rad）。腳本的 `record: <name>` 同時錄到 `<state>/runs/<name>.json`（hwc.run/1）。
- **Session 錄製與錄製目錄**（`host/served/realsessionrec.py`、`host/served/runbundle.py`、`host/served/realruns.py`）：`{type: rec, action: start|end|auto, name?, label?, on?}` 從 start 到 end 掛住 host（任何模式、也可什麼都不做）：每個 tick、相機幀、事件日誌的每一行（`EventLog.observer` 的 tee：mode、move、power、stop…），以及 Stream 每個抵達主機的目標（`stream_in`：link 時間、頁面的 `ask` 序號、目標、它設的 `omega`；只進 tape，不進回放文件的 `meta.events`，上限 `ARRIVALS_MAX`，#390），一個 session 只有一個 tap（腳本／trial 的 `record` 與它互斥，`realmodes.refuse_second_tap`）。上限 `MAX_S` = 120 s（tap 的 rows 留在記憶體，上限由實測每 tick 位元組推導，`tests/test_session_rec.py`）；裝置被拔（demote）時以 `ended: "closed"` 盡力寫出。**一個 run 的結束只有一個地方**（trial 的判定與相機、它或腳本自己的 `record`：`host/served/realhold.py`）：hold；被別的模式取代時（move、stream、park、第二個 trial）`make_way`，`ended` 寫是誰取代了它；session 沒了（demote、關機）時 `close`，`ended: "closed"`。**自動錄製**（#1004，`host/served/autorecord.py`）：只寫機器有動的片段（任一曲柄量到的角度變動 ≥ 0.3°；前後各留 2 s；靜止 5 s 就收段，`ended: "still"`；沒動過的不寫檔；`fault`／`stopped` 算有動，留下原因）。開關是人的選擇：Recorder 視窗的 Auto record 或 `rec auto --on|--no-on`，存在 `<state>/autorecord.<real|emu>.json`、重啟後不變（沒選過：實機開、模擬關），frame 的 `host.auto_record` 說現在開或關。開著且驅動器有電保持、沒有其他錄製時，看門狗掛著 tap 等動作（frame 的 `recording` 在動了之後才是 kind `auto`）；一段滿 `MAX_S` 在同一把鎖內接下一段（段間不漏也不重複 tick），驅動器離開保持或關掉開關以 `ended: "off"` 結束。**與 Record 的關係**：同時只有一個錄製；任何明確的錄製（`rec start`、腳本、trial 的 `record`）掛上時自動那段先收尾存檔（`ended: "yielded"`，鎖放開後才存：`handover`），明確的錄製從頭到尾都留，結束後自動的回到等動作；`rec end` 不結束自動的，錄製中切換開關只影響之後。ESP 的 IMU 串流由錄製共用（`host/served/recimu.py` `Share`）：交接時不關，最後一個離開的才關。檔案在 certify worker 寫（tape → 匯出 → manifest），frame 的 `host.recording` 說正在錄什麼。**一個 run 是一包**：`<state>/tapes/<name>.tape.mcap`（原始紀錄：`sp2.tape/1` 的行存成 MCAP，一個宣告的來源一個 topic，`host/tapes/{sources,mcaptape}.py`，zstd 分塊；MCAP 之前的 `.tape.jsonl.gz` 原樣可讀，找檔只走 `runbundle.tape_file`，讀行只走 `host/tapes/lineio.py`）、`<state>/runs/<name>.json`（回放文件）、`<state>/tapes/<name>.manifest.json`（小檔：種類、長度、結束方式、大小、tape sha256，列表不必開 tape；只採用 `doc.bytes` 與文件大小相符的（匯出時文件先寫、manifest 後寫，`runbundle.manifest_fields`）；回放列表的 index 同樣由 manifest 與本次存檔的紀錄組成，不再解析每個文件，#493）；模擬試驗（`evals/record.py`）只寫文件，列表中標 `legacy`。`{type: runs, action: list|delete}`：list 回 `{type: runs, to, runs}`；delete 把整包移到 `<state>/trash/<時間>-<name>/`（rename，失敗就放回，從不 unlink；垃圾桶由使用者清）、回放頁的列表在 worker 重建，再向所有頁廣播新目錄；正在錄或寫檔的 run 拒絕刪。`host.client`：`rec start|end|auto`、`runs list|delete NAME`。
- **Routine 的錄製與目錄**（`host/served/routinerun.py`、`host/served/routinebook.py`、`host/routines/`）：`script{name:"routine", routine}` 跑一個已存的 Routine（沒有 `amp`：另一個幅度是另一個編譯出的 Routine；乾跑倍率是 excite 生成器的 `scale` 參數），**一律錄製**、不被放慢（k>1 即拒絕）、沒有梯級；`script` 只接 Routine（舊的 excite／wave／brown／chirp／pose-hold 腳本與 `host/session/scenarios.py` 已刪，生成器在 `host/routines/generators`，bring-up 的錄製經 `host/calrun/calroutine.py` 存成 Routine 再跑）。run 的 manifest 與 tape header 多 `routine: {name, id}`（非 routine 的 run 為 null；舊 run 可能帶 `amp`；`scale` 為 null）。`routinebook.catalogue()` 是 `{type: "runs", runs, routines}` 的唯一組裝點（list 回覆、delete 與 Routine 存／刪的廣播都經它）；Routine 的狀態（unrun／ran×n）由 run 目錄依 **id**（不是名字）推導，各 hub 的 run 目錄獨立。Recorder 列出沒跑過的 Routine（無 Play）並在 run 上標明它跑的 Routine；規劃在 `/script.html`，執行在 control.html 的 Script 卡。
- **Release**（`host/safety/powerrules.py`）：不設位姿守衛；2.0 有 16:1 減速箱，任何機器到得了的姿態 release 後，平台會被摩擦力撐住或只下沉一點（使用者 12-01；舊的 5° 傾斜守衛與「手扶平台強制 release」是 1.0 的教訓，1.0 沒有減速箱）。會拒絕它的是 lease／bench 持有者、狀態與韌體的靜止規則（`moving`），全文在 `powerrules.py` 檔頭；所以主機先停住正在動平台的模式，再放（`host/session/powerverb.py`）。實機沒有球與相機，Balance 只是繞 home 的調平。

## 主機的存取

`host/server.py` 的每個請求（頁面、`/api/`、`/runs/`、`/ws`）先過 `hwc.serve.access` middleware（允許清單由 `host/server.py` 以環境變數 `SP2_ALLOW` 傳入）：

- Host 必須是這台的名字（`127.0.0.1`、`localhost`、`::1`、綁定位址、或允許清單的主機名）；有 Origin 時必須是本站或允許清單的主機名（擋跨站 WebSocket 劫持）。
- 連線來源 loopback 一律放行（本機預覽、ssh 通道）；綁定位址本身放行（felix 從自己的 Tailscale IP 連）；其他位址只有允許清單列的才放行，其餘 403 並說原因。
- `SP2_ALLOW` 未設 = 只有本機。允許清單可含 IP、CIDR、Tailscale 登入 `MaxChen228@github`、主機名。
- **遠端存取的營運步驟**：服務綁 127.0.0.1，`tailscale serve --bg --https=443 http://127.0.0.1:<port>`，`SP2_ALLOW="<主機>.tail8c391d.ts.net MaxChen228@github"`。tailscaled 轉發時設 `Tailscale-User-Login` 與 `X-Forwarded-For`，從 loopback 進來、帶轉發標頭的請求只依這兩者比對允許清單。埠與 plist 見 [`entrypoints.md`](entrypoints.md)。

**一次一頁開機器**（`hwc.serve.lease`；指令表 `host/session/policy.py`）：會動機器或改變整個 session 的命令只收持有者的；沒人持有、持有者 5 s 沒送命令、或它關掉時，下一個送命令的頁面拿到。Stop、Pause（不含 Resume）、script 的 Stop 每頁都能送，Release 不是；`ranges`、投球 `preview` 只回答自己，不需 lease。

**命令佇列**（`hwc.serve.inbox`）：訊息上限 64 KiB；Stop／Release 插到佇列最前面，之前排著的駕駛命令作廢並告知其頁面；同一頁的 stream 目標與 ranges 只留最新的；超過 256 個等待就丟並告知。輪到一個命令時再查一次控制權：送它的頁面從送出到這時一直持有才執行；頁面已關、或別頁拿走過（後來又拿回也算），就不執行，告知該頁並記入 session log 的 `command_not_run`（`host/session/leasing.py` `run_refusal`）。不啟動任何東西、只結束動作、驅動電源或使用的命令（指令表 `only_ends`：`mode idle`、Release、`power motor off`、`script pause`、關閉 Follow、`park --after`）在頁面離開後照樣執行，因為它要結束的事（例如 Go）不會跟著頁面停；有別頁接手才不執行。Stop 誰接手都執行。`park --after` 只說等多久，不取得控制權（指令表 `unled`）：取得控制權會讓 idle park 自己正在走的 park 停下。

**停機**：`on_shutdown` 以 GOING_AWAY 關掉每頁的 socket（頁面自動重連），`shutdown_timeout` 5 s，接著寫快照；launchd 的 `ExitTimeOut` 60 s。

## 行程、執行緒與鎖（擁有表）

一個 `host.server` 行程 = asyncio 事件迴圈（hwc.serve，主執行緒）＋ 具名執行緒 ＋ 子行程。規則：每條執行緒只寫它擁有的狀態；跨執行緒只經下表列出的機制（Lock／Condition／Event／Queue／`call_soon_threadsafe`／Worker 管道）。標 **無鎖多寫** 的狀態由兩條以上執行緒寫入而無鎖（或只靠別的鎖排序），細節見末節「未修的發現」。引用以**函式、類別與執行緒名**為準，不列行號（行號隨每次編輯漂移，#141）；`hwc/serve/` 在外部套件 hw-console（`hw-console` repo 的 `hwc/serve/`，釘在 pyproject 的 rev）。

### owner 行程內的執行緒

| 執行緒（建立處） | 擁有（寫入）的狀態 | 鎖 | 與其他執行緒的溝通 | 註 |
|---|---|---|---|---|
| asyncio 迴圈，主執行緒（`host/server.py` `main` 呼叫 `hwc.serve.lifecycle.serve_with_signals`（hw-console，內部 `hwc.serve.app.run_app`）） | 頁面集合、ws 任務、lease（hwc.serve.lease）、`live` 指標 | 無（單執行緒） | 收 session 的 `emit` 以 `call_soon_threadsafe`（`hw-console` 的 `hwc/serve/app.py` `emit`）；頁面命令在此同步呼叫 `RealLive.command`（`hwc/serve/app.py` `socket`，`hub.live.command`）；建立／停止 session 丟給執行緒池（`hwc/serve/app.py` 的 `run_in_executor`，含 `_stopped`） | |
| 預設執行緒池（`run_in_executor`，`hwc/serve/app.py`） | 建立 session（`RealLive.start` 啟動下列常駐執行緒）；停止（`RealLive.stop` 逐條 `join(3.0)`） | 無 | 結果以 await 回到 loop | |
| `real-frames`（`RealLive.__init__` 建立，目標 `_frames`） | `late_frames`；送出的畫面為快照 | 讀 host 時取 `run.lock`（`host/served/realframe.py` `frame`）；以 `RealLive.snapshot` 原子讀取 `(session, spec)` | `_stop` Event（`RealLive.stop` 設）；輸出經 `_out`（hub emit） | 已修 N1：`frame`/`hello`/`_frames` 以單一不可變 `_active` tuple 快照讀取 `(session, spec)`，不再撕裂 |
| `real-commands`（`RealLive.__init__` 建立，目標 `_commands`） | `_stopped_here`；命令經 `RealLive.run_command` → `host/served/realcmd.py` `REAL_HANDLERS` 執行 | 驅動寫入各取 `RtRunner.lock`；Inbox 自有鎖（`hw-console` 的 `hwc/serve/inbox.py` `Inbox`）；`Session.mode` 讀 `host.mode.label`（無鎖，標籤在動作物件上，#843） | `_wake` Event（`RealLive.stop` 與 `command` 設）；Stop 的 admission 在 `host/served/stopadmission.py`（`StopAdmission`） | **無鎖多寫**：`_stopped_here` 在 `RealLive.command`（頁面執行緒）與此執行緒（`_commands`）互改，靠 Inbox 的順序（N8）；N12 已修 |
| `real-watch`（`RealLive.__init__` 建立，目標 `watchdog`） | `_finishing`；經 `RealLive.hold()` 寫 `started_by`、`recording`、`trials.trial`、`trials.meter`、`trials.camera`、`idle.moved`、`host.mode`（經 `stop_mode`），Stop 的 hold 另寫 `host.trim_frozen` | `RtRunner.lock`（`realhold.watch` 內取）；`RealLive.snapshot` 取當下 session | 讀 lease（`lease.holder`）；`hold` 的訊息經 `_out` | 已修 N1／N12：`watch` 每輪讀取 `RealLive.snapshot()`，`hold`／`realhold.locked`／`after` 全程操作同一個快照 session 並於 `runner.lock` 內寫 `s.mode` |
| session 錄製的 tap（`host/served/realsessionrec.py`，在 `real-commands`、`real-watch`、demote／shutdown 的執行緒上被呼叫） | `live.session_rec`（start／finish 在 `runner.lock` 下設／清）、`host.tick`／`host.frame` 的包裝與 `EventLog.observer`（attach 設、detach 清）、`live.saving`（`save_soon` 加、worker 回呼減）、`ServedRecording.events`（任何記錄事件的執行緒 append） | `RtRunner.lock`（attach／detach）；`ServedRecording._tee_lock`（events 計數與 append） | 檔案在 certify worker 寫，完成以 `_out` 的 `recorded` 告知 | 看門狗每輪呼叫 `watch()`（超過 `MAX_S` 就 finish；自動錄製的開、接段、結束），在 `runner.lock` 之外 |
| `real-stop`（`host/served/realstops.py` `StopQueue._loop`，每批一條，無等待呼叫時結束） | `_waiting`、`_running`、`_busy`（於 `StopQueue._lock` 下） | `StopQueue._lock` | `StopQueue.submit` 入列（`RealLive.command` 於 `submit_stop` 呼叫）；Stop 只併入**等待中**的同類呼叫（尚未檢查，必在其前已准入的驅動之後執行），不併入執行中的；同類最多一個等待、一個執行中。stopScript 停住**每一種**在驅動的模式（script、Go、Stream、Balance trial，`realscripts.stop`／`_driving`：非 Hold 即停，Hold at setpoint）；無驅動且無認證時拒絕（"no script is running"） | |
| `host-tick`（`host/served/rtrun.py` `RtRunner.start` 建立，目標 `_loop`；800 Hz 的 tick 在 daemon 的 `rt-tick`，`rtcore/crates/sp2-daemon/src/rt_loop.rs`） | `ticks`、`overruns`、`skipped`、`late`、`next`（`_loop`）；`failed`（`_died`）；`period`（`LoopStats`，`host/served/loopstats.py`） | `RtRunner.lock`（RLock，`__init__`；`_loop` 內取） | 命令與取景經 `lock`（`host.mode` 與 `Session.mode` 皆有鎖保護）；`host` 由 `RtRunner.__init__` 固定、不重綁；host 命令由 `RtMachine._call_rpc` 經 `RtClient.rpc` 的 IPC 送 daemon；即時 TARGET 由 daemon 產生並經其 serial writer 送出（`host/rtclient/machine.py` `_call_rpc`、`rtcore/crates/sp2-daemon/src/serial_io.rs`） | **無鎖多寫**：`failed` 於鎖外寫（`_loop` 經 `_died`）、real-frames 鎖外讀（N5） |
| `real-link`（daemon 內的 `serial-io` 執行緒，`rtcore/crates/sp2-daemon/src/serial_io.rs` `run_serial_thread`：串列埠、握手、監督、重連；host 端只讀事件，`RtMachine.handle_event`，`host/rtclient/machine.py`） | daemon 內：連線狀態、`StopOwed`（`rtcore/crates/sp2-daemon/src/stop_owed.rs`）、計數（`rtcore/crates/sp2-daemon/src/link_stats.rs`）；host 端：`RtMachine` 的快照（`_snap`、`lost`、`qok`） | daemon 內 `serial-io` 與 `rt-tick` 之間是 `rtrb` 環形佇列，無鎖；host 端 `RtClient` 的 `_tx_lock`、`_state_lock`（`host/rtclient/conn.py`） | IPC（Unix domain socket，`rtcore/crates/sp2-daemon/src/ipc.rs`）：事件 `stop_outcome`、`health`、`raw_segment` 等（`rtcore/crates/sp2-daemon/src/protocol.rs`） | 連線狀態只由 daemon 寫；host 端快照是它的鏡像 |
| `real-relink`（`host/served/relink.py` `Relink.start` 建立，目標 `Relink.run`） | `tries`；`RealLive.adopt` 換 `_active`（`session`, `spec`），rig 的 `attach` | `RealLive.swap`（與 `demote`／`shutdown` 串行） | `Relink.halt` Event | 已修 N1／N12：`adopt` 在 `swap` 下原子替換 `_active` |
| `real-powerup`（`host/served/realpowerup.py` `Powerup.start` 建立，目標 `Powerup._run`，`look`） | `Session.waiting`（`realreprobe.power_step` 設／清）、`Session.keeper`（讀到後才啟動）；每個 PERIOD 做一次 reprobe（放開、各沉默腿 reboot）；G474 有驅動器心跳（#412，`Status.back`）時改每 `FAST_PERIOD` 讀一次 status，只對它報「回來了」的腿 reprobe，沒報就不送任何指令；回來了卻一直開機失敗的腿，第 2 次失敗後點名給人，主機仍以漸長的間隔（上限 72 s）繼續 reboot，故障消失後最多等一個間隔就自己恢復（間隔與推導：`host/served/reboots.py`）（無心跳的舊韌體仍每個 PERIOD 對各沉默腿 reboot） | session 的 `runner.lock`（`power_step` 讀值時）；`look` 以 `RealLive.snapshot` 讀一致的 session | `Powerup._halt` Event | G474 有回應但驅動器沒有讀值（馬達電源關）＝**已連線的 session 狀態**（`waiting`），不是 absent：session、link、twin 不重開；電源回來後約 1–2 s 可驅動（`Twin` 是 hub 一生一份，`RealLive.twin`） |
| `real-unplug`（`host/served/relink.py` `Unplug.start` 建立，目標 `Unplug.watch`，`check`） | 經 `RealLive.demote` 換 `_active`、`self.companions`；`old.close(stop=True)` → `RtMachine.close`（關閉 daemon 連線） | `RealLive.swap`；`check` 以 `RealLive.snapshot` 讀一致狀態 | `Unplug.halt` Event | 已修 N1：`demote` 在 `swap` 下原子替換 `_active` |
| `real-close`（`SessionEnd.shutdown` 的臨時執行緒，`SessionEnd.stop_each`） | `_closed`、companions、session 關閉、`owner.release()` | `RealLive._closing`；`SessionEnd._die_lock`（已修 N4） | 致命錯誤：`SessionEnd.die` 於 `_die_lock` 下至多觸發一次 `fatal` 與 `real-close`，`hwc/serve/lifecycle.py` `fatal_exit`（`host/server.py` 掛在 `reallive.FATAL_EXIT`）→ `os._exit(FATAL_CODE)` | |
| `real-reap`（`SessionEnd._close_once` 在有 companion 未停時建立，目標 `SessionEnd._reap`） | `pending_stop`（整個 list 重綁） | 放 port 時取 `swap` | 每 `REAP_S` 重試未停的 companion（依序，共用 judge 最後），全停後 `_let_go_port`（#399） | 受 `guarded`：死亡即 session 致命 |
| `wall`（`host/safety/wallgate.py` `WallGate._spawn` 以 `host/base/lowthread.py` 建立，QoS 預設級，低於 live 執行緒） | 該執行緒的 `Work`（串流的 Space lane＋滑桿的 platform）；`replies`（deque，單寫者） | `Mailbox.cond`：session 只 `put`，執行緒一次取走最新的 start／target／每頁一筆 ranges | `Mailbox` → `replies`；`poll` 取走 | lane 有自己的 Probe 記憶與 scratch、共用唯讀幾何：判定只由姿態與誤差決定，與 lane 無關 |
| `planner <factory>`（`host/safety/planner.py` `Planner._start`，每個運動空間一條，`certify.PLANNERS`） | `Walks` 狀態（自己的 `Safety`、規劃用的驅動模型）；自己的 Space lane | `Planner.cond`（佇列、取消標記、`current`） | `call` 回 `CallFuture`；`cancel` 抬高 `cancel_mark`，方法在取樣間檢查；`restart` 放棄卡住的呼叫、後面的呼叫由新執行緒接手 | 一條執行緒不能被殺：卡住的呼叫結束後答案丟棄 |
| `worker reader`（`host/base/worker.py` `Worker._start` 建立，目標 `Worker._read`） | 父端 `ready`、`running`、`ended`、`calls`、`sent` | `Worker.lock` | 管道 `Pipe`；`Worker.call()` 持鎖送；`progress` 與 `Future` 結果在此執行緒設定 | `Worker.waiting()` 無鎖讀 `ready`／`running`（唯讀） |
| `emu-stdout`（`host/emu/process.py` `EmuProcess.__post_init__` 建立，目標 `_read`） | `world`（單寫者）、`replies`（SimpleQueue） | `EmuProcess.lock` 只包 `ask` | `ask` 以 `replies.get` 等答案；`world` 讀取無鎖（單寫者、整體替換） | 單寫者，無害；啟動握手另有暫時讀取執行緒（`host/emu/process.py` `launch` 內的 `read`，讀兩行即結束，無共享狀態） |
| `emu-usb-rx`（`host/emu/emulator.py` `Emulator` 的接收執行緒） | 收到的 frame 佇列（SimpleQueue） | 無 | `_drain` 由兩條執行緒共用，以鎖串行 | 見子行程表的 `emulator` 列 |
| 其他具名執行緒（各一條，建立處）：`vision-stream`（`host/camera/visionstream.py` `VisionStream`，`_lock`）；`real-vision`（`host/camera/visioncal.py`）；`caltrim`（`host/calrun/caltrim.py`；`host.cal` 由命令執行緒於 `runner.lock` 寫）；`caljob-<id>`（`host/calrun/caljobs.py`，子行程 `Popen`，無鎖）；`emucam`（`host/emu/emucam.py`，`lock`）；`host-continuity`（`host/safety/lastpose.py` `_loop`，`_lk`）；`read-feed`（`host/link/readhist.py` `_run`，`lock`）；`job-journal-write`、`job-journal-read`（`host/served/jobs.py` `_Disk`，SimpleQueue，第一次用到才啟動；`Journal._lock` 只護記憶體，不跨磁碟存取）；`raw-log`（`host/base/eventlog.py` `RawLog.__init__`，目標 `_run`，`_count_lock`）；`run-writer`（`host/tapes/tape.py` `RunWriter`）；`remote-sensor`（`vision/remote.py` `_run`，`lock`）；`real-wall`（`host/served/realwall.py` `RealWall.start`，`lock`） | 各自的快取、樣本、佇列、寫檔 | 見左欄；`raw-log` 獨佔寫檔，計數由 `_count_lock` 守（已修 N7） | 佇列或 `lock` | 已修 N7：`RawLog.add` 僅在 `queue.Full` 路徑取 `_count_lock`（800 Hz 正常路徑零開銷）；`caljob`、`real-vision`、`real-skip` 本次未逐行審鎖 |

### 子行程

| 行程（建立處） | 擁有的狀態 | 鎖 | 與父行程的溝通 | 註 |
|---|---|---|---|---|
| `Worker` 子行程（`host/base/worker.py` `Worker._start` spawn，子端 `_serve`） | 子行程內的 state（如 Safety、collider，呼叫的 `getattr(state, name)`） | 子行程內依序執行，無鎖 | `Pipe`；`cancelled` 共享 Value（`get_lock`）；`gate` Flag（`Flag`，`RawValue`，設計上無鎖） | 父端 `Worker` 的 `calls`／`sent`／`ready` 由 `Worker.lock` 守 |
| judge 子行程（`host/served/realbuild.py` `attach`，`visionwork.judge_worker`＝lazy `Worker`：第一次判定才啟動，`IDLE_S` 沒有判定就結束；slip guard 的 stream 從 hub 啟動就在，有偵測就持續送判定，所以相機看得到板時子行程不會閒置；每台一個；`host/camera/visioncal.py` 的 `_worker`） | 子行程內 `VisionWork`（依 store 內容快取的模型） | 同上 | `Pipe`；三條父端執行緒（`vision-stream`、`real-vision`、`real-skip`）經 `Worker.lock` 送呼叫，子行程依序答（FIFO） | 由 `_Judge` 於 `live.companions` 末端關閉（`SessionEnd.shutdown` 先停使用者）；關閉後的呼叫失敗、不重開子行程（`host/base/worker.py` `closed`） |
| emulator（`host/emu/process.py` `launch`，`Popen`；子端 `host/emu/emulator.py` `main`、`serve`） | 主迴圈 `Emulator.serve` 的 plant 與 pty；`mute`、`deaf`（`Emulator.__init__`）、`gov` | `_drain` 由 `emu-usb-rx` 與 serving loop 共用，以鎖串行（`Emulator._drain`） | stdin 執行緒（`main` 內的 `commands`）→ `Emulator.command`；`emu-usb-rx`（`Emulator._usb_rx`）→ SimpleQueue；信號處理器在主執行緒改 `mute`／`deaf`；父端 stdin 只經 `EmuProcess.ask`（持 `lock`） | 子行程的 stdout 是協定（見「事件去處」表的「子行程 stdout 協定」列） |
| camd（獨立 launchd 行程 `deploy/launchd/com.stewart2.camd.plist.in`；**不是** `host.server` 的子行程） | camd 內部狀態：`Camd.__init__` 的 `lock` 守「被多條執行緒寫入的」，`profile_lock` 守相機的設定檔與讀球影像的人數；執行緒 `work`、`grab`、`watch`（`vision/camd.py`）；UDS 執行緒（`vision/camd_uds.py` `UdsServer.serve`），每個訂閱者再一條只寫 log 的 `ball-seconds`（`vision/camd_seconds.py`） | `Camd.lock`、`Camd.profile_lock` | 父端經 `vision/remote.py`（`remote-sensor`）與 UDS 通訊 | |

### 未修的發現（已修項目移至下方紀錄）

- **N5 `RtRunner.failed`。** `loop` 在鎖外經 `_died` 寫，real-frames 鎖外讀。單次寫入、布林／字串語意，無害。
- **N8 `_stopped_here`。** 集合無鎖，`RealLive.command`（頁面執行緒）與 `_commands`（real-commands）互改；順序由 Inbox 的鎖保證。未見問題。

**已修的發現**：
- **N1**（已修：`host/served/reallive.py` `_active` 原子 tuple + `snapshot()`，`realhold.py`/`realframe.py`/`relink.py`/`powerverb.py` 全程操作單一快照，`tests/test_session_snapshot.py`）。
- **N4**（已修：`host/served/realend.py` `SessionEnd._die_lock` 確保 `die()` 至多發送一次 `fatal` 與啟動一次 `real-close`，`tests/test_loopstats_and_die.py`）。
- **N12**（已修：`host/served/realsession.py` `Session.mode` 讀 `host.mode.label`（無鎖；#843 起標籤在動作物件上，不再有第二份與葉鎖），E-stop `send_power("stop")` 永不阻塞於 `runner.lock`（Stop 的收尾 hold 才把標籤換成 idle），`tests/test_session_snapshot.py`）。

### 事件去處（記錄 sink）

代表性，非全表：`log.add` 共數十處（`grep -rn 'log.add(' host` 可全列）；其餘 sink 的寫入點見各列。

| 事件（來源） | sink | 誰讀 |
|---|---|---|
| stderr／stdout：`fatal`（`SessionEnd.die`）、host 死亡 traceback（`RtRunner._loop`）、raw log 寫入失敗（`host/base/eventlog.py` `io_error`，經 `RawLog._write`、`seal`）、啟動橫幅（`host/server.py` `_register` 之後的啟動流程）、emulator `EMU_DONE`（`host/emu/emulator.py` `main`） | launchd：`~/sp2-state/logs/<svc>.out.log`、`.err.log`（`deploy/launchd/com.stewart2.real.plist.in` 與 sim、camd 的 plist 的 `StandardOutPath`／`StandardErrorPath`）；超過 `SP2_LOG_MAX_MB`（預設 50 MB）輪替（`deploy/sp2-host.sh` 的日誌輪替段） | 人 |
| session `log.add`（`EventLog`：環＋JSONL）：`session`（`Session.open`）、`rt_link_state`、`state`、`lost`、`reconnect_failed`、`stop_failed`、`closed`（`RtMachine.close`；`host/rtclient/machine.py`；daemon 事件見 `rtcore/crates/sp2-daemon/src/protocol.rs`）、`ticks`（`host/served/realsession.py`）、`camera_fault`（`host/served/realsensor.py`：相機停掉；用它的模式在此停下）、`frames_unposed`、`host_died`（`host/served/rtrun.py`）、`watchdog_hold`（`host/served/realhold.py`）、`leader_left`（`host/served/reallive.py`）、`command_not_run`（`host/served/realcmd.py`）、`g474_boot`／`health`／`follow_diag`／`linkwatch_error`（`host/link/linkwatch.py`） | JSONL 只在給了 `--log` 時寫（`Session.open`；部署的每個 hub 都給：`deploy/hooks/launch.sh` 指向該 hub state 目錄的 `links/link-<utc>.jsonl`；raw 位元組只有非 emu 機器寫）；環保留最近 5000 筆（`EventLog.__init__`） | 人；程式只在測試讀 `events()`（`tests/test_real_emu.py`；daemon 側的對應測試見 #1561） |
| raw 位元組（daemon 寫，每段 32 MB：寫入中 `<log>.raw.<n>.part`（flock，備份與 retain 都不碰），關段後 gzip 成 `<n>.gz` 並讀回比對才刪原檔，死掉的寫入者留下的 `.part` 由同資料夾下一個寫入者封存；唯一的壓縮者就是寫入端。記錄端不刪任何段，本機空間由備份的 archive／retain 在 offload 碟雜湊核對後釋放；`segments`／`read_raw` 兩顆碟一起讀；TARGET／POWER／CONFIG 寫出與讀入的 chunk）：`rtcore/crates/sp2-daemon/src/rawlog.rs`（`SEGMENT_BYTES` 32 MB） | daemon 的 raw-log 寫執行緒（`rawlog.rs`） | `read_raw`（`host/base/eventlog.py`）→ `host/shadow/replay.py` `main`、`host/shadow/events.py` |
| tape `run-<stamp>.mcap`（每 tick 的 host 狀態、命令、感測器列；#1046 前是 `.jsonl`，照讀） | `RunWriter` 寫執行緒（`host/tapes/tape.py` `RunWriter._write`），由 `host/session/scriptrun.py` `begin` 建立；`line()` 只由 tick 呼叫 | `RunLog.from_tape`（`host/tapes/runlog.py`）→ `host/served/tape_export.py` `crank_check`、`host/calrun/calmarks.py` `collect_holds`、`host/calrun/calrecord.py` `level`、`host/analysis/gap.py` `main` |
| 試驗與校正產物：`<runs>/<record>.npz`（`RealLive` 的 record 寫出）；`visionlog.jsonl`（`host/camera/visioncal.py`）；`skiplog.jsonl`（退役的 skip monitor 寫出；舊紀錄保留）；`legs-ledger.jsonl`（`host/tapes/tapestat.py` `ledger_path`，由 `host/analysis/gap.py` 追加） | 各檔直接寫 | `RunLog.load`（`ident/dossier.py` `run`，`ident/step_drive.py` `analyse_servo_dry`）；`visionlog`、`skiplog` 在 `host/`、`vision/` 內無讀者，無其他讀者（skip monitor 已退役）；ledger 由 `gap.py` 讀寫 |
| `jobs.jsonl`（每個 Move 與 park 一個 job id：安裝前的 `intent`，之後 `refused` 或 `outcome`＋`why`；`host/served/jobs.py` `Journal`，結束由 `host/served/realhold.py` 判） | `<state>/jobs.jsonl`，由 `job-journal-write` 執行緒 append＋fsync；寫不進的列隨下一列重寫，hub 正常結束時寫完才走（上限 `CLOSE_WAIT_S`） | `job` 動詞（`host.client job <id>`、`job --list [N]`；唯讀，hub 重啟後照查） |
| `deploy.log`（JSONL，每步一行）：`deploy/deploy-felix.sh` 的 `log()`、`deploy/harvest-assets.sh` | `~/sp2-state/deploy.log` | `tests/test_deploy_scripts.py`（`test_harvest_clones_and_logs` 等）；人 |
| `backup.log`（JSONL，每次執行的步驟）：`deploy/backup.sh` 的 `note()` | `~/sp2-state/backup.log` | 程式無讀者（grep）；人。backup 的 stdout／stderr 另經 launchd（`deploy/launchd/com.stewart2.backup.plist.in` 的 `StandardOutPath`） |
| launchd `.out`／`.err`：real、sim、camd（上列 plist）；backup | `~/sp2-state/logs/` 與 `~/tmp/sp2/` | 人 |
| 子行程 stdout 協定（不是 log）：`EMU_WORLD`、`EMU_BALL`、`EMU_DISTURB`（`host/emu/process.py` `EmuProcess._read`） | 父行程記憶體（`world`、`replies`） | `EmuProcess.ask` |

## 生成物與測試

- 指令全表與旗標見 [`workflow.md`](workflow.md)；`npm run build` 約 70 s，一律背景跑。
- `npm test`：pytest（含載入整份 STEP 的整合測試，約 25 s；MJCF 測試需先 build）+ `sh tools/node-test.sh tests/*.test.mjs`（node --test 加 hwc 的 resolver hook）。kin 測試需要先 build 出 `rig.json`。推送閘規則見 `workflow.md`。
- 驅動模擬 live session 的測試共用 `tests/simworld.py` 的 `World`（`advance(s)`）；控制頁與回放頁的 JS 測試用 `tests/dom.mjs`（happy-dom）。
- 預覽：`.claude/launch.json` 的 `twin`（port 8710，`host/server.py`：靜態伺服 `web/`，送 `Cache-Control: no-cache`，`/ws` 即時模擬機器）。`/` 轉到使用者頁，agent 頁 `/agent.html`，使用者頁 `/control.html`，回放頁 `/replay.html`，Routine 規劃頁 `/script.html`。
