# 已踩過的坑（別再踩）

> 由 CLAUDE.md 的〈已踩過的坑〉展開：CLAUDE.md 每條一行規則，這裡是原因、量測數字與守住它的測試。每條前有錨點（`#id`），CLAUDE.md 連到它。

<a id="cad-step"></a>
## CAD / STEP / viewer

<a id="tessellation-platform"></a>
- **OCC 網格化不是跨平台逐位元一致**（不是只差浮點最後一位）：同一個 commit 在 felix 上建兩次，`collision.npz` 逐位元相同（`cmp` 0）；但 cloud（Linux arm64）與 felix（macOS arm64）建出的同一個 commit，有 23／254 個零件頂點數不同（±20，正負都有：所有腿的 crank_yoke／rod_yoke 的 clamp_a／clamp_b 與 `frame/camera/board`；頂板不在其中）。`collision.npz` 的 key 是原始位元組的 SHA-256，所以 space 的 signature 跨機不同（7b27f22c vs 4dbaf0df）。原因已定：程式碼排除（同一台 felix 上建改前與改後的 tree，23 個零件也完全相同、key 相同 `c646432c50358faf`），是 cloud 與 felix 的平台／OCC 建置差。規則：生成物整套（web/assets＋cad/out）由同一次 build 產出並整套分發，不混入他機重建的檔。

<a id="gltf-names"></a>
- **GLTFLoader 會刪掉 node 名中的 `.` `[` `]` `:` `/` 和空白**。所以 part id 用 `-`/`#`；階層名不放進 GLB，只在 `catalog.json` 裡。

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
- **JSON 裡的點經過取整，彼此不再一致**：`rodLen`、`pivot`（頁面的 `web/shared/kin/`、Python 的 `space/kin.py`）要從關節點重新推導，不要直接讀檔案裡的值。

<a id="cad-not-assembly"></a>
- **CAD 擺放不等於組裝**：Shapr3D 檔裡的頂座只是順著連桿擺著，沒有鎖上頂板。曾因此誤判「home 處 gimbal lock」。物理約束（螺栓孔、貼合面）要自己求（`twin/mating.py`），不要相信 CAD 的擺位。

<a id="plate-holes"></a>
- **頂板的孔不能單獨分組**：18 個孔有 9 種等邊三角形分法；哪三孔屬於哪個頂座，只能由鎖合結果決定（`rig.json` 的 `legs[i].plate_holes`）。

<a id="design-contact"></a>
- **碰撞的「設計接觸」**：同一腿內，接觸點落在關節軸承區（半徑 14 mm、軸向 ±55 mm）內才算設計介面。U 型叉兩端各有一顆軸承，距中心 48 mm，軸向範圍太短會在個別腿上誤報。

<a id="space-history"></a>
- **動作空間的判定不能依查詢歷史**（`space/probe.py`）：探針的記憶（距離、軸、culprit）由同一個 collider 上所有 Space 共用，只准拿來省工——每條靠記憶通過的捷徑都要推得出一個現在重算也會過的證明（`d ≥ base + more`）。舊 JS 版沒守這條（記憶軸自己的閉合也算通過、culprit 的停止原因優先），同一條路剛走過鄰近方向時可以多走 0.06–0.23°（golf 211°：11.94° vs 12.17°），結果依查詢順序而變；`tests/test_space_history.py` 守住 Python 版。

<a id="error-ball"></a>
- **誤差球上取最小值的量要逐項讀**：最低頂點、最近特徵、最緊的腿，在 12 個極點之間會換手，所以「最小值本身在極點上的變化」不是界（舊 JS 版的距離閉合、LOOSE、只在極點解 IK 的 `slack` 都錯在這：真實球面取樣找到極點之間解不出的腿、相碰的同腿零件）。界要每個頂點、每片三角形、每條腿各自的下降，再取最小（`space/nbgeom.py` `lowest`、`space/nbtree.py`、`space/reach.py`）；每項的下降也不能只取一階：關節在極點之間有曲率，靠近奇異時擺 10–40°（`space/nbfall.py`：15 個兩軸混合給整個曲率，更高階由**該項自己來源**的比值定（`space/error.py` `ratios`：關節取它與上游、本體取機架到它之間的關節、reach 餘量取算出它的關節，不取由它解出的；整條腿取最大時，由餘量解出的 Rc、Rr、R3 撐大了餘量的界，把 10 個 JS 極值擋在 reach 外），比值 ≥ 1 就停；κ 用 `uv run python -m space.calibrate` 重校，走雲端）；驗證用 `space/oracle.py` 的真實球面取樣（平移球面、轉動球面、邊界混合各 600、加 12 極點，每點 IK + 完整精確檢查），`uv run python -m space.audit` 跑一份 `motion_space.json` 的所有宣稱。12 個極點的凸組合只到內接的十字多面體（對角只有 e/√3），別拿它當球。

