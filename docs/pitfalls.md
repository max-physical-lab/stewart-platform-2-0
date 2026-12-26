# 已踩過的坑（別再踩）

> 這份是坑的唯一出處：原因、量測數字與守門測試只寫在這裡（CLAUDE.md §8）。每條前有錨點（`#id`）供文檔互連。

<a id="cad-step"></a>
## CAD / STEP / viewer

<a id="tessellation-platform"></a>
- **OCC 網格化不是跨平台逐位元一致**（不是只差浮點最後一位）：同一個 commit 在同一台機器上建兩次，`collision.npz` 逐位元相同；但 Linux arm64 與 macOS arm64 建出的同一個 commit，有數個零件的頂點數不同（±20，正負都有：腿上的 crank_yoke／rod_yoke 的 clamp_a／clamp_b 與 `frame/camera/board`；頂板不在其中）。`collision.npz` 的 key 是原始位元組的 SHA-256，所以 space 的 signature 跨平台不同。原因是平台／OCC 建置差，不是程式碼（同一台機器上改前與改後的 tree，零件也完全相同）。規則：生成物整套（web/assets＋cad/out）由同一次 build 產出並整套分發，不混入他機重建的檔。

<a id="gltf-names"></a>
- **GLTFLoader 會刪掉 node 名中的 `.` `[` `]` `:` `/` 和空白**。所以 part id 用 `-`/`#`；階層名不放進 GLB，只在 `catalog.json` 裡。

<a id="interleaved-normals"></a>
- **量化法線（int8、byteStride 4）被 GLTFLoader 做成 InterleavedBufferAttribute，hwc `simplifyGeometry` 靜默回傳未簡化的幾何**（#488）：頁面用的簡化改在 `npm run display` 烘成 float32 的 `model_display.glb`，頁面直接載入。量到：頁面原路徑（GLTFLoader＋simplifyMeshes，Node 離線重現）對量化 model.glb 596/596 零件法線交錯、1 330 808 面 → 1 330 808 面（未簡化）；同一幾何的 float32 法線副本 → 781 646 面，與 bake 逐零件位置＋索引 sha256 全數相同（596/596）；bake 0.012 → 523 240 面；gzip -9：model.glb 13.35 MB、model_display.glb 9.13 MB（0.003）。幽靈原本再以 0.012 粗化（又一次載入時的簡化），移除後幽靈每幀多約 0.26 M 面（近似：整機非逐剛體）；若 GPU 成本不可接受，改烘第二份粗化幾何，不回到載入時簡化。

<a id="import-step"></a>
- **build123d 的 `import_step` 會丟掉 Shapr3D 的顏色**（Shapr3D 把顏色掛在每個 solid 的子形狀樣式上），而且會把名稱弄亂（`曲柄 (3)` 變成 `曲柄__3_`）。改用 `twin/step_parts.py` 直讀 OCAF。

<a id="unnamed-body"></a>
- Shapr3D 匯出時，沒命名的 body 會叫 `COMPOUND`/`SOLID`，視同未命名；同名實例會帶 ` (n)` 後綴，比對時要去掉。

<a id="occt-linear-rgb"></a>
- **OCCT 的 `Quantity_Color` 是線性 RGB**，寫成 hex 前要轉 sRGB（`catalog._srgb`），three.js 的 `Color.set('#hex')` 會再轉回線性。

<a id="shared-tshape"></a>
- 共用 TShape 的實例在 XCAF 裡共用 product label：GLB 的 id 必須掛在**實例**的 component label 上（`glb.py`）。網格要用 OCCT 原生的 `RWGltf_CafWriter` + `SetMergeFaces`（~10 s）；Python 逐頂點 tessellate 要好幾分鐘。

<a id="three-transparent"></a>
- Three r160：切換 `material.transparent` 後必須設 `material.needsUpdate = true`，否則淡化不會生效。

<a id="odd-leg-mirror"></a>
- **奇數腿的馬達座是鏡像件**（det −1）：齒輪箱配準必須允許反射，整組鏡像安裝（`gearbox.register`、`_moved`）。簡化 CAD 的 `motor_block` 和齒輪箱 Base 是同一個實體，是配準的基準。

<a id="pulley-axis"></a>
- 皮帶輪的軸要用離質心最近的圓柱軸，**不能用質心**（平面、頂絲讓質心偏軸）。

<a id="gearbox-collide"></a>
- 齒輪箱內部件 `collide: false`（它們貼著軸承是設計使然）；只有輸出輪參與碰撞。設計變體 `extend()` 移動曲柄鏈時要跳過 `drive/` 下的零件。

<a id="fine-interior"></a>
- **細三角形內部可能比它的頂點離碰撞網格更遠**：頂點歸給不同的碰撞三角形時，到三角形聯集的距離不凸（鞍面、環面，以及沿長條摺線的平行縫）。`twin/nbpieces.py` 把細三角形切成凸的葉，每片葉只對一片三角形取頂點的最大距離（凸），界是證明出來的；舊的「最遠頂點 + 10 %」在 0-0-0-1-0#1 的圓柱面低估（內部 0.032 對頂點 0.019 mm）。守住它：`tests/test_deflection.py` 的鞍面合成測試（內部點確實超過頂點，葉的界仍涵蓋）與獨立細分的三角形內部隨機點。

<a id="occt-torus-angle"></a>
- **OCCT 的環面細分在較小的角度反而更差**：相機板 r 0.1 mm 的環面在 (0.002, 0.1 rad) 記錄 0.0142 mm（實測弦差 0.0139），比 (0.005, 0.35) 的 0.0025 還差；0.05 rad 時 0.0006。`deflection.fine_mesh` 在任一面記錄超過 4·FINE（2·rec 吃掉 SLACK_MAX 的 40 %）時把角度減半（到 FINE_ANGLE/4）；其餘零件最差是圓錐面的 0.0061，不重分。
- **OCCT 在小圓錐面記錄的 deflection 遠大於實際**（`cad/arm.step` 外殼 r 1／4／6 mm 的 45° 倒角錐）：要求 0.005 mm 時記錄 0.044、0.0025 時 0.0315，細網格節點量到的實際只有約 0.003；角度減半反而變差（0.0875 rad：0.050）。slack 取記錄值與量測值的大者，所以 `collision_mesh` 的減半下限放到 0.0025 mm（仍比 FINE 0.002 粗），外殼在 0.0025 得 0.0378 ≤ SLACK_MAX；原本就在 0.005 以內的零件不受影響。

<a id="space-proofs"></a>
## 幾何與動作空間的證明

<a id="round-late"></a>
- **幾何不要先四捨五入再拿去算**。特徵與軸線一律保留 float，只在寫 JSON 時才取位數（曾經因此讓「交會 0.001 mm」淪為取整噪音）。

<a id="json-rounded"></a>
- **JSON 裡的點經過取整，彼此不再一致**：`rodLen`、`pivot`（頁面的 `web/shared/kin/`、Python 的 `space/legkin.py`）要從關節點重新推導，不要直接讀檔案裡的值。

<a id="cad-not-assembly"></a>
- **CAD 擺放不等於組裝**：Shapr3D 檔裡的頂座只是順著連桿擺著，沒有鎖上頂板。曾因此誤判「home 處 gimbal lock」。物理約束（螺栓孔、貼合面）要自己求（`twin/mating.py`），不要相信 CAD 的擺位。

<a id="plate-holes"></a>
- **頂板的孔不能單獨分組**：18 個孔有 9 種等邊三角形分法；哪三孔屬於哪個頂座，只能由鎖合結果決定（`rig.json` 的 `legs[i].plate_holes`）。

<a id="design-contact"></a>
- **碰撞的「設計接觸」**：同一腿內，接觸點落在關節軸承區（半徑 14 mm、軸向 ±55 mm）內才算設計介面。U 型叉兩端各有一顆軸承，距中心 48 mm，軸向範圍太短會在個別腿上誤報。

<a id="space-history"></a>
- **動作空間的判定不能依查詢歷史**（`space/probe.py`）：探針的記憶（距離、軸、culprit）由同一個 collider 上所有 Space 共用，只准拿來省工——每條靠記憶通過的捷徑都要推得出一個現在重算也會過的證明（`d ≥ base + more`）。舊 JS 版沒守這條（記憶軸自己的閉合也算通過、culprit 的停止原因優先），同一條路剛走過鄰近方向時可以多走 0.06–0.23°（golf 211°：11.94° vs 12.17°），結果依查詢順序而變；`tests/test_space_history.py` 守住 Python 版。

