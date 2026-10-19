# Stewart Platform 2.0

六軸 Stewart 平台的**第二代**：機構重新設計（減速箱 + 萬向節式腿部關節），從零開發。
目前的階段：**由 CAD 建立可動的數位分身，並從馬達模擬到平台**。設計在 Shapr3D 裡完成，匯出 STEP 後，自動抽出零件、命名、上色，量出關節軸，再由主機（Python）的 closed-form 逆運動學解出關節，在瀏覽器中畫出整台平台。

> 這是**全新的 repo**，跟 1.0（`MaxChen228/stewart-platform`：ESP32 韌體、Node server、sysid）沒有程式碼相依。1.0 留下的必要硬體知識已經搬到 [`docs/hardware/`](docs/hardware/README.md)。

![home pose](docs/process/22-cad-colors-and-finishes.jpg)

## 快速開始

```bash
uv sync                # Python 3.13 環境（build123d / OCP / numpy）
npm run assets         # 全部生成物，依序 build（STEP → model.glb/collision.npz/catalog/rig/stewart.xml/meshes，~2 min）→ servo（伺服擬合，space 的 envelope、contacts 建 Plant 時要讀 servo.json）→ space（關節與夥伴範圍、動作空間極值與 home、MJCF 極限、平衡器在 home 的傾斜上限、接觸對）→ delivery（F5 送達抖動）；重工作走雲端：`bash tools/cloud-run.sh HEAD 'npm run assets' web/assets design/out`（felix 已退役；下列時間是舊 felix 6 workers 量測，約 ~60 min：space ~56 min、delivery ~3 min）；背景跑
npm test               # pytest（含整份 STEP 的整合測試）+ node --test（頁面的 JS：運動學、控制頁）
npm run serve          # http://127.0.0.1:8710 → /control.html（你的操作頁）、/replay.html（回放頁）、/（agent 的唯讀頁）
```

三個頁面，操作分開，各自一份場景：