<a id="space-signature"></a>
- **動作空間的簽章（`space/space.py` `space_signature`）只雜湊輸入**（組裝、關節表、間隙、誤差），程式改了它看不出來：曾經極值搜尋整個改寫、極值大幅變寬，簽章卻沒變，舊的 `motion_space.json` 照樣通過每道檢查。改了任何會讓同樣輸入算出不同 `motion_space.json` 的程式（`space/` 的搜尋 `pipeline.py`、`extent.py`、`reseed.py`、`explore.py`，認證判定、home、包絡）就把 `SEARCH`（`space/space.py`）加一，再跑 `npm run space`。`tests/test_space_search.py` 把 SEARCH 與 `space/pipeline.py` 整個 import 閉包的雜湊釘在一起：閉包一改就紅，要嘛加 SEARCH 重算，要嘛確認輸出不變後只更新雜湊（表明意圖）。

<a id="collision"></a>
## 碰撞與距離查詢

<a id="no-advancement"></a>
- **別用距離查詢證明餘裕做 conservative advancement**：門檻越大越貴（剪枝變弱），在網格上這樣走查詢少 4–6 倍、牆鐘反而慢 2.6–11 倍（舊 JS 版 three-mesh-bvh 實測，`docs/architecture.md` 動作空間節），別再試；現行判定見下兩條（`space/probe.py`、`space/drift.py`）。

<a id="margin-only"></a>
- **距離查詢只能在 margin 上做**：`maxThreshold` 放到 5–10 mm，每個姿態要 0.3–6 s（近處的面都要比）。所以動作空間不拿「離最近零件多遠」當步長，而是布林查詢 `minThreshold = maxThreshold = margin`（找到第一個低於 margin 的點就停），步長由零件包圍球的位移界定（`space/probe.py`）。精確距離在近平行的面上尤其貴：4k 面的跨腿夾板 12–18 ms／次、同腿 `plate_lower` × 夾板 ~100 ms／次（要證明 3.5 mm 內沒有點）。要的是**下界**時用凸包 slab（`space/drift.py`：沿一個固定在零件上的方向，兩件凸包支撐之差，任何擺位都 ≤ 距離，µs 級；方向取最近點或 Gilbert 算的凸包最近方向）：操作誤差的切片因此從 20–120 s 降到 4–8 s，每條只剩 5–7 次精確距離。

<a id="obb-bvh"></a>
- **對齊座標軸的 BVH 包圍盒，零件歪著放就會失效**：斜放的細長面包圍盒遠大於面本身（連桿 99 mm 的長條面對上 15.6k 面的齒形輸出輪，曾經佔一次檢查 92 % 的時間），CAD 座標裡歪著的平行面剪不掉（fork 在頂板下 2.0 mm，佔 37 ms 中的 20 ms）。舊 JS 版（three-mesh-bvh）為此把每個零件轉到自己的座標再切開長斜面；`space/bvh.py` 用 coal 的有向盒（`BVHModelOBBRSS`），沒有這個問題——換 BVH 類型前先想到這條。效能問題先逐對量測（`space/collide.py` `check` 的 `subset`），不要用猜的。

<a id="penetration-depth"></a>
- **coal 的接觸深度（`Contact.penetration_depth`）在網格上不能用**：BVH 對 BVH 是逐三角面的 EPA，兩片交叉的扁三角面病態，零件只互穿 0.3 mm 卻回 16.8 mm（R1 擋塊，z −20.6）。互穿深度改用 `space/depth.py`：交線附近 10 mm 內、在對方裡面（winding number）的頂點到對方表面的最遠距離（下界；同一條線 z −20.6 → −23：0.07 → 1.05 mm），一對 15–100 ms。**它只在淺時單調**：到對方表面的距離最多半個薄件厚度，壓過去反而變小（clamp_a × end_plate_a：z −26 2.33 mm、−36 1.16 mm），沒有頂點在裡面的面交叉讀 0（motor_block × rod：z −30 起）——拿來當棘輪時一定要另有上界（`host/wayout.py` 的 SEPARATE）。

