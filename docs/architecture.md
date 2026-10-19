# 架構：CAD → 數位分身

```
cad/simplified.step ──(Shapr3D 匯出, AP242)   cad/camera.step（配件，見下）
   │  twin/step_parts.py   OCAF 直讀：212 個帶位置的 solid、原始 Unicode 名、每個 solid 的 CAD 色
   │  twin/model.py        主 STEP + 配件 STEP（參考體對位檢查）= 218 個 solid
   │  twin/features.py     圓柱面 → 共軸群組（軸承座 / 軸 / 孔）= 關節的證據
   │  twin/catalog.py      分類 + 命名（階層名）+ 色彩/表面處理；腿的分派、A 軸方向
   │  twin/rig.py          每腿 6 個關節軸、lower/upper 中心、曲柄長/連桿長；剛體歸屬；home
   │  twin/mating.py       頂座 3 孔 ↔ 頂板孔三角形：螺栓鎖合變換
   │  twin/plate.py        有 cad/plate_design.json 時，依設計重新佈置頂板（並輸出 cad/out/moving_plate.step）
   │  twin/drawing.py      頂板 1:1 切割圖 cad/out/moving_plate.pdf（格式同手繪的 CAD 頂板圖；先切孔、外圓最後；只接受等厚、直通孔、肉厚 ≥ 2 mm 的頂板）
   │  twin/gearbox.py      cad/full_gearbox.step：零件角色、齒數（齒形 FFT）、各級比、軸線、配準（可含反射）
   │  twin/drive.py        把齒輪箱裝到每一腿（取代簡化的 drive/gearbox）；轉動群組、輸出軸承位置 → rig.json
   │  twin/extension.py    設計的曲柄延伸 e（裝好齒輪箱後，要輸出 hub 半徑）：整條腿鏈沿 A 外移 + 墊片；有 cad/crank_hub.step 時改用它
   │  twin/hub.py          重新設計的 hub（e 做在零件裡）：以旋轉複製到 6 腿、核對位置（齒輪箱側端面、螺栓孔型）、每腿量 e（軸孔沿 A 的位移）並核對設計值
   │  twin/bearings.py     cad/608zz.step 的 608ZZ 裝進每個被動關節的 Ø22.2 座孔（每腿 10 顆）：外環＋護蓋歸座孔的剛體、內環歸關節另一側；collide: false
   │  twin/camera.py       相機針孔位姿 + 規格 FOV + 經壓克力折射的視野（rig.json `camera`）
   │  twin/glb.py          OCCT BRepMesh + RWGltf_CafWriter → 一個 GLB，一個 node 對一個 part id
   │  twin/home.py         每腿 home 關節角（`space/platform.py` home 分支的移植，測試釘住兩邊相等）
   │  twin/mass.py         OCCT 體積積分 × 材料密度（twin/materials.py：twin/materials.json 唯一的讀取者，不載入 OCCT，mech/model.py 也用它）→ 質量/質心/慣量（佔位值見 simulation.md）
   │  twin/mjcf.py         MuJoCo 模型：每腿 6R 鏈 + 頂座 weld、home 佈局、STL 網格、eye 相機（docs/simulation.md）
   ▼  twin/build.py        全部算完才寫檔（失敗不會留下 id 不一致的資產）；MJCF 先在暫存目錄編譯並驗閉合
web/assets/{model.glb, catalog.json, rig.json, stewart.xml, meshes/}   ← 生成物，gitignored，`npm run build`；`host/server.py` 伺服 web/（no-cache）與 /ws（即時模擬機器）、/runs/（錄製）、/api/（頁面的幾何問題：`host/inspect.py`；姿態的關節向量：`host/place.py`）
   │  npm run space：python -m space limits → joint_limits.json · python -m space space → motion_space.json · twin/constrain.py → stewart.xml 加上 range、ctrlrange · balance/envelope.py → motion_space.json 的 home.balance · balance/contacts.py → stewart.xml 加上接觸代理對（放開測試選出）
   │
   ▼  web/（three.js r160，importmap 走 CDN，沒有 bundler）
   boot.js     三頁共用：載入資產（model/catalog/rig + 選用的 motion_space，給曲柄圖的極限），組裝 viewer/parts/kin/inspect/sim
   simview.js  agent 頁的模擬：問主機（`/api/simulate`：`host/simulate.py` 在模擬機器上跑腳本）、播放
   inspect.js  碰撞檢視：問主機（`ask`：`/api/report`、`/api/joint`、`/api/heat`）、畫答案（碰撞紅、近距琥珀、交線）；瀏覽器裡不跑碰撞器
   main.js     agent 頁（index.html）入口：唯讀，暴露 window.twin、讀 URL 參數
   control.html + control/   使用者頁：main.js（模式切換、接線）/ win/desk.js + win/geometry.js（視窗桌面：拖曳、Shift 吸附、尺寸級距、版面；幾何是純函式）/ bar.js（頂部系統列：名稱、SIM 倍速、MODE、VIEW、WINDOW、版面重設）/ timescale.js（倍速滑桿的 log 與上限，純函式）/ chart/timechart.js + chart/timeaxis.js（所有時間圖表共用：同一份歷史、時鐘與時間窗；比例、抽樣、端點標籤是純函式）/ panels/（Now、Pose · Cranks、Drives + Tracking、Camera）/ camera.js（OrbitControls、轉向與 home、置中）/ viewcube.js（右下角視角方塊：點面／邊／角轉到 26 個視角、拖曳環繞；純 DOM／CSS 3D）/ ghost.js（目標姿態的半透明機台）/ link.js（主機 `/ws` 的連線：命令出、hello/frame/planned/error 進、斷線重連）/ status.js（由主機 frame 推出的狀態句與狀態色，純函式）/ power.js / pose.js（Target 視窗）/ target.js（Target 的決策：目標是什麼、ghost 畫什麼、問主機哪個姿態；純，注入時鐘與問法）/ wall.js（牆內的姿態確定可達，純函式）/ move.js（Target 的速度與 Go）/ scriptcard.js / catch/（投球機的瞄準板、Balance 的接球追蹤與 Ball 面板）/ sync.js（與主機對齊：送出未確認的模式、誰的滑桿是目標、滑桿何時採用主機的目標；純函式）/ inspect.js（Collision 卡、Show 控制項）+ heat.js（碰撞熱圖：主機的距離場上色）/ pick.js（點選零件）/ eyeview.js（相機畫面：同一個 WebGL context，`viewer.addPass` 先畫到 canvas 角落再 drawImage 複製出來；控制頁放進 Camera 視窗，回放頁由 eyecam.js 包成浮動視窗；模型移動中最多每 29 ms 拍一次，且避開重畫陰影的那一幀，關閉時不畫）/ readout.js（固定寬度的數字：值變了欄位不變寬）/ ui.js（DOM 元件）
   replay.html + replay/     回放頁：main.js（接線）/ player.js（錄製取樣之間內插、倍速）/ plot.js（球到目標的距離：真值 vs 主機估計，點擊跳轉）；錄製檔 `/runs/`（`host/record.py`）
   ball.js     球（世界座標 mm、四元數，帶條紋看得出滾動）與主機估計值的環；入相機畫面（`userData.inShot`）
   look/       外觀模組：tokens.css（顏色、字體、字級、圓角，兩種主題的唯一來源）/ components.css（只用 token 的元件）/ kinds.css（元件的三種用途與可移動：欄線、標記、表面）/ viewcube.css（視角方塊）/ stage.js（攝影棚：環境光、陰影、底盤；讀 --stage-* token）
   viewer.js   場景、Z-up 相機、render-on-demand（只有模擬播放時跑 rAF）；燈光與舞台交給 look/stage.js。agent 頁 render() 立即畫；使用者頁 `coalesce`：render() 只預約下一個 animation frame，一個 frame 最多畫一次（即時模型、ghost、相機各自要求重畫）。陰影圖只在模型動了（`moved()`：rig 擺位、parts 的顯示／透明度）才重畫，只轉相機不畫陰影；使用者頁移動中最多每 29 ms 重畫一次（60 Hz 下隔一幀，陰影最多落後一幀，停下後補畫最後姿態），agent 頁每次都畫（截圖要精確）。模型完成後 `warm()` 以 `compileAsync` 先編譯 shader，不卡在第一幀
   parts.js    catalog 名稱 → THREE.Group 樹；每個 mesh 一個材質；用 glob 定址
   batch.js    合批：同一剛體（placement.js `rigidSets`）裡外觀相同（finish、陰影旗標；顏色改成頂點色）的零件合併成一個 mesh，每個 pass ~110 個 draw call 而非 ~600。零件 mesh 照舊是模型（名稱、材質、顯示、幾何、raycast），只在被合批畫時移到 layer `BATCHED`（沒有相機畫它：主畫面、陰影、相機視窗都在任何工作前跳過，原件幾何也不上傳 GPU；挑零件的 Raycaster 要 enable 它，見 control/pick.js）。每次畫之前（`viewer.addPass(sync, true)`）逐件比對外觀、所屬群組的顯示、擺位：任一零件被改過（上色、透明、finish、隱藏、pick 的發光）該批就改畫原零件，恢復後自動合回；半透明零件不合批（要逐件排序）
   rig.js      kin 解出的剛體變換 → mesh.matrix（世界座標，群組保持 identity）；建合批
   kin/        math.js（無依賴）/ placement.js（零件擺位：`jointState` 由主機給的關節向量組 FK，頁面畫機台的唯一路徑）（另有 `bolted`：頂板與頂座只由姿態擺，控制頁 ghost 拖曳時用）；沒有 IK（〈頁面不跑 IK〉）
design/（設計研究，Python，用 space/、mech/）
   variant.py 設計變體（頂板 r、β；曲柄延伸 e；最小圓盤或規格半徑）· legops.py + frame.py + ops.py 研究運算子（r β e γ ρ crank rod scale；剛體移動是場景的 rest 變換，碰撞器組進擺位，BVH 跨設計重用：`space/bvh.py`）· mesh.py 與 three.js 同頂點同繞向的網格（圓柱、float32）
   coverage.py 射線覆蓋 + Jacobian（碰撞在 coal）· fullmodel.py 全模型指標 · study.py 平行掃描（`npm run study`；studypool.py：spawn 的 worker 各自快取每個 e 的場景與 BVH，死一個只丟它手上的設計）
   threshold.py 每個 (e, r) 二分最小無碰撞 β · select.py 合併 study、Q = J·s_min² 排序與 Pareto · coverage_parity.py 兩份 study 逐射線比對 · run.py 規格驅動的研究（`design.run`）· cli.py 範圍參數、設計鍵 · plot_study.py 圖（學術格式）
   method/ 研究方法（spec.py 規格與雜湊、search.py、funnel.py、decide.py、certify.py、evaluator.py、worker.py、cache.py…；docs/mechanics.md §7）
   JS 原版（variant、evaluate、fullmodel、scene、study、threshold、select、cli、method/*、mech、sim）與 web/collide、web/motion、web/sim 於 2026-10-19 刪除；它們的答案凍結在 tests/fixtures/js/（tests/jsfixture.py：鍵是每個輸入的解碼內容與測試自己的案例，輸入變了就跳過並指名），parity 測試照舊比對
space/（Python 動作空間：主機的安全閘、資產、設計檢查的唯一判定，見〈動作空間的 Python 實作〉）
   scene.py GLB 直讀 · ik.py + nbgeom.py numba 核心 · kin.py、platform.py IK 分支追蹤、零件擺位 · pairs.py、tritri.py、collide.py coal 精確網格碰撞 + 間隙 · depth.py 互穿深度（下界） · limits.py 關節表 · error.py、drift.py、probe.py 操作誤差下的證明 · kinematic.py、space.py walk/path/slice · extent.py、home.py、pipeline.py 極值與 home · symmetry.py 機器的 至多 6 個對稱、explore.py 隨機樹、reseed.py 從對稱像再爬 · trajectory.py 模擬軌跡過碰撞器（接觸對的放開測試） · oracle.py 獨立驗證（真實誤差球取樣）· bench.py 成本 · jsjson.py JS 的數字與 JSON 格式（簽章、檔案逐位元相同）
mech/（Python）
   servo_fit.py bench 數據 → 伺服模型擬合 → web/assets/servo.json · plots.py 力學圖（學術格式）
   model.py 質量模型（原 web/sim params.js + massprops.js 的移植：GLB 網格體積積分 × 材料密度、齒輪箱反射慣量；balance/params.py 的驅動參數也出自它）· dynamics.py 閉鏈剛體動力學（dynamics.js 的移植：M、g、h、Jq、FK，對凍結的 JS 輸出 1e-9；物理自檢 tests/test_mech_physics.py）
   mech.py + bearings.py 傳動力學 → design/out/mech.json · machine.py + sim.py + simsummary.py 腳本跑在模擬機器上（host/ 的整台機器，逐 plant 步讀轉矩）→ design/out/sim_<tag>.json · rigid.py + rigidrun.py 剛體模型（sim.js 的移植，`mech.sim --rigid [--design …]`：設計變體）→ design/out/sim_<tag>[_r…]_rigid.json（對凍結的 JS 輸出：建好的分身 ≤ 1.6e-11、變體 ≤ 1.1e-7；acc > 0 時梯形參考 √(2·slew·|e|) 在目標附近顫動、由捨入決定：同一份 Python 把 home 推 1e-12 mm 轉矩就差 1.1 %，那個情境只比到這個條件數）
```

