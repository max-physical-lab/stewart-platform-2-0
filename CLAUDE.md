# Stewart Platform 2.0 — Agent 守則

> `AGENTS.md` → 本檔（symlink）。先讀這份，再讀 [`docs/architecture.md`](docs/architecture.md) 和 [`docs/mechanism.md`](docs/mechanism.md)。

## 身分：這是全新的 2.0

- 第二代 Stewart 平台，**機構重新設計、從零開發**。現階段的產出：用 Shapr3D 匯出的 STEP 建立可動的數位分身（Python CAD pipeline + three.js viewer：agent 的唯讀頁、使用者的操作頁與回放頁 + 主機上的 closed-form IK）。
- **跟 1.0 沒有程式碼相依**。1.0 = `~/project/stewart-platform`（GitHub `MaxChen228/stewart-platform`：ESP32 韌體、Node server、sysid）。**預設不讀 1.0**：必要的硬體、協議知識、實機教訓都已經搬到 [`docs/hardware/`](docs/hardware/README.md)。只有在這裡查不到時才回 1.0 查，查到後把結論補進 2.0 文檔。
- **不要照搬 1.0 的程式或常數**。1.0 是 6-RSS 直驅、曲柄 73 mm；2.0 有減速箱、腿部是 R-U-S、曲柄 68.8 mm。所有幾何一律從 CAD 量。
- **馬達已定：MKS SERVO42D**（使用者 2026-10-18 定案，不採用 42ES；減速比 16 由 `cad/full_gearbox.step` 定）。模擬一律用 42D 的實測擬合模型。
- MANIFEST：`stewart-platform-2-0`，state=dev，managed_on=main（oscar），category=hardware。

## 鐵律

1. **Python 一律走 uv**（`uv run …`、`uv add …`），禁止直接用 `python`/`python3`。Node 用來跑 ESM 測試和靜態伺服。
2. **每個檔案 ≤ 300 行**。超過就拆模組，不要壓縮可讀性去湊行數。
3. **耗時的操作一律放背景**（build 約 70 s、pytest 整合測試約 25 s、任何超過 ~10 s 的指令）。
4. **結構要親眼看過，不准猜**：判斷零件是什麼、怎麼連接，必須在 viewer 裡用隔離或上色渲染確認。光看特徵數據推論的結論，要標明「未經目視確認」。
5. **過程影像全部保存**：每張有意義的截圖，依序編號複製到 `docs/process/NN-描述.jpg`，並在 `docs/process/README.md` 表格加一行（看到什麼、得出什麼）。截圖原檔在 session 的 tool-results 目錄（`mcp-Claude_Browser-blob-*.jpg`）。
6. **三個頁面，操作分開**：agent 頁（`web/index.html` + `main.js`）保持唯讀，**不准加按鈕、滑桿、OrbitControls 或事件處理器**，所有操作由 agent 透過 `window.twin` 或 URL 參數完成。使用者的互動頁是 `web/control.html`（`web/control/`，操作主機與模擬機器），回放頁是 `web/replay.html`（`web/replay/`，播放錄製的模擬），UI 只加在這兩頁；agent 不透過它們做事。各頁共用 `boot.js` 與底層模組，各自一份場景；`viewer.js`、`parts.js`、`ball.js` 等共用模組不加輸入處理。**控制只在主機（`host/`）**：頁面只送命令、畫主機回報的東西，不在瀏覽器裡跑控制。**頁面也不跑 IK**：機台依主機給的關節向量組 FK 畫（frame 的 `sim.joints`、`host.targetJoints`，`POST /api/place`，模擬與錄製檔的 `joints`），沒有例外：控制頁 ghost 拖滑桿時頂板由姿態直接擺（不需要 IK），腿等主機答（`web/control/target.js`，見 `docs/architecture.md`〈頁面不跑 IK〉）。
7. **STEP 與生成物都不准手改**：`cad/simplified.step`、`cad/crank_hub.step`、`cad/full_gearbox.step` 只能由使用者從 Shapr3D 重新匯出（`cad/608zz.step` 是使用者給的供應商軸承模型）；`web/assets/` 是 build 產物（gitignored）。幾何數字只能從 `rig.json` 取得，JS 裡不准寫死。
8. **分階段 commit，每次 commit 立刻 push；驗證以 LLM 審查為主，機器只跑最小必要項目**：每個階段都要能獨立 commit、可編譯；commit（含合併）後馬上 `git push`（main 與各 session 分支皆然：新 worktree 從 origin/main 切出，沒 push 就會在舊版上開發）。這是研究專案，不是產品：合併不等全套測試，也不等 review。合併前只跑 `npm run lint`（`tools/lint.sh`，靜態檢查不載入模擬堆疊、不進 lane：ruff E9/F/B 與 `tsc` checkJs 要零命中，basedpyright 相對 `.basedpyright/baseline.json` 不得新增；新命中修掉，不准塞進 baseline，檢查器誤報才用帶理由的 `# noqa` / `# pyright: ignore`；不跑 `ruff format`）與 `npm run test:changed`（node --test 全部 + 與 diff 距離 1 的 pytest 檔，載入模擬堆疊的自動走 lane；用法見日常流程）；宣稱行為不變的改寫（效能、重構）另比軌跡雜湊。合併後在背景派 agent review 該 diff（`phased` skill），事後發現的問題開新任務往前修，不回滾、不阻塞。不跑全套 `npm test`（要效率不要保險；除非使用者要求）。
9. **數據說話**：結論要附上量測值或渲染圖；不確定就說不確定（例如減速比、CAN 位址）。

## 日常流程