<a id="error-ball"></a>
- **誤差球上取最小值的量要逐項讀**：最低頂點、最近特徵、最緊的腿，在 12 個極點之間會換手，所以「最小值本身在極點上的變化」不是界（舊 JS 版的距離閉合、LOOSE、只在極點解 IK 的 `slack` 都錯在這：真實球面取樣找到極點之間解不出的腿、相碰的同腿零件）。界要每個頂點、每片三角形、每條腿各自的下降，再取最小（`space/nbgeom.py` `lowest`、`space/nbtree.py`、`space/reach.py`）；每項的下降也不能只取一階：關節在極點之間有曲率，靠近奇異時擺 10–40°（`space/nbfall.py`：15 個兩軸混合給整個曲率，更高階由**該項自己來源**的比值定（`space/error.py` `ratios`：關節取它與上游、本體取機架到它之間的關節、reach 餘量取算出它的關節，不取由它解出的；整條腿取最大時，由餘量解出的 Rc、Rr、R3 撐大了餘量的界，把 10 個 JS 極值擋在 reach 外），比值 ≥ 1 就停；κ 用 `uv run python -m space.calibrate` 重校）；驗證用 `space/oracle.py` 的真實球面取樣（平移球面、轉動球面、邊界混合各 600、加 12 極點，每點 IK + 完整精確檢查），`uv run python -m space.audit` 跑一份 `motion_space.json` 的所有宣稱。12 個極點的凸組合只到內接的十字多面體（對角只有 e/√3），別拿它當球。

<a id="space-signature"></a>
- **動作空間的簽章（`space/space.py` `space_signature`）只雜湊輸入**（組裝、關節表、間隙、誤差），程式改了它看不出來：曾經極值搜尋整個改寫、極值大幅變寬，簽章卻沒變，舊的 `motion_space.json` 照樣通過每道檢查。改了任何會讓同樣輸入算出不同 `motion_space.json` 的程式（`space/` 的搜尋 `pipeline.py`、`extent.py`、`reseed.py`、`explore.py`，認證判定、home、包絡）就把 `SEARCH`（`space/space.py`）加一，再跑 `npm run space`。`tests/test_space_search.py` 把 SEARCH 與搜尋在一個樣本上的輸出（x+ 極值、home 基準）釘在一起：輸出一變就紅，加 SEARCH 重算後再釘新值；樣本以外的極值它看不到。

<a id="collision"></a>
## 碰撞與距離查詢

<a id="no-advancement"></a>
- **別用距離查詢證明餘裕做 conservative advancement**：門檻越大越貴（剪枝變弱），在網格上這樣走查詢少 4–6 倍、牆鐘反而慢 2.6–11 倍（舊 JS 版 three-mesh-bvh 實測，`docs/architecture.md` 動作空間節），別再試；現行判定見下兩條（`space/probe.py`、`space/drift.py`）。

<a id="margin-only"></a>
- **距離查詢只能在 margin 上做**：`maxThreshold` 放到 5–10 mm，每個姿態要 0.3–6 s（近處的面都要比）。所以動作空間不拿「離最近零件多遠」當步長，而是布林查詢 `minThreshold = maxThreshold = margin`（找到第一個低於 margin 的點就停），步長由零件包圍球的位移界定（`space/probe.py`）。精確距離在近平行的面上尤其貴：4k 面的跨腿夾板 12–18 ms／次、同腿 `plate_lower` × 夾板 ~100 ms／次（要證明 3.5 mm 內沒有點）。要的是**下界**時用凸包 slab（`space/drift.py`：沿一個固定在零件上的方向，兩件凸包支撐之差，任何擺位都 ≤ 距離，µs 級；方向取最近點或 Gilbert 算的凸包最近方向）：操作誤差的切片因此從 20–120 s 降到 4–8 s，每條只剩 5–7 次精確距離。

<a id="obb-bvh"></a>
- **對齊座標軸的 BVH 包圍盒，零件歪著放就會失效**：斜放的細長面包圍盒遠大於面本身（連桿 99 mm 的長條面對上 15.6k 面的齒形輸出輪，曾經佔一次檢查 92 % 的時間），CAD 座標裡歪著的平行面剪不掉（fork 在頂板下 2.0 mm，佔 37 ms 中的 20 ms）。舊 JS 版（three-mesh-bvh）為此把每個零件轉到自己的座標再切開長斜面；`space/nbtree.py` 的球樹在各零件自己的座標切成單一三角形，旋轉不變，沒有這個問題（舊的 coal 有向盒 `BVHModelOBBRSS` 同理，2026-12-07 已移出執行期）——換樹類型前先想到這條。效能問題先逐對量測（`space/collide.py` `check` 的 `subset`），不要用猜的。

<a id="sphere-tree-loose"></a>
- **執行期的精確網格查詢（`space/nbmesh.py`）只用球樹會慢三個數量級，要有向盒（`space/nbobb.py`）**：球樹（`space/nbtree.py`，一個三角形一葉）圍細長三角形的球半徑可達數十 mm，與貼近的零件（夾具對頂板 1.56 mm 的 margin）處處相交，剪不掉：一對 1.5 s、一個姿態 2.9 s（coal 的有向盒 10 µs）。節點另配有向盒（三角形角點的主軸、各軸伸展），一對節點用 15 條分離軸的最大間隙剪（任一單位軸上的間隙是距離的下界）：同一姿態 36 µs／次 within、0.2 ms／次 distance，400 姿態 15.7 s（coal 版 19.7 s）。誤差只在樹的節點界：葉上的三角形對三角形距離是精確的（`nbmesh.tri_dist`），所以與 coal 的判定逐位一致（`tests/test_nbmesh.py`、`tools/colliderproof.py`）。

<a id="penetration-depth"></a>
- **coal 的接觸深度（`Contact.penetration_depth`）在網格上不能用**：BVH 對 BVH 是逐三角面的 EPA，兩片交叉的扁三角面病態，零件只互穿 0.3 mm 卻回 16.8 mm（R1 擋塊，z −20.6）。互穿深度改用 `space/depth.py`：交線附近 10 mm 內、在對方裡面（winding number）的頂點到對方表面的最遠距離（下界；同一條線 z −20.6 → −23：0.07 → 1.05 mm），一對 15–100 ms。**它只在淺時單調**：到對方表面的距離最多半個薄件厚度，壓過去反而變小（clamp_a × end_plate_a：z −26 2.33 mm、−36 1.16 mm），沒有頂點在裡面的面交叉讀 0（motor_block × rod：z −30 起）——拿來當棘輪時一定要另有上界（`host/safety/wayout.py` 的 SEPARATE）。

<a id="certificate-eps"></a>
- **憑證網格只能連同 eps 一起用**：`collision.npz` 的 `cV`、`cF` 比碰撞網格粗，碰撞網格上的點最多離它 eps（`twin/deflection.py` `certificate`：碰撞網格的最大 slack + 憑證自己的 slack；現況中位數 0.066、最大 0.145 mm），所以 `nbprobe.first` 與 `Drift.least_later` 在它上面比的是 base + eps_i + eps_k（較緊、但 sound），放行才代表碰撞網格也放行。`nbscreen` 與誤差球下的網格精算必須用碰撞網格：拿憑證去精算，動作空間會縮（每對多吃 ~0.3 mm）；拿憑證但不加 eps，判定就不再 sound。

<a id="pair-slack"></a>
- **一對的 slack 是兩件各自最大 slack 的和，不是兩者取大**（`space/collide.py` `Collider.pslack` = min(s_i + s_k, SLACK)）：兩件的網格可以各自往對方偏，所以網格距離與真實曲面距離最多差兩件之和；取 max 會讓兩個都凸出的面以真實間隙不到 CLEAR 的距離通過。同腿 self 對不加（設計接觸）。

<a id="on-meshes"></a>
- **網格距離比 margin 一律經 `on_meshes(margin, slack)`**：報告的每一對帶自己的 `slack`，消費端（`host/safety/wayout.py` `rims`）拿它換算，不准直接拿網格距離比 CLEAR，也不准統一加 SLACK（沒給 slack 時 `on_meshes(margin)` 才是最寬的 margin + SLACK，只給寬相用）。改了這條規則，`SLACK_RULE` 加一（進 `space/limits.py` `slacked` 與動作空間簽章）。

<a id="numba"></a>
## numba 與位元重現

<a id="numba-kernel"></a>
- **numba 核心不准用 `@`、不准在迴圈裡配置小陣列**：3×3 的 `@` 走 BLAS（~0.5 µs），小陣列 ~50 ns 一個；一隻腿的 IK 原本 15 µs，改成 tuple 向量與預配 scratch 後 1.8 µs（`space/ik.py`）。執行期的網格查詢（`space/nbmesh.py`）是 numba 核心、不占 GIL，所以牆與規劃走主行程的執行緒；離線平行走路（`control/envelope.py`、`space/pipeline.py`）仍用行程（離線的 clearance 建置才用 coal，它不釋放 GIL）。numba 的磁碟快取只比對函式自己的檔：內聯別檔的核心（`nbtree` → `nbgeom` → `nbfall.rest`）在常駐 checkout 會繼續跑舊碼，所以每個核心模組在第一個核心前呼叫 `source/jitcache.py` 的 `fresh(__file__)`，快取鍵含它整個 import 閉包的雜湊（`tests/test_jitcache_guard.py` 守住每個 `cache=True` 的模組都有呼叫）。鍵是**這個行程實際編譯的原始碼**（`source/imported.py` 在 import 時記下 bytes），不是磁碟現況：共享 checkout 在行程跑到一半被合併時，舊碼編出的核心不能存進新碼的鍵。快取放 `~/.cache/sp2-numba/<工具鏈>/<模組>/<鍵>/`（`source/jitdir.py`），所有 worktree 共用（新 worktree 第一次 reach 115 s → 17 s）；工具鏈含 numba/llvmlite/numpy/Python 版本與所有 `NUMBA_*` 設定；`uv run python -m source.jitdir gc [天]` 清久未載入的。核心模組的閉包在 import 時不准讀檔或環境變數（numba 會把全域凍進核心，共享快取就把一份資產帶到別的 worktree；guard 同檔）。