## 真相源（SoT）

| 東西 | 唯一真相源 | 注意 |
|---|---|---|
| 幾何、配置、顏色 | `cad/simplified.step`（Shapr3D 原檔在使用者的 Shapr3D） | 只能重新匯出，**不要手改** STEP |
| 配件 STEP | `twin/model.py` 的 `ACCESSORIES`（id 命名空間 → 檔案） | 從同一份 Shapr3D 設計另外匯出；必須連同至少一個主 CAD 的 body 一起匯出（名稱＋體積＋bbox 對得上 = 同座標系），參考體與 < 0.01 mm³ 的碎片在載入時丟掉 |
| 零件分類規則 | `twin/catalog.py` 的 `ARM_RULES` / `SUPPORT_RULES` / `MOTOR_PARTS` / `CAMERA_RULES` | 依「Shapr3D 子組件名 + 體積指紋（±1%）」比對；每個 solid 必須恰好命中一條規則，否則 build 直接失敗 |
| 關節軸與 RUS 幾何 | `twin/rig.py`（從 CAD 量測） | 不要在 JS 裡手寫任何幾何常數 |
| 運動學 | 主機 `space/ik.py`、`space/platform.py`（IK、分支追蹤）；頁面 `web/kin/`（只有 FK） | IK 的性質（閉合、連續、分支依名稱、失敗回滾）`tests/test_space_platform.py`；頁面只由關節向量畫（`tests/test_web_fk.py` 對 Python 的 Placement，1e-9；ghost 由姿態擺的頂板與頂座對主機 IK 解的，1e-9） |
| 物理模型 | `twin/mjcf.py`（拓撲、伺服、阻尼）、`twin/mass.py`、`twin/proxies.py`（接觸代理） | `stewart.xml` 是生成物；`tests/test_mjcf.py` 用主機 IK（conftest `platform_ik`）驗證 |
| 主機 | `host/`：唯一的控制器（模式 → 可達性檢查 → IK → 曲柄角），經 `machine.py` 的 USB 介面驅動模擬機器（`SimMachine`：plant 上的韌體）或實機 STM32 | `tests/test_host.py`；docs/simulation.md「主機」 |
| 球平衡 plant | `balance/`（`plant.py` 把 `stewart.xml` 換上擬合伺服、反射慣量與球；`kin.py` 是 IK 曲柄解的、`servo.py`、`params.py` 是原 web/sim 的 Python 移植） | `tests/test_balance_parts.py` 逐件比對（伺服對凍結的 JS、IK 對 `space/platform.py`、驅動與質量對 `mech/model.py`）；`balance/validate.py` 與剛體模型（`mech/rigid.py`）對照平台運動、與解析解對照球（docs/simulation.md 末節） |
| 球的量測與估測 | `balance/camera.py`（針孔 + 壓克力側移，與 `twin/camera.py` 同一套 rig.json `camera`）、`sensor.py`、`estimator.py`、`loop.py` | `tests/test_balance_sensing.py`；`balance/sensing.py` 開迴路對真值（docs/simulation.md「相機與估測」） |
| 球平衡控制 | `balance/control.py`（積分器鏈 LQR，傾斜繞「不拋球」的支點）、`scenarios.py`（擾動、指標）、`montecarlo.py` | `tests/test_balance_control.py`；docs/simulation.md「平衡器」 |
| 軸承 | `cad/608zz.step`（供應商模型）、`twin/bearings.py` | 座孔由 CAD 量；質量以規格 12 g 為準，build 核對 |
| 表面處理預設 | `twin/catalog.py` 的 `FINISHES` | 顏色一律來自 CAD；body 名含 `(transparent)` → `clear`（透明） |
| 頂板設計 | `cad/plate_design.json`（r、β、曲柄延伸 e、半徑） | 由 `design/threshold.py` + `select.py` 選出（當時是 JS 原版；β 上限 = 對間最小夾角的一半，`variant.py` beta_max）；build 依它重建頂板並外移曲柄（`rig.json` 的 `crank_extension`）；study 的 e 是總延伸，從建好的 rig 再往外推。半徑是工廠規格（Ø280），build 量出寫進 `rig.json` 的 `platform.radius`；study 的設計預設用頂座外緣 + 3 mm 的最小圓盤，`--radius` 指定規格尺寸，baseline 一律用建好的半徑 |
| 曲柄 hub | `cad/crank_hub.step`（使用者的 Shapr3D 匯出，一個腿的 `主體 125`） | e 做在零件裡（齒輪箱側凸台加長）；build 量每腿的 e 並與設計比對，不符就失敗；`rig.json` 的 `crank_hub` |
| 頂板成對方位 | `rig.json` 的 `platform.pairs`（由 CAD 頂板量出） | 不寫死；`design/variant.py` 讀它 |
| 齒輪箱 | `cad/full_gearbox.step`（使用者的設計圖） | 齒數、比、軸、軸承都由它量；`rig.json` 的 `gearbox` 與 `legs[i].drive` |
| 伺服模型 | `web/assets/servo.json`（`npm run servo`，資料來自 `bench/results/`） | 生成物；`balance/servo.py` 和 `mech/servo_fit.py` 同一組方程，測試比對到 1e-9（原 JS `web/sim/servo.js` 的軌跡凍結比對） |
| 密度、效率 | `twin/materials.json`（唯一讀取者 `twin/materials.py`，不載入 OCCT；`twin/mass.py`、`mech/model.py`（連帶 `balance/params.py`）都經它） | **假設值**（列印件填充 0.5）；要換成量測值見 `docs/mechanics.md` §6 |
| 轉子慣量 J0 | `web/assets/servo.json` 的 `fixed.j0` = `mech/model.py` `ASSUMED.rotor_inertia`（測試核對相等） | 實測值，範圍 80–165 g·cm² |
| 關節極限 | `web/assets/joint_limits.json`（`npm run limits`） | 生成物。`table` 只依腿部 CAD（`legSignature`）；`partners`（A、R3 的夥伴範圍，在 `CLEAR` 間隙下掃）還依頂板（零件、home、中心）、頂座鎖合位置與每個參與碰撞零件的 id、名稱、體積、形心、包圍盒（`partnerSignature`）。不符就拒用；設計變體不傳 catalog，夥伴對回到網格 |
| 動作空間的定義 | `space/`（`CLEAR` = 1.5 mm 在 `collide.py`；操作誤差 `ERR` {e 1.5 mm, ρ 150} 在 `error.py`，待使用者定） | 主機、資產、CLI 與設計研究（`design/coverage.py`）都用它；頁面的碰撞與熱圖問主機 |
| 動作空間的極值 | `web/assets/motion_space.json`（`npm run space`） | 生成物：各軸極值（其他五軸自由；任何一題認證到的最遠姿態，記下是哪一題找到的）與那個姿態、擋住那一題的約束；每腿曲柄包絡（每題認證姿態與隨機樹節點上的曲柄角，再取機器對稱（CAD 有的才算，至多 6 個，記在 `symmetries`）的像的聯集，± 10°：等價腿因此同一個範圍；MJCF ctrlrange，伺服軟限位，不准比可行的命令窄，不是可行判定；`space/symmetry.py`、`space/reseed.py`）；`home`（停靠姿態、錐、面積、擋住最窄方向的約束、每個 z0 的錐）；`home.balance`（`balance/envelope.py`：每顆球繞自己的樞軸平衡時，在 home 認證到的傾斜上限，連同樞軸高度：消費端先比對樞軸再用上限；方向 `push` 是推球的方位角，不是 `home.worst.phi` 的 (roll, pitch) 方位角）；`spaceSignature`（整組 + 兩張表 + `CLEAR` + 操作誤差 e、ρ + 搜尋版本 `SEARCH`），過期由 `tests/test_space_assets.py` 擋 |

## 動作空間的 Python 實作（`space/`）

主機的安全閘（`host/safety.py` 經 `twin/space.py`）、資產（`npm run limits`、`npm run space`、`balance/envelope.py`）、`npm run reach`／`collide` 都走這一份；判定的定義見下節。設計研究（`npm run study`、`design.threshold`、`design.select`、`design.run`）也是：變體是帶 rest 變換的場景，`Collider` 把它組進擺位（`check()` 認得它；`Probe`／`Space` 的界還不認得，遇到就拒用）。它原是 JS 版（`web/motion/`、`web/collide/`、`design/*.mjs`）的移植，JS 於 2026-10-19 刪除：刪除前 JS 對 parity 測試案例的回答凍結在 `tests/fixtures/js/`，以輸入的指紋為鍵（`tests/jsfixture.py`：解碼後的網格、catalog 欄位、rig、關節表…），輸入變了就跳過。