<a id="certificate-eps"></a>
- **憑證網格只能連同 eps 一起用**：`collision.npz` 的 `cV`、`cF` 比碰撞網格粗，碰撞網格上的點最多離它 eps（`twin/deflection.py` `certificate`：碰撞網格的最大 slack + 憑證自己的 slack；現況中位數 0.066、最大 0.145 mm），所以 `nbprobe.first` 與 `Drift.least_later` 在它上面比的是 base + eps_i + eps_k（較緊、但 sound），放行才代表碰撞網格也放行。`nbscreen` 與誤差球下的網格精算必須用碰撞網格：拿憑證去精算，動作空間會縮（每對多吃 ~0.3 mm）；拿憑證但不加 eps，判定就不再 sound。

<a id="pair-slack"></a>
- **一對的 slack 是兩件各自最大 slack 的和，不是兩者取大**（`space/collide.py` `Collider.pslack` = min(s_i + s_k, SLACK)）：兩件的網格可以各自往對方偏，所以網格距離與真實曲面距離最多差兩件之和；取 max 會讓兩個都凸出的面以真實間隙不到 CLEAR 的距離通過。同腿 self 對不加（設計接觸）。

<a id="on-meshes"></a>
- **網格距離比 margin 一律經 `on_meshes(margin, slack)`**：報告的每一對帶自己的 `slack`，消費端（`host/wayout.py` `rims`、`design/coverage.py`）拿它換算，不准直接拿網格距離比 CLEAR，也不准統一加 SLACK（沒給 slack 時 `on_meshes(margin)` 才是最寬的 margin + SLACK，只給寬相用）。改了這條規則，`SLACK_RULE` 加一（進 `space/limits.py` `slacked` 與動作空間簽章）。

<a id="numba"></a>
## numba 與位元重現

<a id="numba-kernel"></a>
- **numba 核心不准用 `@`、不准在迴圈裡配置小陣列**：3×3 的 `@` 走 BLAS（~0.5 µs），小陣列 ~50 ns 一個；一隻腿的 IK 原本 15 µs，改成 tuple 向量與預配 scratch 後 1.8 µs（`space/ik.py`）。coal 的查詢不釋放 GIL：平行走路要用行程（`balance/envelope.py`、`space/pipeline.py`），執行緒沒用。numba 的磁碟快取只比對函式自己的檔：內聯別檔的核心（`nbtree` → `nbgeom` → `nbfall.rest`）在常駐 checkout 會繼續跑舊碼，所以每個核心模組在第一個核心前呼叫 `source/jitcache.py` 的 `fresh(__file__)`，快取鍵含它整個 import 閉包的雜湊（`tests/test_jitcache_guard.py` 守住每個 `cache=True` 的模組都有呼叫）。鍵是**這個行程實際編譯的原始碼**（`source/imported.py` 在 import 時記下 bytes），不是磁碟現況：共享 checkout 在行程跑到一半被合併時，舊碼編出的核心不能存進新碼的鍵。快取放 `~/.cache/sp2-numba/<工具鏈>/<模組>/<鍵>/`（`source/jitdir.py`），所有 worktree 共用（新 worktree 第一次 reach 115 s → 17 s）；工具鏈含 numba/llvmlite/numpy/Python 版本與所有 `NUMBA_*` 設定；`uv run python -m source.jitdir gc [天]` 清久未載入的。核心模組的閉包在 import 時不准讀檔或環境變數（numba 會把全域凍進核心，共享快取就把一份資產帶到別的 worktree；guard 同檔）。