<a id="numba-assoc"></a>
- **把 Python 的判定鏈改寫成 numba 時，連加法的結合都要照抄**：`b + pi + pk`（= (b + pi) + pk）和 `b + (pi + pk)` 差一個 ulp，曾讓 `nbscreen.screen` 少清一對 Python 鏈清得掉的（review of 1d7a645）。numpy 的 stacked matmul／einsum 與 2-D 的逐位元相同，numba 的純量和不同：要保位元就照用 numpy，或照抄同序的純量和（`tests/test_space_ball.py`、`test_space_screen.py` 守住）。numba 裡 strided 3×3 slice 的賦值比純量迴圈慢 ~4 倍（`Drift.at_ball`）。`space.bench` 的姿態檔依簽章（含 SEARCH）重生：SEARCH 一改，a 系列的輸入就跟著變，前後比較要用同一份 design/out/bench_poses.json。

<a id="numba-numpy-bits"></a>
- **numba 重現 numpy 的位元要照 numpy 實際的做法，不是照原始碼的字面**（`kin/crankkernel.py`，`tests/test_crankkernel.py` 守住）：`R @ c`（3×3·3）是逐項捨入的 (p0+p1)+p2；`A @ R.T`（BLAS dgemm）是沿 k 的 fma 鏈 fma(a2,b2,fma(a1,b1,a0·b0))；`einsum('ij,ij->i')` 三欄是 fma(a2,b2,a0·b0)+a1·b1；三元素的 `a @ b`（ddot）與 `np.linalg.norm` 在連續陣列上是 (p0+p1)+p2（norm 再開根號），**有一邊是跨步的 view（如 `R[:, 2]`）時 Accelerate 改成 (p0+p2)+p1**，`-R[:, 2]` 是新的連續陣列又回到前者（`hw/camkernel.py`，`tests/test_camkernel.py`）；numba 沒有 fma，用 `llvm.fma` intrinsic（不開 fastmath，LLVM 只融合帶 contract 旗標的）。**LLVM 會把同一個值的 sin(x)、cos(x) 併成 Darwin 的 `__sincos_stret`，sin 在 0.35 % 的引數上差 1 ulp**；cos 的引數寫成 `x + 0.0`（對 LLVM 是另一個值，cos 是偶函數，零的符號無妨）讓兩個呼叫分開。sin/cos/atan2/acos/hypot/sqrt 與 `np.linalg.solve`（6×6，dgesv）numba 與 numpy 逐位元相同（各 ≥ 3 M 取樣）。cached 的核心 `inspect_asm` 回空字串，檢查組語要用不快取的副本編譯。**numpy 的 gemm 依列數改變加總順序**：`setpoint_kernel._peak` 對應的 `(y∘c)·Vᵀ` 在真實的 600 列 `y` 與 numpy 逐位元相同，同一組資料只取 100 列，Mac 上 `setpoint_run(twin=…)` 在 tick 1 就差 1 ulp（2026-12-04 一次性量測；重現：把 `tests/kernel_inputs.py` `_sp_catch_up` 的 `k` 改成 100；因此預設取 600）。`catch_up` 的 `samples`（`host/rules/streambudget.py`）若改，這個核心的位元要重驗。

<a id="mujoco"></a>
## MuJoCo 與 plant

<a id="no-visual"></a>
- **物理模型不含 visual meshes**（stewart.xml 的 class visual、group 2：模型 1.37M 面裡的 1.33M，每個 plant ~830 MB）：`plant/model.py` 建模時剝掉（`plant/visual.py` strip），相機視線打物理模型自己的接觸代理與腿的基本形（`plant/sightline.py`；視覺網格另立的模型曾是每個 hub +229 MB，#790；對照它 36,000 條視線：代理不會看見網格擋住的球，多擋 0.2 %），桌面高度取整模型世界本體的（`world_lowest`）；`host/rules/dynamics.py` 連網格與接觸對都剝（M、g、h 只讀本體、關節、site、weld）。模型只在自己的子行程編譯一次、存成 `.mjb`（`plant/mjb.py`，快取在 `~/.cache/sp2-mjb`），長駐行程只載入：在行程內編譯 stewart.xml 會留下 ~475 MB 的解碼網格頁（malloc 不歸還；載入只要 +146 MB，12-06 oscar 實測），所以別在長駐行程裡 `MjSpec.compile()`。新程式別把 group 2 幾何載進長駐行程。量記憶體用 `footprint -f bytes <pid>`（phys_footprint：私有 + swap；RSS 在 swap 時會騙人）。

<a id="batchable"></a>
- **MuJoCo 模型要能批次（RL、MJX）就不准有逐步的 Python**：上萬向節曾經併體、代理每步由 Python 擺正（riders，plant 每步 +17 µs，擋住 `mujoco.rollout`／MJX）；現在 rod_yoke、fork、mount 是原生剛體、mount 以 weld 鎖頂板。weld 的 solref 會被 refsafe 夾到 ≥ 2·timestep；`host/rules/dynamics.py` 的轉角殘差用 R_a·R_bᵀ 的四元數向量部 ×2·sign(w)（與 Jacobian 的 ω_a − ω_b 同號同尺度），遠跳要從 qpos0 重啟一次才閉得起來。代價是每步 `mj_step` 約為併體的 2 倍（約束 36 列、nv 42；CG、PGS、稀疏 Jacobian 都更慢），即時 session 反而慢 ~6 %：要再快得減 nv／nefc（拓撲），不是調 solver。

<a id="contact-proxy"></a>
- **接觸代理要自己長大，不能靠 margin**：MJX 不支援網格間的 margin，所以代理長大 PAD（弦差）、geom margin 0（`twin/outer.py`；接觸參數在 `twin/proxies.py` `CONTACT`，沒有 `<pair>`）。長大後的 tol 一定要用 Hausdorff 判（頂點到凸包的精確距離）：只沿面法向推平面會在尖角凸出 pad/sin(θ/2)（頂板細稜柱 1.67 mm，提早碰撞）。**一個胖凸包當代理會在網格相距的姿態互穿**：凸包填滿凹處（end_plate_a 的凸包 2.4 倍體積，網格 1.81 mm 的姿態代理互穿 0.119 mm；同類：motor_block、rod_yoke），所以沿長軸切（`Rule.split`）或依台階切（`Rule.axis`）；先量凸包／零件體積比，再以認證姿態的最小間隙驗；build 會拒絕比值 > 2 且未標記的零件。
<a id="contact-proxy-overhang"></a>
- **代理凸出量切不到 0.75 mm**（2026-11-29 felix 量測）：現行代理在多數零件類型凸出 4–8 mm（mount_upper 7.9、gear_output 7.8、end_plate_b 7.6、fork 5.7、crank_hub 5.4、motor_block 4.9）；CoACD 或切平面在每件 ≤48 塊內最好只到 0.95–3.09 mm（fork 0.95 最佳、crank/rod_yoke 2.8–3.1 最差），≤96 塊也沒有一種到 0.75 mm；全套換上要多約 2112 個 geom（1560 → 3672，µs/step 跟著漲）。rod、cover、牆維持原樣即可（≤0.30 mm）。要更緊的接觸就得接受 ~1–3 mm 的凸出或改用別的碰撞表示，不是再切細。
<a id="contact-proxy-dynamic"></a>
- **接觸不能只宣告見過的對**：以前代理只在 `<contact><pair>` 之間碰撞，對由放開測試裡見過的接觸決定（483 對）；沒人放開過的運動（使用者在頁面上拖斷電的機器）就讓沒宣告的零件互相穿過——第 4、5 腿的曲柄、crank_yoke、連桿、端板交叉（網格 d = 0，`docs/process/385-legs-crossed-overview.jpg`、`docs/process/386-legs-crossed-crank-yokes.jpg`）。現在每個代理碰每個代理（contype／conaffinity 位元 `twin/proxies.py` `DYN`），不碰的 body 對每一對都要有證明（`plant/through.py` `apart`，`npm run space` 與 `tests/test_through.py` 驗）：剛性同體（`space/pairs.py` rel_dof 0：frame 與各 drive、頂板與 mount），或只差一個關節、模型把它限制在 `joint_limits.json` 掃描封閉處（相鄰 body、曲柄 × 自己的 drive）；不准因為「沒跑到」而排除。MuJoCo 的過濾：同 weld、父子 weld（世界除外）用 weld id，`<exclude>` 用 body id，所以 frame、drive 的代理放在各自的靜態 body，排除才能精確到腿；`evals/contacts.py` 只驗證不宣告：放開（`scenarios`）中網格相交的零件，代理必須是模型會碰的而且在接觸中（`plant/through.py`）。代價：plant 每步放開 1.74×、靜置 1.47×，即時 Balance RTF 3.36 → 2.44（[simulation](simulation.md)）。守住它：`tests/test_contacts.py` `test_every_proxy_collides_but_by_design`。