- **組成**：coal（hpp-fcl 的後繼）對每個零件的原始三角網格建 OBBRSS BVH：精確距離、布林的「margin 內有沒有點」、接觸段（`tritri.py`：三角面交線，共面與點接觸算碰到，規則同舊 JS 版的 three-mesh-bvh）。IK（closed-form，分支追蹤）、零件擺位、誤差球的 27 個狀態與它們的界（`nbfall.py`）、slab／Gilbert／小球界都是 numba 純量核心（`ik.py`、`nbgeom.py`），不配置陣列、不用 `@`（numba 對 3×3 的 `@` 走 BLAS，~0.5 µs 一次）：一隻腿的 IK 1.8 µs。
- **判定與查詢歷史無關**：探針的記憶（距離、軸、上次的 culprit）由同一個 collider 上所有 Space 共用，但只用來省工：每條靠記憶通過的捷徑都推得出「現在重算的網格距離 ≥ base + more」（`bound` ≤ 兩件的 pad，記憶距離與任何 slab 都 ≤ 距離），這時重算的證明也會通過；回報的停止原因是依零件對順序的第一個違規（culprit 只是先試）。`tests/test_space_history.py`：四條停在網格零件對上的弦，全新 collider 與先走過三條鄰近弦之後，pose、u、stop 逐位元相同（舊的探針在這個測試上停止原因不同）。所以沒有 `forget()`（不需要清記憶），串流游標、`npm run space` 的極值與 home、平衡上限都可重現。
- **與舊 JS 版的差異（都附刪除前的實測）**：
  - 證明鏈不用「沿記憶軸的 slab 自己的閉合」（JS 的 `s0 − s1 ≥ base`：軸來自歷史），也不用 LOOSE（最近點方向的 slab 緊時就以它的閉合判失敗）：沿固定軸的間隙可以在距離變大時縮小（兩件錯身轉過）。從 0,-60,0 停在 y −43.03（L0 × L1 rod_yoke）往 yaw 切片，LOOSE 在 ±0.19° 停（JS 實際走到 ±39.88° 是靠記憶軸），x 在 −1.6／+1.8 mm（JS 實際 ±2.4）；用 `space/oracle.py` 在誤差球的 412 個姿態上量精確距離，這對的最小值從 1.501 mm 一路變大（yaw 5°：2.91；x 73 mm：6.47），12 個極點上的完整檢查全部乾淨。之後一度改由間隙自己的閉合（12 個極點上的網格距離）判，也錯在同一處：最近的特徵在極點之間換手；現在由兩件的三角形樹判（上節）。
  - 小球界的分塊用三角面重心的中位數切（JS：BVH 第 4 層），包圍球以包圍盒中心、到最遠頂點為半徑：都是運動的上界，數值不同。
  - 極值的爬升在 12 個滑動中取**最好**的，不是第一個變好的：兩條停在同一邊界上的 walk 只一致到 TOL（+roll 在 (0, 0, 20, 32.39°)：pitch 停在 1.47392，JS 1.47758），從那裡 roll 推得動 0.012°（> GAIN·h 0.010）或 0，先到先選會走上不同的分支（認證 29.16° vs 33.12°）。滑動都沒變好時，同樣 12 個再加「退離目標」（e_k·sign − ĝ，JS 是同一輪裡依序試）：一道橫過滑動方向的牆會讓直滑在幾 mm 內就停。
  - `hit()` 只要網格相交就標 collision（JS 只在它找到的第一個 margin 內的點距離為 0 時）；只是標籤。
- **對 JS 的閘（`space/parity.py`，隨 JS 刪除）**：刪除前的最後結果：簽章相同；SEARCH 6（二階加比值）之後 Python 的界比 JS 的嚴，4b465f53 對 ada3de0 在 +z（差 1.0 mm）、−yaw（0.38°）、+yaw（1.2°）比 JS 近，oracle 在 JS 的那些終點取樣都乾淨（取樣不是證明，Python 的界在那裡保守）；−y 的差（0.84）由 oracle 駁倒（leg 1 在球裡離開 IK）；兩份 `joint_limits.json` 除夥伴表中心（2.8e-14）外逐值相等。
- **成本：刪除前與 JS 並排**（`space/bench.py`；JS 端 `space/bench.mjs` 逐個 op 對應 `web/collide`、`web/motion`，已隨 JS 刪除，下表是當時的數字）：兩邊各一個行程、同一份輸入（種子固定；接觸邊緣的姿態 = 從零位朝隨機目標走、被網格擋下的停點，另一半取它們的一半，存在 `design/out/bench_poses.json`，依簽章重生）；每項工作交錯跑（先後輪替），記牆鐘與行程 CPU，場景、BVH 與暖機（新 checkout 的 numba 編譯：第一個誤差球檢查 6.6 s）另計；答案逐項比對。單執行緒。重跑（現在只有 Python）：`uv run python -m space.bench [--quick] [--only a1,c,…]` → `design/out/bench.json` 與一張表；felix 上用 `sh tools/felix-run.sh <ref> 'uv run python -m space.bench --out design/out/bench.json' design/out/bench.json`，**只在 load < 8 時量**（load 高時牆鐘無意義，看 CPU 欄）。
  felix，7ba7615，兩次（01:11–01:20，load 3.6–4.8；`design/out/felix/7ba7615/bench_r{1,2}.json`）。牆鐘 JS / Python（兩次），比 = JS ÷ Python（CPU 比在括號）：
  | 工作（40 姿態 = 20 接觸邊緣 + 20 內部） | 定義 | JS s | Python s | 比 | 優化前 Python（dd957f6，03:16，load 5–9）s（對 JS 的比） | 一致 |
  |---|---|---|---|---|---|---|
  | a1 完整報告（每一對網格，不用表） | 同 | 4.19 / 4.48 | 0.47 / 0.58 | 9.0× / 7.7×（9.2× / 8.0×） | 0.57（7.6×） | 碰撞集合相同，near 距離差 0 |
  | a2 動作空間判定（IK、表、網格），`err: null` | 同 | 0.39 / 0.43 | 0.03 / 0.03 | 13.5× / 12.9× | 0.07（5.9×） | 40/40 判定、停止原因與零件相同 |
  | a3 同上加誤差球 | **不同**（Python 整顆球二階＋比值，JS 12 極點一階） | 0.31 / 0.36 | 0.18 / 0.20 | 1.7× / 1.8×（2.3×） | 0.27（1.2×） | 這組 40/40 判定相同（不保證） |
  | b IK，2000 姿態，各從零位 | 同 | 0.39 / 0.47 | 0.16 / 0.18 | 2.4× / 2.6×（3.0× / 3.3×） | 0.47（0.9×） | ok 相同，\|Δq\| ≤ 3e-14 rad |
  | c 關節表 + 夥伴範圍（`limits`） | 同 | 20.2 / 24.1 | 2.96 / 3.50 | 6.9× / 6.9× | 3.71（6.0×） | `joint_limits.json` 相等（夥伴中心 2.8e-14） |
  | d `reach` 4 目標（walk + 12 slice），誤差球 | **不同** | 44.6 / 49.5 | 22.2 / 25.1 | 2.0× / 2.0× | 40.8（1.2×） | 48 個 slice 端點中位差 0.08；36/48 停止原因相同；+yaw 39.6°：JS 靠記憶軸（上節） |
  | e 6 walk + 4 slice，`err: null` | 同 | 13.5 / 15.5 | 1.19 / 1.35 | 11.4× / 11.5× | 3.30（4.4×） | walk 終點 ≤ 0.69·TOL，slice 端點 ≤ 0.0045，停止原因 18/18 相同 |
  | f home 傾斜（每個 base 24 walk），z0 20、40，`err: null` | 同 | 70.1 / 72.3 | 5.13 / 5.58 | 13.7× / 13.0× | 14.6（4.9×） | 錐 18.030/18.029、18.626/18.626°，每方向 ≤ 0.005° |
  | f2 同上加誤差球 | **不同** | 25.4 / 24.5 | 23.2 / 22.2 | 1.1× / 1.1×（1.3×） | 41.6（0.6×） | Python 的錐小 0.10°（17.350 vs 17.452、17.951 vs 18.049：界較嚴） |
  | 設計研究 `plate-e5`（`design.run` 對 `design/run.mjs`，各 6 workers，method-cache 清空；03:37–03:41，load 5.8–12，研究本身佔 6 核） | 同 | 79.6（user+sys 372.9） | 29.3（77.7）；新 checkout 第一次 77.9（78.4）：setup 50.4 s 是 numba 編譯 | 2.7×（4.8×） | — | pick、screen、certify 表在 1e-9 內相同（fingerprint 是程式的雜湊，本來就不同；ray 的快取計數 822/291 vs 802/299 不同）。result.json 牆鐘：JS setup 0.5、screen 41.4、certify 36.8、worst 0.8 s；Python（熱）2.6、12.1、12.6、0.7 s |