```bash
npm run assets    # 背景跑（felix 6 workers 時 ~60 min：其中極值與 home ~30 min、接觸對 ~23 min；各步時間都是滿寬 6 workers 的，run 槽現只有 ncpu/4 = 2 workers（delivery 也用 `space/cores.py` 的 workers()），約 2–3 倍，未重測）：依序 build（~70 s）→ servo（~9 s；space 的 envelope、contacts 建 Plant 要讀 servo.json）→ space（limits、極值與 home、MJCF 極限、平衡上限、接觸對）→ delivery（~3 min 滿寬），全部生成物（乾淨 checkout 跑測試前必跑）
npm run build     # 背景跑（oscar ~2 min）：顯示網格 model.glb、MJCF，與 space/ 判定用的碰撞網格 collision.npz（每片三角形量過的 slack，`twin/deflection.py`；網格不變的產生器改動只需 `uv run python -m twin.restamp` 重蓋戳記，key 不變、動作空間不重算）；規則不命中或幾何檢查沒過就直接失敗，不會寫出半套資產
npm run limits    # ~15 s（`python -m space limits`）：每個關節單獨掃出幾何極限，加上 A、R3 的夥伴範圍（1.5 mm 間隙）→ web/assets/joint_limits.json（CAD 變了跑 `npm run space`，它先重掃這張表；過期會被拒用）
npm run clearance # 背景跑（並行數同 space；felix 6 workers ~5 min，run 槽下約 3 倍）：每個相對自由度 2 的零件對的二維間隙表（兩關節角的四分樹）→ web/assets/clearance.npz（FAST 牆與網格測試的第一個證明；主機的引擎與 space 搜尋要它，過期或沒有就拒絕）
npm run space     # 背景跑（並行數 = 空閒核心，上限 SP2_WORKERS、預設 2，`space/cores.py`；felix 的 run 槽 ncpu/4、測試 lane ncpu/2；6 workers 時的舊數字：極值與 home ~30 min、平衡上限 ~2 min、接觸對 ~23 min）：limits → clearance → `python -m space space` 動作空間極值與 home（傾斜錐最寬的 z0）→ web/assets/motion_space.json → twin/constrain.py 把 R1 range 與曲柄 ctrlrange 寫進 stewart.xml → balance/envelope.py 平衡器在 home 每顆球的傾斜上限（繞球的樞軸，認證）寫進 motion_space.json 的 home.balance → catching/heave.py 中心線（Catch 的 heave）含誤差的 z 區間寫進 home.heave → balance/contacts.py 放開測試選出接觸代理對寫進 stewart.xml（build 之後必跑）
npm run reach -- 0,-60,0,0,0,0   # `python -m space reach`，~6 s：從零位直線走向這個姿態：停在哪、被誰擋，再列出從那裡各軸的可行區間；預設是機器的動作空間（操作誤差球，`ERR`），--no-err 是設計幾何，--kinematic 只算 IK 與表（含誤差的關節餘量）
npm run lint      # 合併閘（rule 8）：ruff（E9/F/B，pyproject.toml）+ tsc checkJs（tsconfig.json，@types/three 0.160）都零命中，basedpyright 1.31 basic 相對 `.basedpyright/baseline.json` 無新增（整個 repo 20 s（閒）至 57 s（負載 7）、1.6 GB，所以預設只查自 origin/main 分岔點以來改到的 .py（1–3 s）；`npm run lint:all` 查全部：sweep 前、改了別檔呼叫的簽名後）；各步計時。baseline 只在修掉命中後 `uv run basedpyright --writebaseline` 縮小，不為新命中而擴大。【暫】final sweep 前，被未合併分支改動的檔還留 ruff 28 個既有命中（`catching/stroke.py`、`space/{limits,nbgeom,reseed}.py`、`bench/tests{,5,6}.py`、`balance/motor_dq.py`、`tests/test_{balance_plant,host_disturb,mech_physics}.py`；tsc 已零），只要自己不新增就好；basedpyright 在 baseline 寫入前跳過；sweep 後刪此句
npm run test:changed [-- <base | a..b> [路徑…] [--depth n] [--remote]]   # 規則 8 的合併關卡（`tools/test-changed.sh`；`--remote` 把未標 `pinned`［對 Mac digest 的測試，如 `tests/test_fwsend_pin.py`］的 pytest 檔送上雲端，其餘與 node 測試留本機）：node --test 全部 + 與 diff 距離 ≤ 1 的 pytest 檔（`source/affected.py`：改到的測試檔、import 或用字串點名改動檔的測試檔——路徑、檔名、`-m` 模組、node 腳本連同它的 ES import、conftest fixture、刪掉的模組；pyproject/uv.lock/conftest 改了＝全部；重建過的 web/assets 依上次通過時的雜湊算改動）；預設 base = 與 origin/main 的分岔點（含未 commit 與未追蹤檔），`a..b` 看某次合併帶進什麼；`--depth -1 --why` 列整個可達範圍與距離（閉包很寬：改 camera 可達 39 檔、space/kin.py 85 檔，所以關卡只跑距離 1）；pytest 跑預設層（`-m 'not slow'`；slow 層＝在合併關卡 `PYTEST_ADDOPTS=--durations=0` 量到單次 call ≥ 15 s 的測試，只標實際量過的檔，註解寫量測值），載入機台模型的檔（`--heavy`）走 lane、其餘直接跑；掃全 repo 的檢查在檔頭宣告 `SELECTED_BY = (glob, …)`
npm test          # 全套：pytest -m ''（含 slow 層）-n auto + node --test（規則 8：不跑，除非使用者要求；並行數同上：`space/cores.py`）
sh tools/lane.sh [-m GB] <n> <指令…>   # 這台的重工作 lane（npm run space／assets、模擬、battery、診斷腳本、pytest…）：n = 它跑幾個載入模擬堆疊的 process（匯出成它的 SP2_WORKERS；pytest -n 2 算 2）；**載入模擬堆疊的 process 一律走 lane，單檔 pytest 也是**（2026-10-19 七個 agent 各在 lane 外跑 pytest -n 2，16 GB 爆掉、連 Claude 一起被殺）。容量由記憶體定：lane 共 RAM − 6 GB，切成半 GB 的槽（SP2_LANE_SLOTS，預設 2·(RAM − 6)，oscar 16 GB = 20 槽），一個工作佔 ⌈2·n·GB⌉ 槽。GB = 每個 process 的峰值：`-m GB` 指定，否則 SP2_LANE_GB，否則看呼叫者的 checkout（$PWD）：HEAD 有 balance/visual.py 取 1（plant 不含 visual meshes，含相機的即時 session 峰值 0.66–0.73 GB，含 meshes 時 1.5–1.6 GB，`footprint` 量），否則取 3（3d3dc1f 之前的分支每個 process 2.1–2.6 GB，或不在 checkout 裡）。等待者依到達順序排隊（`$SP2_LANE_DIR/queue`）：最老的一等到槽就拿，較晚的只能用扣掉最老者需求後剩下的（寬工作不會被窄工作餓死）；舊 lane 有人持有時照算（3 GB 槽 /tmp/sp2-lane/<0-9>.lock 每個 6 槽、單鎖 /tmp/sp2-heavy.lock 24 槽）；舊 worktree 裡的舊版 lane.sh 看不到本 lane，所以本 lane 騰不出一個舊工作（6 槽）加上隊首的需求時，守衛（`--guard`，每個 lane 一個、自成 session、由任何工作或等待者啟動、lane 清空 5 s 後退出）佔住舊 lane 的空槽檔，讓舊版看到自己的 lane 已滿；守衛的佔用（`$SP2_LANE_DIR/guard/<i>`）不計入，它從不等鎖（不會死結）；槽 = /tmp/sp2-lane-gb/<i>.lock（lockf，崩潰或被殺即釋放），nice 10；複合指令包 `sh -c '…'`。**預設自動轉發到暖機 AWS 箱**（`tools/lane-remote.sh`）：RTF／計時量測（`mech.sim`、`host.record`、`balance.fidelity` 取時間時、`host.perf`）要在前面加 `SP2_LOCAL=1` 留在本機，別的 CPU 會讓數字失真；pinned 測試、整套 `npm test`、無檔名或目錄的 pytest 自動留本機；本機 lane 上限 8 槽（4 GB），超過的工作自動縮 process 數（`SP2_WORKERS` 為縮後值）；箱未就緒會等它開機，不轉本機；copy-back 不覆蓋轉發後本機改過的檔（副本放 `design/out/cloud/<ref>/`）
npm run collide -- 0,0,0,0,0,0   # `python -m space collide`：任意姿態的碰撞報告（零件名、種類、間隙；`cad` = CAD 擺位）
npm run study -- --r 90:120:10 --beta 8:16:1 --e 5:20:5   # 設計掃描（Python，背景跑）：碰撞覆蓋 ~2–3 s CPU/設計（32 條射線、refine 3；212 條、refine 6 約 12 s；每個 worker 第一個設計另加 ~3 s 建 BVH）+ 全模型指標 ~1 s/設計；e 是總延伸（建好的 rig 已含 rig.crank_extension，不能小於它）；--radius 指定頂板規格半徑（預設最小圓盤）；--reuse 重用同射線的覆蓋；旗標見 design/study.py 檔頭
uv run python -m design.threshold home_scan.json --e 5,10 --r 100:130:5   # 每個 (e, r) 的最小無碰撞 β（先用 study --home-only 1 掃 home；背景跑）
uv run python -m design.select a.json b.jsonl --threshold threshold.json --json select.json   # 合併 study → 門檻設計依 Q = J·s_min² 排序（--tie 0.02 內取較剛者）、Pareto；plot_study --select 畫圖（含 study_ridge）
uv run python -m design.run design/studies/plate-e5.json [--workers n]   # 規格驅動的設計研究（背景跑；取代上三行的手工流程）：一個 JSON 定變數／格點／任務盒／保真度／決策規則 → design/out/studies/<name>-<hash>/；評估快取跨研究重用；一維 fibonacci、多維 funnel；方法與運算子（r β e crank rod γ ρ scale）見 docs/mechanics.md §7
uv run python -m design.plot_method <out> --line <study dir> [--before <dir>] [--funnel <dir>] [--prefix N]   # 研究方法圖（學術格式）
uv run python -m twin.drawing [plate.step] [-o out.pdf]   # 頂板 1:1 切割圖（build 會自動輸出 cad/out/moving_plate.pdf）；與手繪 CAD 頂板圖對照的測試在 tests/test_drawing.py
npm run servo     # bench 數據 → SERVO42D 模型擬合 → web/assets/servo.json（背景跑）
uv run python -m mech.servo_score [舊.json 新.json]   # 背景跑（felix）：伺服模型對 20 個 bench 資料集的誤差（步階、正弦串流、F6 起步、τ(ω)），換擬合前後對照
bash tools/cloud-up.sh   # 重工作的預設通道（felix 已退役）：開一台暖機 AWS Graviton（東京 ap-northeast-1，spot c8g.8xlarge，32 vCPU／64 GB；帳號資源記在 `tools/cloud.env`）；已有就沿用。閒置 5 分鐘（`--idle-min`，預設）自動終止，硬上限 240 分鐘（`--max-min`）；`--down` 立刻終止；`--dry-run` 只驗證 launch spec、不花錢。成本約 spot $0.63/小時（8xlarge）+ EBS/IPv4 約 $0.013/小時。**不要預先開機、不要在 session 開頭跑**：`tools/lane.sh`（所有重工作的入口）與 `npm run test:changed` 預設自動轉送雲端，沒機器時才為這個 job 開（約 40 s boot，一次一台，已有就沿用，單日估算花費到 $5 即拒開並退回本機）；`SP2_LOCAL=1` 是唯一的本機 opt-out（RTF／計時量測必設：host.perf、timeline）；`-m pinned` 的測試、伺服器指令永遠本機。手動測試時開機後立刻用完就 `--down`
bash tools/cloud-run.sh <ref|@work> '<指令>' [路徑…]   # 把指令送上雲端（`bash tools/cloud-run.sh HEAD 'npm run space' web/assets design/out`）：暖機在就用它，多個工作透過箱上的 `tools/lane.sh`（依 RAM 定槽數）同時跑、各有自己的 worktree＋venv，共用 `~/.cache/sp2-numba`；沒暖機就冷開一台、跑完（任何離開路徑）終止。程式碼是只含箱上缺的 git bundle 增量，`web/assets`＋`cad/out` 僅在雜湊變了才傳；`@work` = HEAD＋工作樹變更。結果複製回 `design/out/cloud/<短 ref>/`。測試指令預設拒絕（Linux 捨入與 Mac digest 不同；標 `pinned` 的測試只留在本機），不適合量 RTF／計時。`bash tools/cloud-gc.sh [-n]` 掃殘留的 sp2 標記實例／spot 請求／磁碟，`npm run test:changed -- --remote` 把未標 `pinned` 的測試檔送上雲端。`~/.secrets/sp2-cloud.pem` 是 SSH 金鑰；AWS Budgets 月預算 $30 會寄信到 max970228@gmail.com
sh tools/felix-run.sh <ref> '<指令>' [路徑…]   # （felix 已退役，不再是預設；腳本仍留著）在 felix 跑任一指令（`npm run space` 之類的長工作該去那裡，不是這台）：ref 的 checkout + 本工作樹的 web/assets、cad/out 解到 /tmp/sp2-run-*，nice 10，排 2 個 run 槽（`tools/felix-slot.sh`，各 ncpu/4 workers），完事把指定路徑複製回 design/out/felix/<短 ref>/，中斷或結束都清掉 felix 上的 worktree 與 refs/runs（run 一開始就在 felix 上持有 `/tmp/sp2-lock-<id>` 到清理完，gc 看它判斷「還活著」）；清不掉會印警告，`sh tools/felix-gc.sh [-n]` 掃殘留（felix/gc/serve 共用 `tools/felix-lib.sh`）
npm run delivery  # 背景跑（felix ~3 min 滿寬，run 槽下未重測）：模擬機器上量 F5 送達造成的抖動（3 組驅動器時脈 × 16 個 G474 相位）→ web/assets/delivery.json，主機的抖動預算讀它（時序、CAN、驅動器、G474 送達（`host/fwsend.py`）、量測協定、伺服參數或 plant 的檔（stewart.xml、rig.json、servo.json、twin/materials.json：build、space 之後）改了要重跑，過期會被拒用）
uv run python -m host.delivery_study   # 背景跑（felix）：G474 送達設計比較（計時器／playout／鎖 tick 4/5、9/10／速度欄位）× 五情境 × 3 組時脈 → design/out/delivery/compare.{json,md}（docs/hardware/g474-delivery.md §6）
npm run mech      # `python -m mech.mech`：傳動力學（能力、減速比、皮帶、軸承；mech/dynamics.py 的閉鏈剛體模型 + design/coverage.py 的射線）→ design/out/mech.json（背景跑）
npm run sim -- sway:rate=800,skew=1   # `python -m mech.sim`：主機的腳本跑在模擬機器上（與 agent 頁、control 頁同一台：MuJoCo plant、時脈化驅動器、G474 韌體、USB；先 move 回 motion_space.json 的 home）→ design/out/sim_<tag>.json；情境在 host/scripts.py；rate=主機 tick（只收 800：delivery.json 只量過 800，其他值在 parse 與 Trial 就被拒；`--rigid` 任意；F5 計時器固定 800 Hz）、speed/acc=韌體的 F5 欄位、J0=只改 plant 的轉子慣量、skew=機器抽樣的種子（各驅動器時脈與 tick 相位 → F5 延遲 td − 0.09 … td + 0.90 ms、G474 計時器、USB；省略 = agent 頁的抽樣）；fill 拒絕（質量是 stewart.xml 的，改 twin/materials.json 再 build）；`--rigid [--design r,beta[,e[,radius]]]` 改跑剛體模型（`mech/rigid.py`：已刪的 JS web/sim 的 Python 移植，設計變體還沒有 MJCF 時用；可用 fill，→ `sim_<tag>[_r…]_rigid.json`）；轉矩統計逐 plant 步讀；背景跑（felix 每情境 ~13 s）
uv run python -m balance.validate   # 背景跑（~30 s）：球平衡 plant（MuJoCo + 擬合伺服 + 球）對剛體模型（`mech/rigid.py`）與解析解的驗證 → design/out/balance/（數據與圖）
uv run python -m balance.sensing    # ~5 s：相機（壓克力折射、遮擋、延遲）+ Kalman 濾波器開迴路對真值 → design/out/balance/sensing.{json,png}
uv run python -m balance.scenarios  # 背景跑（~1 min）：平衡器對五種擾動（偏置、彈指、推、落下、水平誤差）× 兩種球 → design/out/balance/scenarios.json、balance-scenarios.png
uv run python -m balance.montecarlo -n 200   # 背景跑（felix 5 worker 時約 7 min；現行 run 槽 2 workers，約 2.5 倍）：隨機擾動 × 延遲 × 雜訊 × 水平誤差 → montecarlo.json、balance-montecarlo.png
npm run battery   # `python -m host.battery`（雲端：`bash tools/cloud-run.sh HEAD 'npm run battery' design/out/stability`，結果回 `design/out/cloud/<短 ref>/`）：穩定性電池——每種外部擾動（host/kinds.py：敲擊、推、階躍負載、配重、正弦、chirp、風、扭、桌面搖晃）在 Balance／Stream-hold／Move 的裕度（梯子加倍到第一次失敗再二分）+ chirp 的頻率響應 → report.{json,md}、bode.png；--quick 冒煙
uv run python -m balance.fidelity   # ~1 min：高速撞擊的保真度（剛性面與頂板上的 e、接觸時間、深度對解析解與 Hertz；腿、連桿、底座被撞到）→ design/out/balance/impact.json
uv run python -m host.record [golf/flick …]   # 背景跑（每個 ~3 s）：平衡情境錄成回放檔 → design/out/runs/（/replay.html 播放）
npm run serve     # host/server.py：web/ + /ws（即時模擬機器，control 頁用）+ /api/（頁面的碰撞報告、單關節、熱圖、agent 頁的模擬：host/inspect.py、host/simulate.py）+ /runs/（錄製）
uv run python -m mech.plots <dir> [--compare ,_r115_b16_e20]   # 力學圖（學術格式）；輸入先備齊：npm run mech、npm run sim -- sway:rate=800,skew=1 fast:rate=800,skew=1；--compare 的每個 tag 要 `npm run sim -- --rigid [--design 115,16,20] push:rate=800 pushTilt:rate=800`（空 tag = 建好的分身；設計變體還沒有模擬機器，比較時全部用剛體模型，讀 `_rigid` 檔，別的模擬器會被拒）；缺檔會在畫圖前報錯
```