<a id="multirate"></a>
<a id="rolling-creep"></a>
- **MuJoCo 的滾動摩擦撐不住靜止的球**：軟約束列在低於閾值的受力下持續蠕動（網球接觸設定、橢圓錐：6–26 mm/s），也只有一個係數（沒有起動死區）。球的滾阻與起動由 `plant/rolling.py` 的黏著點施力，球 geom 的滾動摩擦設 0；`tests/test_rolling.py` 守住「低於起動角完全不動」。
- **plant 是多速率的**（`plant/multirate.py`，預設 MuJoCo 每 5 個 DT 一步）：大步裡 `p.d` 落後 ≤ 0.4 ms，讀現在的要走 `p.view()`／`cranks()`／`ball_state()`；**Python 寫狀態前先 `p.flush()`**（`Plant.place_ball` 等已做），否則寫進的是大步開頭的狀態、時間錯位；跟 Python 參考逐位比的測試要 `single_rate` fixture；`SP2_MACRO=1` 回單速率（docs/simulation.md〈多速率 plant〉）。

<a id="impact-friction"></a>
- **MuJoCo 軟接觸的摩擦不是撞擊的摩擦**：摩擦列的參考加速度是 −b·v_slip，b = 2ζω 就是定 restitution 的阻尼（摩擦沒有位置項），所以每次觸板固定去掉 1 − exp(−2πζ/√(1−ζ²)) 的滑動（高爾夫 36 %、乒乓 24 %），與 ω、dt 無關；solreffriction 只是另一個阻尼器，不會反轉滑動（e_x > 0）。撞擊的切向走 `plant/impact.py` 的事件映射（Routh–Coulomb + e_x，condim 1 到分離），滾動留給 MuJoCo；事件要從頂板 free joint 的 qpos 讀姿態，xpos 落後一步會讓下行的頂板早一步觸發（`tests/test_impact_step.py`，[simulation](simulation.md)〈撞擊的切向〉）。

<a id="torque-stats"></a>
- **轉矩統計不能從 1 ms 的 log 取**：會和主機更新率混疊。用 `mech/rigid.py`（剛體模型）在每個 DT 步、在每個 plant 步算的峰值、dτ/dt RMS 與區間包絡。

<a id="servo-j0"></a>
- 伺服模型的 acc>0 只驗證到 5 Hz；空載數據定不出 J0，**所有絕對轉矩數字 ∝ 假設的 J0**（`docs/mechanics.md` §6 E1）。

<a id="cross-platform-group"></a>
## 跨平台與測試

<a id="cross-platform"></a>
- **專案不依賴 macOS，平台差只在浮點最後一位**（Accelerate vs OpenBLAS 的加總順序、Darwin libm／`__sincos_stret` vs glibc、LLVM codegen）。`source/float_env.py` 的 `fingerprint()`（os、arch、BLAS、numpy／numba／llvmlite／mujoco／python 版本）與 `key()`（`darwin-arm64-accelerate`、`linux-x86_64-openblas`）是唯一的環境識別，每個生成物的 provenance 記一筆 `platform`（資訊用，過期判斷仍只雜湊輸入）。測試分三類，**不再有 `pinned`**：(a) 正確性只用容差（`assert_allclose`，或 `assert_array_max_ulp` 且 ulp 上限附理由），到處都跑；(b)「行為不變」只做同機 A/B（同一行程內核 vs 參考、改前 vs 改後逐位元比），天生跨平台；刻意照抄 Accelerate 順序的核心（`host/rules/setpoint_kernel.py`、`kin/crankkernel.py`）在 `mirrors_accelerate()` 為真時斷言逐位元相等，其他平台斷言 ≤ N ulp 並在測試裡寫明；(c) golden（trace digest 等）用 `tests/goldens.py` 存 `tests/goldens/<key()>/`，缺該平台的 golden 一律失敗並提示「在這個平台用 `--force-regen` 錄」，**絕不 skip**，各平台的 golden 在該平台錄（linux-x86_64-openblas 與 darwin-arm64-accelerate 各自一份）；(c′) **不呼叫 libm／BLAS／LAPACK 的 numba 核心**（`control/kfkernel.py`、`hw/camkernel.py`、`host/rules/setpoint_kernel.py`；只有 `+ - * / sqrt` 與 `fma`，輸出按 IEEE 預期每個平台逐位元相同；Linux 待託管 CI 驗證，見 ADR-0016）改存一份 `tests/goldens/shared/`，`golden(name, got, shared=True)` 在每個平台比同一檔，輸入用 `tests/kernel_inputs.py`（自寫 splitmix64、純 Python 浮點、不碰 numpy 亂數與 `normal`／`exp`／`sin`）。共用 golden 只准在 `mirrors_accelerate()` 的平台 `--force-regen`（插件拒絕其他平台），且錄製時 numpy 雙胞胎要在**同一批輸入**逐位元相同，所以它是「numpy 已驗證過」的值，不是盲目祝福；Linux 不跑雙胞胎，只比 golden。含 libm 的核心（`kin/crankkernel.py`、`control/ctlkernel.py`、`estimator.ball_accel`）不適用，維持 (b) 的容差分支（ADR-0016）。marker 只剩 `golden` 與 `timing`。確定性環境：`tests/conftest.py` 與 `tools/run.sh` 設 `OMP_NUM_THREADS=OPENBLAS_NUM_THREADS=VECLIB_MAXIMUM_THREADS=1`（多執行緒 BLAS 的加總順序依執行緒數而變），核心沒有 prange 所以 `NUMBA_NUM_THREADS` 不管；**`nproc` 會服從 `OMP_NUM_THREADS`（=1 時回報 1 核），腳本一律走 `tools/plat.sh`（`plat_ncpu`/`plat_memgb`/`plat_loadavg`/`plat_pcores`/`plat_mtime`，Darwin 與 Linux 同名；BSD `stat -f` 在 Linux 是檔案系統報告）**，別直接呼叫 sysctl/stat -f/nproc。

- **`/bin/sh` 在 Linux 是 dash，它拒絕 `kill -0 -- -PID`（Illegal number）**：群組存活探測與送訊號一律寫 `kill -s 0 -- -PID`、`kill -s KILL -- -PID`（bash 與 dash 皆通；2026-12-03 量測：felix-job 的 `alive()` 在 dash 下永遠 false，每個 job 都變 lost）。

<a id="missing-product"></a>
- **缺建置產物（`web/assets/` 的 rig、motion_space、stewart.xml 等）與缺 golden 一樣失敗、絕不 skip**：skip 讓斷言整段消失卻顯示綠燈。`tests/built.py` 的 `_built()` 以 `pytest.fail` 給出該跑的 `npm run …`；平台限定的 skip 只留給確實只在某平台存在的工具（如 macOS 的 `plutil`）。

<a id="compute-group"></a>
<a id="control-page-group"></a>
## 控制頁

<a id="tag-verb-widget"></a>
- **`tag()` 把動詞放在 `data-verb`、控件放在 `data-widget`；拒絕的落點不讀 DOM**：調色盤（`palette.js` 的 `controlOf`）只用 `data-verb` 找控件，`web/` 沒有任何程式讀 `data-widget`。拒絕的 `widget` 來自動詞列：host 的拒絕帶上該列的 `widget` 欄位（`host/contract/verbs.py` 的 `refusal()`），本頁自造的拒絕由 `web/control/proto/cmd.js` `refusalOf` 經 `rowOf` 補上；`refusals.js` 的 `report` 以 `route(r.re, r.action, r.widget)` 按它的前綴找擁有者（`web/control/window/defineWindow.js` `routeIn`）。改 `data-widget` 不影響拒絕路由；漏設 `data-verb` 則調色盤找不到控件（`tag` 不報錯）。

<a id="collapsed-keeps-node"></a>
- **收合的狀態行用 `.collapsed` 隱藏，不用 `hidden`／`display:none`**：後者把節點移出無障礙樹，polite／assertive 的播報也跟著消失；`.collapsed` 只把節點絕對定位、裁成 1 px，節點留在無障礙樹裡（`web/look/console.css` 的 `.collapsed` 規則；`web/control/console.js`）。

<a id="stop-never-locked"></a>
- **停止列永不鎖**：E-stop 與 Script Stop 不因 link、lease、狀態或暫停而鎖（`web/control/gate/gate.js` `STOP_ROW`，`tests/control_gate_table.test.mjs` 釘住每一列）。把停止控件交給 `bindLock` 會讓斷線或他人持有 lease 時按不下去（DV8）。