- **一道牆（`space/project.py`、`space/probe.py` 的 `fast`、`space/nbprobe.py`）**：串流閘原本只走運動學（IK、關節表、夥伴表：只涵蓋相對自由度 1 的零件對），相對自由度 ≥ 2 的零件對都沒查。`python -m space.wall` 量測（felix，500 條從 home 出發的射線，2500 個串流放行的姿態，c7c4154）：網格拒絕 440 個（17.6 %），其中 105 個（4.2 %）名目上就互穿（深度中位數 2.24、最深 3.57 mm；同腿 motor_block × rod／end_plate 約 2.9 mm、frame/top_plate × rod 與 rod_yoke 夾板、跨腿夾板），串流的停點有 12 % 在互穿中，沿射線比網格牆多走中位數 1.7 mm、最多 108 mm；反過來運動學擋掉、網格允許的空間是 0（夥伴表在樣本上精確）。修正是 `meshes=FAST`：網格只用下界判（整件包圍球帶著誤差球的位移、沿 Gilbert 軸的 slab：此處間隙減整件的位移，或逐頂點在球上的下界、小球閉合，最後三角形樹 `least` 決定），不算精確距離、不讀記憶，所以判定只依姿態（`tests/test_wall.py`：全新平台與走過別處的平台逐點相同），而且它放行的姿態網格測試一定放行。零件對的整串證明在一個 numba kernel 裡（每個探針一次呼叫；Gilbert 先從兩件球心方向的支撐點起步，卡在平行面之間沒收斂的對再多走 400 步：比原本 40 步的版本快 2.5 倍、判定只會更寬，288 個探針上 5 個多放行、0 個少放行）。走法（`project.walk`）：取樣點在誤差球的度量（|Δxyz| + ρ·Σ|Δ角|：球是平移 ≤ e 與繞轉動中心轉 ≤ e/ρ 的凸包，尤拉角的變化轉過的角度不超過三個變化量之和）上相距 ≤ 2e，相鄰兩點的球在線段上相接，中間每個姿態都在某顆已認證的球裡：名目上保有完整設計間隙（網格 walk 只保證 margin/2），也不需要先做運動學前進；第一個失敗的取樣點二分到 TOL。成本（oscar 有負載）：串流每 1 mm 事件中位數 5–9 ms、p99 ~45 ms（運動學 0.45–1.0 ms），所以 server 裡串流閘跑在子行程（`host/wallgate.py`：與 Safety 一起啟動、引擎先暖好；簽章不符就拒絕每個 start；子行程死了，下一次 poll 回報、下一次 start 重生；管線裡一次最多一則訊息：子行程讀到就回 read，閘才寫下一則，其餘只留最新的串流目標、每頁最新的 ranges 與 start——子行程只在兩次走法之間讀管線，建引擎時不讀，60 Hz 的滑桿約 1.6 s 塞滿 8 KiB 緩衝，session 的 send 就卡住：沒有 frame、Stop 排在後面）。回應（`python -m host.streamlat`：滑桿每秒 60 個事件、y ±20 mm、週期 2 s，事件送出 → 認證過的姿態交給主機的 motion）：felix（量測時負載 162，其他 session 的測試佔滿 8 核）p50 14.9 ms、p90 21.9 ms、p99 352 ms；1200 個事件交出 378 個（子行程只走最新的目標，中間的被取代；交出的每一個都等於它回答的那個目標）；即時模擬 rt 中位數 0.88（同負載下閒置 0.93，最低 0.55 vs 0.27）；oscar（負載較輕）p50 12.7、p99 19.6 ms。串流鏈（`host/safety.py`）：子行程每段都從上一段的終點走，主機依序、每次 poll 一個地接手每個認證過的姿態，所以主機拿到的折線就是被認證的那條；串流錨定在主機將要靜止的地方（濾波器的目標，或設定點）；start 被拒或子行程死掉就解除錨定，下一個目標重新 start；串流底下還有 Move 在跑時，目標先保留到 Move 結束（不從半路拉弦）；Move（Go、Script 回 home、Balance 進場）也走 FAST 牆：一條規則決定操作者的每個指令姿態（串流、Go、滑桿的 ranges），這三者開得到的姿態事後不會被 ranges 說成牆外。Balance 的傾斜包絡（`balance/envelope.py`，`home.balance.wall = "fast"`；改了要重跑 `uv run python -m balance.envelope`，felix）與腳本的認證（`tests/test_space_assets.py`）也走 FAST 牆，所以移動中的設定點只有在脫困途中才會在牆外；那時再選 Balance、Script 或 Stream 一律拒絕（still on the way into the motion space），不在 session 執行緒上就地規劃第二條脫困（以前會：數秒沒有 frame、Stop 排在後面、沒有上限）。以前 Move 以網格認證，兩牆之間（網格允許、FAST 不允許；兩牆停點差 p90 0.015、最大 0.23 mm）的姿態 Go 得到、滑桿卻說牆外，停在那裡切 Stream 還要另一個例外（`BetweenWalls`）；`tests/test_stream_chain.py` 以 rays(24, 11)[12] 過 FAST 停點 0.01 mm 的姿態回歸（Go、串流起點、ranges 一致拒絕）。「在空間外」也以 FAST 判：Enable 停在塌落處（`host/host.py`），在 FAST 牆外就是空間外，Go 走脫困到目標，Stream 只走進空間（第一個 FAST 牆內、含誤差球的樣本，不繞行：串流停在極限後 Stop 再 Enable，量到的姿態下垂 0.01–0.02 mm 到牆外，只走一個 0.15 mm 樣本，以前整條路回 home）；「進入」也以 FAST 判，網格測試只留給脫困本身（離開的規則、進空間後的繞行）。2026-10-19 felix 回報的「past the wall」就是這種靜止點，不是 Go 穿牆：Release 後從 yaw ~15° 塌到 z −60.6、yaw 32.1（從 home；模擬重現 −60.6、32.3），Enable 停在那裡，頁面接手主機的目標；L1 R1 25.25° 超過含誤差的 24.2°（極限 25.66° − 誤差 1.45°），所以牆說得對；從 home 走這個目標，直線、先 z、先 yaw 都被拒（94 %、80 %、98 %）。頁面現在對接手來的目標說 the platform rests here（`tests/test_host_rest.py`、`tests/control_pose.test.mjs`）。phase 2 量測（felix，300 條射線，種子 2）：兩道牆幾乎重合（網格 walk 停點減 FAST 停點：中位數 −0.0009、p90 0.015、最大 0.23 mm），但 23 條射線的 FAST 停點網格測試拒絕、26 條的 Move 拒絕走到 FAST 停點：FAST 的 Gilbert 多走 400 步（REFINE），沿收斂後的軸，slab 的逐頂點下界放行了網格測試自己那條軸放行不了的零件對（同一種證明、更好的軸；在這些姿態抽樣誤差球，零件對的距離都 ≥ base）。修正：網格測試對每個零件對先試 FAST 的證明（`probe._open`），放不了的才走原本的路，所以 FAST 放行的姿態網格測試必放行（構造上成立，`tests/test_wall.py` 以這兩條射線回歸）。
- **每個輸入都投影到牆上（`space/project.py`）**：`project(sp, P, to)` = 從 P 的姿態沿直線走 FAST 牆到第一個失敗處（串流閘就是它；腳本、RL 動作夾限也用它）；`ranges(sp, P, pose, box)` = 每一軸在其他五軸固定時、包含 pose 的**連通**區間 [lo, hi]（兩個方向各走一次，永不跳牆：`tests/test_project.py` 的 (−14.37, 24, 32.03, −8.66, −0.42, −9.31) 沿 roll+ 在 15.56° 撞牆、23.56° 又可行，區間只到 15.56），是 generator（每個取樣 yield），gate 在串流目標之間逐樣本走、同一頁的新請求取代舊的。端點往內推 0.05 串流原樣通過、往外推 0.05 停在端點（0.02 內）。成本：home 的六軸 1.9–4.4 s（oscar，約 390 個取樣），遠超 1 ms 的目標：每個取樣要認證約 240 對候選零件，其中 169 對相對自由度 2（同腿 106、跨腿經頂板 51），它們的相對擺位只依兩個關節角，下一步是二維間隙表（關節表的二維版）讓它們 O(1)。頁面以 `{type: ranges, pose, box}` 要（box = 滑桿軌道兩端，走到端點即停、`why` 為 null，省掉軌道外的取樣），回覆只給那一頁（`host/report.py`）。控制頁（`web/control/band.js`，純函式、`tests/band.test.mjs`）在滑桿放開、Home、採用別頁目標（靜止 250 ms 後）、連線與切換模式時要；拖動中本地夾在牆內（端點向內取到 0.01，不等來回），其他五根的區間標成過期（變淡）直到新回覆；軌道畫牆內（綠）、離牆 2 mm／1° 的軟限區（琥珀）、牆外斜線。頁面不含幾何，只畫主機的數字。延遲：oscar 首次約 14 s（子行程啟動、JIT），之後約 5 s（`docs/process/` 262–263）。

  優化前那欄是同一台、同一份輸入的 Python 單獨一次（JS 程式沒變，比值用上面兩次 JS 的平均）。setup（另計）：Python 1.4 s（新 checkout 第一次 14.0 + 暖機 2.1 s：numba 編譯），JS 1.0 + 0.2 s。同工的六列 Python 快 2.4–13.7 倍；誤差球三列 Python 對整顆球做二階加比值、三角形樹，JS 只在 12 個極點讀一階，Python 做的事多，f2 從 41.6 降到 22–23 s 仍只和 JS 打平：這是剩下最值得做的地方（一次 probe 的 28 個球狀態擺位 `pose_state`、`Drift.at` 佔 ~28 %，slab ~17 %，三角形樹 ~10 %；擺位用的 numpy matmul／einsum 加總順序不固定，換成編譯版就不再逐位元相同，所以沒動）。

  優化（每項結果逐位元相同，各有對照測試）：`Platform.solve` 的折半遞迴整段進 numba（`space/ikwalk.py`；一次從零位的 solve ~10 次嘗試，每次 ~50 µs 是 Python：0.69 → 0.18 ms）；broad phase 編譯（`space/nbbroad.py`：25,795 對 × 3 軸的 fancy indexing 每次 2 ms，佔設計 walk 一次 probe 的一半；角點仍由 numpy einsum 擺位，它的加總順序隨對齊變，所以照用以保位元）、coal 的 request/result 每執行緒重用（每查詢省 ~1 µs）：walk + slice 1.07 → 0.35 s；誤差球 slab 跳過下不了最低值的凸包頂點（`nbfall.fall_cap`：curve() 的每組項對點是仿射的，盒內的範數 ≤ 中心處 + Frobenius × 半對角線，邊際含 rest() 對捨入的放大）：機器的判定 24.9 → 17.0 ms／姿態（同 load 13）。極值與 home 全管線（`npm run space`）沒有並排：JS（`design/space.mjs`）只到一階、Python 二階加比值，同序做不到；home 的 tilt（f）就是管線 17 個 home 工作本身，在 `err: null` 下兩邊定義相同。

## 頁面不跑 IK（主機給關節向量）

IK 只在主機（`space/ik.py`、`space/platform.py`）。頁面畫機台只用關節向量（6×6 rad，`[leg][A, Rc, R1, Rr, R2, R3]`）組 FK（`web/kin/placement.js` `jointState`：頂板 = poseT(pose)·home，每個剛體含 mount 都在自己的鏈上），關節向量全來自主機：

| 來源 | 關節 | 實作 |
|---|---|---|
| 即時 frame | `sim.joints`：MuJoCo qpos 直讀（`twin/mjcf.py` 的 `ref` 讓 qpos 就是 rig 的 q），1e-5 rad（曲柄 68.8 mm 處 0.7 µm）；比對 pose 再解 IK 更真：迴路柔性、塌陷、折腿照實畫 | `balance/joints.py`、`host/report.py` |
| ghost（Idle、Script、Balance） | `host.targetJoints`：主機對 `host.target` 的完整 IK，每個 plant 一個 Platform 逐 frame 追蹤分支（失敗時從零位重解一次；不是 session 狀態，不進 snapshot）；Stream、Move 不送（ghost 畫頁面的滑桿：頂板由姿態擺、腿由 `/api/place`，見下） | `host/report.py` `Drawn` |
| agent 頁 `twin.setPose` | `POST /api/place` | `host/place.py` |
| agent 頁 `?sim=` | `/api/simulate` 每幀的 `joints` | `host/simulate.py` |
| 回放頁 | 錄製檔的 `joints`（機台）、`setpoint_joints`（ghost：主機沿整段 run 追蹤分支解，時間上 unwrap，頁面在取樣間內插）；沒有關節的舊錄製檔拒播（重錄：`uv run python -m host.record`） | `host/record.py` |

