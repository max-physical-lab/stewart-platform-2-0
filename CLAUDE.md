# Stewart Platform 2.0 — Agent 守則

> `AGENTS.md` → 本檔（symlink）。只放規則與指標，細節在 `docs/`。先讀 [`architecture.md`](docs/architecture.md)、[`mechanism.md`](docs/mechanism.md)；要開哪個頁面／控制台／埠：[`entrypoints.md`](docs/entrypoints.md)。

## 身分：全新的 2.0

- 第二代 Stewart 平台，機構從零重新設計；產出 = Shapr3D STEP → Python CAD pipeline → three.js viewer（agent 唯讀頁、使用者操作頁、回放頁）+ 主機 closed-form IK。MANIFEST `stewart-platform-2-0`：state=dev，managed_on=main（oscar），category=hardware。
- **跟 1.0 無程式碼相依**（`~/project/max-physical-lab/stewart-platform`，GitHub `MaxChen228/stewart-platform`：ESP32 韌體、Node server、sysid）。**預設不讀 1.0**：知識已搬到 [`docs/hardware/`](docs/hardware/README.md)；查不到才回 1.0，查到補進 2.0 文檔。不照搬 1.0 的程式或常數（6-RSS、曲柄 73 mm；2.0 有減速箱、R-U-S、建置曲柄 108.6 mm，CAD 原為 68.8 mm），幾何從 CAD 量。
- **瀏覽器 viewer 與 FK 在 hw-console**（`~/project/max-physical-lab/hw-console`，uv 套件 `hwc`，Stewart 與 OpenMicroDuck 共用）：`web/shared` 的通用模組、`web/look` 的樣式與 stage、agent 頁的骨架（`hwc/web/agent.js`）、回放頁的骨架（`hwc/web/replay/page.js` `startReplay`、`player.js` 通用內插、`run.js` 檔檢查；錄製檔格式 `hwc.run/1` 在 `hwc/run.py`）、軌道相機（`hwc/web/operator/camera.js`）、樹狀 FK（`hwc/web/shared/kin/fk.js`）、舊 rig.json 的 adapter（`rigv1.js`）都在那裡，頁面經 importmap `hwc/` 引入；本 repo 只留 Stewart 的部分（setPose／inspect／simulate、球、頂板、`panes.css`、`gestui.css`、control／replay 的 Stewart 層：`web/replay/main.js` 把球、ghost、eyecam、plot 疊在 `startReplay` 的掛鉤上）。ws 服務骨架（lease、inbox、gate、access、gzip、qos、warming：`hwc.serve`）與 run／replay 格式和頁面（`hwc.run/1`、`hwc/web/replay`）也在 hw-console。運維原語也在 hw-console 的 `hwc.ops`（`hwc/ops/`：原子寫檔、行程群組、單一擁有者便條、結構化日誌、端點表 `hwc.ops/1`、部署閘 `deploygate.py`、`--check` 執行器 `preflight.py`；服務退出碼契約 `hwc/serve/lifecycle.py`；`/api/deploy`、`/api/hubs` 在 `hwc/serve/{deployinfo,hubs}.py`）：本 repo 的 `core/durable.py`、`core/proc.py`、`core/owner.py`、`core/paths.py`（端點表與 state 路徑）、`host/jsonlog.py`、`host/tools/{deployinfo,hubs,deploygate,preflight}.py`（只留 Stewart 的：機器／校準／assets 事實、`camd` 閘規則、rig／相機／校準檢查）是薄轉接，import 路徑不變（端點表 `deploy/ops.json`（schema `hwc.ops/1`，hw-console 驗）是本 repo 的檔；`deploy/*.sh`、`tools/{plat,lockf,felix-lib}.sh` 是 hw-console `hwc/ops/sh/` 運維工具的薄殼（`tools/plat.sh` 是找這些工具的唯一處，`.hwc-ops/` 是隨 lane 檔送到另一台 Mac 的副本），Stewart 自己的步驟在 `deploy/hooks/{env,launch,install}.sh`）。改 viewer／FK／服務骨架／run 格式在 hw-console 做（commit＋push），再升 pin（`uv lock --upgrade-package hwc`；lock 只動 hwc 時 `test:changed` 只選宣告 `SELECTED_BY = ("hwc-dependency",)` 的測試）。
- **馬達已定 MKS SERVO42D**（使用者 2026-10-18，不採用 42ES；減速比 16 由 `cad/full_gearbox.step` 定）；模擬一律用 42D 實測擬合模型。