<a id="fill-and-ink-together"></a>
- **狀態規則的底色與字色要寫在同一條規則**：套件的 `.btn[aria-pressed]`、`.opt:hover:not(…)` 各自擁有一個狀態的底色或字色，頁面規則只換底色就會讓層疊把「這條的底、那條的字」配在一起（2026-12-07：Components 選單被選的列，亮色是白字配近白底 1.12:1，暗色是暗字配暗底 1.28:1；`.lib-fab` 懸停同理）。換底色時同條規則也寫 `color`；套件的懸停底色走 `--hover`，要自己的懸停底色就改寫 `--hover`（`.lib-fab`、`.gest-pin`），不要另寫一條較低特異度的 `:hover`。`tests/theme_rules.test.mjs`（靜態）與 `npm run test:theme`（真瀏覽器，亮／暗、靜止／懸停／聚焦、即時切換）守住它；token 兩個主題的對比由 hw-console 自己的 theme_contrast 測試 守住。

## 運算（lane 記憶體）

<a id="lane-underdeclared"></a>
- **`-m` 少報，事後成長沒人擋得住放行**：2026-10-24 oscar 上 4 個各宣告 2.5 GB 的 Monte Carlo 實際約 3.3 GB，放行後才長大，load 128、swap 8.9 GB。`jobdesk` 記實測佔用、記憶體不足時暫停最新工作的行程樹；`-m` 照 `held` 給。

## 實機主機（tick、卡死的回收）

<a id="worker-cancel-watermark"></a>
- **worker／planner 的 cancel 是 id 高水位，不是只取消那一筆**（`host/base/worker.py` `cancel()`、`host/safety/planner.py` `Planner.cancel`＝`max(cancel_mark, f.id)`，`_serve` 拒絕所有 id ≤ 水位且尚未開始的呼叫）：取消一個呼叫會連帶殺掉排在它前面、還沒開始的呼叫，包括另一個 script 的 certify（錄製檔的存檔 `RunFiles.make` 與 `reindex` 例外，見 `host/served/runfiles.py` `RunFiles.uncancellable`）；水位升高後，id 較小、仍在跑的呼叫在下個取樣點 `cancelled()` 回 True，`admission.script` 回的是 `bad` 而非例外（假拒絕）。所以 Routine 的 compile（`host/served/realroutines.py`）與 start 共用同一個 worker 卻**永不取消**，compile 傳入永遠 False 的 `cancelled`，被水位拒絕的回 `interrupted`（頁面重送一次）。現行 Stop 取消 Watch 有同樣性質，未改。

<a id="drives-on-before-host"></a>
- **機器回報 on 比主機的 tick 早，這段窗口裡安裝的動作會被無聲換成 Hold**（#833、#863）：`status.state == "on"` 之後，主機第一個看到轉換的 tick（`host/session/host.py` `_tick` → `_truth`）把 `host.mode` 換成 `Hold`，窗口內裝的 mode 消失、動詞卻回 ok。模擬器上 56 次「`wait("on")` 後立刻安裝」掉了 11 次（19.6 %），每次掉的都是 `host.power == "enabling"`。規則：要動的入口先 `Session.require_on(settle=True)`（在 runner 鎖外，等主機的 tick 追上，`Session.wait_driving`）；在鎖內安裝前的 `require_on()` 不等、直接拒絕（tick 要拿同一把鎖，等不到）。不另寫 sleep。守門：`tests/test_require_on_settle.py`。

<a id="hold-setpoint-settles"></a>
- **Hold 裝上後 setpoint 還會再動一陣子，這時按下的起動會被當成「機器在認證時動了」拒絕**（#1833）：routine 結束後 daemon 的姿態濾波器仍以每個遙測幀約 1e-4 mm 收斂；移動中被停下時，setpoint 要走完 daemon 的煞停距離（模擬器上約 1.56 mm，見 [停下來只有一個意思](#stop-is-one-hold)）。起動在這段時間取 `since`，安裝時 `np.allclose(setpoint, since)`（`host/served/reallive.py` `check_install`）就拒絕。規則：從 setpoint 認證的起動（Go、script、balance、stream）呼叫 `Session.require_on(settle=True, still=watch)`，在 runner 鎖外等 Hold 的 setpoint 連續 `STOOD_S`（40 ms）不變（`Session.wait_still`）；安裝時的檢查不放寬。只算 daemon 接下這個 Hold 之後的 tick（`Orders.held_since`），而且要在最近 `HISTORY` 之內：之前靜止的 tick 說的是上一個姿態，daemon 沒了消息之後舊的也不能一直算靜止。`watch` 是這次起動的 `certify.Watch`：等待開始前就要是 `live.planning`（`host/safety/certify.py` `certifying`），否則這段時間按的停住或釋放取消不了這次起動，它照樣驗證、開始動，之後才被停。守門：`tests/test_require_on_settle.py`、`tests/test_real_move.py::test_a_go_pressed_at_once_after_a_stop_script_is_planned_from_where_the_hold_comes_to_rest`。

<a id="tube-doubles-back"></a>
- **認證目標鏈（`rtcore/crates/sp2-core/src/engine/tube.rs`）折返時，濾波器會卡死再暴衝**：目標原路折回時，濾波器停在頂點前不到 `AIM_MM`（0.75 mm）處，同時位於去程與回程兩段上；只往前走到最近一段的 `advance` 留在去程，瞄準點就是目前位姿，更遠的弦又因為頂點超出 0.75 mm 全被拒絕，要等 `CHAIN_CAP`（256）個新目標把頂點擠出去才會動。凡是走 pose stream 的都中：串流、Script、Balance。實機量到的凍結：拖曳最長 9.6 s，5 mm 的 z 掃頻腳本 6.9 s／19.7 s，Balance 9.6 s／30 s。看起來像網路延遲、排程卡頓或控制律不好，但 `rt_tube_overflow` 在凍結結束時出現就是它。認證保證的是濾波器**在哪裡**，不是它經過哪些頂點，所以站在較後的一段上就可以放掉前面的（`Tube::rejoin`）。守門：`rtcore/crates/sp2-core/tests/tube_follow.rs` `a_stream_that_reverses_on_its_own_line_is_followed_without_a_stall`。

<a id="tube-lags-on-curves"></a>
- **認證目標鏈跟不上彎曲的串流，延遲會一直累積**（#1888）：鏈只保證「目標之間的直線」，濾波器必須能在瞄準的頂點停下，曲線上 0.75 mm 內的弦只有約 1 cm，速度上限 √(2aL) 低於平衡指令的速度，落後就補不回來。兩次 REAL 網球平衡的指令流餵給引擎：每秒延遲 0.025 → 0.675 s（7 s），整場到 1.2 s。Balance 有更大的認證：整個傾斜圓錐（`control/cone.py`）。主機在串流開始時以 `resume_motion` 的 `cone` 告訴 daemon 一次，濾波器站在圓錐內、目標也在圓錐內時，直接瞄最新目標（`engine/region.rs`、`Tube::in_region`）。朝目標的每一步都要留得下一段停在圓錐內的直線煞停（`PoseFilter::straight_stop`：各軸按速度成比例減速、同時停），留不下的加速度就不取（`crank_check.rs` `check`）；它是同一條路徑，不隨 tick 間距改變，所以下一個 tick 多晚來都還走得成，目標在圓錐內怎麼跳，濾波器離圓錐都不超過 `AIM_MM`（0.75 mm）。圓錐的認證（`certify_cone`，`own=False`）只含圓錐上的姿態，所以這是離開多少的上限，不是認證；目標離開圓錐超過 0.01 mm 就改走目標鏈，那裡沒有上限，只有 `tube_exits` 計數。先前的煞車各軸先後停、共用一份預算，25 ms 的 tick 讓它停得比 1.25 ms 算的遠；一超過 `AIM_MM` 就退回不檢查的目標鏈，跳動的目標曾讓它離開 3.50 mm。圓錐只隨串流結束（停止、Hold、斷線、主機停頓、馬達斷電），不因目標中斷而失效：主機每次平衡只說一次，用計時丟掉就再也拿不回來（#1903，守門：`tests/region_ends.rs`）。**濾波器一定要在圓錐自己的座標裡跑**（繞支點的傾角，平移由傾角算出）：在姿態座標裡逐軸追平移，同樣兩段流會離開圓錐 2.36／1.89 mm，超過 1.5 mm 誤差球。姿態也要真的在圓錐上：圓錐認證的是 home，把水平校正直接加在 home 上，1.7° 時整個平衡偏出 2.8 mm（#1889），所以 `kin/tilt.py` `TiltCone.place` 由總傾角算平移。守門：`tests/tube_region.rs` `a_real_balance_stream_is_followed_without_falling_behind`、`tests/cone_ball.rs` `targets_that_jump_at_spacings_drawn_at_random_stay_in_the_ball`、`tests/test_modectx.py` `test_a_levelled_balance_stays_in_the_certified_cone`。

