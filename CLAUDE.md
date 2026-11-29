# Stewart Platform 2.0 — Agent 守則

> `AGENTS.md` → 本檔（symlink）。只放規則與指標，細節在 `docs/`。先讀 [`architecture.md`](docs/architecture.md)、[`mechanism.md`](docs/mechanism.md)；要開哪個頁面／控制台／埠：[`entrypoints.md`](docs/entrypoints.md)。

## 身分：全新的 2.0

- 第二代 Stewart 平台，機構從零重新設計；產出 = Shapr3D STEP → Python CAD pipeline → three.js viewer（agent 唯讀頁、使用者操作頁、回放頁）+ 主機 closed-form IK。MANIFEST `stewart-platform-2-0`：state=dev，managed_on=main（oscar），category=hardware。
- **跟 1.0 無程式碼相依**（`~/project/max-physical-lab/stewart-platform`，GitHub `MaxChen228/stewart-platform`：ESP32 韌體、Node server、sysid）。**預設不讀 1.0**：知識已搬到 [`docs/hardware/`](docs/hardware/README.md)；查不到才回 1.0，查到補進 2.0 文檔。不照搬 1.0 的程式或常數（6-RSS、曲柄 73 mm；2.0 有減速箱、R-U-S、曲柄 68.8 mm），幾何從 CAD 量。
- **瀏覽器 viewer 與 FK 在 hw-console**（`~/project/max-physical-lab/hw-console`，uv 套件 `hwc`，Stewart 與 OpenMicroDuck 共用）：`web/shared` 的通用模組、`web/look` 的樣式與 stage、agent 頁的骨架（`hwc/agent.js`）、回放頁的骨架（`hwc/replay/page.js` `startReplay`、`player.js` 通用內插、`run.js` 檔檢查；錄製檔格式 `hwc.run/1` 在 `hwc/run.py`）、軌道相機（`hwc/operator/camera.js`）、樹狀 FK（`hwc/shared/kin/fk.js`）、舊 rig.json 的 adapter（`rigv1.js`）都在那裡，頁面經 importmap `hwc/` 引入；本 repo 只留 Stewart 的部分（setPose／inspect／simulate、球、頂板、`panes.css`、`gestui.css`、control／replay 的 Stewart 層：`web/replay/main.js` 把球、ghost、eyecam、plot 疊在 `startReplay` 的掛鉤上）。ws 服務骨架（lease、inbox、gate、access、gzip、qos、warming：`hwc.serve`）與 run／replay 格式和頁面（`hwc.run/1`、`hwc/web/replay`）也在 hw-console。改 viewer／FK／服務骨架／run 格式在 hw-console 做（commit＋push），再升 pin（`uv lock --upgrade-package hwc`；lock 只動 hwc 時 `test:changed` 只選宣告 `SELECTED_BY = ("hwc-dependency",)` 的測試）。**155 檔簽章 closure 不准動**（`tools/closure-guard.py`）。
- **馬達已定 MKS SERVO42D**（使用者 2026-10-18，不採用 42ES；減速比 16 由 `cad/full_gearbox.step` 定）；模擬一律用 42D 實測擬合模型。

## 鐵律