- **`/api/place` 的分支追蹤是無狀態的**：請求帶 `from` = 頁面上一個答案 `{pose, joints}`，主機 `Platform.restore` 到那裡再走（與已刪的 JS `platform.js` 在頁面裡的追蹤同語義），沒有 `from` 就從零位。主機不存每頁狀態（不必過期、任意多頁、重啟不丟），壞的 `from` 也做不出錯答案：曲柄分支依名稱保持、每個答案都驗閉合，`from` 只選最近的萬向節解；不是該姿態自己的關節會讓 walk 跳分支而被拒（`tests/test_host_joints.py`）。`rig.js` 在「從上一個走不過去」時改從零位再問一次（與 `/api/report` 的從零位一致）。
- **frame 成本**（oscar，`report.frame` + `json.dumps`，各 300 幀的 p50）：Stream 1.49 → 1.85 kB、72 → 83 µs；Script 1.51 → 2.24 kB、69 → 101 µs；Balance 1.93 → 2.66 kB、181 → 213 µs（60 Hz 下 1.3 % 的 frame 週期）。線上是 permessage-deflate（瀏覽器都提出、aiohttp 預設接受，context takeover，傳輸緩衝裡是壓過的位元組）：Stream 345 → 354 B、Balance 602 → 839 B（單獨壓 758 → 913、942 → 1221 B）。`host/server.py` 的 `BACKLOG`（積壓多少位元組起跳過 frame）4096 → 6144：4096 原本是 6.8 幀壓過的 Balance，關節加進來剩 4.9 幀，6144 回到 ~7 幀（Stream 17 幀；不壓縮的客戶端 2.3 幀）。原註解的「~3 幀」是以未壓縮算的（當時 2.1 幀）。錄製檔 143 → 566 kB（golf-offset，600 樣本）。
- **控制頁 ghost：頂板即時、腿等主機（`web/control/target.js`）**：拖 Target 滑桿時，頂板與頂座只由姿態擺（`placement.js` `bolted`：頂板 = poseT·home、mount = poseT·M_i，不需 IK；`tests/test_web_fk.py` 對主機 IK 解的擺位 1e-9），在輸入的同一個 animation frame 畫出；腿是 `POST /api/place` 的關節組 FK。決策只有一個擁有者 `target.js`：`pose.js` 只轉交滑桿的姿態（確定與否、是不是主機自己的目標 adopted）並依目標 settle、問牆，`ghost.js` 只畫 `show({plate, legs})`。
  - **狀態與判定**：最新輸入 P 與它的判定、目標（最新的確定或閉合的姿態）與它的判定、lastOk（目標經過的姿態——確定的輸入、目標本身、閉合後接手的輸入——最新閉合的答案：它的腿、下一問的 `from`、目標被拒時退回的地方；目標沒到過的舊輸入的答案不算。確定的拖曳每個答案都已被下一個輸入超過，仍算：腿落後一個答案、不凍在拖曳起點）、lastV（最近一個輸入的判定：有答案的，或確定的、拖回已閉合目標的算 ok）。判定 = `{ok, joints} | {refused, failed, why} | {noAnswer, error}`：沒答案（逾時、網路、異常的回應）永遠不是拒絕；從 lastOk 走被拒時從零位再問一次，再問沒答案仍算第一次的拒絕。
  - **問法**：同時最多一問、間隔 ≥ 1000/30 ms（≤ 30 Hz）、只問「正在顯示、還沒判定的姿態」：被取代或被丟掉的問題之後再問，被拒或沒答案的不重問（不會迴圈）；兩次嘗試共用 5 s 期限。離開滑桿模式時進行中的問題 abort、答案作廢；主機重連（`pose.home`）忘掉所有判定，不另問；進入滑桿模式也忘掉並重問目標與牆（hello 一定重設模式，所以重連只問一次）。拖回已閉合的目標直接沿用它的判定，不再問。
  - **顯示由狀態推出**：頂板在 P，除非 P 被拒／沒答案，或 P 不確定、還沒答案、而且輸入時 lastV 不是 ok（`P.held`：輸入當下決定，之後晚到的舊輸入答案不改它）——那時在目標，提示沿用那個判定。所以拖過可達邊界時頂板與提示都停住，不在 P 與目標之間以輸入頻率閃，直到某個輸入閉合才再跟手；拖回可達範圍時，舊輸入晚到的拒絕也不會把新輸入的頂板拉回目標；確定、adopted、拖回已閉合目標的輸入照樣立即顯示。腿：姿態閉合就畫它自己的；還沒判定（必有一問在飛或排隊）而姿態確定或 adopted 時畫 lastOk 的腿（落後一個答案）；其餘不畫腿。
  - **目標只在三種時候變**：確定的輸入（立即）、比目標新的輸入的答案閉合、目標本身被拒（退回 lastOk，`onTarget {back}`：pose.js 在那裡重新 settle（碰撞檢查）並問牆；退回的姿態屬於它原本的擁有者（主機自己的或使用者的：pose.js 的 `hosts` 跟著它）；P 是 adopted 或 sent 時退回不送出）。靜止時目標絕不是被拒的姿態，兩個例外：沒答案的確定姿態（沒答案不是拒絕），以及還沒有任何姿態閉合時（重畫或重連後目標就在可達範圍外：沒有可退的地方，目標停在被拒的姿態，提示照實說）。
  - **呼叫端的契約**（`follow` 與 `sent` 是拖頂板的介面，`web/control/drag.js`）：`pose.set(p)`、`pose.follow(p)` 回 `{ok, pending}`（ok：p 現在就是目標；pending：等主機答，閉合才接手；被拒過的姿態兩者皆 false）。`follow` 是 3D 視圖拖頂板：不問牆，它造成的目標變化標 `sent`，`onPose` 不再串流（`sync.js` `streamed`）——Stream 裡拖曳每個指標姿態都自己 `stream(p)`、不看 `ok`（超出可達時主機沿牆滑；答案晚到也不會把舊姿態排在新姿態後面送出）；`tests/control_sync.test.mjs` 擋下以 `follow()/set()` 的 `.ok` 決定是否送出的寫法。
  - **測試**：`tests/control_target.test.mjs` 對主機模型跑 3000 個種子的隨機事件序列（確定／不確定／adopted 的輸入、閉合／拒絕／逾時／網路錯誤／錯答、時間、模式切換、重連且主機可達範圍改變），每個事件後檢查：(a) 畫出的腿是頂板自己的，或（有一問在飛／排隊時）目標經過的姿態中最新閉合答案的腿（由畫面與主機的答案推，不讀 lastOk）；(b)(c) 靜止時頂板 = 目標、腿 iff 目標閉合、顯示的都有判定、提示 = 最新輸入的判定；(d) 最多一問在飛；(e) 目標只依上述三種方式變，靜止時不在被拒的姿態；(f) 從畫面與主機的答案讀（不讀 target.js 的狀態）：兩個閉合的答案（或確定的輸入、拖回目標、進入模式）之間，頂板為不確定的輸入離開目標至多一次，且答案只在關於那個姿態時才把頂板從不確定的輸入上移開。固定情境（`tests/control_target_cases.test.mjs`）：拖回已閉合目標不再問、adopted 時退回不送出、舊輸入晚到的拒絕不動新輸入。變異測試抓得到：不重問、兩問同飛、沒答案當拒絕、舊答案蓋過新目標、拒絕不退回、閃爍、由晚到的判定決定停住、重畫沿用判定、拖回目標不接手、退回當使用者的送出、舊輸入的答案當 lastOk、提示不停住、確定與拖回不算 ok。
- **牆是可達性的充分保證（「確定」的論證，`web/control/wall.js` `inWall`）**：主機的 ranges（`space/project.py`，FAST 牆）對每軸 k 認證從它的目標沿 k 到 [lo, hi] 的整段（其餘五軸不動）：每個取樣點的整顆誤差球（平移 ≤ e = 1.5 mm、轉動 ≤ e/ρ，ρ 150）都可行（IK 在分支上閉合、每個關節在範圍內、每個零件對保有間隙），相鄰取樣點的球在線段上相接（間距 ≤ 2e）。所以只差那個目標一軸、落在該軸新鮮區間內的姿態一定可行——比 IK 閉合更強（還無碰撞）；容差 1e-9 ≪ e。不涵蓋（交給主機答）：離開牆的目標兩軸以上（可行集非凸；放開滑桿後新牆回來前（oscar 3–9 s）拖第二支滑桿）、沒有牆（還沒回、被拒、重連後）、adopted 的目標、Home。主機仍拒絕一個確定的姿態時（實作不一致）以主機為準：目標退回。
- **延遲**（輸入 → 畫出；頂板不等主機正是為了這欄：先前同一套節流問 felix 的答案 p50 26–43、p90 71–139 ms、尖峰 1.3–3.9 s，`web/control/ghostlat.js` 與 `pace.js` 是那次量測，研究用，沒有頁面載入它們）：

  | 量測（measured on oscar, server local：`host/server.py` 8712） | 頂板 | 腿（答案到達，60 Hz 拖曳）p50／p90 |
  |---|---|---|
  | `target.js`（ace769f 起） | 同一幀（`input` 處理 0.1 ms 內 `onShow`，畫在下一個 animation frame） | 7.4／17.6 ms，再加下一幀 |

  felix 經 WiFi 的延遲未量測（頂板不受影響；腿約落後上列 felix 問答的時間）。

## 頁面的幾何問題（`host/inspect.py`，Python 回答）

頁面不跑碰撞器：碰撞報告、單獨轉一個關節、熱圖都問主機（`web/inspect.js` 的 `ask`），由 `space/` 的同一個精確網格碰撞器與關節表回答，頁面只畫。只回答本機的請求；第一個問題才載入網格（~1 s）；全部依序在一個 worker 行程裡回答（`host/worker.py`，第一個問題才啟動）：coal 查詢持有 GIL，以前在伺服器的執行緒上，每次放開滑桿的自動碰撞檢查（30–115 ms，第一次 ~1 s）都拖慢即時 session 的執行緒。

| 路由 | 回答 | 實作 |
|---|---|---|
| `GET /api/inspect` | `{margin, zone, limits, stale}`：主機的假設（間隙、軸承區、關節表在不在、過期原因） | `space/report.py` `Inspector.hello` |
| `POST /api/report {pose}` | 自己的 IK（從零位）→ `{ok, minClearance（null = margin 外）, collisions, near（最近 12）, contacts, place}` 或 `{ok: false, unreachable}`；30–115 ms | `Inspector.report` |
| `POST /api/joint {leg, joint, qDeg}` | 從 CAD 擺位單獨轉一個關節，只查它的兩個剛體（關節表掃的就是這個）；另附每個零件的擺位 `state` | `Inspector.joint` |
| `POST /api/heat {pose}` | 報告 + `heat {parts:[{id, pos, d}]（base64 float32）, facets, fade, ms}` | `space/heat.py`（見使用者操作頁的熱圖） |
| `POST /api/place {pose, from?}` | 主機的 IK → `{ok, joints（6×6 rad）, failed, why}`；`from` = 頁面上一個答案（見〈頁面不跑 IK〉）；不經 Inspector，自己一把鎖，解 ~10 µs | `host/place.py` |
| `GET`／`POST /api/simulate {scenario}` | 腳本清單；在模擬機器上跑一個腳本的 60 fps 取樣 `{name, label, T, fps, ratio, frames:[{t, pose, joints, setpoint, q, qTarget, qd, load}], ms}`（agent 頁 `twin.simulate`） | `host/simulate.py`（不經 Inspector 的鎖，自己一把） |

欄位名與意義沿用 JS 的報告（`web/collide/view.js`，已刪）；`place` 是每個被點名零件的世界變換，熱圖的頂點在零件自己的座標。

## 動作空間的定義（`space/`）

可行 = IK 在追蹤的分支上閉合（不跳分支）∧ 每個關節在掃出的範圍內 ∧ 每個夥伴範圍成立 ∧ 沒有軸承區外的接觸 ∧ 非同腿零件間隙 ≥ `CLEAR`。便宜的先判（IK、查表：µs），網格最後（ms）。平台物件 P（`space/platform.py`，`save`/`restore` 快照）帶著 IK 分支，所以每個查詢都從 P 的姿態沿連續路徑走過去。

零件對依**相對自由度**（兩剛體之間最短路徑上的關節數；靜止件合為 S、頂板與所有頂座合為 P，`space/pairs.py`）決定由誰判：

| 相對自由度 | 零件對 | 判定 |
|---|---|---|
| 0 | 頂座 ↔ 頂座（鎖在頂板上） | 鎖合位置算一次（`probe`）；`check` 照舊帶著報告 |
| 1 | 相鄰剛體（關節表）；夥伴：曲柄 ↔ 任何靜止件（A）、叉 ↔ 頂板或任何頂座（R3） | 一維表（`joint_limits.json`）：只有一個關節能動它們，擺位只依那個角 |
| ≥ 2 | 其餘 | 網格 `probe`（`space/probe.py`）：布林、遇到第一個就停、上次的肇事對先測；非同腿問「margin 內有沒有點」，同腿問接觸段（共面或軸承區內的接觸不算） |