<a id="numba-assoc"></a>
- **把 Python 的判定鏈改寫成 numba 時，連加法的結合都要照抄**：`b + pi + pk`（= (b + pi) + pk）和 `b + (pi + pk)` 差一個 ulp，曾讓 `nbscreen.screen` 少清一對 Python 鏈清得掉的（review of 1d7a645）。numpy 的 stacked matmul／einsum 與 2-D 的逐位元相同，numba 的純量和不同：要保位元就照用 numpy，或照抄同序的純量和（`tests/test_space_ball.py`、`test_space_screen.py` 守住）。numba 裡 strided 3×3 slice 的賦值比純量迴圈慢 ~4 倍（`Drift.at_ball`）。`space.bench` 的姿態檔依簽章（含 SEARCH）重生：SEARCH 一改，a 系列的輸入就跟著變，前後比較要用同一份 `design/out/bench_poses.json`。

<a id="numba-numpy-bits"></a>
- **numba 重現 numpy 的位元要照 numpy 實際的做法，不是照原始碼的字面**（`balance/kinkernel.py`，`tests/test_kin_kernel.py` 守住）：`R @ c`（3×3·3）是逐項捨入的 (p0+p1)+p2；`A @ R.T`（BLAS dgemm）是沿 k 的 fma 鏈 fma(a2,b2,fma(a1,b1,a0·b0))；`einsum('ij,ij->i')` 三欄是 fma(a2,b2,a0·b0)+a1·b1；三元素的 `a @ b`（ddot）與 `np.linalg.norm` 在連續陣列上是 (p0+p1)+p2（norm 再開根號），**有一邊是跨步的 view（如 `R[:, 2]`）時 Accelerate 改成 (p0+p2)+p1**，`-R[:, 2]` 是新的連續陣列又回到前者（`balance/camkernel.py`，`tests/test_camkernel.py`）；numba 沒有 fma，用 `llvm.fma` intrinsic（不開 fastmath，LLVM 只融合帶 contract 旗標的）。**LLVM 會把同一個值的 sin(x)、cos(x) 併成 Darwin 的 `__sincos_stret`，sin 在 0.35 % 的引數上差 1 ulp**；cos 的引數寫成 `x + 0.0`（對 LLVM 是另一個值，cos 是偶函數，零的符號無妨）讓兩個呼叫分開。sin/cos/atan2/acos/hypot/sqrt 與 `np.linalg.solve`（6×6，dgesv）numba 與 numpy 逐位元相同（各 ≥ 3 M 取樣）。cached 的核心 `inspect_asm` 回空字串，檢查組語要用不快取的副本編譯。

<a id="fk-chord-history"></a>
- **`CrankIK.forward` 的結果在 tol 內依呼叫歷史而變**：chord 法用的是 ik 上一次 Newton 的 Jacobian（`_fk_J`），所以同一個 (q, guess) 在不同的 FK 歷史下收斂到差 ~1e-10 的點。tick 執行緒的 ik 和 planner worker 裡的副本歷史不同，Return 的水平擬合（`host/level.py`）因此 proc 與 tick 在第 10 位不同（同一台機器也一樣，不是跨平台）：要跨行程逐位元一致的呼叫用 `forward(..., chord=False)`（Newton，只依 q 與 guess；`tests/test_return_offtick.py`）。

<a id="mujoco"></a>
## MuJoCo 與 plant

<a id="no-visual"></a>
- **物理模型不含 visual meshes**（stewart.xml 的 class visual、group 2：模型 1.37M 面裡的 1.33M，每個 plant ~830 MB）：`balance/plant.py` 載入時剝掉（`balance/visual.py` split），相機視線打它們自己的模型（`plant.visual`，第一條視線才編譯），桌面高度取整模型世界本體的（`world_lowest`）；`host/dynamics.py` 連網格與接觸對都剝（M、g、h 只讀本體、關節、site、weld）。MuJoCo 的資產快取關掉（每行程 478 MB）。新程式要用 group 2 幾何就從 `plant.visual` 拿，別加回物理模型。量記憶體用 `footprint -f bytes <pid>`（phys_footprint：私有 + swap；RSS 在 swap 時會騙人）。

<a id="batchable"></a>
- **MuJoCo 模型要能批次（RL、MJX）就不准有逐步的 Python**：上萬向節曾經併體、代理每步由 Python 擺正（riders，plant 每步 +17 µs，擋住 `mujoco.rollout`／MJX）；現在 rod_yoke、fork、mount 是原生剛體、mount 以 weld 鎖頂板。weld 的 solref 會被 refsafe 夾到 ≥ 2·timestep；`host/dynamics.py` 的轉角殘差用 R_a·R_bᵀ 的四元數向量部 ×2·sign(w)（與 Jacobian 的 ω_a − ω_b 同號同尺度），遠跳要從 qpos0 重啟一次才閉得起來。代價是每步 `mj_step` 約為併體的 2 倍（約束 36 列、nv 42；CG、PGS、稀疏 Jacobian 都更慢），即時 session 反而慢 ~6 %（`docs/simulation.md`〈原生剛體的成本〉）：要再快得減 nv／nefc（拓撲），不是調 solver。