- **預覽**：`preview_start` → `twin`（`.claude/launch.json`，port 8710，`host/server.py`；**felix 已退役，使用者的即時機器是 oscar 本機的 `twin`（port 8710）**（`host/access.py`：loopback 一律放行，其他裝置要列在 `SP2_ALLOW`，否則 403，見 `docs/architecture.md`〈主機的存取〉）：oscar 只跑即時 twin、RTF 量測與輕工作，保持不被搶 CPU，所以 RTF 在這裡量才乾淨；**重工作（`npm run space`／`assets`／`delivery`、`space.audit`、battery、研究掃描、未標 `pinned` 的 pytest 扇出）一律走 `tools/cloud-run.sh`**（見上，`cloud-up.sh` 開暖機）。`tools/felix-deploy.sh`／`felix-serve.sh`／`felix-run.sh`／`felix-test.sh` 仍在 repo，但不再是預設，felix 上的 `com.stewart2.twin` 不再更新；合進 main 後使用者要看的變更，就在 oscar 的 `twin` 上看。preview_start 讀的 `.claude/launch.json`、cwd 看 session 的 root：Agent 工具的 worktree 是**主 checkout**（2026-10-19 實測：伺服器的 cwd 是主 checkout，服務它的 web/），所以 launch.json 用相對路徑；port 取 preview_start 給的環境變數 `PORT`（預設 8710／8731；被占用時它改配別的 port 放進 `PORT`，命令不讀它就 EADDRINUSE）。**worktree 裡的 session 要看自己的程式就別用 preview_start**：新 worktree 沒有 gitignored 的 `web/assets`、`cad/out`，先從主 checkout 複製（或 `npm run assets`），再背景跑 `uv run python -m host.server <port>`（felix 已退役，`tools/felix-serve.sh` 不再用），用瀏覽器工具 navigate。`twin-felix`／`twin-felix-ref`（launch.json）隨 felix 退役，不再用。`twin` 只服務已 commit 的程式碼；重工作不放 oscar，RTF 才穩。伺服器啟動就建好即時 session，沒頁面或使用者按 Pause 時停住（~0 CPU，`host/gate.py`）；停住或關機時寫快照，同一份程式重啟會從那一刻接著跑，不冷開機（`host/snapshot.py`；部署別的 commit 仍冷開機）。`twin` 的靜態 web/ 送 `Cache-Control: no-cache`，改完 JS 重新整理即生效；`/ws` 是即時模擬機器的主機；改了 `host/`、`balance/`、`space/` 的 Python 要重啟伺服器；資產重建後 `/api/` 的檢查與模擬自己依新資產重建）；使用者頁在 `/control.html`，錄製的模擬在 `/replay.html`（`uv run python -m host.record` 產生）。內建瀏覽器的截圖**常常落後一幀**：操作後等 ~1.5 s 再截；如果左下狀態列顯示的還是舊 pose，就再截一次。`twin.setPose`／`twin.inspect` 問主機，要 `await`（答完才畫）。Viewer 平時沒有 rAF 迴圈，每次 API 呼叫完會自己 render；只有模擬播放（`twin.simulate`、`?sim=`）時跑 rAF，`twin.stopSim()` 停止。
- **辨識零件**：`twin.colorize('legs/leg_0', 0.15)` 給每個零件不同色並回傳 legend，搭配 `twin.view(az, el, dist, [x,y,z])` 對準關節近拍。
- **CAD 更新時**：使用者重新匯出到 `cad/simplified.step` → build → space（關節表、動作空間、MJCF 極限都依 CAD）。如果分類規則失敗（體積指紋或子組件名變了），先渲染確認新零件是什麼，再改 `twin/catalog.py` 的規則表，最後跑測試並截圖存檔。
- 相機（或其他配件）更新時：使用者連同一個主 CAD body（目前是 center_ring）重新匯出到 `cad/camera.step`；對位檢查不過就是座標系不同，請使用者重匯，不要在程式裡補偏移。
- 新增零件類型：在 `catalog.py` 加規則與命名 → 如果它屬於運動鏈，再決定它歸哪個剛體（`rig.py` 的 `BODIES` 依名稱前綴歸屬）→ 補測試。