1. **Python 一律 `uv run`／`uv add`**，禁用 `python`/`python3`；Node 只跑 ESM 測試和靜態伺服。
2. **每個檔案 ≤ 300 行**，超過就拆模組。
3. **耗時操作一律背景**（build ~70 s、pytest 整合 ~25 s、任何 > ~10 s）。
4. **結構要親眼看過**：零件是什麼、怎麼連，必須在 viewer 隔離／上色渲染確認；只看特徵數據的結論標「未經目視確認」。
5. **過程影像全保存**：有意義的截圖依序存 `docs/process/NN-描述.jpg`（截圖一律 .jpg；繪圖模組產出的圖表為 .png），並在 `docs/process/README.md` 加一行（原檔 `mcp-Claude_Browser-blob-*.jpg` 在 tool-results）。
6. **三個頁面，操作分開**：agent 頁（`web/index.html` + `main.js` + hwc 的 `agent.js`）唯讀，不加按鈕、滑桿、OrbitControls、事件處理器，只經 `window.twin`／URL 參數操作；UI 只加在 `web/control.html`、`web/replay.html`；共用模組不加輸入處理。**控制只在主機 `host/`**，**頁面不跑 IK**，只依主機的關節向量組 FK（[全文](docs/workflow.md#鐵律全文claudemd-只留摘要)）。
7. **STEP 與生成物不准手改**：`cad/*.step` 只能由使用者從 Shapr3D 重匯（`simplified`、`arm`、`full_gearbox`；`608zz` 是供應商模型）；`web/assets/` 是 build 產物；幾何數字只取自 `rig.json`，JS 不寫死。
8. **分階段 commit，每次 commit／合併立刻 `git push`**（新 worktree 從 origin/main 切）。研究專案：LLM 審查為主，合併前只跑 `npm run lint` 與 `npm run test:changed`（[細節](docs/workflow.md#合併閘claudemd-規則-8)；新命中修掉，不塞 baseline；檢查器誤報才用帶理由的 `# noqa`／`# pyright: ignore`；不跑 `ruff format`）；行為不變的改寫另比軌跡雜湊；合併後背景派 agent review（`phased`），問題往前修，不回滾、不阻塞；不跑全套 `npm test`（除非使用者要求）。
9. **數據說話**：結論附量測值或渲染圖；不確定就說不確定。

## 日常流程

完整說明（時間、旗標、輸出、過期規則）：[`docs/workflow.md`](docs/workflow.md)。「背」＝背景跑。

| 指令 | 用途 |
|---|---|
| `npm run assets` | 背：build → servo → space → delivery（乾淨 checkout 測試前必跑）；逐階段 log 與心跳在 `design/out/stages/assets/`，`uv run python tools/stages.py status assets` 看進度，卡死（無輸出無 CPU 30 分）自動殺 |
| `npm run build` | 背：model.glb、MJCF、collision.npz |
| `npm run limits` | 每個關節單獨的幾何極限 |
| `npm run clearance` | 背：零件對的二維間隙表 |
| `npm run space` | 背：動作空間、home、平衡上限、接觸對（build 後必跑） |
| `npm run reach -- 0,-60,0,0,0,0` | 從零位走向姿態：停在哪、被誰擋 |
| `npm run collide -- 0,0,0,0,0,0` | 任意姿態的碰撞報告 |
| `npm run lint` | 合併閘：ruff + tsc + basedpyright（`lint:all` 查全部） |
| `npm run test:changed [-- <base> --remote]` | 合併閘：node 全部 + 距離 1 的 pytest |
| `npm test` | 全套；規則 8：不跑 |
| `sh tools/node-test.sh [--test-concurrency n] tests/<檔>.test.mjs` | 單跑 node 測試（頁面 import `hwc/…`：hw-console 的瀏覽器模組，要帶 resolver hook；`node --test` 直接跑會找不到） |
| `uv run python tools/closure-guard.py [--stamp-day]` | 動到 155 檔簽章 closure（rl/fit、host/delivery、space/limits、twin/build 及其 import）就失敗；只有 stamp day 才加旗標 |
| `npm run serve` | `host/server.py`：web/、`/ws`、`/api/`、`/runs/`；`-- --machine sim\|emu\|real:<dev>`（`[--scale S] [--log PATH]`）：非 sim 時這個行程擁有機器（host/reallive.py），頁面唯讀觀看、`claim` 後才能下指令（lease）|
| `uv run python -m host.client [--hub dev\|sim\|real\|emu:<port>\|URL] <動詞>`（`verbs` 列出全部） | 腳本／代理端：任何 hub 的 /ws 客戶端（同步 API `host.client.Client`；子命令由 `host/verbtable.py`／`routetable.py` 自動產生；租約動詞先 claim 並每 `hello.leaseRenewS` 續租，Stop 永不 claim；預設 dev，real 要字面 `--hub real`；租約規則 `host/leasing.py`） |
| `uv run python -m host.realsession --machine emu\|real:<dev> [--scale S] [--log PATH]` | 實機／模擬 G474 的 bring-up 主控台（`emu` = 實機那份 C 韌體 + plant + 驅動器模型，可注入故障；`sim` = Python 韌體，研究／RL 用）（headless；`real:` 要 `design/out/calibration.json`，[bringup §1.2](docs/bringup.md)） |
| `npm run servo` | 背：bench 數據 → servo.json |
| `npm run delivery` | 背：F5 送達抖動 → delivery.json |
| `npm run mech` | 背：傳動力學 → design/out/mech.json |
| `npm run sim -- sway:rate=800,skew=1` | 背：主機腳本跑在模擬機器 |
| `npm run battery` | 背：穩定性電池（擾動裕度、Bode） |
| `uv run python -m mech.plots`／`mech.servo_score`／`host.delivery_study` | 力學圖／伺服誤差／G474 送達比較 |
| `uv run python -m balance.validate`／`sensing`／`scenarios`／`montecarlo -n 200`／`fidelity` | 球平衡驗證／相機濾波／擾動／隨機擾動／撞擊 |
| `uv run python -m host.record [golf/flick …]` | 背：錄成回放檔（`/replay.html`）；實機／emu 的腳本錄製走 `host.client run excite --record NAME`（`host/realrecord.py`，同一種檔） |
| `uv run python -m returning.reach`；`sh tools/lane.sh 16 uv run python -m returning.bench -n 3` | Return 可達集；Monte Carlo |
| `npm run study`；`uv run python -m design.threshold`／`design.select`／`design.run <spec>`／`design.plot_method` | 背：設計掃描與規格驅動研究 |
| `uv run python -m twin.drawing` | 頂板 1:1 切割圖 |
| `uv run python -m rl.fit`／`rl.fidelity`；`sh tools/lane.sh 16 uv run python -m rl.train`／`rl.evaluate`；`rl.bench` | RL（phase 3，Balance）：擬合驅動（sysid 輸入一變就拒跑）→ 訓練 → 全機成對評估；env-steps/s（[`rl.md`](docs/rl.md)） |

- **Playground**＝使用者操作頁（`web/control.html`，網址仍是 `/control.html`）；之後一律稱 playground（使用者 2026-10-29）。**只在 felix 跑**，不吃 oscar 資源：launchd `com.stewart2.twin`，`http://100.118.39.104:8730/control.html`，服務 felix 的 `~/deploy/sp2-live`（main 的部署 worktree；`SP2_ALLOW` 放行 oscar 100.79.106.79）。更新＝在 felix 上把該 worktree 切到 origin/main、同步 `web/assets`、`uv sync --frozen`、`launchctl kickstart -k gui/$(id -u)/com.stewart2.twin`。
- **預覽**：agent 驗證才用 `preview_start` → `twin`（port 8710，oscar 本機，驗完就停）。worktree 的 session 別用 preview_start，背景跑 `uv run python -m host.server <port>`。截圖常落後一幀，等 ~1.5 s。
- **辨識零件**：`twin.colorize('legs/leg_0', 0.15)` + `twin.view(az, el, dist, [x,y,z])`。
- **CAD／相機更新、新零件類型**：流程在 [workflow](docs/workflow.md#伺服器預覽cad-更新)（使用者重匯 STEP → build → space；對位不過請使用者重匯，不在程式補偏移）。

## 運算資源

- **重的運算一律在 felix，不吃 oscar**（使用者 2026-10-29：oscar 是使用者正在用的筆電，agent 不准讓它卡）：`tools/run.sh` 從 oscar 起預設就送 felix（felix 滿了就在 felix 排隊，不回 oscar；dirty tree 以快照 commit 送過去；計時／serving 類也送 felix），oscar 的 lane 上限 4 槽（`SP2_OSCAR_SLOTS`）且 nice 19；oscar 上只留幾秒內結束的輕檢查（git、編輯、ruff／tsc、小 node 測試）。pytest、Monte Carlo、build／assets／space、RL、韌體建置一律 `sh tools/run.sh`（`npm run test:changed` 已經如此）。要在 oscar 自己跑（使用者明說才用）：`SP2_HEAVY_HERE=1`／`SP2_PLACE=local`、解除上限 `SP2_OSCAR_UNCAPPED=1`。
- **felix 是滿載、記憶體閘控的 lane**（使用者 2026-10-23：可 24 h 全載，只要記憶體不爆；舊文「oscar 與 felix 兩台」已被上一條取代）：載入模擬堆疊的 process（含單檔 pytest）一律 `sh tools/run.sh [-m GB] [-i 輸入] [-o 輸出] <n> <指令>`（參數同 `lane.sh`；本機放得下就是 lane.sh，否則自動送到放得下的那台 [已推的 commit、乾淨樹]，兩台都滿就排在要等的 GB 較少的那台；`--dry` 只印去處；槽 = 2·(RAM−4 GB)，可用記憶體 − n/2 GB ≥ 2 GB 才放行）；`tools/lane.sh` 仍是只排本機、`tools/felix-run.sh` 仍是手動指定 felix，`sh tools/where.sh` 看兩台。即時 `twin` 的家是 felix，現在停著。
- **雲端預設不用**，留給正式 RL 階段（使用者 2026-10-23）：要用才設 `SP2_CLOUD=1`（lane／test:changed）或直接 `cloud-run.sh`／`cloud-batch.sh`；預算是**總花費**的手動上限（`sh tools/cloud-budget.sh` 查／`set`／`refresh`），不要預先開箱。
- 計時：`SP2_LOCAL=1 sh tools/rtf.sh <cmd>`（等安靜機器）；小改動的速度 A/B 用 `host.perfab`，動作空間（FAST 牆、網格測試）的 A/B 與判定雜湊用 `space.wallab`。
- **Agent 與 session 不准停／終止 lane 箱**（不跑 `cloud-up.sh --down|--terminate|--force`、不直接 aws stop/terminate）：只有閒置看門狗與 `cloud-batch run` 的收尾能停；停著的 lane 箱由 lane／batch 自動開回來，不另開新箱（細節〈箱子的生命週期〉）。
- 細節（槽數、記憶體閘、felix、cloud-*）：[`docs/compute.md`](docs/compute.md)。

## 已踩過的坑

每條一行規則；原因、數字、守住它的測試見 [`docs/pitfalls.md`](docs/pitfalls.md)（依下列主題分組，連結即錨點）。

**[CAD / STEP / viewer](docs/pitfalls.md#cad-step)**
- GLTFLoader 刪 node 名的 `. [ ] : /` 與空白；part id 用 `-`/`#`，階層名只放 `catalog.json`。
- 不用 build123d `import_step`（丟顏色、弄亂名稱），用 `twin/step_parts.py` 直讀 OCAF。
- Shapr3D 的 `COMPOUND`/`SOLID` 視同未命名，同名實例的 ` (n)` 後綴比對時去掉。
- OCCT `Quantity_Color` 是線性 RGB，寫 hex 前轉 sRGB。
- GLB id 掛在實例的 component label；網格用 `RWGltf_CafWriter` + `SetMergeFaces`。
- Three r160 切換 `material.transparent` 後要 `needsUpdate = true`。
- 奇數腿馬達座是鏡像件，配準要允許反射。
- 皮帶輪軸用離質心最近的圓柱軸，不用質心。
- 齒輪箱內部件 `collide: false`，只有輸出輪參與；`extend()` 跳過 `drive/`。
- 細三角形內部可能比頂點離碰撞網格更遠：slack 用 `twin/nbpieces.py` 的凸葉證明，不用頂點取樣（[#](docs/pitfalls.md#fine-interior)）；OCCT 環面細分角度小反而差（[#](docs/pitfalls.md#occt-torus-angle)）。

**[幾何與動作空間](docs/pitfalls.md#space-proofs)**
- 幾何不要先四捨五入再算，只在寫 JSON 時取位數。
- JSON 的取整點彼此不一致：`rodLen`、`pivot` 從關節點重新推導。
- CAD 擺放不等於組裝：物理約束用 `twin/mating.py` 求，不信 CAD 擺位。
- 頂板的孔不能單獨分組，只能由鎖合結果決定（`rig.json` `legs[i].plate_holes`）。
- 碰撞的「設計接觸」＝同腿關節軸承區（半徑 14 mm、軸向 ±55 mm）內。
- 動作空間的判定不能依查詢歷史；記憶只准省工，每條捷徑要有重算也會過的證明（`space/probe.py`）。
- 誤差球上取最小值的量要逐項讀、逐項取下降界（含曲率），別只看極點。
- 改了會讓同輸入算出不同 `motion_space.json` 的程式：`SEARCH`（`space/space.py`）加一，再跑 `npm run space`。

**[碰撞](docs/pitfalls.md#collision)**
- 不用距離查詢做 conservative advancement。
- 距離查詢只在 margin 上做（布林查詢）；要下界用凸包 slab（`space/probe.py`、`space/drift.py`）。
- 對齊座標軸的 BVH 包圍盒在歪放零件上失效：用有向盒 `BVHModelOBBRSS`；先逐對量測。
- coal 的 `Contact.penetration_depth` 在網格上不能用，改 `space/depth.py`（只在淺時單調）。
- 憑證網格（`cV`、`cF`）只能連同 eps 用（base + eps_i + eps_k）；`nbscreen` 與網格精算用碰撞網格。
- 一對的 slack 是兩件各自最大 slack 的**和**（上限 SLACK），不是取大；self 對不加。
- 網格距離比 margin 一律經 `on_meshes(margin, slack)`；規則改了 `SLACK_RULE` 加一。

**[numba](docs/pitfalls.md#numba)**
- numba 核心不用 `@`、不在迴圈配置小陣列；coal 不釋放 GIL，平行用行程；核心模組先呼叫 `fresh(__file__)`（`source/jitcache.py`）。
- 改寫判定鏈成 numba 時，連加法的結合順序都照抄。
- 重現 numpy 的位元要照 numpy 實際的做法（fma 鏈、跨步 view、sincos 併呼叫）不是照字面。
- `CrankIK.forward` 的 chord 讓結果在 tol 內依呼叫歷史而變：要跨行程逐位元一致（tick 對 worker）用 `chord=False`（[#](docs/pitfalls.md#fk-chord-history)）。

**[MuJoCo 與 plant](docs/pitfalls.md#mujoco)**
- 物理模型不含 visual meshes：group 2 幾何從 `plant.visual` 拿，別加回。
- 模型要能批次（RL、MJX）就不准有逐步 Python。現行模型 rollout 可批次、MJX 不行（全動態接觸 31 248 對，MJX 沒有 broadphase）：已知的第 3 階段項目（可證明的修剪＋靜態 pair 清單），不是沒注意到的衝突。
- 接觸代理自己長大 PAD、geom margin 0（`twin/proxies.py` `CONTACT`；沒有 `<pair>`），tol 用 Hausdorff 判。
- 接觸一律動態（代理位元 DYN）；排除要有證明（剛性同體或單一關節的掃描表，`balance/through.py` `apart`），不宣告「見過才配對」的 pair（[#](docs/pitfalls.md#contact-proxy-dynamic)）。
- 一個胖凸包當代理會在網格相距的姿態互穿：先量凸包／零件體積比，> 2 要切（`Rule.split`／`Rule.axis`）或以認證姿態的最小間隙驗後標 `fat_ok`，否則 build 拒絕（[#](docs/pitfalls.md#contact-proxy)）。
- plant 是多速率：讀現在的走 `p.view()`，Python 寫狀態前先 `p.flush()`。
- 球撞頂板的切向不用 MuJoCo 的軟接觸摩擦（它用 restitution 的阻尼，固定去掉一部分滑動）：走 `balance/impact.py` 的事件映射，別調 solreffriction（[#](docs/pitfalls.md#impact-friction)）。
- 轉矩統計不從 1 ms log 取（混疊），用 `mech/rigid.py`／`mech/machine.py` 逐步算。
- 絕對轉矩數字 ∝ 假設的 J0；伺服 acc>0 只驗證到 5 Hz（[#](docs/pitfalls.md#servo-j0)）。

**[跨平台](docs/pitfalls.md#cross-platform-group)**
- 專案不依賴 macOS，平台差只在浮點最後一位（OCC 網格化例外：跨機頂點數會不同，見 `docs/pitfalls.md#tessellation-platform`）：測試只用容差／同機 A/B／per-platform golden（缺 golden 失敗不 skip）；腳本走 `tools/plat.sh`，不直接呼叫 `nproc`／`sysctl`／`stat -f`。

**[運算](docs/pitfalls.md#compute-group)**
- `lane.sh -m` 要用量到的 RSS（`/usr/bin/time -l`）不要猜：lane 收 max(宣告, 實測 RSS)，看門狗會 SIGSTOP 最新工作；放行時的「可用記憶體」看不到事後成長（[#](docs/pitfalls.md#lane-underdeclared)）。

**[雲端](docs/pitfalls.md#cloud)**
- lane 回拉不覆寫「出貨後改過」的本地檔（以內容比對出貨快照，不看 mtime），產物改放 `design/out/cloud/<short>/`；下一個 lane 會等前一個的背景 pull 結束並轉述它保留了哪些檔（[#](docs/pitfalls.md#lane-pull-tie)）。

## 待使用者決定（只有這類才問）

CAN 位址 ↔ 腿的對應與方向、任務工作空間的大小（假設 ±25 mm、傾斜 ±15°、yaw ±20°，以零位為中心；要不要改以 home 為中心、連帶重選頂板）、是否把頂板新設計（`cad/out/moving_plate.step`）匯回 Shapr3D、相機板在 CAD 中沒有固定件（PCB 頂面距 center_ring 底 1.0 mm）、相機鏡頭 102° 是對角還是水平、相機板安裝方向（4:3 長邊朝向）、操作誤差 E（`space/error.py` `ERR`：1.5 mm、ρ 150，取模擬追蹤誤差；實機要加歸零殘差）。其餘依最佳實踐自己決定，事後簡報。

## 文檔地圖

| 檔案 | 內容 |
|---|---|
| [`README.md`](README.md) | 簡介、快速開始、現況 |
| [`docs/architecture.md`](docs/architecture.md) | pipeline、真相源、id/命名、viewer API |
| [`docs/mechanism.md`](docs/mechanism.md) | 關節拓撲、幾何、慣例、IK |
| [`docs/mechanics.md`](docs/mechanics.md) | 齒輪箱、SERVO42D 模型、力學、最佳化 |
| [`docs/simulation.md`](docs/simulation.md) | MuJoCo 模型、驗證、**佔位值清單**、plant |
| [`docs/results.md`](docs/results.md) | **Phase 1 結果索引**：每個數字的資料（`design/out/`）、重現指令、S3 歸檔 |
| [`docs/balance-limits.md`](docs/balance-limits.md) | Balance 極限：指標（`host/limits.py`）、基準、試過沒進的 |
| [`docs/catching.md`](docs/catching.md) | Catch 模式 |
| [`docs/catching-frontier.md`](docs/catching-frontier.md) | Catch 的前緣：可接集合、綁住它的（水平誤差、飽和）、側滑與轉向、配對 Monte Carlo 的數字 |
| [`docs/return.md`](docs/return.md) | Return 模式：撞擊律、打擊面、規劃器 |
| [`docs/rally.md`](docs/rally.md) | Wall rally：網球對牆連續擊球——牆的事件映射、週期軌道與 deadbeat、牆位篩選、閉環 Monte Carlo、敏感度與需要的校準 |
| [`docs/rl.md`](docs/rl.md) | RL 第一輪（Balance）結論：為何不贏 LQR、傾斜上限與安全餘量、可重用的驅動模型／oracle／基準 |
| [`docs/impulse-singularity.md`](docs/impulse-singularity.md) | 錘擊響應、驅動器模態、失效門檻、Type-2 奇異地圖與建議的條件邊際 |
| [`docs/workflow.md`](docs/workflow.md) | 指令全說明、合併閘、預覽、CAD 更新 |
| [`docs/compute.md`](docs/compute.md) | lane、雲端、cloud-batch、rtf.sh、felix 歷史 |
| [`docs/pitfalls.md`](docs/pitfalls.md) | 坑的原因與數字（依主題分組） |
| [`docs/bringup.md`](docs/bringup.md) | 實機 bring-up、校準、系統鑑別（`ident/`）與硬體需求 H1–H7 |
| [`docs/hardware/README.md`](docs/hardware/README.md) | 硬體清單、待定項、手冊索引 |
| [`docs/hardware/g474-delivery.md`](docs/hardware/g474-delivery.md) | G474 F5 送達韌體規格 |
| [`docs/hardware/camera.md`](docs/hardware/camera.md) | 相機規格、折射、視覺管線（`vision/`：捕捉、偵測、`--camera`、H7 量測、合成精度） |
| [`docs/hardware/extcam.md`](docs/hardware/extcam.md) | 頂板邊緣三顆外部相機：模型、驗證、佈局研究、慣量與間隙、接縫 |
| [`docs/hardware/lessons-from-1.0.md`](docs/hardware/lessons-from-1.0.md) | **碰硬體前必讀**：CAN、vFOC、安全紀律 |
| [`docs/hardware/servo42d-model.md`](docs/hardware/servo42d-model.md) | SERVO42D 實測行為模型（bench 量測；與手冊衝突以它為準） |
| [`docs/process/`](docs/process/README.md) | 建構過程截圖與結論 |