<a id="contact-proxy"></a>
- **接觸代理要自己長大，不能靠 margin**：MJX 不支援網格間的 margin，所以代理長大 PAD（弦差）、geom margin 0（`twin/outer.py`；接觸參數在 `twin/proxies.py` `CONTACT`，沒有 `<pair>`）。長大後的 tol 一定要用 Hausdorff 判（頂點到凸包的精確距離）：只沿面法向推平面會在尖角凸出 pad/sin(θ/2)（頂板細稜柱 1.67 mm，提早碰撞）。**一個胖凸包當代理會在網格相距的姿態互穿**：凸包填滿凹處（end_plate_a 的凸包 2.4 倍體積，網格 1.81 mm 的姿態代理互穿 0.119 mm；同類：motor_block、rod_yoke），所以沿長軸切（`Rule.split`）或依台階切（`Rule.axis`）；先量凸包／零件體積比，再以認證姿態的最小間隙驗；build 會拒絕比值 > 2 且未標記的零件。
<a id="contact-proxy-overhang"></a>
- **代理凸出量切不到 0.75 mm**（X52，2026-11-29 felix 量測，在已刪的 stamp-day-a 樹上）：現行代理在多數零件類型凸出 4–8 mm（mount_upper 7.9、gear_output 7.8、end_plate_b 7.6、fork 5.7、crank_hub 5.4、motor_block 4.9）；CoACD 或切平面在每件 ≤48 塊內最好只到 0.95–3.09 mm（fork 0.95 最佳、crank/rod_yoke 2.8–3.1 最差），≤96 塊也沒有一種到 0.75 mm；全套換上要多約 2112 個 geom（1560 → 3672，µs/step 跟著漲）。rod、cover、牆維持原樣即可（≤0.30 mm）。要更緊的接觸就得接受 ~1–3 mm 的凸出或改用別的碰撞表示，不是再切細。
<a id="contact-proxy-dynamic"></a>
- **接觸不能只宣告見過的對**：以前代理只在 `<contact><pair>` 之間碰撞，對由放開測試裡見過的接觸決定（483 對）；沒人放開過的運動（使用者在頁面上拖斷電的機器）就讓沒宣告的零件互相穿過——第 4、5 腿的曲柄、crank_yoke、連桿、端板交叉（網格 d = 0，`docs/process/385-legs-crossed-overview.jpg`、`docs/process/386-legs-crossed-crank-yokes.jpg`）。現在每個代理碰每個代理（contype／conaffinity 位元 `twin/proxies.py` `DYN`），不碰的 body 對每一對都要有證明（`balance/through.py` `apart`，`npm run space` 與 `tests/test_through.py` 驗）：剛性同體（`space/pairs.py` rel_dof 0：frame 與各 drive、頂板與 mount），或只差一個關節、模型把它限制在 `joint_limits.json` 掃描封閉處（相鄰 body、曲柄 × 自己的 drive）；不准因為「沒跑到」而排除。MuJoCo 的過濾：同 weld、父子 weld（世界除外）用 weld id，`<exclude>` 用 body id，所以 frame、drive 的代理放在各自的靜態 body，排除才能精確到腿；`balance/contacts.py` 只驗證不宣告：放開與拖動（`DRAGS`）中網格相交的零件，代理必須是模型會碰的而且在接觸中（`balance/through.py`）。代價：plant 每步放開 1.74×、靜置 1.47×、拖動 1.11×，即時 Balance RTF 3.36 → 2.44（[simulation](simulation.md)）。守住它：`tests/test_contacts.py` `test_dragged_unpowered_no_part_passes_another`（舊模型上失敗）、`test_every_proxy_collides_but_by_design_checked_for_this_motion_space`。