<a id="command-age"></a>
- **串流的目標會排隊，平台在跟的指令有多舊要量**（#1876、#2020）。Balance 每次送目標時，附上估計器採用的最後一次球影像曝光時間，換算到 daemon 時鐘。每個目標沿途保留自己的時間，因此平台還在追舊目標時，新影像或新指令不會把它算新。沒有使用球影像的目標從引擎採用時計。年齡 `aim_age_ms` 出現在 `host.link`、每個 tick 的錄製檔與 `bench.ballrun` 的 lag 圖表。50 ms TTL 仍從收件算起，逾時煞停記在 `stream_expired`、`stream_expiries`、`rt_stream_expired`。
  - 稀疏更新比同等延遲傷的根因在律自己的步進，不在年齡：快速模擬（第 8 至 13 秒，`machines.learned` 種子 0–24 × 網球／桌球 × G1／H1，每列 100 次）每 40 ms 更新只通過 1 次、年齡 p95 僅 66 ms，每條指令晚到 80 ms 卻通過約一半。逐一改一樣驗證：關掉引擎 50 ms 過期煞車（T40 本就不煞車）與把濾波器改細步都沒有變；把律在同一次呼叫內子步進 20 次、或只把 shaper 兩級與 `x0` 的顯式因子 `ωh`／`calm·dt` 換成保持輸入的精確步 `1−e^{−ωh}`，T40 都回到約 64–66 次（與準時相同）。顯式步在 `ωh → 1` 時幾乎消掉該級的設計遲滯，迴圈增益與相位隨之變了。修正在 `control/balancer.py`（`__call__` 的 shaper 與 `_calmed`），`_led` 的步進未動。
  - 年齡規則只報告，不結束 Balance：修復後全部條件（稀疏、延遲、跳動、REAL 載入主機型態）碰欄率最高 11%（每 110 ms 一次，11/100），沒有任何條件是多數掉球；候選量測（峰值超限持續、平均年齡、超限占比、p95）每一個都在球仍被保住的 run 結束過平衡，而停住平台只會讓球滾落。故 `host/served/cmdage.py` 改看最近 2 秒的平均年齡，超過界限（80 ms，`control/loopmargin.py`：健康與 REAL 型態 300 次 run 的 2 秒平均最大 74 ms，持續延遲 60 ms 起每次都超過）時由 watchdog 記一筆 `command_age` 事件說明遲到的指令是失敗的原因，平衡不被結束。球短暫看不見（`SEEN_FRESH_S` 0.1 s 內無新曝光）改以採用時刻計，不會被叫成遲到指令。Follow、Script、移動不靠球的反應，年齡只供觀察。守門見 `rtcore/crates/sp2-core/tests/command_age.rs`、`tests/test_command_age.py`、`tests/test_command_age_emu.py`。

<a id="jump-per-elapsed-tick"></a>
- **跳變守衛要以「經過的 tick」計，不是「跑過的 tick」**：2026-12-01 REAL 在 felix（load 22–31）上主機今天死了四次，每次都在動作中把機器停住。從 raw link log 解出來：計畫中的 move 內兩個 tick 相隔 22 ms（另一次 47 ms），下一個點就是同一條軌跡上 3.5°（9.3°）之後，被當成「一個 tick 跳 3.5°」（上限 2°）殺掉主機。TARGET 帶時間標籤，G474 依序播，餓死的 tick 送出的是同一條軌跡，不是跳變。守衛的 daemon 側回歸測試見 #1561（同樣的步距只隔一個 tick 仍須拒絕）。tick 執行緒被餓死本身沒有解決：REAL hub 約 1.2 核、SIM hub＋模擬器約 2.2 核長駐、lane 降級後仍 load 22，tick overruns 3,751／25 分鐘。

<a id="collapse-near-singular"></a>
- **靠近 type-2 奇異點的坍塌，先原地解扭，再回家**（**更正 12-01 19:4x**：下文所有姿態都是主機在校正 rev 90 下由編碼器 FK 算出的；rev 90 是 18:24 的一次 rezero（腿 0、3、5，`want` 中腿 3 為 31°，來源未記錄），geomid 的相機（CAD 腿、相機定錨）在 19:28 的靜止影像量到各腿曲柄誤差 +0.1、+3.5、−17.1、+63.6、−3.4、+2.6°，主機的「home」實為 [−28, 47, 47, −12°, 30°, −16°]。所以這裡的「坍塌姿態」與「回到 home」是錯誤座標框下的數字，不是板子的真實姿態；規劃器在給定姿態上的行為分析（出路被切斷、解扭最快提升 σ_min）仍成立，但它不證明實機曾在奇異點附近。教訓：**rezero 之後、任何認證移動之前，用相機核對 FK**；18:25 與 18:27 兩次主機死亡都發生在這次 rezero 之後）：同日板子在 z 135 mm 被 release，落在 [-15.2, 4.1, 65.6, 8.4°, 29.0°, -43.7°]，σ_min 0.306（空間要 0.33）。姿態空間的出路時有時無，取決於 FK 姿態的雜訊（18:36 dry-run 拒絕、18:52 規劃成功並開回家，`docs/process/447`、`448`）：帶 1.5 mm 誤差球的空間在這裡被切斷（L2 × L3 rod yoke 在曲柄直線的 s 0.25–0.36 需要 3–4 mm，名義只需 1.6 mm）。量測：原地解扭（三個角度歸零、x y z 不動，即把塌下的一側推高、另一側拉低）頭 10 % 把 σ_min 拉到 0.548、6 % 處進入空間，通過出路規則；只把 roll、pitch 放平而 yaw 不動，L0 × L1 rod yoke 立刻靠近被拒；曲柄直線與姿態直線約到 0.45、10 % 進入。所以 `host/safety/guard.py` 的出路對 ill-conditioned 的靜止點先瞄準原地解扭；姿態空間的出路都被拒時，改走曲柄直線（`host/safety/crankway.py`：六個曲柄一起轉向目標角度，實際驅動的姿態折線逐樣本過出路規則，直到從所在處到目標的空間內路徑被認證）。證據全數保存在 felix `~/sp2-state/stuck-20261201-183441/`（frame、hello、stack sample、raw link log、相機快照、離線分析腳本與輸出）。

<a id="camera-off-home"></a>
- **離 home 越遠，相機的曲柄角自己就越不準：同一個界限不能到處用**：相機模型只在 home 附近準（每腿 p95 0.34°）；park 姿態下零點正確的腿也會差到 14.5°，超過半圈（11.25°）。用半圈當滑齒界限，機器一 park 就誤報；拿它四捨五入選整圈，會把正確的腿寫錯一圈。REAL 12-14～12-22 的 8653 筆可信列：14.5°～22.5° 之間沒有任何一筆，真故障的 9 筆全部 ≥ 38°。所以界限是近 home 11.25°、其他姿態 16.875°（四分之三圈），唯一擁有者是 `host/calrun/zerocheck.py` `limit_deg`／`turns_off`，滑齒守衛、整圈證明、整圈寫入都問它。離 home 的誤差不能學起來扣掉：減去前一次 park 的誤差只把 p95 從 8.5° 降到 6.2°，換姿態就不成立。代價：錯一圈（22.5°）的腿在 park 可能只讀到 8°，那裡看不出來；慢速回 home 途中誤差消失，近 home 的界限就抓到，所以整圈證明只准 Enable 與慢速回 home。測試：`tests/test_slipguard.py`、`tests/test_zerocheck.py`。
- **零點換掉之後才到的舊影格，判的是舊零點**：REAL 12-22 07:47:18，校正寫入後 10 ms 收到寫入前曝光的一筆，新零點立刻又被標成待確認。`slipguard.current` 只收零點變更之後曝光的列。

<a id="trim-freeze-rule"></a>
- **修正（trim）在任何模式下都做，只有 Stop 與 daemon 自己的 trim drop 建立凍結（freeze）、其他 hold 保留既有凍結、只有新 drive 或 trial 安裝才解凍（thaw）**（使用者 11-30 規則）。凍結只有一個擁有者：daemon 的 `TrimState`（`rtcore/crates/sp2-core/src/engine/trim.rs`）；Python 不寫凍結，只把 daemon telemetry 的 bit 4 經 `RtRunner.mirror_host` 鏡像進每個 session 綁定的同一個空格（`StopAdmission.freeze`），所以換 session（demote、adopt）不丟凍結。建立凍結的 Stop 有兩條路：daemon 自己看到的 power Stop 經 `EngineCmd::Stop`；只在主機裡 hold 住機器的 Stop（stopScript）由它的 run 在自己的 stop 動作之後、token 歸還之前送 `EngineCmd::FreezeTrim` 給 daemon（`host/served/stopadmission.py` `run_stop`，經 `host/served/orders.py` `Orders.freeze_trim` 等它的確認回覆；送不到只記錄在 `trim_freeze_error`／`Orders.trim_freeze_failed` 與 log，Stop 照停，規則 13）。準入只取 `stops.lock`、不等 runner 鎖，power Stop 的 G474 stop 在凍結之前送出。其他任何 hold 都不寫凍結，hold 也從不送會 thaw 的 pose target。trim drop：減掉 trim 的角度加上零點解不出姿態時（`TrimState::apply`），daemon 把 trim 放掉並凍結在「沒有」，主機告訴它的零點留著，下一個 motion 命令才從零斜坡回去（從那裡出發的軌跡，第一個 tick 又放掉一次，整段沒有修正，再下一個動作才加回）；它若連零點一起忘掉，就要主機再說一次，而主機只在零點改變時才說（#2035）。解凍也只有 daemon 一處：它接受新的 motion 命令時（`StartTrajectory`、`SetPoseTarget`，即新 drive／trial／stream 真正抵達 daemon 時；安裝失敗到不了 daemon 就不 thaw）。守衛：`tests/test_trim_freeze_owners.py`、`tests/test_stop_sends_trim_freeze.py`。

