# Stewart Platform 2.0

六軸 Stewart 平台的**第二代**：機構重新設計（減速箱 + 萬向節式腿部關節），從零開發。
目前的階段：**Phase 1 收尾**（使用者 2026-10-20 的三階段：1 前置準備：健康的 codebase、整理好的研究成果、成績好的 Balance → 2 使用者組裝實機（含 bring-up、系統鑑別、模擬重擬合，[`docs/bringup.md`](docs/bringup.md)）→ 3 RL）。設計在 Shapr3D 裡完成，匯出 STEP 後自動抽出零件、命名、上色、量出關節軸；主機 hub（Python）認證動作空間、跑 Balance，800 Hz 即時迴圈與 IK/FK 在 Rust daemon（`sp2-daemon`，[`docs/entrypoints.md`](docs/entrypoints.md)）；MuJoCo plant 從馬達模擬到平台；瀏覽器只畫。

> 這是**全新的 repo**，跟 1.0（`MaxChen228/stewart-platform`：ESP32 韌體、Node server、sysid）沒有程式碼相依。1.0 留下的必要硬體知識已經搬到 [`docs/hardware/`](docs/hardware/README.md)。

![home pose](docs/process/22-cad-colors-and-finishes.jpg)

## 快速開始

前置需求：`uv`（管理 Python 3.13 與 venv）、Node（`npm ci`）、`jq`（`tools/felix-lib.sh` 必需，缺它會 exit 2）、C 編譯器（`make -C firmware/g474 test`），以及能讀取私有 repo `hw-console`（`uv sync` 以 git rev 取得 hwc）。

```bash
npm run bootstrap      # 一條指令：uv sync --frozen + npm ci + 生成物（先從公開 release `products` 下載、sha256 驗證、判定新鮮；再從 felix 取；取不到就停下 rc=1 並印修法，bootstrap 不自建（#891））；tools/bootstrap.sh，發布見 `.github/workflows/products.yml`
uv sync --frozen       # （bootstrap 已做）Python 3.13 環境，照 uv.lock 不解析新版本
npm ci                 # （bootstrap 已做）前端／viewer 依賴，照 package-lock.json
make -C firmware/g474 test  # G474 韌體 core 的主機單元測試（C99，無 HAL；build/fwtest）
npm run fw:build       # 建置 DRG ST-10 韌體（PlatformIO 6.1.19 由 uvx 取得，平台與工具鏈版本鎖在 platformio.ini；tools/pio.sh）；燒錄見 firmware/g474/flash.sh（DFU 本身）；有 hub 在跑的燒錄走 `sh tools/fw-flash.sh <bin>`：先（驅動器開著時）`move --target home`，再 `fw settle`（放開、等靜止、寫下靜止姿態；沒有 hub 就報 NOT SETTLED 照燒），再停 hub、燒、起 hub（#938：每次重置都斷驅動器的電，下垂中的腿事後整圈無法判定）；停 hub 到起 hub 這段在自己的 session 跑、忽略 HUP/INT/TERM/PIPE、輸出寫 `$SP2_STATE_DIR/fw-flash/last.log`，呼叫端被殺也會燒完並起 hub（#954）；被 SIGKILL／斷電切斷時留下 `fw-flash/pending`，之後不帶參數跑 `sh tools/fw-flash.sh` 會重燒記下的映像並起 hub
npm run assets         # 全部生成物：build（STEP → model.glb／collision.npz／stewart.xml…）→ display（model_display.glb）→ servo → space → delivery；重運算一律送 felix：`sh tools/run.sh 6 npm run assets`（[`docs/compute.md`](docs/compute.md)）
npm run test:changed   # 合併後範圍檢查（不擋合併）：node 全部 + 距離 2 的 pytest（送 felix）；全套 npm test 不跑，除非使用者要求（規則 8）
npm run serve          # http://127.0.0.1:8710 → /control.html（你的操作頁）、/replay.html（回放頁）、/script.html（Routine 規劃頁）、/（實機監控頁）、/agent.html（agent 的唯讀頁）
```

其他入口（指令全表見 [`docs/workflow.md`](docs/workflow.md)）：