- 成本（JS 版實測：80 個隨機姿態，同一姿態交錯量測；兩次都在其他 session 的負載下）：`check`（帶關節表）中位數 45.3 → `probe` 12.8 ms（load 15–20，3.5×；p90 90.9 → 17.9 ms），105 → 21.6 ms（load 30–40，4.9×）。不帶關節表的 `check` 238 ms：相鄰剛體在軸承區內的接觸要逐三角面算完。頁面的檢視不在這裡：由主機的 Python 碰撞器回答（`space/report.py`，見「頁面的幾何問題」）。
- `walk`/`segment(P, to)`：先找運動學的根（2 mm / 1° 前進 + 二分；在 reach / branch 根往內退 0.01，讓動力學的差分可解），再在它之內用網格驗證：每步讓每個移動零件的包圍球位移 ≤ `step` = margin / 2（|Δc| + ρ·θ；步長這麼短時擺位視為單調變化）。兩件每步最多靠近 margin，兩個取樣點都清出 margin 時，中間至少還有 margin / 2：要求間隙的零件對在取樣點之間**不會接觸**，但間隙可能短暫低於 margin（最低 margin / 2）。只要求不接觸的同腿零件，壁厚 < 2·step 才可能被跳過。第一個違規二分到 0.01 mm / 0.005°；步長縮到容差以下零件仍移動超過 `step` 時以 `singular` 停下。回傳 `{pose, u, stop}`，P 停在最後可行的姿態；generator 中途被丟棄時 P 回到起點。夥伴範圍掃描的角步長也依同一原則：轉動零件最遠點每步移動 ≤ margin。
- `slice(P, axis, sign)`：沿一軸的連通可行區間，三個 pass：運動學 → 網格 4 mm 步 → 網格 `step`（認證）；generator，每個 pass 結束 yield 一次，網格 pass 中逐步 yield（分時用）。
- 停止原因 `stop`：`reach | branch {legs, within?}`、`joint {leg, joint, qDeg, limitDeg, slackDeg, a, b, partner?}`、`collision | clearance {kind, a, b, need?}`、`singular {moved}`；`space/kinematic.py` `stop_text` 給一行文字。
- `path(P, poses)`／`certify(P, poses)`：一條折線（規劃好的移動、腳本）逐段走，回傳 `{pose, index, u, stop}`：停在第 index 段（往 poses[index]）的 u 處。Python：`Space.certify_path(poses) -> PathWalk`。
- **操作誤差（機器的動作空間，`space/error.py` + `drift.py`、`nbfall.py`、`nbtree.py`）**：實機姿態和指令最多差 e 的零件位移（|Δc| + ρ·θ；`ERR` = {e 1.5 mm, ρ 150}，取模擬的追蹤誤差，實機要加歸零殘差：**待使用者定**）。一個姿態要算可行，它周圍這顆球裡每個姿態都要設計可行。球是平移 ≤ e 與轉動 ≤ e/ρ 的凸包，在姿態之外讀 27 個狀態（12 個極點：±e 沿 x y z、±e/ρ 繞 x y z；15 個兩軸混合，都在球面上；都在 P 的分支上解），每個量由它們得到斜率與整個曲率（`space/nbfall.py`）：一次項 = 平移三軸、轉動三軸各自斜率歐氏和中較大的那個，二次項 ≤ 曲率三個分塊 Frobenius 範數最大者的一半，再往上的項由來源的比值 r 定（該腿關節級數的第二項比第一項）：至少是從第三項起的等比級數 `(lin·r/2 + quad)·r/(1 − r)`，靠近奇異時取樣到的三階長得比等比快，r > 1/(2·KAPPA) 處再乘 2·KAPPA·r（KAPPA 由 39 個任務 4693 個姿態、16.9 萬個關節擺幅的球面取樣校準，取涵蓋全部所需的 3 倍）。比值是估計：三階壓過二階的來源（曲柄死點附近的 acos）會讀低，那裡由 reach 餘量擋。只用一階時，關節擺幅、間隙在極點之間的曲率漏掉（審查：R1 超出表 0.001–0.006°、跨腿間隙 1.465–1.499 mm）；靠近奇異（曲柄與連桿共線、萬向節 Rr 與 R3 共線）時關節在 1.5 mm 內擺 10–40°，二階也不夠，比值 ≥ 1 就停（`singular {legs, within, joint}`）。取最小值的量（最低的頂點、最近的特徵、最緊的那條腿）要**逐項**讀（每個頂點、每片三角形、每條腿各自的變化）再取最小：12 個極點上讀「最小值本身」的變化，在最小的那項於極點之間換手時不成立（審查以真實球面取樣抓到：腿在 (1, −1, 1)/√3 方向 0.97 mm 處解不出、同腿零件相碰、+z 的 L0 × L1 只剩 1.426 mm）。主機、`motion_space.json` 用它（簽章含 e、ρ）；設計研究不用（`err: null`）。
  - 關節：每個關節在球上轉多少（`slack` 的 `dq`），關節表與夥伴表就各縮多少；有狀態解不出就停（reach／branch，`within`）。每條腿解得出的三個條件寫成餘量（`space/reach.py`：曲柄的 h − |k|，下對 Rc、R1 與萬向節 Rr、R2 兩個 PK2 子問題的判別式），各自扣掉在球上的下降仍要 ≥ 0，否則 reach 停：極點都解得出、極點之間解不出的腿也擋得住（−x 的 leg 5：曲柄餘量 3.6 mm，在球上最多降 3.59）。
  - 網格零件對要多留「球上會靠近多少」，由便宜到貴試，每個都是兩件距離在整顆球上的下界（每點的變化如上，比值取帶動兩件的腿中較大的）：上次距離減掉之後的相對位移 → 沿上次那個軸的 slab → BVH 第 4 層小球的界（任何運動都成立，但不分方向：一起動的兩片夾板會被算成整個相對轉動的力臂，1.2–1.5 mm，實際只靠近 0.1–0.2）→ 沿兩件凸包最近方向的 slab（Gilbert 演算法，只用支撐點）→ 網格距離加沿最近點方向的 slab → 都不過時，兩件的三角形樹一起走（`space/nbtree.py`：節點的包圍球帶著它在球上的位移、小節點沿 Gilbert 軸的 slab、兩片葉子沿三角形本身的最近點方向，`space/nbtri.py`），看到的是近處的特徵本身，不是凸包。slab 在球上的下界逐頂點讀（`nbgeom.lowest`）。舊 JS 版最後一步是 12 個極點上網格距離的閉合（之前還有 LOOSE：沿最近點方向 slab 的閉合），兩者都只在極點上成立，Python 沒有。
  - 判定不依查詢歷史（上節）：舊 JS 版靠 collider 共用的記憶挑證明，同一姿態的判定會隨之前走過什麼而差（golf 平衡傾斜 211°：單獨 11.94°，緊接 212° 之後 12.17°）；Python 版由 `tests/test_space_history.py` 守住。
  - slab：沿一個固定在零件 i 上的方向，k 的凸包支撐減 i 的，是任何擺位下兩件距離的下界，µs 級。沿最近點方向、兩件的近側又正是凸包（面對面的塊）時，它等於距離本身，在球上的閉合就是間隙的閉合。JS 版實測：4 個姿態 58/58 對的 slab 等於距離；取樣姿態的閉合最多到 slab 閉合的 0.95（取樣有種子）；12 個極點上的距離都 ≥ slab − 閉合。
  - 成本（JS 版，home 切片，load ~7）：只用網格距離算閉合時，y− 20 s、x− 120 s（每條約 4,100 次精確距離：夾板對 12–18 ms 一次，同腿 `plate_lower` × 夾板要證明 3.5 mm 內沒有點，約 100 ms）。加上 slab 與凸包軸後 4.2 s、7.9 s，每條只剩 5–7 次精確距離。凸包是便宜的保守距離，上面否決 conservative advancement 時缺的就是它（設計空間還沒用上）。
- 極值（`space/extent.py`、`pipeline.py`）：最大化一個目標（某軸 ±、某腿曲柄角 ±）。從現在的姿態沿梯度推到邊界；再對每個座標 ± 滑 h、再推，取最好的（上節）；沒有就換**橫移同時往目標反方向退**的變體（邊界凸進橫移的路時，直接橫移在幾 mm 內就進牆；−y 因此從 −43.7 到 −120.8）；都不行 h 減半（10 → 0.5 mm / 5 → 0.25°）。每一步都是 walk（路徑記下每一段直線），所以極值是從零位連續走到的。三個 pass：運動學爬升 → 網格（4 mm 步）重走它的路徑、被擋就從那裡接著爬 → 整條路徑用 0.75 mm 步重走（認證），又被擋就從那裡用認證步長再爬。結果是區域最佳，所以是全域極值的**下界**，所以再加兩層（`pipeline.py`、`reseed.py`）：6 棵隨機樹（`explore.py`，掃描步長）的各目標最佳節點，與所有結果在 6 個對稱（`symmetry.py`）下的像，都當種子（走種子的路徑，再爬），每個目標最多 2 輪、每輪取超過現值 2 mm／° 的最好一個；某一題卡在頂點（−z 時六個 R1 同時頂住）或牆邊時，別題或對稱像到過的地方會帶它過去。每軸的極值取所有題認證到的姿態中最遠的。
- home（`space/home.py`）：(0, 0, z0) 中傾斜錐最寬的那個（`mechanism.md`〈Home〉）。`tilt(space, P, z0)` 是 generator（走路時跟著 walk yield）：先走到基點，再沿 24 個 (roll, pitch) 方向各走到停；`best(rows)` 取錐最寬、`TIE` 0.1° 內面積最大的。`pipeline.py` 和極值一起放進 pool。
- 一個指令走一個 walk、平台停在可行點時會記住「網格已清過」，下一個 walk 不重驗起點：串流的小步每步只要一次 probe。
- **試過、否決：在網格上做 conservative advancement**（每對零件證明一段餘裕 σ，兩件累計位移 ≤ σ 前不再查）。σ 用世界包圍盒間距或布林查詢「need + t 內有沒有點」（t = 8/3/1、4/1、16/4/1、2 mm）。6 條射線、逐步結果與每步全查**逐位元相同**，查詢次數少 4–6 倍，牆鐘卻慢 2.6–11 倍（14.1 s → 36–160 s）：JS 版 three-mesh-bvh 的 `closestPointToGeometry` 在 need + t 證明「沒有點」的成本隨 t 陡增（BVH 剪枝變弱），而擋路的都是一直很近的對（跨腿 `rod_yoke` 夾板 1.5–8 mm），σ 幾步就用完。要有效得先有便宜的保守距離（代理幾何或 SDF），沒有做。另外量過：x→−x 鏡像在零件層級不成立（每腿 driver PCB 偏 35 mm、`frame/top_plate` 差 2 mm），不能拿對稱省算；下半腿（曲柄、夾具、連桿）只依 upper 點，但靠近的對都在上半腿，3-D 表幫不到。

## Part id 與名稱

- **id**（`0-0-5-1-1#2`）= 組件樹的子索引路徑 + leaf 內的 solid 索引；build 合成的零件用保留前綴：齒輪箱 `100+腿號-…`、曲柄延伸墊片 `200-腿號#0`（沒有 `cad/crank_hub.step` 時才有；study 的墊片 `ext-腿號` 只在記憶體）。換上的 hub 沿用原 hub 的 id，`catalog.json` 的 `cad_path`/`cad_body` 則是 `crank_hub.step` 的。在同一份 STEP 結構下是穩定的；它是 GLB node 名，也是所有資產之間的鍵。用 `-`/`#` 是因為 GLTFLoader 會刪掉 `.` `[` `]` `:` `/` 和空白。
- **name**（`legs/leg_0/rod/end_plate_a`）= 給人和 agent 用的階層名，由 catalog 生成。成對零件用 `_a`/`_b`（沿 A 軸由內而外），頂座用 `plate_lower`/`plate_upper`；同類多個的用 `_0.._n`。
- 配件的 id 帶命名空間前綴（`cam-0-0#27`），不會撞到主 STEP。
- 組織：`frame/…`、`legs/leg_i/drive/{motor/…, motor_block, gearbox/<零件>}`（齒輪箱零件如 `gearbox/output`、`gearbox/belt_2`、`gearbox/bearing_35x47x7`）、`frame/camera/…`、`legs/leg_i/{crank, crank_yoke, rod, rod_yoke, fork, mount}/…`、`platform/moving_plate`、`frame/cover`。腿底下的群組 = 運動學剛體；`drive/` 裡輸出輪隨曲柄轉，馬達輪與中間軸依 `legs[i].drive.groups` 以 16×、4× 曲柄角轉動（`kin/placement.js`）。

## Viewer（唯讀，由 agent 操作）

agent 頁（`index.html`）：**畫面純觀看，沒有任何 UI 互動**；所有操作由 agent 透過 `window.twin` 或 URL 參數完成。使用者自己操作用另一頁（下一節），回放另有一頁；各頁各自一份場景，互不干擾。