<a id="stop-is-one-hold"></a>
- **停下來只有一個意思：對 daemon 送一次 `hold`，不看 label，也不送主機估的停點**（#1873）：label 只是頁面顯示的模式名。runner 曾經只在 label 是 `idle` 時才以 `hold` 取代進行中的軌跡，其他 label（stopScript、`mode move`）改送主機估的停點當 pose target；daemon 在軌跡中拒收 pose target（#1685），所以板子照跑到 Go 的終點（模擬器，煞停距離 1.56 mm：多跑 5.9 mm）；`mode move` 之後還被那個停點拉回 5.97 mm（stopScript 的 trim 凍結擋住了那些 pose target，沒有拉回）。停在哪裡只有 daemon 知道：它從自己命令的速度煞車（#1684，`rtcore/crates/sp2-core/src/engine/tick/brake.rs` `brake_or_hold`），軌跡已走完時同一個 `hold` 停在終點不動。主機的 `Hold.target` 是由 telemetry 估的停點，不可送成 pose target。唯一出口是 `host/served/orders.py` `Orders.hold`，與裝上 `Hold` 在同一段鎖內。daemon 沒收下的 `hold`（1 s 沒回答，或佇列滿）下一輪再送一次，log 記 `hold_unanswered`；連續第二次才算主機死，先叫驅動器停再結束 session（`Owed`、`RtRunner._died`）。重送無害：煞車中的繼續煞，停住的不動。守門：`tests/test_stop_rests.py`、`tests/test_rtrun_host_died.py`。

<a id="late-zeros"></a>
- **daemon 晚回答零點（`set_cal_zero`）不是主機死，但零點沒確認前什麼都不起動**（#1961，REAL 2026-12-24：daemon 停 1 s，正在走的 Move 當時每個 setpoint 都送一次零點，逾時沒人接，hub 整個重啟）：與 `hold` 同一條規則（`host/served/orders.py` `Owed`）：第一次沒收下就記 `cal_sync_late`、下一輪重送，連續第二次才算主機死。中間 `Orders.cal_late` 有值：串流的目標不送（`hold` 照送；daemon 已在走的軌跡照走），新的動作與 Enable 被拒（`zerogate.drive_gate`、`Session.power_rules`），因為驅動器通電後才到的零點會把曲柄轉過去（模擬器：回答晚 0.7 s、一腳零點差 3°，Enable 後 2.5 s 內曲柄自己轉 2.34°）。所以 Enable 還多等一件事：主機的校正值（`host.cal`）一改，到 daemon 確認它為止都拒絕（`Orders.enable_late`）；背隙修正不等，驅動器斷電時它隨編碼器每一格在變。零點沒變就不送也不等（`calmodel.same_zeros`：每腳與上次說的差不到編碼器半格）：背隙修正每個 setpoint 重算一次，同一個值的最後幾位會不同，逐位比較時移動中的平台每秒說約 50 次，每次都擋住下一個目標直到 daemon 回答（#2035）。逾時不代表沒套用，所以主機的零點即使改回上次確認的值也要重送。守門：`tests/test_cal_sync.py`。

<a id="stop-linearization"></a>
- **Stop 不回滾：寫入在 Stop 的 hold 所取的那把鎖下原子完成（round 18 #207–#209、#212）**：一次 Stop 拆成兩步，admission（S 鎖下：epoch+1、token）與 run（G474 停機於任何鎖之外，之後 hold 才取寫入者的鎖 R）。寫入者呼叫 `StopAdmission.commit(epoch, lock, write)`，由 commit 自己取寫入者的鎖（R；crank 為 eng.lock）：先在 S 鎖下讀 epoch，再執行 `write()` 至結束，中間沒有第二次檢查、也沒有回滾路徑。線性化論證：(1) 寫入在 admission 之前就檢查過、或 admission 發生於檢查之後但 R 仍被持有時，寫入於 R 下完成，hold 等 R，故寫入線性化在 hold 之前；(2) 寫入晚於 admission，S 讀取即拒絕，什麼都不寫。因此沒有半寫狀態，也就沒有需要撤銷的東西。例外：非 Stop 的失敗（rezero 於 commit 前失敗）仍以 `_undo` 撤回 ORIGIN，而 `op.committed` 之後不撤。長任務（視覺校正、擬合、記錄）每次原子寫入前檢查 epoch，Stop 取消它們。守衛 `tests/test_write_path_guard.py` 只承認帶鎖參數的 `.commit(epoch, lock, write)`，不承認 `.check(`，也不承認沒有鎖的 commit；其極限見該檔 docstring。

## Stop 的時序邊界（round 20 量測）
- 量測：`live.command(stop)` 經 admission、`powerverb.power`，雙 rig 各 1000 次 Stop（共 2000），R 持有者為 3 個寫入執行緒（每次持 0–40 ms、間隔 0–10 ms）。機器為 stub：G474 的 stop 送出時刻由 `power("stop")` 打點，不含回覆等待。
- admit → G474 stop 送出：crank p50 0.08 / p99 0.15 / max 0.20 ms；platform p50 0.07 / p99 0.15 / max 0.34 ms（保護邊界，必須 < 50 ms p99：達標）。
- admit → 狀態套用（hold）與 admit → token 歸還：兩 rig 皆 p50 ≈ 43–45 ms、p99 ≈ 90–93 ms、max ≈ 130–148 ms。這段等待 R（`_stop_state` / `_platform_stop_hold` 執行緒），G474 已在前一步停止，所以只延後狀態套用，不影響保護。
- 持鎖者長於 hold 的等待上界：R 被寫入者連續持有時，hold 執行緒可能落後數百 ms（未量到上界；寫入者間隔 0 時會飢餓）。

## 能量化動作的 ON 視窗（round 22 #242）
- 規則：energizing 動作（enable、clear、reboot、H5 錄製的 enable；`host/session/powerverb.py energize_locked`）在 R 下依序：所有讀取（View、規則）→ 最終 Stop 檢查 → 唯一的寫入 → 寫入後檢查 Stop 計數，若有 Stop 進來則在同一臨界區內 **inline** 送 G474 stop（不經佇列、不經執行緒）。
- 最終檢查到寫入之間不得有 I/O；寫入後的 `came_since` 只讀 S 鎖。
- ON 視窗上界＝一次序列寫入的延遲（寫入後 inline stop 的寫入），不是佇列或執行緒跳轉。Stop 本身不取 R（G474 stop 先送），所以只有這一段可能在 stop 之後仍 ON。
- 量測：ON 視窗的實測數字（G474 序列寫入延遲）尚未量到；測試 double 無延遲，不能當作上界的數字。需在 felix 模擬器（real 路徑）上量寫入往返時間後回填此處。
- 測試：`tests/test_stop_rule.py`（每個動作指令、Stop 落在每一刻；檢查與寫入之間若有讀取，表會變紅）。

## Pose 濾波器的曲柄加速度（rtcore，#1515）
<a id="crank-check-fixed-gains"></a>
- **增益是估計，不是上界**：`PoseFilter` 用一階增益把曲柄加速度預算分給六個姿態軸。沒有圓錐的串流用固定增益（0.50 deg/mm、2.60 deg/deg），在認證空間內真實增益最高是它的 5.35 倍；曲率項 `J̇ẋ` 從來不在預算裡。板子讀的是它收到的曲柄角的二階差（`safety::accel::guard_reading`），所以 `engine/crank_check.rs` 在每一步之前讀同一個數，過了才走；沒過就收回加速度，退到 kept plan 的下一步。證據：312 條認證射線，main 11 條跳閘，新版 0 條（峰值 4393 ≤ A_G）。
<a id="pose-filter-late-on-its-budget"></a>
- **濾波器的加速度上限若比板子的守門低一半，平衡就慢半拍**（#1906）：傾角的固定增益 2.60 是圓錐內真實值（0.9–1.4）的兩倍，間距懲罰（下一點）又把 4398 deg/s² 砍到 2254，所以每個傾角軸只剩約 870 deg/s²；REAL 平衡有 7–28 % 的 tick 頂在上限，兩段 REAL 指令流的延遲 p50／p95 是 43／64 與 37／44 ms，律以為只有 5.4 ms。兩個修正：
  - **送出的姿態是等加速度路徑在該 tick 時刻的精確取樣**，不是半隱式步進（`v += a dt; x += v dt`）。板子的二階差於是是路徑加速度的加權平均，任何間距都不會讀得比計畫高；半隱式會讀成 `a·2ρ/(1+ρ)`（ρ＝這個間距除以上一個），間距忽然變長時接近兩倍（`tag_grid.rs`）。
  - **平衡的增益由 daemon 在串流開始時從 IK 讀出**（`TiltRegion::gains`：水平與圓錐邊緣 24 個方位的最大值，整個圓錐內誤差 0.5 %；再加 3 % 給曲柄自己的曲率），預算是整個 `A_G`（4398 deg/s²）。少了那 3 %，一步之內的加速度會超出預算：板子讀的是平均，這一步讀不出來，但下一個 tick 就沒有付得起的煞停。沒有圓錐的串流不知道自己會走到哪裡，維持固定增益與 2254。
  - 變快之後，先碰到的是 Jump 守門：每個 frame 最多 2 deg，不論間距多長，25 ms 的 tick 只容許 80 deg/s。所以平衡的每一步都以「照這個速度再走一個最長的 tick，每個曲柄轉不超過 `V_G`（74.3 deg/s，扣掉兩個 ramp；律的傾角速度就是由它定的，`host/safety/accel.py` `V_BALANCE`）× 25 ms」為限。看的是一步**結束時**的速度，不是該 tick 的平均：25 ms 的 tick 結束時可達平均的兩倍（曾到 115 deg/s，下一個長 tick 就跳閘）；各軸的份量取絕對值相加，因為煞車時先停的軸不再抵消另一軸。
  - 結果：同兩段流延遲 15–17 ms，剩下的是濾波器自己的帶寬（2/ω＝14.8 ms）；圓錐內任何方向、任何間距，跟著律最快的傾角速度時板子讀到最多 3757 deg/s²，目標亂跳時 4402。守門：`tests/tube_region.rs`、`region.rs` `no_crank_turns_more_than_the_gains_anywhere_in_the_cone`。
  - 濾波器用滿預算之後，疊在它上面的斜坡（零點修正、換來源的差值）只能用留給它的 `A_TRIM`（57 deg/s²）。斜坡到了目標曾在一個 tick 內把速度歸零（1.25 ms 時 2269 deg/s²），比 4 個週期長的 tick 只走 4 個週期（板子讀成減速），疊上圓錐的 4398 就跳閘（#1954）。現在踩上目標的那一步，速度要離原速度和靜止都在一步的加速度內，否則先煞再回來（`safety/level.rs` `ramp`）；時間算到最長的 tick。守門：`tests/trim_ramp.rs`。
