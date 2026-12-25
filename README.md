# Stewart Platform 2.0

六軸 Stewart 平台的**第二代**：機構重新設計（減速箱 + 萬向節式腿部關節），從零開發。
目前計畫見 [`CLAUDE.md`](CLAUDE.md) §1（唯一現況來源）。設計在 Shapr3D 裡完成，匯出 STEP 後自動抽出零件、命名、上色、量出關節軸；主機 hub（Python）認證動作空間、跑 Balance，800 Hz 即時迴圈與 IK/FK 在 Rust daemon（`sp2-daemon`，[`docs/entrypoints.md`](docs/entrypoints.md)）；MuJoCo plant 從馬達模擬到平台；瀏覽器只畫。

> 這是**全新的 repo**，跟 1.0（`MaxChen228/stewart-platform`：ESP32 韌體、Node server、sysid）沒有程式碼相依。1.0 留下的必要硬體知識已經搬到 [`docs/hardware/`](docs/hardware/README.md)。

![home pose](docs/process/22-cad-colors-and-finishes.jpg)

## 快速開始

前置需求（版本各由所列的檔案宣告）：`uv`（Python 版本：`.python-version`）、Node（`package.json` 的 `engines`）、Rust（`rustup`；工具鏈：`rust-toolchain.toml`；建 `sp2-daemon` 用）、C 編譯器（G474 韌體核心的主機單元測試與 emu 的 `libg474sim`）、`jq`（hw-console 的 ops 殼工具讀 `deploy/ops.json`）、[`jobdesk`](https://github.com/max-physical-lab/jobdesk)（測試與重工作的佇列，CLAUDE.md 規則 3）。Python 依賴宣告在 `pyproject.toml`（hw-console 的 `hwc` 以 git rev 釘在 `[tool.uv.sources]`）、鎖在 `uv.lock`；前端依賴鎖在 `package-lock.json`。

```bash
npm run bootstrap          # uv sync --frozen、npm ci、取得新鮮的生成物；來源的順序與取不到時的修法見 tools/bootstrap.sh 檔頭
sh deploy/build-rtcore.sh  # sp2-daemon（hub 唯一的執行器）；快取已有同一 key 的建置就不重建
npm run serve              # 本機 hub（emu）；啟動行印出網址，操作頁是 /control.html
```

之後的指令（跑測試、lint、推進 main、部署、實機）在 [`CLAUDE.md`](CLAUDE.md) §4；每個指令的完整說明（生成物、動作空間、Balance 評估、錄製、預覽）在 [`docs/workflow.md`](docs/workflow.md)；韌體建置在 [`docs/hardware/controller-g474.md`](docs/hardware/controller-g474.md) §8，燒錄只經 `tools/fw-flash.sh`（用法在檔頭）。

四個頁面，操作分開，各自一份場景：`/control.html`（操作頁，`/` 也轉到這裡）、`/replay.html`（回放）、`/script.html`（Routine 規劃）、`/agent.html`（agent 唯讀）。各頁的角色、常駐的 hub 與埠見 [`docs/entrypoints.md`](docs/entrypoints.md)，行為與 agent 頁的 API 見 [`docs/architecture.md`](docs/architecture.md)。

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

完整地圖見 [`CLAUDE.md`](CLAUDE.md) §6〈文件地圖〉（唯一地圖；`AGENTS.md` 是同一份）。

## 目錄地圖

根目錄每一項的用途與說明文件（與 `git ls-files | cut -d/ -f1 | sort -u` 一一對應）。原始碼的分層見 [`docs/architecture.md`](docs/architecture.md)。

| 項目 | 內容 | 說明 |
|---|---|---|
| `host/` | 唯一控制器 `host.server`：動詞表、模式、安全閘、校正、錄製、主機端的 `host.client` | [`architecture.md`](docs/architecture.md)（主機、實機與模擬機、停止） |
| `rtcore/` | Rust 硬即時控制核心工作區（`sp2-core`、`sp2-daemon`）：800 Hz 無鎖控制迴圈與單一實作核心 | [`architecture.md`](docs/architecture.md) |
| `web/` | 頁面（`agent.html` 唯讀、`control.html` 操作、`replay.html` 回放、`script.html` Routine 規劃）與其模組 | [`architecture.md`](docs/architecture.md)（介面、viewer、控制頁） |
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
| `evals/` | 評估：球的測試、擾動、接觸、錄製產生器（`evals/record.py`） | [`balance-limits.md`](docs/balance-limits.md)、[`workflow.md`](docs/workflow.md)（錄製） |
| `design/` | 軌跡研究（`design/motion/`，唯一留下的設計內容） | [`architecture.md`](docs/architecture.md)（模型建造）、`design/motion/README.md` |
| `cad/` | Shapr3D 匯出的 STEP 與設計參數（`simplified.step`、`full_gearbox.step`、`plate_design.json`、`hardware.json`）；只能重新匯出，不手改 | [`architecture.md`](docs/architecture.md)（真相源） |
| `bench/` | 台架量測的腳本與結果（`bench/results/<日期>-<研究>/`） | [`bringup.md`](docs/bringup.md)、[`geometric-identification.md`](docs/geometric-identification.md)、[`entrypoints.md`](docs/entrypoints.md)（bench/） |
| `firmware/` | G474 控制板韌體：C 核心（`firmware/g474/core`，模擬器與主機單元測試共用）、PlatformIO 建置、燒錄 | [`docs/hardware/controller-g474.md`](docs/hardware/controller-g474.md)、[`simulation.md`](docs/simulation.md) |
| `deploy/` | felix 部署與常駐服務：`deploy-felix.sh`、`sp2-host.sh`、`install.sh`、launchd 模板（`launchd/`） | [`entrypoints.md`](docs/entrypoints.md) |
| `tools/` | 建置與排程腳本：`run.sh`（重運算的送件；放哪台由 `jobdesk place` 決定）、`lane.sh`、`lint.sh`（推送閘）、`test-changed.sh`、`node-test.sh` | [`workflow.md`](docs/workflow.md)、[`compute.md`](docs/compute.md) |
| `tests/` | pytest（Python）與 node test（JS）；守衛與規則測試也在這裡 | [`workflow.md`](docs/workflow.md)（測試與推送閘） |
| `typings/` | 原生模組的型別 stub（mujoco 為生成物、coal 手寫），給 basedpyright 讀；內容約數萬行，不手改 | `typings/README.md` |
| `docs/` | 文檔：架構、機構、力學、模擬、實機、坑、硬體、過程紀錄 | 本頁〈文檔〉 |
| `.dependency-cruiser.cjs` | 代理頁（`agent.html`）的 import 規則：不得觸及 hwc 的 ui kit 與 `web/control/ui.js`（CLAUDE.md 鐵律 6） | [`architecture.md`](docs/architecture.md)（控制頁守衛）、`CLAUDE.md` |
| `.dependency-cruiser.control.cjs` | 控制頁的模組圖：`web/control` 無循環、視窗資料夾互不 import（`tools/lint.sh` 的 depcruise 步驟） | [`architecture.md`](docs/architecture.md)（控制頁守衛）、[`workflow.md`](docs/workflow.md)（推送閘） |
| `.github/` | CI 設定：`workflows/`（每個 workflow 的觸發與排程寫在它自己的 `on:`）、`dependabot.yml`、`codemap.toml`（地圖的 zone） | [`workflow.md`](docs/workflow.md)、[`compute.md`](docs/compute.md) |
| `.gitignore` | 不進版控的生成物與本地目錄（`cad/out/`、`web/assets/`、`.venv/`、`node_modules/`、`.pio/`） | [`workflow.md`](docs/workflow.md)（生成物） |
| `.gitattributes` | 生成檔的合併規則（`merge=regen`）；列出的檔與 `tools/regen.py` 的表一致（`tests/test_regen.py`） | [`workflow.md`](docs/workflow.md)（推送閘） |
| `.git-blame-ignore-revs` | `git blame` 略過的整 repo 格式化 commit（啟用方式在檔頭） | 本身 |
| `.jobdesk.toml` | 本 repo 對 jobdesk 的宣告：任務（`jobdesk tasks` 列出）與放置規則 | [`compute.md`](docs/compute.md) |
| `conftest.py` | pytest 只在 jobdesk 任務內跑的閘（CLAUDE.md 規則 3） | `CLAUDE.md` |
| `.python-version` | uv 使用的 Python 版本 | README〈快速開始〉（`uv sync`） |
| `rust-toolchain.toml` | Rust 硬即時核心鎖定的工具鏈版本與元件（`rustfmt`、`clippy`） | `rtcore/Cargo.toml` |
| `.basedpyright/` | basedpyright 的 baseline（`baseline.json`，只准縮） | [`workflow.md`](docs/workflow.md)（推送閘） |
| `.claude/` | 專案層 Claude Code 設定（`launch.json`：`twin` 預覽伺服器） | [`workflow.md`](docs/workflow.md)（伺服器、預覽） |
| `knip.json` | knip 的入口清單：未使用 export 檢查的 entry 點 | [`architecture.md`](docs/architecture.md)（守衛表）、[`workflow.md`](docs/workflow.md)（推送閘） |
| `tsconfig.json` | 前端 JS 的型別檢查設定（`checkJs`、`noEmit`） | [`workflow.md`](docs/workflow.md) |
| `tsconfig.strict.json` | web/ 的 strict 型別閘：列出的模組必須 strict 乾淨（`tools/strict_gate_js.py`，#160） | [`workflow.md`](docs/workflow.md)（推送閘） |
| `eslint.config.mjs`、`eslint-suppressions.json` | web/ 的函式大小與圈複雜度閘（ESLint flat config）；既有超標記在 suppressions，只准縮，不准加（`tools/lint.sh`） | [`workflow.md`](docs/workflow.md)（推送閘） |
| `package.json`、`package-lock.json` | npm 腳本（`build`、`assets`、`space`、`lint`、`test:changed`、`serve` 等）與前端依賴的鎖定檔 | [`workflow.md`](docs/workflow.md)（指令全表） |
| `pyproject.toml`、`uv.lock` | Python 專案定義、套件分層（importlinter）、basedpyright 設定、依賴鎖定（hwc 以 git rev 釘住） | [`workflow.md`](docs/workflow.md) |
| `AGENTS.md` | `CLAUDE.md` 的符號連結（同一份守則） | `CLAUDE.md` |
| `CLAUDE.md` | agent 的開發守則：鐵律、流程、文件地圖 | 本身 |
| `README.md` | 本頁：簡介、快速開始、現況、文檔與目錄地圖 | 本身 |