- URL：`?pose=x,y,z,r,p,y&view=az,el,dist&iso=<pattern>&collide=1&sim=<情境>&playback=0.25&eye`
- 模擬（主機跑，要 `npm run serve`）：`await twin.simulate('sway', {playback, loop})` 請主機在模擬機器上跑腳本（`POST /api/simulate`，`host/simulate.py`：主機經模擬 USB 把腳本串給驅動器、MuJoCo plant，與 control 頁 Script 模式同一條路），回傳 60 fps 的取樣後播放（`playback` = 播放倍速）；狀態列顯示真實姿態、對主機設定點的誤差、驅動器負載、馬達 RPM。腳本是 `host/scripts.py` 的（`GET /api/simulate` 列出），從主機回 home 後起算；同一腳本第二次直接回快取（資產重建後重算）（第一次含建 session，數秒到數十秒）。`twin.simFrame(res, t)` 定格到某時刻（截圖用）；`twin.stopSim()`。
- `twin.eye()`：從相機看出去（`rig.camera`，針孔、4:3 letterbox，不畫折射）；`twin.view()` 回到一般視角。
- `await twin.setPose([x,y,z,roll,pitch,yaw])` → `{ok, crankDeg[6], failed[], why, stale?}`：主機解（`POST /api/place`，從上一個畫出的姿態走過去，走不過去就從零位解），頁面依關節畫。失敗時保持原狀（crankDeg 是問的當下畫著的；還沒畫過任何姿態時為 null）；被之後的 setPose／播放幀／inspectJoint 超過的答案不畫（`stale: true`）。`await twin.inspect(pose)` 先 setPose 再問 report；不可達回 `{ok: false, unreachable}`，被超過回 `{ok: false, stale: true}`。
- `twin.view(az, el, dist, [tx,ty,tz])`：相機（az 從 +X 往 +Y 量，單位度；dist 單位 mm）。
- 碰撞（主機回答，要 `npm run serve`）：`await twin.inspect(pose, {ghost})` → `{collisions:[{kind,a,b,count,at,bearing}|{kind:'joint',leg,joint,qDeg,limitDeg,a,b,at}], near, minClearance, contacts, place}`（間隙全在 margin 外時 `minClearance` 為 `Infinity`），碰撞零件紅、近距離琥珀、其餘半透明，並畫出交線；`await twin.inspectJoint(leg, 'R2', 128)` 從 CAD 擺位單獨轉一個關節看它撞到什麼（純網格：轉過頭穿透到面不再相交時回報無碰撞）；`twin.clearCollision()`。
- 零件（pattern 是 glob：`*` 不跨 `/`、`**` 跨層、`?` 單一字元、`a/**/b` 也比對 `a/b`；pattern 會連同整棵子樹一起比對，所以 `legs/leg_0/rod` 就等於整個 rod 剛體。例如 `legs/*/fork`、`**/screw_*`）：`find`、`isolate(pattern, ghost)`、`colorize(pattern, ghost)`（回傳 legend）、`style(pattern, {color, opacity, visible, finish})`、`reset()`、`tree()`。
- 也暴露 `catalog`、`rig`、`kin`、`scene`、`camera`、`target`。陰影圖只在模型動了才重畫：直接改 `twin.scene` 或零件（visible、opacity、castShadow、matrix）之後要呼叫 `twin.moved()` 再 `twin.render()`，否則截圖裡的陰影是舊的（API 呼叫自己會處理）。API 以 `web/parts.js` 與 `web/main.js` 的檔頭註解為準；組裝在 `web/boot.js`。

## 使用者操作頁（control.html）

使用者自己操作的頁面，與 agent 頁分開（各自一份場景，不暴露 `window.twin`）；agent 不透過它做事。各區塊的行為以 `web/control/*.js` 檔頭為準。**頁面是操作面板，不是控制器**：唯一的控制器是 Python 主機（`host/`），頁面經 `/ws`（`link.js`）送命令、畫它回報的 frame（`{host, sim}`，協議全在 `host/report.py` 檔頭）。所有連上的頁面看同一台機器，一頁換模式，其他頁跟著顯示（頁面送出的模式在主機確認前不被舊 frame 蓋回；倍速是 session 的，各頁依 frame 的 `sim.k` 顯示）。目標由主機決定歸屬：frame 的 `host.targetBy` 是最後送串流目標或 Go 的頁面 id（hello 的 `you`），那一頁畫自己的滑桿，其他頁畫主機回報的 `host.target`。命令的回覆（`refused {re, message}`、`planned`）只送給發出命令的那一頁，依 `re` 交給對應的卡片（脫困的拒絕例外：模式與 Go 是每頁共有的，送給所有頁面）；`error` 是 session 或模擬世界的事（球掉了、重啟），每頁都收到。session 致命錯誤時主機關掉所有連線，頁面自動重連到新 session，錯誤訊息保留到新的 hello。無聲斷掉的連線（WiFi、睡眠）：session 在跑時頁面 4 s 沒收到任何訊息就丟掉重撥（暫停時沒有 frame，不算）；伺服器每 10 s ping 一次（aiohttp heartbeat），5 s 沒 pong 就關掉那頁。

- 機台：實體 = 機器回報的平台位置（模擬時是 `sim.world` 真值與 `sim.joints`：MuJoCo 的關節角，依關節畫，迴路的柔性與塌陷照實顯示；實機會是編碼器 FK 與主機的 `host.joints`），半透明 ghost = 目標（Stream、Move 畫滑桿：頂板與頂座由姿態直接擺、腿等主機的 `/api/place`（`target.js`）；其他模式畫主機回報的 `host.target` 與它的 `host.targetJoints`；`ghost.js`；同一剛體的零件合併成一個 mesh，37 個 draw call 而非 145）。球與主機估計值的環來自 `ball.js`。
- 元件依用途分三類，外觀不同（`look/kinds.css`；兩種主題都看得出來）：**控制**（淺色卡片 `.card`、▸：Power、Target、Script、Collision、Pitcher）、**觀測**（深色儀表 `.panel`、○：Now、Pose · Cranks、Drives、Tracking、Ball、Camera）、**系統**（毛玻璃 `.sys`、■：頂部系統列、Show 彈出框、視角方塊、點零件的卡片）。頂部列整條是一個系統元件（`bar.js`、`look/topbar.css`），分段以細線隔開：名稱｜SIM｜MODE｜VIEW（Ghost、Show ▾、Dark）｜WINDOW｜Reset layout、?；模式選取是中性色，不用卡片的琥珀色。
- 桌面（`win/desk.js`、`look/desk.css`）：每張卡片與面板都是可自由移動、可重疊的視窗。只有右上角握把能拖（拖標題不動）；按住 Shift 時吸附到畫面邊緣與其他視窗（並排留 10 px、邊對齊，14 px 內才吸；另一軸 48 px 內的視窗才算），虛線導引；左上角 macOS 式 − / + 依序切換尺寸 c / s / h / m / l（c = 收合：只剩標題與最少的摘要，如 Power 的狀態與每腿點、Drives 的峰值與腿、Tracking 的距離、Now 的狀態字）。同一份 markup 依尺寸顯示（`data-min`、`data-only`、`data-c`）。尺寸級距時離畫面邊緣最近的角不動，視窗朝反方向長。版面：使用者沒動過時依計畫排（左欄控制、右欄觀測、下排 Now 與時間軸，時間軸填滿中間的空間、放不下就換小一級；欄太高時由下往上把視窗降一級），模式切換、內容變高、視窗大小變了都重排；一旦拖過或改過尺寸，版面就是使用者的：每個視窗記住最近的角（錨點）與尺寸，存在這個瀏覽器（localStorage；不能存時只在這頁有效），視窗變高時錨點那一角不動；Reset layout 回到計畫。手機（≤ 640 px）改成單欄：模型留在上半，視窗在下半捲動，不能拖。幾何（吸附、錨點、級距、計畫）是純函式（`win/geometry.js`，`tests/control_layout.test.mjs`）。
- 時間圖表（`chart/timechart.js`）：Pose、Cranks、Drives 的負載、Tracking、Ball 全部用同一個模組，共用一份歷史（每個主機 frame 一筆，依機器時間 t，保留 60 s）、同一個時鐘與時間窗，所以同一時刻在每張圖的 x 相同；頂部 WINDOW 滑桿連續（無刻度）、log 尺度 1–60 s。每張圖只宣告畫什麼（序列、y 範圍：固定／從 0 自動／對稱自動、刻度、極限色帶）；目標虛線、實際實線；自動比例 1-2-5 階，變大立即、變小要連續 1 s 用不到；約每個像素一點抽樣；右側是各實線的當下值，彼此推開不重疊。
- 倍速（頂部 SIM）：模擬時間 ÷ 真實時間，一個 log2 滑桿（1/64× 到主機的 `hello.sim.kMax`，整段都拉得到），放開時送 `{type: sim, action: timescale, k}`；超過這台電腦跑得到的上限（frame 的 `sim.rtMax`）的軌道畫斜線、旁邊顯示 max，**只是標示、不擋滑桿**：要求超過上限時主機全速跑、frame 的 `behind` 說它落後。（曾經滑桿停在 rtMax：低倍速時 rtMax 量得偏低，滑桿就被壓住拉不回來——1/16× 時 0.11–0.17，同一分鐘全速實跑 0.34–0.59。）rtMax 由主機估（推進每模擬秒的成本、每塊的固定開銷與 frame 的成本，外推到全速、最大塊時的速度，`host/clock.py` `ceiling`；實際跑到的速率是下限）。**只有全速的窗（跑得比倍速慢）能把它調低**，跟得上的窗只能調高：低倍速時執行緒大多在睡，macOS 把它排到效率核，每塊成本可到全速時的 2 倍，外推會偏低（`clock.rates`）。靠近 2 的冪時吸到整數倍；雙擊回 1×。
- Now（`panels/now.js`）：一個字＋一圈。顏色依狀態類別（`status.js` `stateOf`）：前往目標琥珀、到了／保持綠、煞住或等待藍、沒驅動灰、故障紅，字、圈、收合摘要同色；圈是移動或腳本的進度；大尺寸才顯示主機的說明句、模擬速度與時鐘；警示（錯誤、被拒的命令）每個尺寸都顯示 8 s。
- Pose · Cranks（`panels/timeline.js`）：一個面板、標題裡切換。Pose 是相對 home（hello.home）的六軸，每軸一色（`--pose-*`），對稱自動比例；Cranks 是六腿曲柄角（frame `host.q` 實際、`host.qTarget` 指令），每腿一色（`--leg*`），奇數腿的極限是偶數腿的鏡像，所以以各自的方向畫（`crankSense`），一對極限色帶就適用全部；極限來自 `motion_space.json` 的 `crank`（`boot.js` 的 `crankLimits`），JS 不寫死。尺寸 s 只列當下值，h 是 m 的一半寬，m 全寬，l 更高。
- 穩定的讀數：隨 frame 或滑桿變的欄位，大小一律固定，數字跳動時版面不動。`readout.js` 的 `num(v, d, w)` 固定小數位與寬度（`-0` 印成 0、沒有值時同寬的 –）；表格 `table-layout: fixed`；儀表的值欄固定；只在值變了才寫 DOM；圖表大小由 ResizeObserver 給，不在每個 frame 讀版面。
- 電源（`power.js`，Power 視窗，左欄最上、每個模式都在；每個尺寸都有 Stop，收合時標題留狀態與每腿的點）：機器冷開機（關著、躺在擋塊上），Enable（就地致能、保持；有腿跳脫且可清除時這顆變成 Clear）→ 主機以量到的姿態 Hold（mode idle，沒有模式亮），再選模式；Release（靜止時才收：失能，平台落回擋塊）、Stop（E-stop：F7 煞住保持，Enable 從原地續行）、Clear（0x9D 跳脫後）。按鈕依韌體狀態啟用（`CAN` 表，`host/firmware.py` 的規則），每腿一個狀態標（on／off／tripped／clearing），故障訊息照 frame `host.power.fault`。機器不是 on 時模式選項全部停用，Now 顯示電源狀態。
- 四種模式（頂部列的 MODE，都是主機的模式；Auto = Balance ┆ Manual = Script、Move、Stream）。**只有一個 home**（hello.home = `motion_space.json` 的 home）；Target 滑桿與 Pose 圖都讀相對它的值（0 = home），協議裡的姿態仍相對零位。**換模式本身不動機器**：Balance、Script 由主機先認證並規劃回 home；切到 Stream／Move 時頁面不送目標，滑桿採用主機在該模式第一個 frame 的 `host.target`（原地保持；或 Stream 從運動空間外進入時，那條路的終點：進入空間的第一點；路上已有使用者的目標時是那個目標：frame 的 `target` 是主機將要去的地方），之後別頁設的目標也採用（`sync.js` `adopter`）：
  - **Script**：選主機的腳本（`host/scripts.py`，清單由 hello 給）；Run 後主機先 min-jerk 回 home 再照寫的軌跡串流；循環在結束 0.5 s 後由頁面重送。Stop = `stopScript`（不論哪一頁啟動的都停，主機停在原處）；只有本頁啟動的腳本會循環。
  - **Stream**：滑桿即時串流目標（`{type: stream, pose}`；主機先在運動空間裡從上一個認證點走直線到它，被牆擋住時沿牆滑：剩下的位移一次一軸（誤差球度量下最大的先），每段從上一段的終點走、沒有一軸背離目標，最多兩輪（`space/project.py` `slide`）；每個轉角都是一個認證點，依序交給主機（每段從上一個轉角認證；濾波器在轉角處會抄近路，和它在兩個認證點之間一樣 ASSUMED 在 margin 內，抽查 4 條轉角弦都走得通）；只擋一軸時不多走（直線就是那一軸的走法），走不動的軸在別軸動過之前不再試（從牆上起步的走法每次約 9 次檢查）；還到不了就停在走得到的地方，frame `host.limit` 說原因，狀態顯示 at the limit：`host/safety.py`、`host/wallgate.py`）；主機用 `host/setpoint.py` 的臨界阻尼濾波整形，加速度／速度向量依關節空間預算（`StreamBudget`，在 setpoint 當下的位姿算 J、M）等比縮放，800 Hz 曲柄角送給機器。腿到不了的 setpoint 不送，保持最後一個可達的；模擬跟不上時時鐘變慢（rt < 1），不跳步。
  - **拖曳頂板**（`web/control/drag.js`、`dragmath.js`，Stream 與 Move）：在 3D 視圖按住頂板拖：水平面上滑（過抓點的水平面），Shift 升降（過抓點、面向相機的鉛直面），Alt（Option）繞頂板中心轉 yaw；指標下的姿態每個動畫幀成為目標（Target 窗跟著），Stream 裡即時串流、主機沿牆滑（上一條），放開後等主機說這次的走法完成（frame `host.walking` false：目標帶序號，子行程只走最新的，答到最新的才算完）且目標停穩 300 ms，再接手主機走到的那一點（所以拖過牆放開，目標落在機器停的地方；之間使用者再送任何目標就取消）；Stream 裡每個指標姿態都送出（`follow`，不看主機答不答得出 IK：腿到不了的姿態 Target 窗留在主機最後閉合處，主機沿牆走），放開時 Stream 只等主機的走法；Move 裡放開是 `set`（設目標、定住後檢查碰撞、問牆），Go 才認證。拖的時候 orbit 關掉；在頂板以外按住照舊 orbit，沒移動的按壓是 pick 的點擊。頁面只用 rig.json 的 `platform.ids` 與 `center`，沒有其他幾何。
  - **Move**：滑桿只移 ghost；Go 先要求目標通過碰撞檢查，再送 `{type: move, target, speed}`（主機再以 FAST 牆（串流與滑桿同一道）認證整條直線，離開運動空間就 refused，並說走得到哪裡），主機的 `host/plan.py` 從靜止的現行 setpoint 規劃直線 min-jerk 移動（`planned` 回報 T、T_min 與綁定的限制）。唯一參數「速度」= T_min / T，T_min 由轉速（1500 RPM）與轉矩（含 F5 階梯抖動，佔上限 0.8）求得。移動中再按 Go 會被拒絕；切到 Stream 不重設整形器，第一個串流目標以移動當下的速度接手（Stream ↔ Move 之間都不重設；所以剛從 Stream 切到 Move 時，Go 要等串流整形停穩，最多約 0.6 s，之前會回 refused）。
  - **Balance**：主機自己平衡（相機 → 濾波 → 平衡器，`host/modes.py`）；沒有操作平台的輸入。頁面跟著每次投球判斷 falling → bouncing → catching → settling → caught／lost（`catch/track.js`，門檻取自 hello：`balance.settle`、`sim.landed_mm`、`sim.dwell`，與 `balance/scenarios.py` 判定相同；主機本身不判定接球），Now 顯示這些字；右欄多一個 Ball 視窗（`catch/balldash.js`：真值與主機估計的離心距離曲線、傾角對上限（frame 的 `host.tiltMax`，換球後 hello 的 `balance.tiltMax` 已過時）、球在不在板上）；場景畫投球瞄準（`catch/aim.js`，無阻力拋體草圖）與球最後 1 s 的軌跡（`catch/trail.js`）；Camera 視窗疊上主機收到的偵測像素（標題列顯示那一幀多舊）（frame 的 `host.cam {t, px}`，沿真實鏡頭的射線畫，不受視窗 FOV 影響）。