<a id="crank-check-plan-moves"></a>
- **目標每 tick 都在動，上一 tick 的計畫不能靠重算延續**：V4 每 tick 針對新目標重建 ladder（σ 離散層），兩個 tick 的層不是同一組步，上一 tick 驗過的計畫在下一 tick 沒有對應的步；陡帶邊緣（離 IK 邊界 0.26 mm 起）失去所有計畫，讀數升到 5357 deg/s²，曲柄 2 在 tick 1839 跳閘。修法是保留已驗證的計畫（`plan_tgt`、`plan_dt`），尾步就是它的下一步：濾波器的煞車步是「狀態、上一步曲柄、間距」的函數，穩定間距下計畫剩下的步就是上一 tick 驗過的那些（歸納），所以尾步 O(1)，不重驗。
<a id="crank-check-own-spacing"></a>
- **計畫步長取本 tick 自己的 dt**：同一組 312 條射線（800 Hz，執行時視窗），計畫用視窗最短間距 5 條跳閘、3607 步無計畫；兩個間距都驗 4 條、3184 步；只用本 tick 的 dt：0 條、0 步。讀數對 h 不單調、也沒有可用的全域上界（q'' + 高階項的 O(h²)），所以只能在它實際用的間距上驗。範圍因此是**穩定間距已證**。間距每 tick 都變時靠的是精確取樣（`tag_grid.rs`，#1906）：半隱式步進曾在隨機間距（0.9–1.7 ms）讀到 6003、週期停頓（5.0 ms）讀到 5915 deg/s²；現在 52 條認證射線、七種變動間距（0.63–12 ms）0 跳閘，最多 2994。離可達邊緣 0.5 mm 以內、間距又在變時仍可能跳閘（#1518），認證姿態離邊緣至少 1.5 mm。
<a id="crank-check-work-budget"></a>
- **驗證的工作量有界；預算只影響速度，不影響安全**：一個 tick 的驗證是 IK 呼叫數（每步最多 5 層、停止最多 `PLAN_STEPS`=512 步）。預算用完：候選不採用（不是未驗證就採），退到 kept plan 的下一步（尾步永遠負擔得起），所以 `WORK_IK` 是效能選擇，不是安全限值。目標＝312 條射線上速度與到位都沒有可量到損失的最小預算：1729／864／432／216 IK 的最慢射線速度比 0.915／0.915／0.904／0.842、到位差 max 59／59／60／104 tick、預算用盡 70／1116／3316／5203 tick；取 864。天花板（絕不超過）＝(1/800 s − daemon 其他工作最長 32.3 µs)／最壞每 IK 成本，兩者在 oscar 量、乘 felix 對 oscar 的單核比 1.25（Geekbench 6 單核 M4 Air 3763 對 M3 Air 3065＝1.23），再減一個 tick 超出預算的 `OVERSHOOT_IK`=6。**一個沒驗證的步不留計畫**：間距變了且預算用完時取的步，下一 tick 重新驗證並再計一次 `crank_unverified`（否則下一 tick 會把它當歸納成立的計畫，靜默打破不變式）。**量 CPU 成本不要在有 spinner 的機器上；量 tick 間距要用 daemon 的排程**：20 個 spinner 下，以 daemon 的方式提升 `rt-tick`（`os_rt::promote_rt_tick`）時，真實 tick 間距新版與 main 相同（p99 1252–1253 µs、p99.9 1254–1256 µs、最大 1264–1272 µs，超過 2 倍週期與超過 25 ms 皆 0）；沒提升時新版較差（超過 2 倍週期 1030／1587 對 main 240／146），因為工作 p50 14 µs 對 0.4 µs、被搶佔的機率與 tick 長度成正比。提升後每 tick 工作 p99.9 約 0.35 ms、最大 0.41 ms（oscar），要留在 `promote_rt_tick` 宣告的計算額度（半個週期＝625 µs）之內。閒置機 p99.9 0.5 ms、最大 0.7–1.1 ms。
<a id="crank-check-path-leaves-space"></a>
- **路徑與認證**：312 條認證射線中有 56 條的濾波器路徑（每 10 tick 取樣）在第 25–67 個樣本離開認證空間（30 clearance、26 joint），main 同樣 56 條；原因是各軸各自限加速度、不走直線（目標本身認證；同一線段比例的直線姿態 55/56 通過），不是曲柄檢查造成，已開 #1521。
<a id="crank-check-dead-band"></a>
- **濾波器在可達邊緣前停住，不穿越**：`crank_check` 不採用任何超出可達域的姿態，停止計畫也要讀得過，所以朝越過 IK 邊緣的目標時，它在邊緣前停住，不跳閘、不穿越（早期版本在離邊緣 10 µm 以上的靜止點一步就落入陡帶、跳閘 254300 deg/s²，#1504）。實測（對稱 rig、800 Hz、執行時間距視窗）：離邊緣 3 mm 起步停在 0.138 mm，1 mm 起步停在 0.113 mm，0.5 mm 起步停在 0.103 mm。停點離邊緣小於認證空間的誤差球 E = 1.5 mm（`space/error.py` `ERR`），所以認證姿態不會落在它到不了的地方；若某處超過 E，平台就停在可達姿態前，是活性問題。守門：`tests/pose_filter_cranks.rs::the_filter_stops_short_of_the_edge_by_less_than_the_certified_margin`（上界 E）與 `tests/pose_filter_edges.rs`。

<a id="balance-end-level"></a>
- **Balance 結束時把球留在「看起來水平」的板上，光滑球會滾下盤（#2071）**：結束時板子去的是 filter 的 `level`，但 filter 把「球所在處的 pull」與「板子的 level」分開（`uneven` 先驗 350 mm/s²／處），球靜止在一處時學到的是該處 pull，不是 level；且 pull 還帶著 gain 因子（rest 到 pull 本身會過衝約 9 mm/s²）。舊 end 只要求球在 feedback 下「夠慢」（≤10 mm/s、0.5 s）就放手：golf／ping-pong 從約 4 mm/s² 就滾，level 誤差 15–35 mm/s² 時 reply 時速度還不到 3 mm/s、10 s 內全部離盤（288 跑掃描，main：golf hand lean≥1° 16/16、pingpong hand 16/16、pingpong G lean 2.1° 8/8 撞軌或離盤）。修法（`host/session/modes.py` `_end_rest`）：先在 level 上驗證球真的靜止（速度 ≤3 mm/s、0.5 s、漂移 ≤10 mm），滾了就收回 feedback，改 rest 在球靜止處的 pull／(1+gain)（靜止 2 s 才取，filter 的 pull 均值才收斂）；`END_S` 到期仍不能靜止就照樣 rest、由 `rolling` 讓 trial 答案說「still rolling」而不是 ok（`host/served/realhold.py`）。修後同掃描：tennis／golf／ping-pong 三種 lean × G／hand 全數停住不動，unknown 24 顆僅 rand:21（lean 2.1°、G）5 s 內無法靜止（誠實報 rolling，仍離盤）。守門：`tests/test_balance_ending.py::test_a_smooth_ball_on_a_leaning_base_is_left_at_rest`（main 上紅：576 mm 出盤）。