## 已踩過的坑（別再踩）

- **GLTFLoader 會刪掉 node 名中的 `.` `[` `]` `:` `/` 和空白**。所以 part id 用 `-`/`#`；階層名不放進 GLB，只在 `catalog.json` 裡。
- **build123d 的 `import_step` 會丟掉 Shapr3D 的顏色**（Shapr3D 把顏色掛在每個 solid 的子形狀樣式上），而且會把名稱弄亂（`曲柄 (3)` 變成 `曲柄__3_`）。改用 `twin/step_parts.py` 直讀 OCAF。
- Shapr3D 匯出時，沒命名的 body 會叫 `COMPOUND`/`SOLID`，視同未命名；同名實例會帶 ` (n)` 後綴，比對時要去掉。
- **OCCT 的 `Quantity_Color` 是線性 RGB**，寫成 hex 前要轉 sRGB（`catalog._srgb`），three.js 的 `Color.set('#hex')` 會再轉回線性。
- 共用 TShape 的實例在 XCAF 裡共用 product label：GLB 的 id 必須掛在**實例**的 component label 上（`glb.py`）。網格要用 OCCT 原生的 `RWGltf_CafWriter` + `SetMergeFaces`（~10 s）；Python 逐頂點 tessellate 要好幾分鐘。
- **幾何不要先四捨五入再拿去算**。特徵與軸線一律保留 float，只在寫 JSON 時才取位數（曾經因此讓「交會 0.001 mm」淪為取整噪音）。
- **JSON 裡的點經過取整，彼此不再一致**：`rodLen`、`pivot`（頁面的 `web/shared/kin/`、Python 的 `space/kin.py`）要從關節點重新推導，不要直接讀檔案裡的值。
- **CAD 擺放不等於組裝**：Shapr3D 檔裡的頂座只是順著連桿擺著，沒有鎖上頂板。曾因此誤判「home 處 gimbal lock」。物理約束（螺栓孔、貼合面）要自己求（`twin/mating.py`），不要相信 CAD 的擺位。
- **頂板的孔不能單獨分組**：18 個孔有 9 種等邊三角形分法；哪三孔屬於哪個頂座，只能由鎖合結果決定（`rig.json` 的 `legs[i].plate_holes`）。
- **碰撞的「設計接觸」**：同一腿內，接觸點落在關節軸承區（半徑 14 mm、軸向 ±55 mm）內才算設計介面。U 型叉兩端各有一顆軸承，距中心 48 mm，軸向範圍太短會在個別腿上誤報。
- **別用距離查詢證明餘裕做 conservative advancement**：門檻越大越貴（剪枝變弱），在網格上這樣走查詢少 4–6 倍、牆鐘反而慢 2.6–11 倍（舊 JS 版 three-mesh-bvh 實測，`docs/architecture.md` 動作空間節），別再試；現行判定見下兩條（`space/probe.py`、`space/drift.py`）。
- **動作空間的判定不能依查詢歷史**（`space/probe.py`）：探針的記憶（距離、軸、culprit）由同一個 collider 上所有 Space 共用，只准拿來省工——每條靠記憶通過的捷徑都要推得出一個現在重算也會過的證明（`d ≥ base + more`）。舊 JS 版沒守這條（記憶軸自己的閉合也算通過、culprit 的停止原因優先），同一條路剛走過鄰近方向時可以多走 0.06–0.23°（golf 211°：11.94° vs 12.17°），結果依查詢順序而變；`tests/test_space_history.py` 守住 Python 版。
- **誤差球上取最小值的量要逐項讀**：最低頂點、最近特徵、最緊的腿，在 12 個極點之間會換手，所以「最小值本身在極點上的變化」不是界（舊 JS 版的距離閉合、LOOSE、只在極點解 IK 的 `slack` 都錯在這：真實球面取樣找到極點之間解不出的腿、相碰的同腿零件）。界要每個頂點、每片三角形、每條腿各自的下降，再取最小（`space/nbgeom.py` `lowest`、`space/nbtree.py`、`space/reach.py`）；每項的下降也不能只取一階：關節在極點之間有曲率，靠近奇異時擺 10–40°（`space/nbfall.py`：15 個兩軸混合給整個曲率，更高階由**該項自己來源**的比值定（`space/error.py` `ratios`：關節取它與上游、本體取機架到它之間的關節、reach 餘量取算出它的關節，不取由它解出的；整條腿取最大時，由餘量解出的 Rc、Rr、R3 撐大了餘量的界，把 10 個 JS 極值擋在 reach 外），比值 ≥ 1 就停；κ 用 `uv run python -m space.calibrate` 重校，跑在 felix）；驗證用 `space/oracle.py` 的真實球面取樣（平移球面、轉動球面、邊界混合各 600、加 12 極點，每點 IK + 完整精確檢查），`uv run python -m space.audit` 跑一份 `motion_space.json` 的所有宣稱。12 個極點的凸組合只到內接的十字多面體（對角只有 e/√3），別拿它當球。
- **numba 核心不准用 `@`、不准在迴圈裡配置小陣列**：3×3 的 `@` 走 BLAS（~0.5 µs），小陣列 ~50 ns 一個；一隻腿的 IK 原本 15 µs，改成 tuple 向量與預配 scratch 後 1.8 µs（`space/ik.py`）。coal 的查詢不釋放 GIL：平行走路要用行程（`balance/envelope.py`、`space/pipeline.py`），執行緒沒用。numba 的磁碟快取只比對函式自己的檔：內聯別檔的核心（`nbtree` → `nbgeom` → `nbfall.rest`）在常駐 checkout 會繼續跑舊碼，所以每個核心模組在第一個核心前呼叫 `source/jitcache.py` 的 `fresh(__file__)`，快取鍵含它整個 import 閉包的雜湊（`tests/test_jitcache_guard.py` 守住每個 `cache=True` 的模組都有呼叫）。鍵是**這個行程實際編譯的原始碼**（`source/imported.py` 在 import 時記下 bytes），不是磁碟現況：共享 checkout 在行程跑到一半被合併時，舊碼編出的核心不能存進新碼的鍵。快取放 `~/.cache/sp2-numba/<工具鏈>/<模組>/<鍵>/`（`source/jitdir.py`），所有 worktree 共用（新 worktree 第一次 reach 115 s → 17 s）；工具鏈含 numba/llvmlite/numpy/Python 版本與所有 `NUMBA_*` 設定；`uv run python -m source.jitdir gc [天]` 清久未載入的。核心模組的閉包在 import 時不准讀檔或環境變數（numba 會把全域凍進核心，共享快取就把一份資產帶到別的 worktree；guard 同檔）。
- **把 Python 的判定鏈改寫成 numba 時，連加法的結合都要照抄**：`b + pi + pk`（= (b + pi) + pk）和 `b + (pi + pk)` 差一個 ulp，曾讓 `nbscreen.screen` 少清一對 Python 鏈清得掉的（review of 1d7a645）。numpy 的 stacked matmul／einsum 與 2-D 的逐位元相同，numba 的純量和不同：要保位元就照用 numpy，或照抄同序的純量和（`tests/test_space_ball.py`、`test_space_screen.py` 守住）。numba 裡 strided 3×3 slice 的賦值比純量迴圈慢 ~4 倍（`Drift.at_ball`）。`space.bench` 的姿態檔依簽章（含 SEARCH）重生：SEARCH 一改，a 系列的輸入就跟著變，前後比較要用同一份 `design/out/bench_poses.json`。
- **numba 重現 numpy 的位元要照 numpy 實際的做法，不是照原始碼的字面**（`balance/kinkernel.py`，`tests/test_kin_kernel.py` 守住）：`R @ c`（3×3·3）是逐項捨入的 (p0+p1)+p2；`A @ R.T`（BLAS dgemm）是沿 k 的 fma 鏈 fma(a2,b2,fma(a1,b1,a0·b0))；`einsum('ij,ij->i')` 三欄是 fma(a2,b2,a0·b0)+a1·b1；numba 沒有 fma，用 `llvm.fma` intrinsic（不開 fastmath，LLVM 只融合帶 contract 旗標的）。**LLVM 會把同一個值的 sin(x)、cos(x) 併成 Darwin 的 `__sincos_stret`，sin 在 0.35 % 的引數上差 1 ulp**；cos 的引數寫成 `x + 0.0`（對 LLVM 是另一個值，cos 是偶函數，零的符號無妨）讓兩個呼叫分開。sin/cos/atan2/acos/hypot/sqrt 與 `np.linalg.solve`（6×6，dgesv）numba 與 numpy 逐位元相同（各 ≥ 3 M 取樣）。cached 的核心 `inspect_asm` 回空字串，檢查組語要用不快取的副本編譯。
- **動作空間的簽章（`space/space.py` `space_signature`）只雜湊輸入**（組裝、關節表、間隙、誤差），程式改了它看不出來：曾經極值搜尋整個改寫、極值大幅變寬，簽章卻沒變，舊的 `motion_space.json` 照樣通過每道檢查。改了任何會讓同樣輸入算出不同 `motion_space.json` 的程式（`space/` 的搜尋 `pipeline.py`、`extent.py`、`reseed.py`、`explore.py`，認證判定、home、包絡）就把 `SEARCH`（`space/space.py`）加一，再跑 `npm run space`。`tests/test_space_search.py` 把 SEARCH 與 `space/pipeline.py` 整個 import 閉包的雜湊釘在一起：閉包一改就紅，要嘛加 SEARCH 重算，要嘛確認輸出不變後只更新雜湊（表明意圖）。
- **距離查詢只能在 margin 上做**：`maxThreshold` 放到 5–10 mm，每個姿態要 0.3–6 s（近處的面都要比）。所以動作空間不拿「離最近零件多遠」當步長，而是布林查詢 `minThreshold = maxThreshold = margin`（找到第一個低於 margin 的點就停），步長由零件包圍球的位移界定（`space/probe.py`）。精確距離在近平行的面上尤其貴：4k 面的跨腿夾板 12–18 ms／次、同腿 `plate_lower` × 夾板 ~100 ms／次（要證明 3.5 mm 內沒有點）。要的是**下界**時用凸包 slab（`space/drift.py`：沿一個固定在零件上的方向，兩件凸包支撐之差，任何擺位都 ≤ 距離，µs 級；方向取最近點或 Gilbert 算的凸包最近方向）：操作誤差的切片因此從 20–120 s 降到 4–8 s，每條只剩 5–7 次精確距離。
- **對齊座標軸的 BVH 包圍盒，零件歪著放就會失效**：斜放的細長面包圍盒遠大於面本身（連桿 99 mm 的長條面對上 15.6k 面的齒形輸出輪，曾經佔一次檢查 92 % 的時間），CAD 座標裡歪著的平行面剪不掉（fork 在頂板下 2.0 mm，佔 37 ms 中的 20 ms）。舊 JS 版（three-mesh-bvh）為此把每個零件轉到自己的座標再切開長斜面；`space/bvh.py` 用 coal 的有向盒（`BVHModelOBBRSS`），沒有這個問題——換 BVH 類型前先想到這條。效能問題先逐對量測（`space/collide.py` `check` 的 `subset`），不要用猜的。
- **coal 的接觸深度（`Contact.penetration_depth`）在網格上不能用**：BVH 對 BVH 是逐三角面的 EPA，兩片交叉的扁三角面病態，零件只互穿 0.3 mm 卻回 16.8 mm（R1 擋塊，z −20.6）。互穿深度改用 `space/depth.py`：交線附近 10 mm 內、在對方裡面（winding number）的頂點到對方表面的最遠距離（下界；同一條線 z −20.6 → −23：0.07 → 1.05 mm），一對 15–100 ms。**它只在淺時單調**：到對方表面的距離最多半個薄件厚度，壓過去反而變小（clamp_a × end_plate_a：z −26 2.33 mm、−36 1.16 mm），沒有頂點在裡面的面交叉讀 0（motor_block × rod：z −30 起）——拿來當棘輪時一定要另有上界（`host/wayout.py` 的 SEPARATE）。
- **物理模型不含 visual meshes**（stewart.xml 的 class visual、group 2：模型 1.37M 面裡的 1.33M，每個 plant ~830 MB）：`balance/plant.py` 載入時剝掉（`balance/visual.py` split），相機視線打它們自己的模型（`plant.visual`，第一條視線才編譯），桌面高度取整模型世界本體的（`world_lowest`）；`host/dynamics.py` 連網格與接觸對都剝（M、g、h 只讀本體、關節、site、weld）。MuJoCo 的資產快取關掉（每行程 478 MB）。新程式要用 group 2 幾何就從 `plant.visual` 拿，別加回物理模型。量記憶體用 `footprint -f bytes <pid>`（phys_footprint：私有 + swap；RSS 在 swap 時會騙人）。
- **MuJoCo 模型要能批次（RL、MJX）就不准有逐步的 Python**：上萬向節曾經併體、代理每步由 Python 擺正（riders，plant 每步 +17 µs，擋住 `mujoco.rollout`／MJX）；現在 rod_yoke、fork、mount 是原生剛體、mount 以 weld 鎖頂板。weld 的 solref 會被 refsafe 夾到 ≥ 2·timestep；`host/dynamics.py` 的轉角殘差用 R_a·R_bᵀ 的四元數向量部 ×2·sign(w)（與 Jacobian 的 ω_a − ω_b 同號同尺度），遠跳要從 qpos0 重啟一次才閉得起來。代價是每步 `mj_step` 約為併體的 2 倍（約束 36 列、nv 42；CG、PGS、稀疏 Jacobian 都更慢），即時 session 反而慢 ~6 %（`docs/simulation.md`〈原生剛體的成本〉）：要再快得減 nv／nefc（拓撲），不是調 solver。
- **接觸代理要自己長大，不能靠 margin**：MJX 不支援網格間的 margin，所以代理長大 PAD（弦差）、pair margin 0（`twin/outer.py`）。長大後的 tol 一定要用 Hausdorff 判（頂點到凸包的精確距離）：只沿面法向推平面會在尖角凸出 pad/sin(θ/2)（頂板細稜柱 1.67 mm，提早碰撞）。
- Three r160：切換 `material.transparent` 後必須設 `material.needsUpdate = true`，否則淡化不會生效。
- **奇數腿的馬達座是鏡像件**（det −1）：齒輪箱配準必須允許反射，整組鏡像安裝（`gearbox.register`、`_moved`）。簡化 CAD 的 `motor_block` 和齒輪箱 Base 是同一個實體，是配準的基準。
- 皮帶輪的軸要用離質心最近的圓柱軸，**不能用質心**（平面、頂絲讓質心偏軸）。
- 齒輪箱內部件 `collide: false`（它們貼著軸承是設計使然）；只有輸出輪參與碰撞。設計變體 `extend()` 移動曲柄鏈時要跳過 `drive/` 下的零件。
- **轉矩統計不能從 1 ms 的 log 取**：會和主機更新率混疊。用 `mech/rigid.py`（剛體模型）在每個 DT 步、`mech/machine.py`（模擬機器）在每個 plant 步算的峰值、dτ/dt RMS 與區間包絡。
- 伺服模型的 acc>0 只驗證到 5 Hz；空載數據定不出 J0，**所有絕對轉矩數字 ∝ 假設的 J0**（`docs/mechanics.md` §6 E1）。

