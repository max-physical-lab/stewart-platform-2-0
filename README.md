# Stewart Platform 2.0

六軸 Stewart 平台的**第二代**：機構重新設計（減速箱 + 萬向節式腿部關節），從零開發。
目前的階段：**Phase 1 收尾**（使用者 2026-10-20 的三階段：1 前置準備：健康的 codebase、整理好的研究成果、成績好的 Balance／Catch／Return → 2 使用者組裝實機（含 bring-up、系統鑑別、模擬重擬合，[`docs/bringup.md`](docs/bringup.md)）→ 3 RL）。設計在 Shapr3D 裡完成，匯出 STEP 後自動抽出零件、命名、上色、量出關節軸；主機（Python）解 closed-form IK、認證動作空間、跑四個模式（Balance、Catch、Return、Rally）；MuJoCo plant 從馬達模擬到平台；瀏覽器只畫。

> 這是**全新的 repo**，跟 1.0（`MaxChen228/stewart-platform`：ESP32 韌體、Node server、sysid）沒有程式碼相依。1.0 留下的必要硬體知識已經搬到 [`docs/hardware/`](docs/hardware/README.md)。

![home pose](docs/process/22-cad-colors-and-finishes.jpg)

## 快速開始

```bash
uv sync                # Python 3.13 環境（build123d / OCP / numpy）
npm install            # 前端／viewer 依賴（three、typescript，鎖在 package-lock.json）
make -C firmware/g474 test  # G474 韌體 core 的主機單元測試（C99，無 HAL；build/fwtest）
npm run fw:build       # 建置 DRG ST-10 韌體（PlatformIO；package.json 寫死 ~/.platformio/penv/bin/pio，需先裝 PlatformIO 到該 venv）；燒錄見 firmware/g474/flash.sh
npm run assets         # 全部生成物，依序 build（STEP → model.glb/collision.npz/catalog/rig/stewart.xml/meshes，~2 min）→ servo（伺服擬合，space 的 envelope、contacts 建 Plant 時要讀 servo.json）→ space（關節與夥伴範圍、動作空間極值與 home、MJCF 極限、平衡器在 home 的傾斜上限、抬升／側移界、Return 打擊片、接觸對）→ delivery（F5 送達抖動）；重工作走 lane：`sh tools/lane.sh 6 npm run assets`（本機）或 `sh tools/felix-run.sh 6 HEAD 'npm run assets' web/assets design/out`（felix）；下列時間是舊 felix 6 workers 量測，約 ~60 min：space ~56 min、delivery ~3 min）；背景跑
npm run test:changed   # 合併閘：node 全部 + 距離 1 的 pytest（重的走雲端）；全套 npm test 不跑，除非使用者要求（規則 8）
npm run serve          # http://127.0.0.1:8710 → /control.html（你的操作頁）、/replay.html（回放頁）、/（agent 的唯讀頁）
```

三個頁面，操作分開，各自一份場景：