- **`/control.html`：使用者操作頁**。Python 主機（`npm run serve`）的操作面板：頁面經 WebSocket 送命令，控制全在主機。實體 = 機器回報的平台、半透明 = 目標；四種模式：Script（主機的腳本）、Stream（滑桿即時串流，主機整形成 800 Hz 曲柄角）、Move（設好目標後以單一速度參數跑 min-jerk 移動）、Balance（主機用相機自己平衡球）；深色儀表面板顯示追蹤誤差、每腿負載與轉速；碰撞檢查、零件顯示、拖曳轉視角與右下角視角方塊；元件依用途（控制、觀測、系統）外觀不同，數字跳動時欄位大小不變。見 [`docs/architecture.md`](docs/architecture.md#使用者操作頁controlhtml)。
- **`/replay.html`：回放頁**，播放錄製的模擬（`uv run python -m host.record` 產生，`design/out/runs/`），UI 只加在這頁與操作頁。
- **`/`：agent 頁**，純觀看，沒有任何互動元件，由 agent 透過 `window.twin.*` 或 URL（`?pose=0,0,20,5,0,0&view=-60,25,900&iso=legs/leg_0`）操作。API 見 [`docs/architecture.md`](docs/architecture.md#viewer唯讀由-agent-操作)。

## 現況

| 已完成 | 數值 / 說明 |
|---|---|
| STEP → 218 個零件（主體 212 + 相機 6），全部有階層名、CAD 色、表面處理 | `frame/`、`legs/leg_0..5/…`、`platform/`；規則不命中就 build 失敗 |
| 從幾何量出關節 | 每腿 6 軸（A 主動 + 5 被動），軸線交會誤差 < 0.01 mm；曲柄 68.80 mm、連桿 165.02 mm |
| closed-form IK + 分支追蹤（只在主機：`space/ik.py`、`space/platform.py`；頁面不跑 IK，依主機的關節向量畫） | 六腿閉合驗證：位置 1e-6 mm、旋轉 1e-5 rad；連續性測試（`tests/test_space_platform.py`） |
| 頂座鎖上頂板（螺栓孔約束） | 殘差 0 mm；R3 垂直 |
| 零件級碰撞偵測 + 關節極限 + 視覺檢查（主機的 Python 碰撞器回答，頁面只畫；熱圖 numba，0.2–1.3 s） | `await twin.inspect(pose)`、`npm run collide`、`npm run limits` |
| 動作空間：一份可行定義（IK、關節與夥伴範圍、零件碰撞、1.5 mm 間隙；機器的：操作誤差球 e 1.5 mm 內每個姿態都要可行），所有消費端共用 | `space/`（Python：coal 精確網格、numba IK，判定與查詢歷史無關；主機的安全閘經 `twin/space.py`）；`npm run reach -- <pose>`；各軸極值與曲柄包絡 `motion_space.json`，MJCF 的 R1 range 與 ctrlrange；頁面的碰撞檢視與熱圖問主機（`host/inspect.py`）；設計研究（`design/`）也用它；見 [`docs/architecture.md`](docs/architecture.md#動作空間的-python-實作space) |
| 頂板重新設計（原設計同對腿在 home 互撞） | r=117.5 mm、β=8.9°、曲柄延伸 e=5 mm（做在重畫的 hub 裡，`cad/crank_hub.step`）、頂板 Ø280（工廠規格）：最小的無碰撞 β（剛性最高，間隙 ≥1.5 mm；0.1°、212 條射線確認），剛性為 β=29° 設計的 ×7.5 / ×6.8、最差方向工作空間 0.52；選法與數字見 [`docs/mechanics.md`](docs/mechanics.md) §5；STEP：`cad/out/moving_plate.step`；1:1 切割圖：`cad/out/moving_plate.pdf` |
| 1:16 皮帶齒輪箱裝上六腿 | 由 `cad/full_gearbox.step` 量出 GT2 20→80→20→80、中心距 60 mm；奇數腿鏡像；viewer 中馬達輪 16×、中間軸 4× 跟著曲柄轉 |
| SERVO42D 位置模式模型 | 擬合空載＋列印負載 n = 0 的步階與正弦串流（相對 RMS 6.5 %；n = 0 串流 0.49°、增益誤差 ≤ 0.05），轉矩尺度由負載 bench 原始數據算出 → `web/assets/servo.json`；20 個資料集的誤差 `mech/servo_score.py` |
| 馬達 → 平台完整模擬 | 主機腳本 → USB → G474 → 六顆時脈化伺服 → 齒輪箱 → MuJoCo plant；`npm run sim`（`mech/sim.py`）與 agent 頁 `twin.simulate('sway')`、control 頁都是同一台模擬機器；結論見 [`docs/mechanics.md`](docs/mechanics.md) |
| MuJoCo 物理模型（`stewart.xml`） | 伺服跟 IK 曲柄角、關重力：平台誤差 ≤ 1e-9 mm；質量與致動器是佔位值，見 [`docs/simulation.md`](docs/simulation.md) |
| 過程影像紀錄 | [`docs/process/`](docs/process/README.md) |

| 未決（多數需要使用者決定，見 [`docs/hardware/README.md`](docs/hardware/README.md)） |
|---|
| CAN 位址 ↔ 腿的對應（馬達已定 SERVO42D、控制器已定 STM32G474，2026-10-17） |
| 曲柄在任務盒內擺動 −34.3°…+34.6°（整個動作空間到 ±142°，`docs/mechanics.md`），超出單圈編碼器在 N=16 下的唯一範圍 ±11.25° → 需要多圈或歸零方案 |
| 轉子慣量 J0 與負載下轉矩上限（絕對轉矩數字的唯一主要未知，實驗 E1） |
| 任務工作空間的大小（目前假設 ±25 mm、±15° 傾斜、±20° yaw） |
| 工作空間邊界：現行頂板只剩 R1 關節極限（`crank_yoke` 夾具 ↔ 連桿端板）擋住，最差方向到任務空間的 0.52；要更大只能拿剛性換（[`docs/mechanics.md`](docs/mechanics.md) §5 門檻外的設計），或放寬 R1（腿部零件，不在頂板範圍內） |
| Type-II 奇異面的完整分布、減速箱背隙 |

## 文檔

- [`CLAUDE.md`](CLAUDE.md)：給 agent 的開發守則（`AGENTS.md` 是同一份）。
- [`docs/architecture.md`](docs/architecture.md)：pipeline、真相源、id 與命名、viewer API。
- [`docs/mechanism.md`](docs/mechanism.md)：拓撲、幾何、慣例、IK、已知特性。
- [`docs/mechanics.md`](docs/mechanics.md)：齒輪箱、伺服模型、平台力學與模擬、最佳化結論、待做實驗。
- [`docs/simulation.md`](docs/simulation.md)：MuJoCo 模型、驗證數據、佔位值。
- [`docs/hardware/`](docs/hardware/README.md)：2.0 的硬體清單與待定項、1.0 實機教訓、SERVO42D/42ES CAN 手冊。
- [`docs/process/`](docs/process/README.md)：數位分身建構過程的截圖與結論。