<a id="multirate"></a>
- **plant 是多速率的**（`balance/multirate.py`，預設 MuJoCo 每 5 個 DT 一步）：大步裡 `p.d` 落後 ≤ 0.4 ms，讀現在的要走 `p.view()`／`cranks()`／`ball_state()`；**Python 寫狀態前先 `p.flush()`**（BallWorld 的放球等已做），否則寫進的是大步開頭的狀態、時間錯位；跟 Python 參考逐位比的測試要 `single_rate` fixture；`SP2_MACRO=1` 回單速率（docs/simulation.md〈多速率 plant〉）。

<a id="impact-friction"></a>
- **MuJoCo 軟接觸的摩擦不是撞擊的摩擦**：摩擦列的參考加速度是 −b·v_slip，b = 2ζω 就是定 restitution 的阻尼（摩擦沒有位置項），所以每次觸板固定去掉 1 − exp(−2πζ/√(1−ζ²)) 的滑動（高爾夫 36 %、乒乓 24 %），與 ω、dt 無關；solreffriction 只是另一個阻尼器，不會反轉滑動（e_x > 0）。撞擊的切向走 `balance/impact.py` 的事件映射（Routh–Coulomb + e_x，condim 1 到分離），滾動留給 MuJoCo；事件要從頂板 free joint 的 qpos 讀姿態，xpos 落後一步會讓下行的頂板早一步觸發（`tests/test_plant_impact.py`，[simulation](simulation.md)〈撞擊的切向〉）。

<a id="torque-stats"></a>
- **轉矩統計不能從 1 ms 的 log 取**：會和主機更新率混疊。用 `mech/rigid.py`（剛體模型）在每個 DT 步、`mech/machine.py`（模擬機器）在每個 plant 步算的峰值、dτ/dt RMS 與區間包絡。

<a id="servo-j0"></a>
- 伺服模型的 acc>0 只驗證到 5 Hz；空載數據定不出 J0，**所有絕對轉矩數字 ∝ 假設的 J0**（`docs/mechanics.md` §6 E1）。

<a id="cross-platform-group"></a>
## 跨平台與測試

<a id="cross-platform"></a>
- **專案不依賴 macOS，平台差只在浮點最後一位**（Accelerate vs OpenBLAS 的加總順序、Darwin libm／`__sincos_stret` vs glibc、LLVM codegen）。`source/platform.py` 的 `fingerprint()`（os、arch、BLAS、numpy／numba／llvmlite／mujoco／python 版本）與 `key()`（`darwin-arm64-accelerate`、`linux-aarch64-openblas`）是唯一的環境識別，每個生成物的 provenance 記一筆 `platform`（資訊用，過期判斷仍只雜湊輸入）。測試分三類，**不再有 `pinned`**：(a) 正確性只用容差（`assert_allclose`，或 `assert_array_max_ulp` 且 ulp 上限附理由），到處都跑；(b)「行為不變」只做同機 A/B（同一行程內核 vs 參考、改前 vs 改後逐位元比），天生跨平台；刻意照抄 Accelerate 順序的核心（`host/setpoint_kernel.py`、`balance/kinkernel.py`）在 `mirrors_accelerate()` 為真時斷言逐位元相等，其他平台斷言 ≤ N ulp 並在測試裡寫明；(c) golden（trace digest 等）用 `tests/goldens.py` 存 `tests/goldens/<key()>/`，缺該平台的 golden 一律失敗並提示「在這個平台用 `--force-regen` 錄」，**絕不 skip**，linux-aarch64-openblas 的 golden 在雲端 box 上錄、darwin 的留著。marker 只剩 `golden`（上雲端）與 `timing`（RTF／牆鐘，只在 oscar，`tools/rtf.sh`；路由見 `tools/lane-remote.sh`、`test-changed.sh`）。確定性環境：`tests/conftest.py` 與 `tools/cloud-job.sh` 設 `OMP_NUM_THREADS=OPENBLAS_NUM_THREADS=VECLIB_MAXIMUM_THREADS=1`（多執行緒 BLAS 的加總順序依執行緒數而變），核心沒有 prange 所以 `NUMBA_NUM_THREADS` 不管；**`nproc` 會服從 `OMP_NUM_THREADS`（=1 時回報 1 核），腳本一律走 `tools/plat.sh`（`plat_ncpu`/`plat_memgb`/`plat_loadavg`/`plat_pcores`/`plat_mtime`，Darwin 與 Linux 同名；BSD `stat -f` 在 Linux 是檔案系統報告）**，別直接呼叫 sysctl/stat -f/nproc。