- 球（`catch/pitcher.js`，Pitcher 視窗，**每個模式都在**）：模擬世界的「手」——換球（新 plant，標題列）、瞄準投球（瞄準板是從上看的頂板（`rig.json` platform.radius）：拖球決定落點（限在驗證過的圓內）、拖它旁邊的把手決定側向速度與方向（箭頭）、旁邊的直滑桿決定高度；範圍 = hello `sim.drop`：`balance/scenarios.py` DROP（Monte Carlo 抽樣的範圍）的內切圓，|v| ≤ 141 mm/s；骰子在範圍內均勻抽一個瞄準，Drop 才投；主機 `host/world.py` 再驗一次，超出就 refused）、Place、Flick、Push、×（Remove，標題列）（`{type: sim, action}`，實機沒有，實機時停用）。球不是控制模式：它在任何模式都照物理滾（可在 Stream 手動傾斜頂板玩球），Balance 只是改由主機來平衡。
- 碰撞（Stream/Move）：檢查的是目標姿態（主機的 `POST /api/report`：自己的 IK，不動模型，30–115 ms）；放開滑桿後自動檢查，姿態一動就作廢舊結論（還在路上的回答丟掉）。
  - 熱圖（主機的 `POST /api/heat`，`space/heat.py`；頁面的 `heat.js` 只上色與畫）：相撞與近距離的零件依與對方的帶號距離上色（內部深紅 → 接觸紅 → 1.5 mm 橙 → 4 mm 黃、淡出），只取 4 mm 內的面、細分到 1.25 mm 再逐頂點取樣（CAD 網格的面太大、有 0.5 × 99 mm 的長條，不能直接用原頂點）。細分在 `space/nbrefine.py`：緊湊的面切成四片；扁平帽形（一條長邊、頂點在中點附近）從長邊中點二分成兩條錐形長條（四分會保持帽形，4^k 片）；錐形長條切成頂端的半尺寸副本＋一條 band（梯形），band 只沿長度對半切（2^k 片；純三角形會 3^k）。全部零件共用 8 萬面預算，最大的面先切，所以預算吃緊時每個零件停在同一解析度。距離在 `space/nbnear.py`：對方零件的球樹（`nbtree.build`）上找最近點，符號取最近特徵（面、邊、角）的角度加權偽法向量（Bærentzen & Aanæs；角與邊先依位置焊接，render 網格在折線處每面各一份頂點）；只看單一面的法向量，或拿 1e-3 mm 內的面去湊邊角（舊的逐點 coal 版），在銳邊會判錯（z −38 的 clamp_a 有 6–12 點內外顛倒，繞數驗證在外面）。剔除面時只問「三頂點都在 4 mm + 邊長內嗎」（布林、找到就停），最後才對去重頂點算精確距離。全在 numba：9 碰撞的姿態 63633 面 0.66 s（逐點 coal 35.7 s），輕的 0.19 s（2.8 s），面數與距離和舊版逐點相同（差 < 5e-7 mm）。兩曲面交線畫白線。接觸面夾在兩零件之間，所以畫兩層：透視層（穿過零件、55 %）＋ 表面層。兩個相鄰剛體的接觸（關節極限違規，或沒有極限表時的網格碰撞）排除該關節的軸承區；剔除面時用不遮罩的距離，只有三頂點都在軸承區內（區域是凸的）才整面略過。顏色在 `--heat-*` token；圖例由同一份色階生成（主機的淡出距離與圖例不同就報錯）。Show 隱藏的零件，熱圖也隱藏（交線在任一零件顯示時顯示）。姿態一動或重新檢查，還在路上的回答就丟掉。測試：`tests/test_space_heat.py`（長條面數、預算均勻、剔除、銳邊與角落符號、焊接、軸承區剔除）。
  - 清單每一項可點：相機轉到接觸點（接觸段的重心、關節中心或間隙中點：報告的 `at`）。
- 視角：OrbitControls（`change` 時 render，沒有 rAF 迴圈）；右下角視角方塊（`viewcube.js`，CAD 慣例；純 DOM／CSS 3D，不開第二個 WebGL context，只在 `change` 時重畫）：點面、邊或角轉到那個方向（320 ms 緩動、走短邊；減少動態時直接跳；目標點與距離不變，所以對準碰撞點後可以換方向看），拖曳環繞，⌂ 回起始視角並取消平移；Tab 聚焦後方向鍵在同樣 26 個視角間走（左右繞垂直軸 45°，正上／正下時 90°；上下換一圈；連按從轉向的終點接著走，按住不放則每轉完一次走一步），Home 回起始視角。方塊在邊長 √3 倍的方框內轉，任何視角都不超出（右欄底部停在方框上方）；只有面與 ⌂ 接受指標，四周點穿到場景；面的中間格最大（1:2:1，桌面 31 px、手機 25 px）。面對應舊預設：FRONT −Y（az −90）、RIGHT +X（舊 side）、TOP +Z（front 在下方，el 89.9）；正上／正下時保留最接近目前方位（90° 的倍數）的那一面：從上看它在畫面下方，從下看在上方。旁邊的 x/y/z 三軸標出世界座標。純函式（面的方向、矩陣、方向鍵的下一個視角）由 `tests/viewcube.test.mjs` 驗證。
- 主題：頂部列的 Dark 切換深淺色；選到與系統相同時改回跟隨系統。全頁英文、JetBrains Mono；圖表（canvas）的軸用 Computer Modern（CMU Serif），兩者 CDN 釘版本。
- 點零件（`pick.js`）：拖曳不算點擊、半透明／隱藏的零件點穿；卡片列出 catalog 名稱、id、體積，零件發光；Isolate 經由 Show 只留這個零件（Show all 還原）。

## 生成物與工具

- `npm run build`（= `uv run python -m twin.build`）：約 70 s，**一律放背景跑**。
- `npm test`：pytest（含載入整份 STEP 的整合測試，約 25 s；MJCF 測試需要先 build）+ `node --test tests/*.test.mjs`（頁面的 JS：kin、control、合批、視角方塊…；kin 測試需要先 build 出 `rig.json`）。JS 的動作空間、碰撞與設計研究已刪，它們對 parity 測試案例的回答凍結在 `tests/fixtures/js/`（`tests/jsfixture.py`）。
- 預覽：`.claude/launch.json` 的 `twin`（port 8710，`host/server.py`：靜態伺服 `web/`，送 `Cache-Control: no-cache`：沒有它，瀏覽器會沿用啟發式快取的舊 ES module；`/ws` 即時模擬機器與它的主機；`/runs/` 錄製的模擬）；手動跑則用 `npm run serve`。agent 頁 `/`，使用者頁 `/control.html`，回放頁 `/replay.html`。