- **`/control.html`：Playground（使用者操作頁）**。常駐在 felix：`http://<felix>:8730/control.html`（位址：`deploy/endpoints.json`）。Python 主機（`npm run serve`）的操作面板：頁面經 WebSocket 送命令，控制全在主機。實體 = 機器回報的平台、半透明 = 目標；四種模式：Script（主機的腳本）、Stream（滑桿即時串流，主機整形成 800 Hz 曲柄角）、Move（設好目標後以單一速度參數跑 min-jerk 移動）、Balance（主機用相機自己平衡球）；深色儀表面板顯示追蹤誤差、每腿負載與轉速；碰撞檢查、零件顯示、拖曳轉視角與右下角視角方塊；元件依用途（控制、觀測、系統）外觀不同，數字跳動時欄位大小不變。見 [`docs/architecture.md`](docs/architecture.md#使用者操作頁controlhtml)。
- **`/replay.html`：回放頁**，播放錄製的模擬（`uv run python -m host.record` 產生，`design/out/runs/`），UI 只加在這頁與操作頁。
- **`/`：agent 頁**，純觀看，沒有任何互動元件，由 agent 透過 `window.twin.*` 或 URL（`?pose=0,0,20,5,0,0&view=-60,25,900&iso=legs/leg_0`）操作。API 見 [`docs/architecture.md`](docs/architecture.md#viewer唯讀由-agent-操作)。

## 現況

**四個模式（模擬機器，皆無 RL；數字附 95 % 信賴區間）**：每個數字的資料與重現指令見 [`docs/results.md`](docs/results.md)（`design/out/` 的索引）。

| 模式 | 標題數字 | 綁住它的 | 文檔 |
|---|---|---|---|
| Balance | 標稱 1000/1000 穩定；相機雜訊 2–4 px 991/1000（自適應濾波，逐幀截斷 4×；原 197）；延遲 80–145 ms 964/1000；延遲與雜訊皆 3× 948/1000；60 mm 擾動 0.46 s 回穩；風（持續負載）預設 1.23 m/s²（golf，物理 1.37；持續負載檢定 `balance/load.py`） | 2 Hz 桌面晃動 golf 雙峰 3.4／8 m/s²（球到盤緣，非能力） | [`balance-limits.md`](docs/balance-limits.md) |
| Catch | bring-up 校準後（水平 σ 0.023–0.05°）落下接住 golf 97.9–98.5 %、pingpong 97.6–97.9 %（1296 次／列）；拋接 vh 500 迎面 57 %、側向 38 % | 水平誤差（未校準 65 %）；4 m 落下的撞擊飽和 | [`catching-frontier.md`](docs/catching-frontier.md) |
| Return | 落點 ≤ 300 mm：今天的板下相機 0.332［0.297, 0.367］，邊緣魚眼（H1）0.554［0.518, 0.592］（720 球） | 打擊行程牆（motor_block × end_plate_a），不是感測 | [`return.md`](docs/return.md) |
| Rally | 網球對牆連續擊球：held-out 種子 2000–2049，49/50 回合達 300 擊（P(300 擊內失敗) ≤ 9.1 %，95 %），14 932 擊 0 驅動器違規 | 牆位（捲尺 ±5 mm 內主機自己學）與相機姿態（≤ ~0.25°）校準 | [`rally.md`](docs/rally.md) |

| 已完成 | 數值 / 說明 |
|---|---|
| STEP → 218 個零件、關節量測、closed-form IK（只在主機） | 軸線交會 < 0.01 mm；曲柄 68.80 mm、連桿 165.02 mm；六腿閉合 1e-6 mm |
| 動作空間：一份可行定義（IK、關節範圍、精確網格碰撞、1.5 mm 間隙、操作誤差球 1.5 mm），主機每個指令姿態先認證 | `space/`、`host/safety.py`；`motion_space.json` |
| 頂板重新設計、1:16 皮帶齒輪箱、SERVO42D 擬合模型 | [`mechanics.md`](docs/mechanics.md) |
| 馬達 → 平台完整模擬（主機 → USB → G474 → 伺服 → 齒輪箱 → MuJoCo） | 主機控制緒每 tick 上限 1.25 ms；Return 最慢 tick 中位 0.20 ms、p99 0.39 ms |
| 物理接觸：每個接觸代理都和其他所有代理碰撞，只排除有證明的對（`balance/through.py`）；斷電拖動腿不再互穿 | 236 次放開＋12 次拖動，最深 1.44 mm；指令軌跡零代理互碰（守衛測試）；代價 RTF ≥ 2.17×；MJX 待 phase 3（31 248 對） |
| Bring-up 校準與系統鑑別流程（隱藏真值的模擬驗證） | 水平殘差 0.023°；曲柄零點 14 次保持 0.112° rms；J0 誤差 4 %、kv 7 %；延遲 ≤ 0.03 ms；`ident/`、[`bringup.md`](docs/bringup.md) |
| 雲端運算（AWS Graviton 批次佇列、總花費上限） | [`compute.md`](docs/compute.md)；`sh tools/cloud-budget.sh` |
| 過程影像紀錄 | [`docs/process/`](docs/process/README.md) |

| 待使用者決定 |
|---|
| 硬體需求 H1–H7（[`bringup.md`](docs/bringup.md) §9）：H1 頂板邊緣三顆魚眼相機（Return 0.33 → 0.55）、H2 外參治具、H3 相機座剛性 0.1 mm／0.02°、H4 歸零（擋塊＋相機，不加硬體）、H5 斷電反驅測試、H6 敲擊測試、H7 相機延遲 ≤ 30 ms |
| Return 的打擊行程牆：要再多就得改機構（放寬 5／10／20 mm 多 5.6／8.3／12.8 % 可達格） |
| CAN 位址 ↔ 腿的對應與方向；任務工作空間大小（假設 ±25 mm、±15°、±20° yaw）；操作誤差 E（1.5 mm，實機要加歸零殘差） |
| 頂板新設計是否匯回 Shapr3D；相機板安裝方向與鏡頭 102° 的定義 |

## 文檔

- [`CLAUDE.md`](CLAUDE.md)：給 agent 的開發守則（`AGENTS.md` 是同一份）。
- [`docs/architecture.md`](docs/architecture.md)：pipeline、真相源、id 與命名、viewer API。
- [`docs/mechanism.md`](docs/mechanism.md)：拓撲、幾何、慣例、IK、已知特性。
- [`docs/mechanics.md`](docs/mechanics.md)：齒輪箱、伺服模型、平台力學與模擬、最佳化結論、待做實驗。
- [`docs/simulation.md`](docs/simulation.md)：MuJoCo 模型、驗證數據、佔位值。
- [`docs/results.md`](docs/results.md)：phase 1 結果索引（每個數字的資料目錄、重現指令、S3 歸檔）。
- [`docs/bringup.md`](docs/bringup.md)：實機 bring-up、校準、系統鑑別與硬體需求 H1–H7。
- [`docs/compute.md`](docs/compute.md)：雲端批次、lane、預算。
- [`docs/hardware/`](docs/hardware/README.md)：2.0 的硬體清單與待定項、1.0 實機教訓、SERVO42D/42ES CAN 手冊。
- [`docs/process/`](docs/process/README.md)：數位分身建構過程的截圖與結論。