## 待使用者決定（只有這類才問）

CAN 位址 ↔ 腿的對應與方向、任務工作空間的大小（目前假設 ±25 mm、傾斜 ±15°、yaw ±20°，以零位為中心；要不要改以 home 為中心、連帶重選頂板）、是否把頂板新設計（`cad/out/moving_plate.step`）匯回 Shapr3D、相機板在 CAD 中沒有固定件（PCB 頂面距 center_ring 底 1.0 mm）、相機鏡頭 102° 是對角還是水平、相機板的安裝方向（決定 4:3 長邊朝哪個方向）、操作誤差 E（`space/error.py` `ERR`：目前 1.5 mm、ρ 150，取模擬追蹤誤差；實機要加歸零殘差，量到再定）。其餘技術選型、實作細節，自己依最佳實踐決定，事後簡報。

## 文檔地圖

| 檔案 | 內容 |
|---|---|
| [`README.md`](README.md) | 專案簡介、快速開始、現況 |
| [`docs/architecture.md`](docs/architecture.md) | pipeline、真相源、id/命名、viewer API |
| [`docs/mechanism.md`](docs/mechanism.md) | 關節拓撲、幾何、慣例（pose、腿序、軸向號）、IK、已知特性 |
| [`docs/mechanics.md`](docs/mechanics.md) | 齒輪箱、SERVO42D 模型、平台力學與模擬、最佳化結論、待做實驗 |
| [`docs/simulation.md`](docs/simulation.md) | MuJoCo 模型：拓撲、慣例、驗證數據、**佔位值清單**（質量、致動器）；球平衡 plant（`balance/`） |
| [`docs/hardware/README.md`](docs/hardware/README.md) | 2.0 硬體清單、待定項、手冊索引 |
| [`docs/hardware/g474-delivery.md`](docs/hardware/g474-delivery.md) | G474 的 F5 送達韌體規格：時間標籤軌跡、tick 鎖相、時槽、派送、失效處理、待 bench 項 |
| [`docs/hardware/camera.md`](docs/hardware/camera.md) | 相機規格、CAD 替身、壓克力折射造成的視野與誤差 |
| [`docs/hardware/lessons-from-1.0.md`](docs/hardware/lessons-from-1.0.md) | **碰硬體前必讀**：CAN 同 ID 相剋、vFOC 純 P、編碼器、傾倒、安全紀律 |
| [`docs/process/`](docs/process/README.md) | 建構過程截圖與結論 |