## 鐵律

1. **Python 一律 `uv run`／`uv add`**，禁用 `python`/`python3`；Node 只跑 ESM 測試和靜態伺服。
2. **模組依職責拆分（`.py` 以 AST 語句數警示、不設物理行硬上限）**：一個模組一個職責；不為湊行數把一個類拆成共享隱藏狀態的 mixin（同一狀態的方法留在同一檔）。
3. **耗時操作一律背景**（build 6–9 min（5 次 stage log：366–521 s，中位 463 s）、pytest 整合 ~25 s、任何 > ~10 s）。
4. **結構要親眼看過**：零件是什麼、怎麼連，必須在 viewer 隔離／上色渲染確認；只看特徵數據的結論標「未經目視確認」。
5. **過程影像全保存**：有意義的截圖依序存 `docs/process/NN-描述.jpg`（截圖一律 .jpg；繪圖模組產出的圖表為 .png），並在 `docs/process/README.md` 加一行（原檔 `mcp-Claude_Browser-blob-*.jpg` 在 tool-results）。
6. **四個頁面，操作分開**：agent 頁（`web/agent.html` + `main.js` + hwc 的 `agent.js`）唯讀，不加按鈕、滑桿、OrbitControls、事件處理器，只經 `window.twin`／URL 參數操作；UI 只加在 `web/control.html`、`web/replay.html`、`web/script.html`（Routine 規劃頁，程式在 `web/control/script/`，只做動作生成（編譯、存檔、載入、刪除）與兩台機器錄下的 run 資料管理（標 emu／real：列表、看、下載、刪），**不下令給任何機器、不用租約、不看電源**——跑動作是 control.html 的 Script 卡；與 control.html 共用 `link.js`、gate、`cmd`，一樣只送動詞列的命令、畫主機回報的東西）；共用模組不加輸入處理。**控制只在主機 `host/`**，**頁面不跑 IK**，只依主機的關節向量組 FK（[全文](docs/workflow.md#鐵律全文claudemd-只留摘要)）。
7. **STEP 與生成物不准手改**：`cad/*.step` 只能由使用者從 Shapr3D 重匯（`simplified`、`arm`、`full_gearbox`；`608zz` 是供應商模型）；`web/assets/` 是 build 產物；幾何數字只取自 `rig.json`，JS 不寫死。
8. **分階段 commit，每個 commit 立刻用 `jobdesk land` 併進 main（2026-12-14 起，進 main 的唯一入口）**：commit 後在自己的 checkout 跑 `jobdesk land`（背景跑，等它回答），不要自己 `git push` 到 main，也不必先 rebase、regen 或 lint；退出碼 0＝已在 origin/main（之後 `git pull --rebase`），1＝退回（照輸出修好、commit、再 land），75＝佇列本身出錯（再跑一次）；細節見 `docs/workflow.md`（合併佇列）。可在分支或 worktree 上做（新 worktree 從 origin/main 切）；land 完刪掉分支與 worktree（本機與遠端），main 是唯一長存的分支，oscar、felix、GitHub 保持同步（使用者 2026-11-30 要的是這個終態，不是禁止開分支）。共用 checkout 時用 `git commit --only -- <paths>`。**先整合、部署，再測試（使用者 2026-12-07）**：唯一的閘是 `jobdesk lint`（ruff 等靜態檢查），由 `jobdesk land` 對整疊執行（手動推送的例外規則見 `docs/workflow.md`〈推送閘〉）；過了就合併、部署，`npm run test:changed`、CI 與 review 在後面跑，找到的問題整理後往前修，不擋合併與部署，需要人或執行期狀態的閘一律視為 bug 拿掉（[細節](docs/workflow.md#推送閘claudemd-規則-8)；新命中修掉，不塞 baseline；檢查器誤報才用帶理由的 `# noqa`／`# pyright: ignore`；所有 .py 檔都要通過 `ruff format --check`（lint 查整個 repo，2026-12-07 已整個 repo 格式化一次；line-length 160 見 pyproject.toml、ADR-0017；#158））；行為不變的改寫另比軌跡雜湊；review（`phased`）在合併後背景跑，問題往前修，不回滾、不阻塞；不跑全套 `npm test`（除非使用者要求）。
9. **數據說話**：結論附量測值或渲染圖；不確定就說不確定。
10. **pose 控制只有三類入口**：即時（`stream`、`balance`）、`move`（含 `park`）、`script`（先編譯軌跡）。要讓機器動的新功能接到這三類的動詞上；不自寫驅動腳本、不直接改 `host.mode`。安裝點清單與唯一例外的理由在 `tests/test_one_implementation.py` `MOTION_INSTALLS`，守門會擋新繞道。

## 日常流程

完整說明（時間、旗標、輸出、過期規則）：[`docs/workflow.md`](docs/workflow.md)。「背」＝背景跑。

| 指令 | 用途 |
|---|---|
| `npm run assets` | 背：build → servo → space → delivery（乾淨 checkout 測試前必跑；`uv run python tools/stages.py status assets` 看進度） |
| `npm run build`／`space`／`limits`／`clearance`／`reach`／`collide` | 資產與動作空間（[workflow](docs/workflow.md)） |
| `npm run lint`、`npm run test:changed` | lint 是唯一的閘；test:changed 在合併、部署後跑（規則 8）；`npm test` 全套不跑 |
| `npm run serve [-- --machine emu\|real:<dev>]` | `host.server`：唯一擁有機器的行程（預設 emu）；頁面要先 `claim` 租約 |
| `uv run python -m host.client [--hub dev\|sim\|real\|emu:<port>\|URL] <動詞>` | 腳本、代理與實機 bring-up 的客戶端（[bringup §1.2](docs/bringup.md)）；`verbs` 列出全部動詞（由 `host/contract/verbtable.py` 產生） |
| `jobdesk real -- sh <腳本>`／`jobdesk real --id NAME` | 實機要排隊：權杖＝控制權；互動式在取得持有時回來並印 `export SP2_HOLD=NAME`，用完 `jobdesk kill <id>`（[compute](docs/compute.md#實機realjobdesk-real)） |
| `host.client --hub real power enable` → `mode balance --secs N --record NAME` → `park` | 一次實機平衡試驗：client 持租約到結束並印判定與檢查值；試驗自動錄影（`~/sp2-state/board/NAME/`）。不另寫 trial 腳本 |
| `SP2_STATE_DIR=~/sp2-state uv run python -m bench.ballrun NAME -o DIR` | 事後分析（在 felix；也可直接給 tape 路徑）：球到中心距離、每次擾動與回正、偵測跳點、圖、逐幀標註影片（影片與 tape 由資料自動對時） |

其餘指令（servo、delivery、balance 驗證、錄製、頂板圖、單跑 node 測試）與旗標：[`docs/workflow.md`](docs/workflow.md)。

- **Playground**＝使用者操作頁 `web/control.html`（使用者 2026-10-29 命名）。兩個 hub 只在 felix 跑：SIM `:8730`、REAL `:8731`（REAL 不得比 SIM 新）；頁面上方的切換只換本分頁連哪個 hub。launchd、部署、埠與 felix 現況：[`docs/entrypoints.md`](docs/entrypoints.md)。
- **預覽**：agent 驗證才用 `preview_start` → `twin`（port 8710，oscar 本機，驗完就停）。截圖常落後一幀，等 ~1.5 s。
- **辨識零件**：`twin.colorize('legs/leg_0', 0.15)` + `twin.view(az, el, dist, [x,y,z])`。
- **CAD／相機更新、新零件類型**：流程在 [workflow](docs/workflow.md#伺服器預覽cad-更新)（使用者重匯 STEP → build → space；對位不過請使用者重匯，不在程式補偏移）。

## 運算資源

- **重運算預設在 felix**（使用者 2026-10-29；felix 滿了可在 oscar 跑，2026-11-30）：pytest、Monte Carlo、build／assets／space、韌體建置一律交給 jobdesk，只說要做什麼：`jobdesk test <檔…>`、`jobdesk lint`、`.jobdesk.toml` 宣告的任務（`jobdesk tasks` 列出），沒宣告的才 `jobdesk run -- <指令>`；放哪台、多少資源由 jobdesk 決定，不加 `--on`／`--needs`、不寫 `run.sh`／`lane.sh` 前綴（guard 會擋）。經 jobdesk 送的、會把產物寫進 checkout 的指令（`.jobdesk.toml` 的 `here` 規則）一律在送件那台跑（使用者 2026-12-13）。雲端＝jobdesk 的雲端節點（AWS eu-north-1，`jobdesk node add`，依使用者指定的每日預算，未指定＝0）；舊的 AWS Batch 路徑已於 #1011 退役（東京殘留 stack 見 #1010）；見 [`docs/compute.md`](docs/compute.md)。
- **佇列是 `jobdesk`**（兩台各一，`lane.sh`／`run.sh` 進同一個）：直接交工作用 `jobdesk run --why "…" -- <指令>`（背景、切細），看狀態 `jobdesk board`。放置、計時（`tools/rtf.sh`）：[`docs/compute.md`](docs/compute.md)。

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
- 量化法線（int8）被 GLTFLoader 做成交錯屬性，hwc `simplifyGeometry` 會靜默原樣回傳：頁面用的簡化烘成 `model_display.glb`（`npm run display`），不在頁面載入時簡化（[#](docs/pitfalls.md#interleaved-normals)）。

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
- 對齊座標軸的 BVH 包圍盒在歪放零件上失效：網格樹用各零件自己座標的球樹（`space/nbtree.py`，旋轉不變）；先逐對量測。
- coal 的 `Contact.penetration_depth` 在網格上不能用，改 `space/depth.py`（只在淺時單調）。
- 憑證網格（`cV`、`cF`）只能連同 eps 用（base + eps_i + eps_k）；`nbscreen` 與網格精算用碰撞網格。
- 一對的 slack 是兩件各自最大 slack 的**和**（上限 SLACK），不是取大；self 對不加。
- 網格距離比 margin 一律經 `on_meshes(margin, slack)`；規則改了 `SLACK_RULE` 加一。

**[numba](docs/pitfalls.md#numba)**
- numba 核心不用 `@`、不在迴圈配置小陣列；執行期的網格查詢是 numba 核心（`space/nbmesh.py`，不佔 GIL）：牆與規劃是主行程裡的執行緒、共用一個 collider（每條執行緒一條 lane，`space/runtime.py`）；coal 只留在離線建置（`space/clearance.py` 的表）與測試的 oracle（`tests/coal_oracle.py`），不准進服務路徑；核心模組先呼叫 `fresh(__file__)`（`source/jitcache.py`）。
- 改寫判定鏈成 numba 時，連加法的結合順序都照抄。
- 重現 numpy 的位元要照 numpy 實際的做法（fma 鏈、跨步 view、sincos 併呼叫）不是照字面。

**[MuJoCo 與 plant](docs/pitfalls.md#mujoco)**
- 物理模型不含 visual meshes，長駐行程也不載它（相機視線打接觸代理）：別加回。
- 模型要能批次（RL、MJX）就不准有逐步 Python。模型可批次（批次 API 與現況見 `docs/simulation.md`〈拓撲〉），MJX 不行（全動態接觸：1,598 個 DYN 代理、1,135,123 個可碰對，MJX 沒有 broadphase）：已知的第 3 階段項目（可證明的修剪＋靜態 pair 清單），不是沒注意到的衝突。
- 接觸代理自己長大 PAD、geom margin 0（`twin/proxies.py` `CONTACT`；沒有 `<pair>`），tol 用 Hausdorff 判。
- 接觸一律動態（代理位元 DYN）；排除要有證明（剛性同體或單一關節的掃描表，`plant/through.py` `apart`），不宣告「見過才配對」的 pair（[#](docs/pitfalls.md#contact-proxy-dynamic)）。
- 一個胖凸包當代理會在網格相距的姿態互穿：先量凸包／零件體積比，> 2 要切（`Rule.split`／`Rule.axis`）或以認證姿態的最小間隙驗後標 `fat_ok`，否則 build 拒絕（[#](docs/pitfalls.md#contact-proxy)）。
- plant 是多速率：讀現在的走 `p.view()`，Python 寫狀態前先 `p.flush()`。
- 球的滾阻與起動死區不用 MuJoCo 的滾動摩擦（軟約束會蠕動、只有一個係數）：走 `plant/rolling.py` 的黏著點（[#](docs/pitfalls.md#rolling-creep)）。
- 球撞頂板的切向不用 MuJoCo 的軟接觸摩擦（它用 restitution 的阻尼，固定去掉一部分滑動）：走 `plant/impact.py` 的事件映射，別調 solreffriction（[#](docs/pitfalls.md#impact-friction)）。
- 轉矩統計不從 1 ms log 取（混疊），用 `mech/rigid.py` 逐步算。
- 絕對轉矩數字 ∝ 假設的 J0；伺服 acc>0 只驗證到 5 Hz（[#](docs/pitfalls.md#servo-j0)）。

**[跨平台](docs/pitfalls.md#cross-platform-group)**
- 專案不依賴 macOS，平台差只在浮點最後一位（OCC 網格化例外：跨機頂點數會不同，見 `docs/pitfalls.md#tessellation-platform`）：測試只用容差／同機 A/B／per-platform golden；不呼叫 libm 的 numba 核心（kf、cam、setpoint）用一份跨平台 shared golden（`golden(..., shared=True)`，`docs/decisions.md` ADR-0016）（缺 golden 與缺建置產物的規則見 `docs/pitfalls.md#missing-product`）；腳本走 `tools/plat.sh`，不直接呼叫 `nproc`／`sysctl`／`stat -f`。

**[實機主機](docs/pitfalls.md#real-host-group)**
- 機器回報 on 早於主機的 tick：窗口內安裝的動作被無聲換成 Hold；要動的入口先 `require_on(settle=True)`，鎖內用 `require_on()`（[#](docs/pitfalls.md#drives-on-before-host)）。
- 跳變守衛以經過的 tick 計（tick 被餓死時同一條軌跡的下一點不是跳變）（[#](docs/pitfalls.md#jump-per-elapsed-tick)）。
- 靠近奇異點的坍塌先原地解扭（塌的一側推高、另一側拉低）再回家；姿態出路都被拒時走曲柄直線（[#](docs/pitfalls.md#collapse-near-singular)）。

**[控制頁](docs/pitfalls.md#control-page-group)**
- `tag()`：動詞進 `data-verb`、控件進 `data-widget`，調色盤與拒絕路由各靠一個；對調或漏設，錯位不報錯。
- 收合的狀態行用 `.collapsed`，不用 `hidden`／`display:none`：後者把播報節點移出無障礙樹。
- 停止列（E-stop、Script Stop）永不鎖，不交給 `bindLock`（`web/control/gate/gate.js` `STOP_ROW`）。
- 頁面規則換狀態底色，同一條規則也寫字色：層疊會把這條的底配到套件那條的字（Components 選單被選的列曾是白字配近白底）（[#](docs/pitfalls.md#fill-and-ink-together)）。

**[運算](docs/pitfalls.md#compute-group)**
- `lane.sh -m` 照量到的峰值給（`jobdesk wait` 結尾的 held）：放行看不到事後成長，記憶體不足時 `jobdesk` 會暫停最新的工作（[#](docs/pitfalls.md#lane-underdeclared)）。

## 待使用者決定（只有這類才問）

CAN 位址 ↔ 腿的對應與方向、任務工作空間的大小（假設 ±25 mm、傾斜 ±15°、yaw ±20°，以零位為中心；要不要改以 home 為中心、連帶重選頂板）、是否把頂板新設計（cad/out/moving_plate.step）匯回 Shapr3D、相機板在 CAD 中沒有固定件（PCB 頂面距 center_ring 底 1.0 mm）、相機鏡頭 102° 是對角還是水平、相機板安裝方向（4:3 長邊朝向）、操作誤差 E（`space/error.py` `ERR`：1.5 mm、ρ 150，取模擬追蹤誤差；實機要加歸零殘差）。其餘依最佳實踐自己決定，事後簡報。

## 文檔地圖

| 檔案 | 內容 |
|---|---|
| [`README.md`](README.md) | 簡介、快速開始、現況 |
| [`docs/architecture.md`](docs/architecture.md) | pipeline、真相源、id/命名、viewer API |
| [`docs/mechanism.md`](docs/mechanism.md) | 關節拓撲、幾何、慣例、IK |
| [`docs/mechanics.md`](docs/mechanics.md) | 齒輪箱、SERVO42D 模型、力學、最佳化 |
| [`docs/simulation.md`](docs/simulation.md) | MuJoCo 模型、驗證、**佔位值清單**、plant |
| [`docs/balance-limits.md`](docs/balance-limits.md) | Balance 極限：指標、基準、試過沒進的、Monte Carlo 結果 |
| [`docs/impulse-singularity.md`](docs/impulse-singularity.md) | 衝擊與 Type-2 奇異：條件邊際、stall、串流重力停止、扭擊上限 |
| [`docs/workflow.md`](docs/workflow.md) | 指令全說明、推送閘、預覽、CAD 更新、git 規則 |
| [`docs/compute.md`](docs/compute.md) | jobdesk、lane.sh、run.sh、rtf.sh、felix |
| [`docs/entrypoints.md`](docs/entrypoints.md) | 行程、埠、launchd、部署與 felix 現況 |
| [`docs/pitfalls.md`](docs/pitfalls.md) | 坑的原因與數字（依主題分組） |
| [`docs/bringup.md`](docs/bringup.md) | 實機 bring-up、校準、系統鑑別（`ident/`）與硬體需求 H2–H7 |
| [`docs/geometric-identification.md`](docs/geometric-identification.md) | 相機校正曲柄的研究：誤差傳播、零點＋背隙模型與取捨、區域驗收（原始資料 `bench/results/2026-12-01-geomid/`） |
| [`docs/hardware/README.md`](docs/hardware/README.md) | 硬體清單、待定項、手冊索引 |
| [`docs/hardware/controller-g474.md`](docs/hardware/controller-g474.md) | G474 控制板韌體：結構、CAN、現行定案 |
| [`docs/hardware/g474-delivery.md`](docs/hardware/g474-delivery.md) | G474 F5 送達韌體規格 |
| [`docs/hardware/camera.md`](docs/hardware/camera.md) | 相機規格、折射、視覺管線（`vision/`：捕捉、偵測、`--camera`、H7 量測、合成精度） |
| [`docs/hardware/lessons-from-1.0.md`](docs/hardware/lessons-from-1.0.md) | **碰硬體前必讀**：CAN、vFOC、安全紀律 |
| [`docs/hardware/servo42d-model.md`](docs/hardware/servo42d-model.md) | SERVO42D 實測行為模型（bench 量測；與手冊衝突以它為準） |
| [`docs/process/`](docs/process/README.md) | 建構過程截圖與結論 |