- **Balance**：`uv run python -m evals.scenarios`（五種擾動）、`uv run python -m evals.montecarlo -n 200`（隨機擾動；[`docs/balance-limits.md`](docs/balance-limits.md)）。
- **動作空間認證**：`npm run space`（`motion_space.json`；認證規則見 [`docs/decisions.md`](docs/decisions.md) ADR-0006）。
- **F5 送達**：`npm run delivery`（模擬機器上量抖動 → web/assets/delivery.json（生成物）；韌體規格 [`docs/hardware/g474-delivery.md`](docs/hardware/g474-delivery.md)）。
- **找球（相機）**：`vision/detect.py`（[`docs/hardware/camera.md`](docs/hardware/camera.md)）。
- **崩潰回報**：`deploy/crashreport.sh`，由 `deploy/sp2-host.sh` 在非停止的異常結束時呼叫（[`docs/entrypoints.md`](docs/entrypoints.md)）。

四個頁面，操作分開，各自一份場景：

- **`/control.html`：Playground（使用者操作頁）**。常駐在 felix：`http://<felix>:8730/control.html`（位址：`deploy/ops.json`）。主機 hub（`npm run serve`，Python＋`sp2-daemon`）的操作面板：頁面經 WebSocket 送命令，控制全在主機。實體 = 機器回報的平台、半透明 = 目標；四種模式：Script（主機的腳本）、Stream（滑桿即時串流，主機整形、`sp2-daemon` 以 800 Hz 送曲柄角）、Move（設好目標後以單一速度參數跑 min-jerk 移動）、Balance（主機用相機自己平衡球）；深色儀表面板顯示追蹤誤差、每腿負載與轉速；碰撞檢查、零件顯示、拖曳轉視角與右下角視角方塊；元件依用途（控制、觀測、系統）外觀不同，數字跳動時欄位大小不變。見 [`docs/architecture.md`](docs/architecture.md#使用者操作頁controlhtml)。
- **`/replay.html`：回放頁**，播放錄製的模擬（`uv run python -m evals.record` 產生，`<state>/runs/`，預設 `design/out/runs/`），UI 只加在這頁與另兩個操作頁。
- **`/script.html`：Routine 規劃頁**。選生成器（`sweep`／`waypoints`／`brown`／`wave`／`excite`）與參數，主機編譯成不可變的動作（取樣表＋雜湊 id），看預覽與曲柄檢查，存檔；此頁只規劃，不下令給機器。動作是不可改的「編譯檔」：另一個幅度或另一台機器就重新編譯成另一個動作（id 涵蓋編譯時的條件）。要跑：先 Move home，操作頁 Script 卡選已存的動作、Run（沒有參數；條件不符會拒絕並要求重新編譯）；每次執行都錄製並掛在該動作底下，Recorder 也列出尚未執行的動作。與操作頁同一個 hub 與租約。
- **`/`：實機監控頁**，完全唯讀：經本 hub 的 `/ws/monitor` 單向轉送 REAL（:8731）的 frame，顯示板子狀態（主機 `host/safety/boardstate.py` 的分層狀態表：哪一層、為什麼、下一步）、六腿驅動與曲柄、連線統計與 3D 姿態；右上開關可關閉（關閉即斷線，REAL 不再為它送 frame）。
- **`/agent.html`：agent 頁**，純觀看，沒有任何互動元件，由 agent 透過 `window.twin.*` 或 URL（`?pose=0,0,20,5,0,0&view=-60,25,900&iso=legs/leg_0`）操作。API 見 [`docs/architecture.md`](docs/architecture.md#viewer唯讀由-agent-操作)。

## 現況

**Balance（模擬機器，無 RL；數字附 95 % 信賴區間）**：

| 標題數字 | 綁住它的 | 文檔 |
|---|---|---|
| 現行控制律蒙地卡羅 872/1000 收斂（`f24764e2a`）；梯子與延遲／雜訊壓力測試是 2026-12-12 重寫前控制律的歷史數字，尚未在現行律重跑 | 2 Hz 桌面晃動 golf 雙峰 3.4／8 m/s²（球到盤緣，非能力） | [`balance-limits.md`](docs/balance-limits.md) |

| 已完成 | 數值 / 說明 |
|---|---|
| STEP → 218 個零件、關節量測、closed-form IK（只在主機） | 軸線交會 < 0.01 mm；STEP 曲柄 68.80 mm（建置用 108.6 mm 替代曲柄，見 [`docs/mechanism.md`](docs/mechanism.md)）、連桿 165.02 mm；六腿閉合 1e-6 mm |
| 動作空間：一份可行定義（IK、關節範圍、精確網格碰撞、1.5 mm 間隙、操作誤差球 1.5 mm），主機每個指令姿態先認證 | `space/`、`host/safety/guard.py`；`motion_space.json` |
| 頂板重新設計、1:16 皮帶齒輪箱、SERVO42D 擬合模型 | [`mechanics.md`](docs/mechanics.md) |
| 馬達 → 平台完整模擬（主機 → USB → G474 → 伺服 → 齒輪箱 → MuJoCo） | 800 Hz tick 在 `sp2-daemon`（見 [`architecture.md`](docs/architecture.md)〈主機端時間〉） |
| 物理接觸：每個接觸代理都和其他所有代理碰撞，只排除有證明的對（`plant/through.py`）；斷電拖動腿不再互穿 | 236 次放開＋12 次拖動，最深 1.44 mm；指令軌跡零代理互碰（守衛測試）；代價 RTF ≥ 2.17×；MJX 待 phase 3（31 248 對） |
| Bring-up 校準與系統鑑別流程（隱藏真值的模擬驗證） | 水平殘差 0.023°；曲柄零點 14 次保持 0.112° rms；J0 誤差 4 %、kv 7 %；延遲 ≤ 0.03 ms；`ident/`、[`bringup.md`](docs/bringup.md) |
| 過程影像紀錄 | [`docs/process/`](docs/process/README.md) |

| 待使用者決定 |
|---|
| 硬體需求 H2–H7（[`bringup.md`](docs/bringup.md) §9）：H2 外參治具、H3 相機座剛性 0.1 mm／0.02°、H4 歸零（擋塊＋相機，不加硬體）、H5 斷電反驅測試、H6 敲擊測試、H7 相機延遲 ≤ 30 ms |
| CAN 位址 ↔ 腿的對應與方向；任務工作空間大小（假設 ±25 mm、±15°、±20° yaw）；操作誤差 E（1.5 mm，實機要加歸零殘差） |
| 頂板新設計是否匯回 Shapr3D；相機板安裝方向與鏡頭 102° 的定義 |

## 文檔

- [`CLAUDE.md`](CLAUDE.md)：給 agent 的開發守則（`AGENTS.md` 是同一份）。
- [`docs/architecture.md`](docs/architecture.md)：pipeline、真相源、id 與命名、viewer API。
- [`docs/mechanism.md`](docs/mechanism.md)：拓撲、幾何、慣例、IK、已知特性。
- [`docs/mechanics.md`](docs/mechanics.md)：齒輪箱、伺服模型、平台力學與模擬、最佳化結論、待做實驗。
- [`docs/simulation.md`](docs/simulation.md)：MuJoCo 模型、驗證數據、佔位值。
- [`docs/balance-limits.md`](docs/balance-limits.md)：Balance 極限與 Monte Carlo 結果。
- [`docs/bringup.md`](docs/bringup.md)：實機 bring-up、校準、系統鑑別與硬體需求 H2–H7。
- [`docs/geometric-identification.md`](docs/geometric-identification.md)：相機校正曲柄的研究——誤差傳播、模型取捨、區域驗收。
- [`docs/slip-pipeline.md`](docs/slip-pipeline.md)：滑齒偵測、相機復位與陀螺儀警報（#1617）。
- [`docs/workflow.md`](docs/workflow.md)：指令、推送閘、git 規則。
- [`docs/compute.md`](docs/compute.md)：jobdesk 佇列、run.sh、計時。
- [`docs/entrypoints.md`](docs/entrypoints.md)：行程、埠、launchd、部署。
- [`docs/decisions.md`](docs/decisions.md)：關鍵決策紀錄（ADR），每條附理由與出處。
- [`docs/hardware/`](docs/hardware/README.md)：2.0 的硬體清單與待定項、1.0 實機教訓、SERVO42D CAN 手冊。
- [`docs/process/`](docs/process/README.md)：數位分身建構過程的截圖與結論。

## 目錄地圖

根目錄每一項的用途與說明文件（與 `git ls-files | cut -d/ -f1 | sort -u` 一一對應）。原始碼的分層見 [`docs/architecture.md`](docs/architecture.md)。

| 項目 | 內容 | 說明 |
|---|---|---|
| `host/` | 唯一控制器 `host.server`：動詞表、模式、安全閘、校正、錄製、主機端的 `host.client` | [`architecture.md`](docs/architecture.md)（主機、實機與模擬機、停止） |
| `rtcore/` | Rust 硬即時控制核心工作區（`sp2-core`、`sp2-daemon`）：800 Hz 無鎖控制迴圈與單一實作核心 | [`architecture.md`](docs/architecture.md) |
| `web/` | 頁面（`index.html` 實機監控、`agent.html` 唯讀、`control.html` 操作、`replay.html` 回放、`script.html` Routine 規劃）與其模組 | [`architecture.md`](docs/architecture.md)（介面、viewer、控制頁） |
| `twin/` | CAD → 資產與 MJCF：STEP 讀取、零件分類、關節量測、GLB、碰撞網格 | [`architecture.md`](docs/architecture.md)（CAD → 資產管線） |
| `space/` | 動作空間與碰撞：IK 分支追蹤、精確網格碰撞、`motion_space.json` 的生成 | [`architecture.md`](docs/architecture.md)（動作空間的 Python 實作） |
| `kin/` | 運動學：姿態 ↔ 曲柄角（`CrankIK`、FK）與其 numba 核心 | [`mechanism.md`](docs/mechanism.md) |
| `control/` | 平衡控制律（積分器鏈 LQR、估測器、傾斜包絡） | [`architecture.md`](docs/architecture.md)（控制模型）、[`balance-limits.md`](docs/balance-limits.md) |
| `plant/` | MuJoCo 世界：球的剛體、視線遮擋、關節讀取、接觸代理、衝擊事件 | [`simulation.md`](docs/simulation.md) |
| `hw/` | 實體機器的事實：SERVO42D 模型與驅動、CAN、相機針孔、球與砝碼規格 | [`docs/hardware/servo42d-model.md`](docs/hardware/servo42d-model.md)、[`architecture.md`](docs/architecture.md)（分層） |
| `mech/` | 傳動與剛體模型、伺服擬合（`mech/servo_fit.py` → web/assets/servo.json） | [`mechanics.md`](docs/mechanics.md) |
| `vision/` | 板上相機 `camd`（常駐 daemon）、偵測、tap、UDS／HTTP 介面 | [`docs/hardware/camera.md`](docs/hardware/camera.md)、[`entrypoints.md`](docs/entrypoints.md)（camd） |
| `ident/` | 實機系統鑑別，先在模擬機上驗證 | [`bringup.md`](docs/bringup.md) |
| `core/` | 所有層共用的底層：角度、旋轉、運動曲線、物理常數、路徑（`core/paths.py`），不 import 上層 | [`architecture.md`](docs/architecture.md)（分層） |
| `source/` | 專案自身來源的索引：模組閉包、numba 快取鍵、產物新鮮度判定（`source/assetsfresh.py`）、測試選擇（`source/affected.py`） | [`workflow.md`](docs/workflow.md)（推送閘）、[`pitfalls.md`](docs/pitfalls.md)（numba） |
| `evals/` | 評估：蒙地卡羅、擾動、接觸、錄製產生器（`evals/record.py`） | [`balance-limits.md`](docs/balance-limits.md)、[`workflow.md`](docs/workflow.md)（錄製） |
| `design/` | 軌跡研究（`design/motion/`，唯一留下的設計內容） | [`architecture.md`](docs/architecture.md)（模型建造）、`design/motion/README.md` |
| `cad/` | Shapr3D 匯出的 STEP 與設計參數（`simplified.step`、`full_gearbox.step`、`plate_design.json`、`hardware.json`）；只能重新匯出，不手改 | [`architecture.md`](docs/architecture.md)（真相源） |
| `bench/` | 台架量測的腳本與結果（`bench/results/<日期>-<研究>/`） | [`bringup.md`](docs/bringup.md)、[`geometric-identification.md`](docs/geometric-identification.md)、[`entrypoints.md`](docs/entrypoints.md)（bench/） |
| `firmware/` | G474 控制板韌體：C 核心（`firmware/g474/core`，模擬器與主機單元測試共用）、PlatformIO 建置、燒錄 | [`docs/hardware/controller-g474.md`](docs/hardware/controller-g474.md)、[`simulation.md`](docs/simulation.md) |
| `deploy/` | felix 部署與常駐服務：`deploy-felix.sh`、`sp2-host.sh`、`install.sh`、launchd 模板（`launchd/`） | [`entrypoints.md`](docs/entrypoints.md) |
| `tools/` | 建置與排程腳本：`run.sh`（重運算送 felix）、`lane.sh`、`lint.sh`（推送閘）、`test-changed.sh`、`node-test.sh` | [`workflow.md`](docs/workflow.md)、[`compute.md`](docs/compute.md) |
| `tests/` | pytest（Python）與 node test（JS）；守衛與規則測試也在這裡 | [`workflow.md`](docs/workflow.md)（測試與推送閘） |
| `typings/` | 原生模組的型別 stub（mujoco 為生成物、coal 手寫），給 basedpyright 讀；內容約數萬行，不手改 | `typings/README.md` |
| `docs/` | 文檔：架構、機構、力學、模擬、實機、坑、硬體、過程紀錄 | 本頁〈文檔〉 |
| `.dependency-cruiser.cjs` | 代理頁（`agent.html`）的 import 規則：不得觸及 hwc 的 ui kit 與 `web/control/ui.js`（CLAUDE.md 鐵律 6） | [`architecture.md`](docs/architecture.md)（控制頁守衛）、`CLAUDE.md` |
| `.dependency-cruiser.control.cjs` | 控制頁的模組圖：`web/control` 無循環、視窗資料夾互不 import（`tools/lint.sh` 的 depcruise 步驟） | [`architecture.md`](docs/architecture.md)（控制頁守衛）、[`workflow.md`](docs/workflow.md)（推送閘） |
| `.github/` | CI 設定：`tests.yml`（push 與每晚在 GitHub hosted Linux；Mac 限定的檔每晚在 felix）、`suite-hosted.yml`（手動分片）、`codemap.yml`（地圖）與 `codemap.toml` | [`workflow.md`](docs/workflow.md)、[`compute.md`](docs/compute.md) |
| `.gitignore` | 不進版控的生成物與本地目錄（`cad/out/`、`web/assets/`、`.venv/`、`node_modules/`、`.pio/`） | [`workflow.md`](docs/workflow.md)（生成物） |
| `.python-version` | uv 使用的 Python 版本（3.13） | README〈快速開始〉（`uv sync`） |
| `rust-toolchain.toml` | Rust 硬即時核心鎖定的工具鏈版本與元件（`rustfmt`、`clippy`） | `rtcore/Cargo.toml` |
| `.basedpyright/` | basedpyright 的 baseline（`baseline.json`，目前沒有任何債） | [`workflow.md`](docs/workflow.md)（推送閘） |
| `.claude/` | 專案層 Claude Code 設定（`launch.json`：`twin` 預覽埠 8710） | [`workflow.md`](docs/workflow.md)（伺服器、預覽） |
| `knip.json` | knip 的入口清單：未使用 export 檢查的 entry 點 | [`architecture.md`](docs/architecture.md)（守衛表）、[`workflow.md`](docs/workflow.md)（推送閘） |
| `tsconfig.json` | 前端 JS 的型別檢查設定（`checkJs`、`noEmit`） | [`workflow.md`](docs/workflow.md) |
| `tsconfig.strict.json` | web/ 的 strict 型別閘：列出的模組必須 strict 乾淨（`tools/strict_gate_js.py`，#160） | [`workflow.md`](docs/workflow.md)（推送閘） |
| `.test_durations` | pytest-split 的測試耗時表（`least_duration` 分片）；hosted 跑的 JUnit 時間更新（#155） | [`workflow.md`](docs/workflow.md)（推送閘、CI） |
| `eslint.config.mjs`、`eslint-suppressions.json` | web/ 的函式大小與圈複雜度閘（ESLint flat config）；既有超標記在 suppressions，只准縮，不准加（`tools/lint.sh`） | [`workflow.md`](docs/workflow.md)（推送閘） |
| `package.json`、`package-lock.json` | npm 腳本（`build`、`assets`、`space`、`lint`、`test:changed`、`serve` 等）與前端依賴的鎖定檔 | [`workflow.md`](docs/workflow.md)（指令全表） |
| `pyproject.toml`、`uv.lock` | Python 專案定義、套件分層（importlinter）、basedpyright 設定、依賴鎖定（hwc 以 git rev 釘住） | [`workflow.md`](docs/workflow.md) |
| `AGENTS.md` | `CLAUDE.md` 的符號連結（同一份守則） | `CLAUDE.md` |
| `CLAUDE.md` | agent 的開發守則：鐵律、日常流程、已踩過的坑索引 | 本身 |
| `README.md` | 本頁：簡介、快速開始、現況、文檔與目錄地圖 | 本身 |