<a id="compute-group"></a>
## 運算（lane 記憶體）

<a id="lane-underdeclared"></a>
- **`-m` 少報會讓 lane 的記憶體閘失靈（2026-10-24，已修）**：4 個 `catching.frontier` 各宣告 5 槽（2.5 GB）實際約 3.3 GB，加一個 `balance.montecarlo`，每次放行都過閘（`plat_availgb` 3.6 GB、`kern.memorystatus_vm_pressure_level` 1、換出率沒過 256 頁/s）——工作是放行**之後**才長大的，放行時刻的任何讀數都看不到——機器最後 load 115–128、swap 8.9 GB、壓縮區 5.7 GB、0 % idle（10-23 同型）。「可用記憶體」含 inactive，會高估；放行時的快照擋不住事後成長。修法在 `tools/lane-mem.sh`：記帳收 max(宣告, 量到的 RSS)、新工作收宣告＋ramp 餘裕、可用再扣「尚未長到宣告」的 GB；看門狗每 10 s 看可用／換出率／swap 成長，不夠就 SIGSTOP 最新工作的行程樹、有空間再 SIGCONT。新工作的 `-m` 仍要量（`/usr/bin/time -l`），少報的代價現在是排隊更久，不是機器爆掉。

<a id="cloud"></a>
## 雲端（lane／pull）

<a id="lane-pull-tie"></a>
- **lane 回拉的生成物可能沒落地（已修，2026-10-20；歷史與現況）**。兩個原始 bug：(1) `ship_t` 取整秒且在快照之前，`cloud-pull.sh --since`／`cloud_back_new` 對「與該組不同且 mtime ≥ ship_t」的本地檔一律視為「出貨後本地改過」而不覆寫，同一秒內寫檔再開 lane（`uv run python -m twin.constrain && sh tools/lane.sh 8 uv run python -m balance.contacts`）就踩到：stewart.xml 被擱在 `design/out/cloud/work-31b6036/`，本地留著未調查的版本，下一步 delivery 以「None vs 41f88830」拒跑（assets-combo-proof）；(2) 回拉在背景跑，前一個 lane 一結束就開下一個，會把回拉前的舊檔（或 `.pull.tmp`）當生成物送出（同樣的拒跑）。**現在**：(1) 「改過」由**內容**決定——build products 對照出貨當下的 manifest（`cloud-pull.sh --ship`，由 lane-remote 的 `$tmp/manifest` 複製給背景 pull，pull 結束刪掉）：本地 sha 等於當時出貨的 sha ＝ 沒改過（同秒、時鐘超前都一樣），不同或當時沒有的檔 ＝ 改過；結果拷回（`cloud_back_new`）的追蹤／未忽略檔對照快照 `$ref` 的 blob；只有快照與 manifest 都不認得的檔（被 gitignore 的別處產物）才用 mtime，且是**嚴格大於**、`ship_t` 在快照之後才取（同一秒內「快照後才編輯」的檔會被當成沒改過，視窗是毫秒級，接受）。(2) pull 進行時在 `$CLOUD_STATE/pull-active/<checkout cksum>.<pid>` 留標記（`tools/cloud-pullwait.sh`；pid 已死或不是 cloud-pull 就當殘留清掉），`lane-remote.sh` 與 `cloud_work_ref`（`cloud-run @work`）在快照前 `cloud_pull_wait`：等到它結束（上限 `SP2_PULL_WAIT_MAX_S` 900 s，到了放行並警告），並把該 pull log 裡 `changed here since the ship`／`could not fetch` 轉述到 stderr——所以串接 lane 不必再手動等 `pull: done`。回拉啟動時也關掉 fd 8／9，呼叫端讀 lane 的 pipe 到 EOF 不會被背景 pull 拖住。**仍要知道**：被保留的檔只有在「下一個 lane 啟動時」才會被轉述（背景 pull 自己的 log 在 `~/.cache/sp2-cloud/pull-<hash>.log`）；同一 checkout 同時跑兩個 lane 的 pull 彼此不排序（內容定址，後到者覆蓋）。測試 `tests/test_lane_pull_tie.py`。
