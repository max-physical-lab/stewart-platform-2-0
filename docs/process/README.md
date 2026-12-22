# 數位分身建構過程（2026-10-17）

> 依時間排列的建構紀錄（CLAUDE.md 規則 5：影像全保存）；每列的數字屬當時的模型與程式，**不是現行結果**。現行數字與資料：`results.md`（已退役：removed in 8dedb6fa；現行數字見各主題文件，如 `simulation.md`）。

來源：`cad/simplified.step`（Shapr3D 匯出，212 個 solid）。截圖出自 `web/` 唯讀 viewer（Z-up、mm）；82 起含使用者操作頁 `web/control.html`。

| # | 圖 | 看到什麼 / 得出什麼 |
|---|---|---|
| 01 | ![](01-first-render-overview.jpg) | 第一次全機渲染：底座 + 6 腿 + 圓盤平台 |
| 02 | ![](02-bug-gltf-strips-dots-in-node-names.jpg) | Bug：GLTFLoader 會刪掉節點名稱裡的 `.` → id 對不上、隔離後全黑；id 分隔符改用 `-` |
| 03 | ![](03-one-leg-isolated-per-solid-colors.jpg) | 單腿隔離、每個 solid 各給一色：曲柄 → 連桿 → 上夾具 → 叉 → 頂座 |
| 04 | ![](04-crank-hub-and-clevis.jpg) | 曲柄 = hub（4 孔接減速箱）+ 兩半夾具構成 U 形叉口 |
| 05 | ![](05-lower-joint-rod-end-in-clevis.jpg) | 下關節：連桿端板舌片插入曲柄叉口（R1 銷）；夾具軸承座可繞曲柄軸自轉（Rc）→ 萬向節 |
| 06 | ![](06-crank-from-behind-hub-bolt-face.jpg) | 曲柄背面：hub 螺栓面 |
| 07 | ![](07-upper-joint-fork-into-mount.jpg) | 上關節：叉的銷穿過上夾具眼孔（R2），叉軸插入頂座軸承（R3） |
| 08 | ![](08-native-occt-glb-all-212-parts-mapped.jpg) | 改用 OCCT 原生 glTF writer（11 s，取代 Python 迴圈的數分鐘）；212/212 個零件 id 全部對上 |
| 09 | ![](09-drivetrain-motor-gearbox-hub-coaxial.jpg) | 傳動：馬達 → D 軸 → 減速箱（簡化成單一 solid）→ hub，同軸 A |
| 10 | ![](10-drivetrain-backside-single-light-issue.jpg) | 背光面全黑 → 補一盞 fill light |
| 11 | ![](11-frame-plates-walls-deck-and-top-disk.jpg) | 機架：底板 / 頂框板 / 三面側牆 / 中央圓台；最上方是平台圓盤 |
| 12 | ![](12-top-view-disk-does-not-reach-mounts.jpg) | 俯視：圓盤 r=110，頂座在 r≈158 → **CAD 中平台沒有接到頂座** |
| 13 | ![](13-side-view-disk-vs-tilted-mounts.jpg) | 側視：頂座跟圓盤同高，且朝連桿方向傾斜 |
| 14 | ![](14-first-motion-heave-25mm.jpg) | 第一次運動：升降 +25 mm，曲柄 ±19.7°（鏡像對稱） |
| 15 | ![](15-leg4-bodies-at-combined-pose.jpg) | 複合姿態下第 4 腿：叉口與端板保持咬合 |
| 16 | ![](16-combined-pose-12-10-20-8-6-12.jpg) | 姿態 [12,−10,20,8,−6,12]，6 腿全部可解 |
| 17 | ![](17-leg0-rod-and-upper-clamp-at-pose.jpg) | 第 0 腿：運動中的連桿與上夾具 |
| 18 | ![](18-pitch-10deg-closed-form-solver.jpg) | 改用 closed-form IK 之後：pitch 10° |
| 19 | ![](19-upper-gimbal-pin-through-eye.jpg) | 上萬向節近拍：銷仍穿在眼孔中心，無分離 |
| 20 | ![](20-home-pose-rigged.jpg) | 綁定完成後回到 home：所有關節角為 0，跟 CAD 原始姿態一致 |
| 21 | ![](21-cad-colors-first-try-overexposed.jpg) | 改讀每個 solid 自帶的 Shapr3D 顏色（之前的匯入器會把它丟掉）；光線太亮 |
| 22 | ![](22-cad-colors-and-finishes.jpg) | 調低光線後：顏色與 Shapr3D 畫面一致；材質依 finish 分（matte / satin / rod / metal / motor / pcb） |
| 23 | ![](23-name-api-colorize-leg0-ghosted.jpg) | 用名稱操作：`colorize('legs/leg_0/**', 0.12)`，第 0 腿每個零件各一色，其餘半透明 |
| 24 | ![](24-bodies-colored-by-type.jpg) | 依剛體類型上色（曲柄 / 夾具 / 連桿 / 叉 / 頂座） |
| 25 | ![](25-unbolted-heave-25.jpg) | （未鎖頂座的舊版）升降 25 mm |
| 26 | ![](26-unbolted-roll-10.jpg) | （舊版）roll 10° |
| 27 | ![](27-unbolted-yaw-20.jpg) | （舊版）yaw 20° |
| 28 | ![](28-bolted-home-transparent-plate.jpg) | **頂座鎖上頂板**：三孔三角形對上頂板孔位（殘差 0），R3 變垂直；home 時曲柄水平，頂板比 CAD 低 10.88 mm；頂板依 `(transparent)` 標記透明 |
| 29 | ![](29-bolted-mounts-flush-under-plate.jpg) | 側視：6 個頂座貼齊頂板下表面 |
| 30 | ![](30-bolted-combined-pose.jpg) | 鎖上後複合姿態 [15,−10,10,8,−6,12] |
| 31 | ![](31-top-view-bolt-triangles.jpg) | 俯視：透明頂板下的頂座與螺栓三角孔 |
| 32 | ![](32-transparent-cover-isolated.jpg) | 單獨顯示 `frame/cover`（Ø100 盤，z 47–49，透明） |
| 33a | ![](33a-user-report-clamps-touching.png) | 使用者回報：同一對的兩支腿，上夾具互相碰到 |
| 33 | ![](33-collision-home-rod-yoke-clamps.jpg) | 零件級碰撞引擎（three-mesh-bvh）在 home 重現：3 對 `rod_yoke/clamp_a` 互撞，紅線是交線；同對的兩個頂座只隔 0.20 mm |
| 34 | ![](34-joint-limit-R1-rod-tongue-hits-crank-yoke.jpg) | 由幾何掃出的關節極限：R1 −25.66°，連桿舌片撞到曲柄夾具 |
| 35 | ![](35-joint-limit-R2-fork-hits-rod-yoke.jpg) | R2 ±125.8°，叉撞到上夾具（A、Rc、Rr、R3 整圈都不會撞） |
| 36 | ![](36-study-coverage-vs-beta.png) | 頂板設計掃描：工作空間覆蓋率 s_min 對成對半角 β（每條線一個半徑 r）；β≈29° 起涵蓋整個任務空間 |
| 37 | ![](37-study-stability-vs-beta.png) | 同上，最差 σ_min（剛性）；β 越大越軟，β≈40° 接近奇異 |
| 38 | ![](38-new-plate-r110-beta29-home.jpg) | 新頂板（r=110、β=29°、Ø259.4）在 home |
| 39 | ![](39-new-plate-top-view.jpg) | 俯視：成對頂座拉開 |
| 40 | ![](40-after-same-view-clamps-apart.jpg) | 與 33a 同視角：上夾具分開了 |
| 40a | ![](40a-after-collision-overlay-none.jpg) | 碰撞檢查：0 碰撞、1.5 mm 內沒有任何零件（全部淡化） |
| 41 | ![](41-workspace-limit-rod-hits-motor-block.jpg) | 新設計的工作空間邊界：下降＋傾斜時，第 2 腿連桿切進自己的馬達座（紅線）——下一個瓶頸在下半部 |
| 42 | ![](42-gearbox-leg0-power-path.jpg) | 第 0 腿齒輪箱上色：馬達輪 → 皮帶 1 → 中間軸 → 皮帶 2 → 輸出輪（與曲柄 hub 鎖在一起）；輸出與馬達同軸 |
| 43 | ![](43-gearbox-leg1-mirrored-axial.jpg) | 第 1 腿（奇數）沿軸向看：張緊臂換到另一側——整組齒輪箱是鏡像件，配準要允許反射 |
| 44 | ![](44-sim-sway-in-viewer-t0.75.jpg) | viewer 播放 sway 模擬 t = 0.75 s：整台平台照模擬結果移動，狀態列顯示誤差、馬達轉矩、RPM |
| 45 | ![](45-output-bearing-on-motor-pulley.jpg) | 剖視：輸出輪的 15×24 軸承套在馬達輪輪轂上 → 曲柄懸臂負載有一部分經馬達輪傳到馬達軸 |
| 46 | ![](46-servo-fit-steps.png) | SERVO42D acc=0 步階：量測 vs 擬合模型（2–180°），相對 RMS 7.1 % |
| 47 | ![](47-servo-validation-acc240.png) | acc=240 步階（主擬合未用；用來定 FF 與 ACC 兩個參數，屬樣本內）：時間最優梯形 + ACC 1.5 倍後 RMS 5.9 % |
| 48 | ![](48-servo-track-phase.png) | 正弦追蹤相位（驗證）：0.5–30 Hz 誤差 ≤ 4.3° |
| 49 | ![](49-ratio-tradeoff.png) | 減速比取捨：旋轉加速度在 N = 16 最大、平移在 21；速度 ∝ 1/N → 16 是好選擇 |
| 50 | ![](50-sim-sway-pose.png) | sway 模擬（400 Hz F5）：姿態追蹤誤差 < 0.42 mm |
| 51 | ![](51-sim-sway-torque.png) | sway 馬達轉矩包絡：峰值 0.120 N·m（上限 77 %），抖動來自 400 Hz 的目標步階 |
| 52 | ![](52-sim-fast-pose.png) | fast 模擬（3 Hz heave 15 mm + roll 8°）：最大誤差 1.27 mm |
| 53 | ![](53-sim-fast-torque.png) | fast 馬達轉矩：400 Hz 時碰到上限 → 建議 1000 Hz（需 1 Mbps CAN） |
| 54 | ![](54-plate-r120-b9-e5-iso.jpg) | 0.5° 解析度時選的頂板（r=120、β=9°、e=5 mm、Ø279.4，後被 69 取代）在 home：成對頂座靠近（「最小無碰撞 β」規則） |
| 55 | ![](55-plate-r120-b9-e5-top.jpg) | 俯視：三對頂座各自靠攏，對內上萬向節中心距 37.5 mm |
| 56 | ![](56-crank-extension-spacer-e5.jpg) | 曲柄延伸 e=5 mm：輸出輪與曲柄 hub 之間的墊片（紅，Ø35，接續輸出輪 hub） |
| 57 | ![](57-study-threshold-beta-vs-r.png) | 每個 (e, r) 的最小無碰撞 β（32 條射線、二分到 0.5°）：幾乎與 e 無關，r 90→160 時 12°→6.5° |
| 58 | ![](58-study-frontier-stiffness-vs-workspace.png) | 剛性 min(Kt, Kr)（相對原頂板）對工作空間 s_min；虛線 = 等 Q = J·s²；圈 = 選定 |
| 59 | ![](59-study-coverage-vs-beta-small.png) | 小 β 區的工作空間（e=0）：低於門檻（碰撞）直接掉到 0 |
| 60 | ![](60-study-stiffness-vs-beta.png) | 最差平移剛性對 β（只畫可建造的設計）：門檻處約 100 N/mm，幾乎只看 β |
| 61 | ![](61-sim-push-x.png) | 10 N 側推（800 Hz）：原頂板 0.51 mm 靜態偏移＋30 Hz 振鈴 → r120 β9 頂板 0.065 mm（定案頂板見 72） |
| 62 | ![](62-sim-push-roll.png) | 0.5 N·m 翻滾推：0.030° → 0.008° |
| 63 | ![](63-sim-sway-pose-800hz.png) | sway（800 Hz、每腿延遲 1.7–2.8 ms）在 r120 β9 頂板（定案見 74）：誤差 0.48 mm（原頂板 0.46） |
| 64 | ![](64-sim-sway-torque-800hz.png) | sway 馬達轉矩：峰值 0.080 N·m（上限 52 %），馬達 618 RPM |
| 65 | ![](65-sim-fast-pose-800hz.png) | fast（3 Hz）在 r120 β9 頂板（定案見 76）：誤差 1.13 mm（原頂板 1.18） |
| 66 | ![](66-sim-fast-torque-800hz.png) | fast 馬達轉矩：腿 0、1 碰到上限，馬達 1460 RPM（平順上限 1500）——兩種頂板都在驅動極限 |
| 67 | ![](67-ratio-tradeoff-new-plate.png) | r120 β9 頂板的減速比取捨（定案見 71）：平移加速度在 N = 16 最大、旋轉在 11（16 時 90 %）→ 16 仍合適 |
| 68 | ![](68-study-ridge-q-vs-r.png) | 確認最佳解：門檻 β 二分到 0.1°、r 每 2.5 mm、212 條射線 refine 6 複驗。沿門檻 Q 在 r 115–117.5 是平脊（灰帶 = 最高 Q 的 2 % 內），J 隨 r 單調上升 → 平手取較剛的 r = 117.5（β 8.9°）；r120 β9 本身不在門檻上（r = 120 的門檻是 8.6°） |
| 69 | ![](69-plate-r117.5-b8.9-e5-iso.jpg) | 定案頂板 r=117.5、β=8.9°、e=5 mm、Ø274.4 在 home |
| 70 | ![](70-plate-r117.5-b8.9-e5-top.jpg) | 俯視：同對上萬向節中心距 2r·sin β = 36.4 mm |
| 71 | ![](71-ratio-tradeoff-r117.5.png) | 定案頂板的減速比取捨：平移加速度在 N = 15 最大（16 時 99 %）、旋轉在 10（16 時 90 %）→ 16 仍合適 |
| 72 | ![](72-sim-push-x-three-plates.png) | 10 N 側推：原頂板、r120 β9、定案 r117.5 β8.9（後兩者幾乎重疊：峰值 0.089 mm、靜態 0.064 mm） |
| 73 | ![](73-sim-push-roll-three-plates.png) | 0.5 N·m 翻滾推：峰值 0.011°、靜態 0.009°（定案） |
| 74 | ![](74-sim-sway-pose-r117.5.png) | sway（800 Hz、每腿延遲）在定案頂板：誤差 0.48 mm |
| 75 | ![](75-sim-sway-torque-r117.5.png) | sway 馬達轉矩：峰值 0.080 N·m（上限 51 %），617 RPM |
| 76 | ![](76-sim-fast-pose-r117.5.png) | fast（3 Hz）在定案頂板：誤差 1.13 mm |
| 77 | ![](77-sim-fast-torque-r117.5.png) | fast 馬達轉矩：碰到上限，1441 RPM（平順上限 1500） |
| 78 | ![](78-plate-drawing-220-vs-274.4.png) | （後被 81 取代：工廠規格 Ø280）頂板 1:1 切割圖疊圖（灰：使用者手繪的 CAD 頂板 Ø220；黑：定案 Ø274.4）。`twin/drawing.py` 由 CAD 頂板重產手繪圖，18 孔誤差 ≤0.0003 mm（圖面座標 = CAD 轉 −30°；孔位有三重對稱與鏡像對稱，正反面看都一樣）；定案圖的 18 孔與 build 的 STEP、研究用的 `variant()`、rig.json 鎖合結果三方一致（≤1e-5 mm），每組三角形重心 r=117.5、偏離成對軸 ±8.9°、邊長 25.98（＝頂座孔距）；最外孔到板緣肉厚 5.79 mm（原 5.06） |
| 79 | ![](79-crank-hub-e5-leg5-iso.jpg) | 使用者重畫的 hub（cad/crank_hub.step（已退役：removed in 1cda97fb），紅）裝在 leg 5：e=5 做在零件裡，齒輪箱側凸台加長 5 mm、4 個 M4 孔加 Ø6 沉頭、頂面兩個 Ø14 側窗；不再有墊片零件 |
| 80 | ![](80-crank-hub-e5-leg5-side.jpg) | 側視：hub 齒輪箱側端面貼在輸出輪上（沿 A 位置與原 hub 相同到 1e-4 mm），軸孔與曲柄軸（藍）外移 5.000 mm；6 腿量到的 e 全為 5.000，R1 外移 5.000000 mm，關節極限 144 值全部不變 |
| 81 | ![](81-plate-drawing-220-vs-280.png) | 頂板改為工廠規格 Ø280（孔位不變）：212 條射線 refine 6 與 Ø274.2 最小圓盤逐射線相同（Δs = 0，停止原因 212/212 相同），頂板從不是限制；只有慣量變大：最低固有頻率 53.2 → 52.7 Hz、加速度 −1 % |
| 82 | ![](82-control-page-pose-sliders-orbit.jpg) | 使用者操作頁 `control.html`（與 agent 的唯讀頁分開，各自一份場景）：滑桿 z 15 mm、roll 8°、yaw −12° 即時解 IK，滑鼠拖曳轉視角；投影中心左移半個面板寬，模型落在面板左側的空白區 |
| 83 | ![](83-control-page-unreachable-top-view.jpg) | x 50、z 40、roll/pitch 30°：腿 1、2 IK 不可達 → 紅字提示，模型停在最後一個可達姿態；top 預設視角 |
| 84 | ![](84-control-page-collision-ik-reachable-but-colliding.jpg) | z −20 mm、pitch 11°：IK 可達但有 19 處碰撞（腿 4/5 連桿撞自己的馬達座與輸出輪、腿 0/4/5 R1 超出 25.7° 極限）→「IK 可達」不等於可行，所以預設「每次移動後自動檢查碰撞」 |
| 85 | ![](85-control-page-sim-worker-playback.jpg) | 模擬改在 Web Worker 計算：sway 在主執行緒算 27 s 會凍住頁面（node 6.8 s），改後頁面持續可操作、Stop 可取消；播放時讀數顯示姿態、誤差、馬達轉矩、RPM |
| 86 | ![](86-control-page-phone-dark.jpg) | 手機寬度（375 px）＋深色：面板預設收合，直式畫面把 camera.zoom 降到 1.4·寬/高，讓底座整個放得下；無水平捲動 |
| 87 | ![](87-dashboard-stream-at-target.jpg) | 新外觀＋儀表板（Stream）：滑桿 z 30 → 實體跟著半透明目標；Tracking 圖的「到目標距離」（琥珀）一次 30 mm 峰值後收斂、lag（藍）≤ 0.03 mm；Drives 轉矩峰值約 50 %；停下後 z 29.98，0.02 mm 是伺服純 P 的下垂量 |
| 88 | ![](88-dashboard-move-target-collides.jpg) | Move：目標 x 20、pitch 12° 時腿 5 的 R1 到 34.5°（極限 25.7°）→ Go 被擋住，機台不動，只有 ghost 移到目標 |
| 89 | ![](89-dashboard-move-timeline.jpg) | Move：x 15、z 20，速度 10 % → T 1296 ms（最快 130 ms，受腿 1 轉矩限制）；底部時間軸 1.17/1.30 s；轉矩和轉速曲線是平滑的 min-jerk 鐘形；抵達誤差 0.02 mm |
| 90 | ![](90-dashboard-script-sway.jpg) | Script（sway）：在 worker 計算 4.6 s 後播放，同一組面板顯示 lag 約 0.3 mm、腿 2 轉矩 41 %、494 RPM；Cranks 表顯示每腿的關節空間誤差 |
| 91 | ![](91-dashboard-dark.jpg) | 深色主題：卡片與舞台改用深色 token，儀表面板兩種主題相同 |
| 92 | ![](92-type-cm-mono-move.jpg) | 字體改成 Computer Modern（CMU Serif：文字、按鈕）＋ JetBrains Mono（標題、數字、儀表）。Move 進行中再按一次 Go 會被拒絕（「still moving」）：min-jerk 必須從靜止出發；狀態面板加上一句說明現在發生什麼 |
| 93 | ![](93-type-cm-mono-script.jpg) | Script（sway）在新字體下；圖表加上單位、每秒格線與時間標籤（−4 … 0 s） |
| 94 | ![](94-type-cm-mono-dark.jpg) | 深色主題：ghost 有自己的深色 token（`--stage-ghost` #8fc3ea），切換主題時跟著更新 |
| 95 | ![](95-collision-heatmap-overview.jpg) | 碰撞熱圖（目標 z −20、pitch 11°，19 處碰撞）：每個相撞零件依與對方的帶號距離上色——插入對方內部深紅、接觸紅、1.5 mm 橙、4 mm 黃後淡出；白線是兩曲面的交線。腿 4/5 的連桿穿過馬達座、曲柄 hub |
| 96 | ![](96-collision-heatmap-focus.jpg) | 點清單裡的一項 → 相機轉到那個接觸點（L5 馬達座 ↔ 連桿）。接觸面夾在兩個零件之間，所以熱圖畫兩層：透視層（55 % 不透明，穿過零件）＋表面層（深度測試、全強度） |
| 97 | ![](97-collision-heatmap-occluded.jpg) | 除錯：只畫表面層時熱圖完全被零件擋住（看起來「只有文字」）；關掉深度測試才看得到 L5 曲柄夾 ↔ 連桿端板的接觸區 → 改成兩層繪製 |
| 98 | ![](98-pick-part-card.jpg) | 點模型上的零件：指標旁出現卡片（catalog 名稱、id、體積），零件以 accent 色發光；拖曳旋轉不算點擊，半透明或隱藏的零件會被點穿 |
| 99 | ![](99-pick-isolate.jpg) | Isolate：只留這個零件（經由 Show 卡片，選單顯示 clamp_b），按鈕變成 Show all。全頁改成英文、JetBrains Mono；圖表軸用 Computer Modern |
| 100 | ![](100-perf-after.jpg) | 效能（量測於負載高的機器，含 GPU，`gl.finish`）：改前每次 render 6.6 ms（陰影 ~2.5 ms），即時模式每個 frame 畫 2–3 次，`kin.setPose` 同步 render 10.4 ms。改後：一個 frame 最多畫一次；只轉相機不畫陰影 2.2–4.1 ms；模型動了 3–5.7 ms；即時 frame 的主執行緒成本 0.26 ms（靜止時同一姿態不再重算、不重畫）；ghost 合併成每剛體一個 mesh，draw call 557 → 449；儀表只寫有變的 DOM、圖表不再讀版面；熱圖分片繪製，不再卡住頁面 |
| 101 | ![](101-heat-uniform.jpg) | 熱圖 review 修正後，同一姿態（0,0,-20,0,11,0，19 處碰撞，對焦 L5 rod）：沿長條連續漸層。四分細分保留長條比例（rod 67k 面），改成「切掉長於最長邊一半的邊」＋把錐形長條的梯形部分當作 band 只沿長度對半切（2^k 而非 3^k）；預算改成全域最大面優先，預算吃緊時每個零件同一解析度（23 個零件都到 1.6 mm，舊版 21 個零件停在原始 CAD 面、最長 107 mm）。node 實測 80k 面，瀏覽器分片約 2.8 s；單一碰撞姿態 26k → 9k 面、1.4 → 0.6 s。圖例由同一份色階生成（inside、0–4 mm）|
| 102 | ![](102-heat-follows-show.jpg) | Show 卡片只顯示 leg 5：其他零件的熱圖跟著隱藏，只剩 leg 5 的接觸區 |
| 103 | ![](103-method-plate-e5-q-vs-r.png) | 規格驅動的 plate-e5 研究（design/studies/plate-e5.json（已退役：removed in 92f2ebd1），`node `design/run.mjs（已退役：removed in ce37fe91））：沿門檻的 Q vs r。空心＝篩選（32 條射線），實心＝認證（212 條、refine 6），灰三角＝認證層 Q 的上界（篩選剛性 × 可達上界，可達上界取篩選 s＋Δs（0.0125）與 212 條射線 IK 停點的較小者）；上界碰到平手帶（最佳 2 % 內）的 6 點才認證。選出 r117.5 β8.9 e5（Q 0.980、J 0.957、s_min 0.522），與 §5 相同 |
| 104 | ![](104-method-plate-e5-cost.png) | 同一決策兩種射線（合併 main 後的程式碼，各自冷快取、依序跑）：步進射線＋篩選上界（design/studies/plate-e5-walk.json（已退役：removed in 92f2ebd1））篩選 12 點、認證 8 點，331 s、CPU 1935 s；根求解射線＋IK 上界（`plate-e5.json`）篩選 11 點、認證 6 點，178 s、CPU 887 s。選出的設計與數值相同。CPU 是行程時間，含 worker 執行緒，與 `time` 一致；牆鐘受機器上其他工作影響 |
| 105 | ![](105-funnel-legs-6d-trace.png) | 六變數漏斗（design/studies/legs-6d.json（已退役：removed in 92f2ebd1）：r、e、rod、crank、γ、ρ，β 取最小無碰撞值）每個門檻設計的 Q，依評分順序：代理（淺綠方塊，80 個）→ 網格篩選（藍綠圓，42 個；開頭幾個是各變數端點的校準點）→ 認證（深紫菱形，26 個），紅線＝目前最佳認證 Q。最佳認證 Q 由 1.91 升到 2.33 後，選中設計鄰點的篩選與認證（認證階段後段的藍綠圓）再把它推到 2.39：r117.5 e15 rod185 crank76.8 γ19.0 ρ165.7 β9.1（J 0.789、s_min 0.909），落在 e、rod、crank 的上界 |
| 106 | ![](106-funnel-legs-6d-proxy-vs-screen.png) | 代理（20 條射線，網格只含 5 組決定性零件對）vs 網格篩選（32 條射線、完整碰撞器），17 個兩層都評分的門檻設計。門檻：兩層都追過的 22 點中 21 點相同（含 5 點兩層都無有效 β；1 點差 0.1°），misses 為空。代理 Q 偏高的 9 點（1.6–37 %）都是篩選多出的射線找到更差的方向，不是碰撞漏判：差最大的點（篩選 1.13、代理 1.55）上，篩選的最差射線（s 0.641，連桿撞馬達座）不在代理的 20 條裡，次差的兩條（0.750、0.773）兩層相同；其餘 8 點差 ≤ 0.4 % |
| 107 | ![](107-dash-load-full-speed-move.jpg) | Drives 面板改用隨轉速變的上限：每腿負載 = 每個 servo 步的 \|α_cmd\|/ceiling(N·q̇)（扭矩上限，或 ~400 RPM 以上的電壓限制 P/ω），取兩幀之間的峰值。全速計畫移動（15,−10,12,8,−5,10，T 213 ms）面板峰值 79 %，等於 sim `peakLoad` 0.785；舊算法（τ/0.38 N·m）只會顯示 47 % |
| 108 | ![](108-dash-load-fast-stream.jpg) | 快速 stream（每 250 ms 跳一次滑桿：x ±25、y ±15、yaw ±20）：面板峰值 100 %，是真的飽和。headless 重跑同一序列 peak load 1.000，舊算法也是 1.000，所以不是面板算錯；stream filter 的預算（在 home 算）在遠離 home 的反向跳動時不夠保守 |
| 109 | ![](109-dash-load-stream-local-budget.jpg) | 108 的根因：stream filter 用 home 的 J、M。在 x=−25 時真實曲柄轉速達 1.28 W（顫振 ∝ ω，電壓上限 ∝ 1/ω，兩者一起吃掉預算），慣性力矩比 home 估的高 1.39 倍，加上伺服串級的過衝，峰值落在 yaw 反向後 9 ms、leg 4、451 RPM 加速段。修法：`streamBudget.at(pose)` 在 setpoint 自己的位姿算 J、M、g，移動中每 8 ms 更新一次（約 0.6 ms 的動力學模型）。同一序列，面板各腿峰值 65/64/65/46/73/33 %；headless peak load 0.72（< TORQUE_SHARE 0.8）；task space 內隨機跳 6 組，0.72–0.75 |
| 110 | ![](110-camera-parts-from-below.jpg) | 相機（`cad/camera.step`，ELP-USBFHD01M-L21）仰視逐件上色：板（PCB＋鏡座＋鏡頭為同一 solid，半透明）、2 顆鏡座螺絲、5-pin（藍）與 2-pin（橘）排針；另有 22 個 0.1 mm 的字樣碎片（面積 < 0.01 mm²，埋在排針裡）→ 濾掉 |
| 111 | ![](111-camera-under-cover-in-ring.jpg) | 只顯示 center_ring（半透明）＋ cover ＋ camera：鏡頭朝上，頂端距 cover 下表面 3.5 mm；PCB 頂面 z=23.0，比 ring 底面（z=24）低 1.0 mm，CAD 中沒有東西固定它 |
| 112 | ![](112-camera-top-view-through-plates.jpg) | 全機 CAD 色俯視：相機在中心，透過兩片透明板可見 |
| 113 | ![](113-camera-eye-home.jpg) | `twin.eye()`：從相機看出去（DECXIN-2633V2，102° 對角，4:3，針孔）。home 時頂板（Ø220）左右都在畫面內，上下超出；四角被頂座擋住。整個視野都穿過 cover 的實心區（cover 塗紅不透明時整片都是紅色） |
| 114 | ![](114-camera-eye-combined-pose.jpg) | 複合姿態 [15,−10,10,8,−6,12] 下的相機視角：頂板偏移，下方頂座和連桿進入畫面 |
| 115 | ![](115-mujoco-combined-pose.jpg) | MuJoCo（`stewart.xml`，offscreen）：伺服跟 web/shared/kin 的曲柄角、複合姿態 [15,−10,10,8,−6,12]、開重力 3 s。腿與平台閉合，rod_yoke/fork 併入後外觀仍連續 |
| 116 | ![](116-mujoco-eye-combined-pose.jpg) | 同一姿態下 MuJoCo 的 `eye` 相機（1280×960）：頂板和頂座的取景與 viewer 的 #114 一致 → MJCF 相機 = rig.json camera |
| 117 | ![](117-eyecam-live-z12.jpg) | 使用者頁的即時相機視窗（control/eyecam.js（已移至 `web/control/eyeview.js`））：Stream 把 z 推到 12 mm，視窗裡的頂板與頂座跟著模擬出的平台移動；畫面只有機台本體（ghost、熱圖、底盤不入鏡） |
| 118 | ![](118-eyecam-dragged-over-docks.jpg) | 拖標題移動：視窗浮在儀表面板上（z-index 3），被限制在視窗內（拖到底時停在下緣） |
| 119 | ![](119-eyecam-collapsed.jpg) | 收合成標題列（`+` 展開）；位置、寬度、開合存在 localStorage，重新整理後還原 |
| 120 | ![](120-eyecam-widened.jpg) | 右下角拉寬到 447 px：canvas 依 DPR 變成 894×671 裝置像素，4:3 不變；視窗變高後自動移回畫面內 |
| 121 | ![](121-eyecam-dark.jpg) | Dark 主題：相機上方的天空換成 `--stage-sky` 的暗色 |
| 122 | ![](122-eyecam-fov-spec.jpg) | 相機視窗加 FOV 滑桿（沿規格軸：對角 30–150°）；在規格 102° 時讀數是白字、「spec」按鈕停用；滑桿值換成針孔的垂直 FOV（102° 對角 → 73.07°，等於 rig.json 的 `fov_v_deg`） |
| 123 | ![](123-eyecam-fov-143.png) | 拉到 143°：整片頂板、六個頂座和連桿都入鏡（規格 102° 時頂座只露出角落）；讀數變琥珀色表示不是現有的鏡頭，「spec」一鍵回到 102° |

## 結論

- 每腿等效為 RUS（STEP）：曲柄 68.800 mm、連桿 165.016 mm，6 腿完全一致；下關節兩軸、上關節三軸都精確交於一點（殘差 < 1e-6 mm，原始未捨入的資料）。
- ~~Rr∥R3 → gimbal lock~~（已推翻）：CAD 裡的頂座沒有組裝到頂板，只是順著連桿擺放。用螺栓孔約束鎖上之後（頂座 3 孔 r1.6 等邊 25.98 mm ↔ 頂板 6 組同形孔 r1.8），R3 變成垂直，home 時連桿與 R3 夾 38.8°（現行頂板；r=120、β=9° 時 38.4°；原 r=110、β=29° 時 43.3°），整個測試工作空間內都沒有 gimbal lock。
- Home 定義：頂板水平、每支曲柄停在 CAD 角度（水平）。原頂板時比 CAD 低 10.88 mm；r=110、β=29° 時比 CAD 高 16.49 mm（上萬向節中心 z=167.49）；r=120、β=9°、e=5 時比 CAD 低 1.60 mm；現行頂板（r=117.5、β=8.9°、e=5）比 CAD 低 2.43 mm（z=148.57）。
- 原頂板的成對頂座只隔 26 mm（β=8.3°）：home 就互撞。設計掃描（36–37）顯示 β 是主導變數；先選「整個任務空間無碰撞」中剛性最高的 r=110、β=29°，之後改用「最小無碰撞 β」（剛性最高）並加入曲柄延伸 e：先在 0.5° 解析度選 r=120、β=9°、e=5（57–62），再把門檻細到 0.1°、212 條射線複驗，定案 r=117.5、β=8.9°、e=5 mm：剛性 ×7.5 / ×6.8、工作空間最差方向 0.52（68–77，`docs/mechanics.md` §5）。
- 關節極限由幾何掃出：R1 單側 25.66°、R2 ±125.8°，其他四軸整圈自由。β=29° 時工作空間邊界大多由連桿 ↔ 自己的馬達座、以及 R1 極限決定；β≈9° 時 e=5 把連桿撞馬達座推出邊界，只剩 R1 極限。
- 曲柄眼孔軸 R1 和馬達軸 A 之間有 0.48° 的夾角（6 腿相同，CAD 原始幾何）。
| 124 | ![](124-machine-panel.jpg) | 右側 Tracking／Drives／Cranks 合併成一張 Machine 面板，三段以細線分隔、各留圖例；What's happening 保持獨立 |
| 125 | ![](125-docks-folded.jpg) | 兩邊都收合：左邊只剩「Stewart 2.0 +」標題列（像相機視窗但固定不動），Machine 只剩標題；（此版模型會隨收合重新置中，見 126–127 修正）；收合狀態存在瀏覽器，重新整理後保留 |
| 126 | ![](126-fold-open.jpg) | 修正前一版：收合不再移動 3D 視圖。置中只依視窗版面（各 dock 由樣式表固定的寬度、Pose 條固定高度：進度列閒置時保留空間），不看收合狀態或面板內容 |
| 127 | ![](127-fold-closed.jpg) | 同一視窗兩邊都收合：模型停在與 126 相同的畫面位置；底部 Pose 條高度 143 px 前後不變 |
| 128 | ![](128-bearings-lower-joint.jpg) | 608ZZ 軸承（`cad/608zz.step`，`twin/bearings.py`）裝進 leg 0 下萬向節，其餘零件淡化：Rc 一對同軸（沿曲柄眼孔軸）、R1 一對垂直於它，各自落在 crank_yoke 的 Ø22.2 座孔裡（座深 7.0–7.2 mm、軸承寬 7 mm）。外環＋護蓋/滾珠歸座孔所在剛體，內環歸關節另一側（Rc→crank、R1→rod） |
| 129 | ![](129-bearings-upper-joint.jpg) | 同一腿上萬向節：R3 一對疊在頂座兩片板裡（頂板下方），R2、Rr 各一對在 rod_yoke；淡化的其他腿可見同樣的 10 顆。每腿 10 顆 × 12 g = 120 g，運動部件總質量 746 → 1628 g（同時列印件改 50 % 填充） |
| 130 | ![](130-plant-vs-js.png) | 球平衡用的 plant（`plant/plant.py`：MuJoCo + 擬合的 SERVO42D + 齒輪箱反射慣量）與 JS 模擬（`web/sim`（已退役：removed in f116335d），另一套閉鏈動力學）吃同一串 F5：sway 的 x、z 重合；四個情境的最大差 ≤ 0.015 mm、0.0032°，遠小於模擬自身的追蹤誤差（sway ~0.5 mm）。兩邊的質量來自同一份 web/sim/materials.json（已移至 `twin/materials.json`，見 0720810e）（含 608 軸承、列印件 50 % 填充） |
| 131 | ![](131-ball-roll.png) | 頂板由伺服撐在 roll 5°，球從中心放開：模擬點落在 ½at² 上，a = g(sinθ − c_r cosθ)/(1+k)。乒乓球（薄殼 k≈0.66）0.512 vs 0.511 m/s²（+0.19 %）、高爾夫球（k=0.4）0.605 vs 0.604（+0.08 %） |
| 132 | ![](132-ball-bounce.png) | 球從 30 mm 落到 home 的頂板：反彈頂點 ≈ e²h（虛線）。乒乓球 e 0.878（設 0.87），高爾夫球 0.783（設 0.80：46 g 的球讓伺服撐住的頂板退讓，吸走一點能量）。接觸用固定 2000 rad/s 的線性彈簧阻尼（solref 直接式），不用 (timeconst, dampratio)：那種寫法剛度 ∝ 1/ζ²，彈性好的球在 1e-4 s 步長下會越彈越高 |
| 133 | ![](133-fold-midway.jpg) | 三個收合同時進行到 90 ms（`getAnimations()` 暫停後定格）：左側卡片往標題捲起、相機視窗高寬同時縮、Machine 往標題收，皆淡出。高度用 grid 列 1fr↔0fr（各瀏覽器），寬度用 `interpolate-size` 的 fit-content↔0（Chromium；0fr 欄在 shrink-to-fit 宿主裡 Chromium 會直接跳到最小，實測否決）。相機畫面全黑是隱藏窗格 rAF 停擺所致，展開後中心像素為天空灰 |
| 134 | ![](134-sensing.png) | 主機看到的球（`evals/sensing.py`，頂板 ±1.5° 搖、高爾夫球）：幀晚 20 ms 到（橘點落在真值右側），Kalman 濾波器倒回曝光時刻更新再重播到現在（藍虛線貼著真值）。「現在」的位置 0.115 mm rms，直接用最新一幀 0.74–0.94 mm：延遲補償約 7× |
| 135 | ![](135-method-plate-e5-q-vs-r.png) | plate-e5 改用逐條收緊的認證上界（design/method/certify.mjs（已退役：removed in ce37fe91），3d197f7；對照 103）：空心＝篩選，實心＝認證，灰實心三角＝點的上界 B* = max(B(β_k), B(β_k+1)) 在任何認證射線之前（β_k+1 多半只有 home 與 IK 停點可用，所以 1.15–1.41；r 112.5 的 β_k+1 篩選過，1.01），灰空心三角＝被剪掉時的 B*（r 105、112.5、122.5、132.5 各跑 9／36／18／9 條認證射線）。篩選 7 點、認證 3 點（舊版 11、6），選出的設計與數值與 103 相同（r117.5 β8.9 e5，Q 0.980）|
| 136 | ![](136-cert-legs-6d-bound.png) | legs-6d 的 42 個篩選點，B*／剪枝門檻 (1 − tie)·Q_max 對該點跑過的認證射線數（對數軸，0 畫在 0.7）。灰＝被剪掉（× 是離開處；x = 0.7 的 8 點一條認證射線都沒跑），深紫＝認證（線尾是認證 Q）。認證點的 B*／門檻一直停在 ~1.45：它們的 B(β_k) 直到最後幾條射線都還在平手帶內，所以 β_k+1 從沒跑，B* 要等 β_k 證明有效後才變成認證 Q。紅三角＝839f60e 的篩選上界，那一版認證 26 點，上界是門檻的 0.98–1.08 倍（低於 1 的 3 點是在最佳值確定之前認證的） |
| 137 | ![](137-cert-legs-6d-cost.png) | legs-6d 各階段牆鐘：839f60e（篩選上界）vs 3d197f7（certify.mjs 上界），各自冷快取、接在 plate-e5 之後依序跑。CPU 4933 → 2068 s，認證 26 → 5 點，認證射線 8632 → 1632 條（另沿用篩選射線 1437 條）。校準與代理兩層工作幾乎相同（射線數差 < 4 %），牆鐘卻差 1.6／2.1 倍：機器負載不同，所以認證的比較以射線數為準 |
| 138 | ![](138-balance-scenarios.png) | 平衡器（`evals/scenarios.py`，高爾夫球）對五種擾動：偏置放開、彈 400 mm/s、推、30 mm 落下皆在 0.7–0.9 s 內收斂（5 mm 內且貼板）、最後 0.05–0.11 mm rms，θ̈ ≤ 0.5·g/s 的上限讓球不再離板（跳 ≤ 0.01 mm；落下的跳是球自己反彈）。水平誤差那條停在 2.1 mm：主機用指令姿態反投影，頂板實際偏 1.8°，相機看不出來 |
| 139 | ![](139-balance-montecarlo.png) | 200 次隨機試驗（擾動 × 球 × 延遲 10–40 ms × 雜訊 0.2–1 px × 水平誤差 ±1.5°）：全部收斂、無一掉落，中位 0.74–0.99 s、最慢 1.81 s（乒乓球落下的彈跳）；收斂時間與延遲、雜訊幾乎無關（r 0.01、0.03） |
| 140 | ![](140-sim-sway-pose-feasible.png) | 情境改進動作空間後的 sway（1 Hz、x 9、z 5 mm、pitch 4°、yaw 6°；舊版 x 15、z 8、pitch 6°、yaw 10° 越過 R1），800 Hz、每腿延遲隨機：追蹤誤差 0.299 mm（舊 0.489） |
| 141 | ![](141-sim-sway-torque-feasible.png) | 同上的馬達轉矩（每 1 ms 包絡）：峰值 0.110 N·m = 驅動上限的 29 %、381 RPM；仍是 acc=0 的抖動主導（KV·KP·ω·J0/(2·rate) 在 381 RPM 預測 0.101） |
| 142 | ![](142-sim-fast-pose-feasible.png) | fast 改為 5 Hz、z 9 mm、roll 4.5°（舊 3 Hz、z 15、roll 8° 越過 R1），維持同級峰速：誤差 1.18 mm |
| 143 | ![](143-sim-fast-torque-feasible.png) | 同上的轉矩：0.294 N·m、1315 RPM，碰到電壓上限（驅動負載 1.0）——仍是「在驅動極限」的情境。紅虛線是低速上限 0.38 N·m；碰到的是隨轉速下降的 P_ACC/ω（1315 RPM 時 0.105 N·m），圖上沒畫 |
| 144 | ![](144-plant-vs-js-feasible.png) | 新情境下 plant（MuJoCo，已加 R1 range 與 ctrlrange；主機原樣串流 JS 的設定點）對 JS 模擬：四個情境最大差 ≤ 0.019 mm、0.0047°（fast 的 z、roll；其他 ≤ 0.0103 mm、0.0012°），沒有任何關節碰到 range |
| 145 | ![](145-replay-golf-drop.jpg) | 回放頁（`/replay.html?run=golf-drop`，`evals/record.py` 錄的平衡情境）播放中：t 0.35 s 高爾夫球落下後彈起（錄到的跳 7.8 mm），頂板以主機的設定點傾斜 4.3°；右側面板的距離曲線（天藍＝球、琥珀＝主機的估計值）在 0.7 s 進 5 mm 帶，與 `evals.scenarios` 的 0.71 s 一致 |
| 146 | ![](146-replay-camera-sees-ball.jpg) | 同一個 run 的相機視窗：球（`userData.inShot`）出現在相機畫面中央、隔著頂板，與 `plant/sensor.py` 的成像條件一致；ghost、地台不入鏡 |
| 147 | ![](147-control-balance-host.jpg) | 控制頁 Balance 模式，經 `/ws` 由 Python 主機控制（頁面只送命令、畫回報）：按 Drop 後 1 s 內 balanced（球距目標 0.1 mm），Flick 後球被彈到 54 mm、主機拉回；右側 Drives 的負載來自 frame 的 `sim.load`（實機沒有這個讀數），Cranks 是編碼器讀數與主機估的速率 |
| 148 | ![](148-control-ball-card-stream.jpg) | Ball 卡獨立於控制模式、每個模式都在（可收合）：Stream 模式 Place 一顆高爾夫球，滑桿手動傾斜（pitch 4°、roll −5°），球照物理滾下頂板，Ball 卡與狀態面板都報「the ball fell off the plate」；Slow-mo、模式在第二個頁面同步顯示，不再被舊 frame 蓋回 |
| 150 | ![](150-control-balance-caught.jpg) | control 頁 Balance 模式接住瞄準投球（投球機：高爾夫球、落點 (30, 20) mm、高 25 mm、不帶側向速度）：狀態顯示 caught，落下後 0.61 s 收斂、停在離目標 0.18 mm 處；Ball 面板的距離曲線（天藍＝真值、琥珀＝主機估計值）在彈跳後一同收斂，傾角 0.2°（上限 12°），相機列為 seen (641, 480) px、24 ms 前；手動卡片（姿態、移動）都隱藏 |
| 151 | ![](151-control-balance-random-drop.jpg) | Random 從驗證過的範圍（`evals/montecarlo.py` DROP）均勻抽一次投球：x −11.6、y 11.4、高 23.7 mm、側向 126 mm/s 朝 284°，0.45 s 接住；投球機的滑桿顯示抽到的值（以 0.1 截斷，仍在範圍內） |
| 152 | ![](152-control-mode-groups-phone.jpg) | 手機寬度（375 px）：模式列分成兩組膠囊（AUTO：Balance；MANUAL：Script、Move、Stream），兩組都在第一列，切換按鈕在第二列，左側欄仍在兩列之下；Balance 模式下只剩投球機卡片 |
| 153 | ![](153-control-pitcher-merged-random.jpg) | 投球機併入主線後（取代 Ball 卡，主機端瞄準投球 `host/world/world.py aimed` 與 frame `host.cam`）：Balance 模式 Random 抽到 x −34.3、y −47.2、高 26.8 mm、側向 198 mm/s，0.9 mm 內 settling；Ball 面板真值／估計曲線、傾角 3.5° 對上限 12°、相機 seen (638, 479) px 23 ms 前；頂板上方的半透明球是下一投的瞄準草圖（釋放點）。rt 0.49 是因背景同時跑 npm test |
| 154 | ![](154-control-cold-start-off.jpg) | 冷啟動（虛擬 G474 開機、驅動器未致能）：Power 卡 off、六顆驅動器燈滅，平台靠重力癱在 R1 機械止擋上（z −20.31 mm），模式膠囊全部停用、不畫 ghost；開機時 G474 用 0x35 讀數 + 落地窗圈數定出每軸原點 |
| 155 | ![](155-control-enabled-move-home.jpg) | Enable 後原地保持（resynced：主機目標＝量到的姿態），Move → Go 回 home：259 ms 到位、誤差 0.01 mm，狀態 at target；安全層在 Go 時以網格驗證整段直線（從止擋上的姿態出發，起點本身的邊界不再誤報 at the limit） |
| 156 | ![](156-control-stopped-f7.jpg) | Stop（F7 煞停）：六軸 stopped、在原地保持，模式回 idle、膠囊停用；Enable 可從這裡恢復、Release 放手 |
| 157 | ![](157-control-released-falls-back.jpg) | Release：驅動器停用，物理模擬讓平台自然倒回止擋（z −20.31 mm），主機編碼器讀數跟著下來（command＝actual），狀態回 off |
| 158 | ![](158-home-cone-binding-clamps.jpg) | home（z0 30）傾斜錐的邊上（roll −18°，φ 180°）：L0（紅）與 L1（藍）的 `rod_yoke/clamp_a` 在對稱面 x = 0 處相距 ~2.1 mm（頂點取樣），誤差 E = 1.5 時要 1.6 mm 才算可行 → 15–55 mm 的 z0 上錐都停在 ~18° 的原因：跨腿夾板間隙是傾斜的瓶頸 |
| 159 | ![](159-control-pick-clear-plate.jpg) | 透明件（壓克力頂板 `platform/moving_plate`、`frame/cover`，finish clear 不透明度 0.3）原本點不到：pick 把不透明度 < 0.5 的都當成被淡化而穿透。改成只穿透「被 Show 卡淡化」的零件（不透明度低於它自己 finish 的值），透明件在自身不透明度時照常可選 |
| 160 | ![](160-control-before-kinds.jpg) | 改版前的操作頁（深色、Stream）：狀態 What's happening 是右欄的深色面板，跟 Machine 一樣；Stewart 2.0、Show、Camera 預設視角（iso/front/side/top）都是淺色卡片，和 Target pose、Collision 這些控制卡看不出差別。數字跳動時欄位跟著變寬變高：版面探針量到 15 s 內，Pose 表的欄頭變了 362 次、Ball 表 89 次；狀態換行 12 次，把 Ball 與 Machine 推上推下 |
| 161 | ![](161-control-kinds-viewcube-light.jpg) | 改版後（淺色）：元件依用途分三類，靠表面、左側欄線、標題前的標記分辨：控制（淺卡、琥珀、▸）、觀測（深色儀表、天藍、○）、系統（毛玻璃、中性、■）。左上的 System 面板合併了名稱、狀態、Show 與操作提示，其下的控制卡各自收合；相機視窗是唯一可移動的元件，標題有握把、陰影較高；右下的視角方塊取代 Camera 卡 |
| 162 | ![](162-control-balance-dark-stable.jpg) | 深色、Balance 接住一顆球：右欄 Ball 在 Machine 上方，右欄底部讓出視角方塊。讀數固定寬度（`readout.js`、`table-layout: fixed`、固定行數），版面探針在 Balance（Random 投球）15 s、Stream（滑桿掃動）12 s 都量到 0 次尺寸／位置變化 |
| 163 | ![](163-control-phone.jpg) | 手機（375 px）：System 面板（收合到名稱與狀態）與 Power 在上，其他控制卡收合、整欄一起捲動；控制頁不放儀表；相機視窗收在左下；視角方塊縮成 52 px（面的位移跟著 CSS 的 --cube 走） |
| 164 | ![](164-replay-phone-readout.jpg) | 回放頁（手機）：右欄只留第一個面板（What happened 讀數），底部讓出視角方塊；Camera 卡改成同一個視角方塊 |
| 165 | ![](165-merged-main-enable-move-home.jpg) | 合併頁面重構後的 main（2721624）：冷開機躺在擋塊 z −20.31 → Enable（on、原地保持）→ Move 的 Home（0, 0, 30）→ Go：545 ms 到達，actual z 29.99、lag 0.008 mm；console 無錯誤 |
| 166 | ![](166-sim-sway-pose-home.png) | 情境恢復原本的振幅、繞 home（0, 0, 30）：sway（1 Hz、x 15、z 8 mm、pitch 6°、yaw 10°），800 Hz、每腿延遲隨機，姿態畫相對 home 的偏移：追蹤誤差 0.491 mm（縮過的情境繞零位 0.299，140；同振幅繞零位 0.489） |
| 167 | ![](167-sim-sway-torque-home.png) | 同上的馬達轉矩（每 1 ms 包絡）：峰值 0.140 N·m、驅動負載 48 %、497 RPM（同振幅繞零位 617 RPM、73 %）；抖動式 KV·KP·ω·J0/(2·rate) 在 497 RPM 預測 0.132 |
| 168 | ![](168-sim-fast-pose-home.png) | fast 恢復為 3 Hz、z 15 mm、roll 8°，繞 home：誤差 1.18 mm |
| 169 | ![](169-sim-fast-torque-home.png) | 同上的轉矩：0.272 N·m、1130 RPM，碰到電壓上限（驅動負載 1.0）——仍是「在驅動極限」的情境 |
| 170 | ![](170-sim-push-x-home.png) | 10 N 側推 0.5 s，三種頂板都在 home（建好分身的 home）上：峰值 68 / 69 / 110 µm、靜態 49 / 49 / 76 µm（建好 / r120 β9 / r115 β16 e20）；零位時 89 / 91 / 152 µm（72） |
| 171 | ![](171-sim-push-roll-home.png) | 0.5 N·m 翻滾推：峰值 0.0073° / 0.0068° / 0.0110°、靜態 0.0056° / 0.0053° / 0.0085°；零位時 0.011° / 0.011° / 0.018°（73） |
| 172 | ![](172-plant-vs-js-home.png) | plant 對 JS 模擬繞 home：兩邊都從零位靜止起跑、同一條 min-jerk 0.5 s 走到 home、停 0.5 s，再跑原振幅的情境（畫的是情境那段、相對 home）。四個情境最大差 ≤ 0.0153 mm、0.0040°（fast 的 z、roll；其他 ≤ 0.0108 mm、0.0023°），沒有任何關節碰到 range |
| 173 | ![](173-viewer-mount-fork-yoke.jpg) | viewer 上色隔離一條腿的上萬向節：頂座 mount（上黃、下藍，中間紅色層），其下的小件是 fork（繞 R3），再下是夾住 rod（青）的 rod_yoke 兩半（綠、紫，繞 Rr）。數值對照：代理 px_fork0 在 z 144–184 mm（12 × 23 × 40），px_rod_yoke0 在 z 102–162（57 × 36 × 60）。mount 下板、fork、rod_yoke 都會在斷電時碰到別腿，各給一個代理（下板凸包；fork、rod_yoke 隨動，見 177） |
| 174 | ![](174-viewer-frame-parts.jpg) | 淡化腿部、上色 frame：頂板（青）是有中央開口與三個缺口的環、三片 L 形牆、蓋板。凸包會填掉腿穿過的開口，所以頂板與牆要拆成凸塊（175） |
| 175 | ![](175-top-plate-prisms.png) | frame 頂板的上表面三角化後以 Hertel–Mehlhorn 合併成 41 個凸多邊形（凹弧處允許凸出 ≤ 0.3 mm，實際最多 0.18 mm），各沿厚度擠出成稜柱；零件每個頂點都在某塊稜柱內（`twin/slab.py`） |
| 176 | ![](176-contact-proxies-home.jpg) | home（z 30）的全部接觸代理（橘，group 3）疊在視覺網格上、單獨、仰視：馬達座與 crank_yoke、端板凸包，rod 膠囊，rod_yoke 與 fork（零件 ∪ 轉半圈；fork 是頂座下的十字），frame 的頂板稜柱、牆與蓋板。代理只比網格大 PAD 0.1 mm 加凸包的填補 |
| 177 | ![](177-rider-yaw50.jpg) | yaw 50°、z 20 近拍腿的上萬向節（疊合／只代理／只網格）：rod_yoke 與 fork 的代理已轉到 R2 = rod 軸 × R3 軸的方向，正好罩住各自的零件（頂座下的十字是 fork、夾住 rod 的塊是 rod_yoke），不再是迴轉體（rod_yoke 的迴轉體在 yaw ±57.9° 重疊鄰腿 2.9 mm）。`tests/test_contacts.py`：20 姿態 R2 ⊥ Rr、⊥ R3 < 1e-9 |
| 178 | ![](178-release-zero-r1-vertex.jpg) | 零位六軸斷電（兩個視角、t 0 / 0.04 / 0.11 / 0.31 s）：對稱下沉，0.31 s 靜止在 z −20.32，曲柄 ±19.6°，全部 R1 頂到極限、不碰任何代理（R1 頂點由 web/shared/kin 內插 −20.31） |
| 179 | ![](179-release-yaw38.jpg) | yaw 38.75° 斷電：頂板邊沉邊扭（t 0.24 s z −47.8、yaw 51.9），0.73 s 靜止在 z −46.51、yaw 49.4°，曲柄 −69°/−59.9° 交替；黃色是接觸中的代理：奇數腿 end_plate_a 抵自己的馬達座、相鄰兩腿 rod_yoke 互抵（代理間隙 0.19、0.08 mm，無穿透） |
| 180 | ![](180-release-home-legs012.jpg) | home 只放開 0、1、2 腿（3、4、5 保持）：頂板向放開側塌、扭 −19.7°，1.32 s 停在 (48.64, 16.96, −13.66 mm, −12.03°, −19.04°, −19.66°)；接觸 rod_yoke0×rod_yoke1、頂板的一塊 × rod_yoke2 |
| 181 | ![](181-release-x-corner.jpg) | 動作空間 +x 角落（98.7, −5, 0）斷電：塌到 z −51 後仍在擺（被動關節阻尼是佔位 1e-4），3 s 時 rod_yoke2 靠在 mount_lower2 上（0.14 mm）。這類 6 種到 3 s 未靜止，放開測試只要求不穿透、迴路不開 |
| 182 | ![](182-catching-oracle.png) | 落下梯子 0.01–20 m（含阻力），不動板 vs oracle 接球（數字 = touch 數）：不動板彈 6 mm–5.7 m；oracle 全 32 階落定，hop 0.97–2.94 mm，touch 0–6（docs/catching.md（已退役：removed in 802723a6） §2.2） |
| 183 | ![](183-catching-force.png) | 首觸峰值力 vs 落高：Hertz 估計（線）與 plant（點，接觸剛性佔位）；高爾夫的 Hertz 線（板以 0.8 m/s 下行）在 ~1.6 m 穿過 6 mm PMMA 的 877 N；oracle 實際首觸較慢，1.5 m 已 897 N，乒乓到終端速度只有 62 N |
| 184 | ![](184-catching-trace-golf-1m.png) | 高爾夫 1 m 落下：4 次 touch（反彈 310 → 225 → 150 mm），第 2、3 次在 z 85–92（V(z) 小）只以 34、99 mm/s 下行、幾乎是不動板反彈；第 5 段飛行 dock（黑虛線）後 ease 到靜止；板高 4.6–92.4 mm |
| 185 | ![](185-catching-capability.png) | 能力地圖（H 0.3 m，D × α，三種相機）：板下相機乒乓 21/44、高爾夫 14/46；擋住的多是相機（C），其次切向（T），高爾夫還有壓克力（V）；外部立體 29/44、21/46 |
| 186 | ![](186-control-desk-balance.jpg) | 控制頁改成視窗桌面（1280×800，Balance）：頂部一條系統列；左欄 Power、Pitcher（瞄準板），右欄 Drives、Tracking、Ball（因欄高自動降到 s）、Camera，下排 Now、Pose · Cranks（h 半寬）；一次 Drop 走過 falling → bouncing → settling → caught，Now 綠色 CAUGHT，每張圖同一時間窗 |
| 187 | ![](187-control-desk-move-cranks.jpg) | Move 模式：Target 視窗含速度與 Go（arrived、規劃 T），Collision 出現；Cranks 檢視六腿各一色、以各自方向畫，±極限色帶 −141° / 84.5° 來自 motion_space.json |
| 188 | ![](188-control-desk-phone.jpg) | 手機 375×812：頂部列四行（無名稱與 Reset layout，? 說明仍在），模型留在上半，視窗在下半單欄捲動（不能拖），覆蓋視角方塊 |
| 189 | ![](189-control-desk-dark-script.jpg) | 深色主題、Script 模式（Script 視窗取代 Target／Collision）；卡片、面板、系統列三種表面在深色下仍分得開 |
| 190 | ![](190-perf-batching-pick-same.jpg) | 合批前（左，main 31d1162）與合批後（右）的 control 頁，同一個點選路徑：點到 `legs/leg_4/rod/end_plate_b` → Isolate（其餘零件 ghost 0.12）。被選零件發光、其餘半透明、卡片內容逐項相同；整頁逐像素比對只有頂部列的即時數字與 ghost 和實體重合處的 z-fighting 不同（兩邊都有，來自即時模擬的微小差異）。draw call 每幀 1332 → 220 |
| 191 | ![](191-perf-batching-colorize-same.jpg) | agent 頁 `twin.colorize('legs/leg_0', 0.15)`：合批前（左）與後（右）逐像素最大差 5/255（0.002 % 像素 > 2）。上色或透明的零件所在的那一批改畫原零件，其餘批照舊合併；`twin.reset()` 後全部合回（restore 案例：0.0015 % 像素 > 8，散落在共面零件的邊上） |
| 200 | ![](200-move-collapsed-yaw49-enabled.jpg) | 使用者回報的狀態重現（felix，430bb70）：yaw 38.75° 放手後塌到 z −46.5、yaw 49.4（圖中自 home 量 z −76.5），Enable 後 on、停在那裡；Move／Home／Go 從這裡起算 |
| 201 | ![](201-move-way-out-home-arrived.jpg) | 同一狀態 Go home：「planning…」約 8 s（way out 在 session 執行緒上認證，期間無 frame），之後 T 782 ms 到 home（arrived）；藍色是 Collision 熱圖的近距離面 |
| 202 | ![](202-move-way-out-home-oscar.jpg) | oscar（sim 0.07×）同一流程也到 home，只是認證凍結更久；使用者看到的「Move 壞了」＝這段凍結（frames、Stop 都卡在它後面） |
| 203 | ![](203-home-mismatch-stream-at-pose0.jpg) | 修正前：Balance → Stream，Target 滑桿（相對零位）讀 z 0.0、Pose 圖（相對 home）讀 z −30.0、Now 說 AT TARGET：頁面的初始目標仍是零位（main.js 的 `HOME`），一進 Stream 就送出，平台從 home 降 30 mm |
| 204 | ![](204-one-home-stream-after-balance.jpg) | 修正後（7746be3，felix 伺服）：Balance → Move（拖到 z −15 未 Go）→ Balance → Stream：進 Stream 只送模式、不送目標，滑桿採用主機的 target 讀 0（= home），平台停在 z 30 不動 |
| 205 | ![](205-one-home-move-drag-from-home.jpg) | 修正後：Move 中拖 z 到 −15（相對 home）：不送命令、滑桿不被拉回，ghost 低 15 mm、Pose 圖的目標虛線同步，Now 顯示 WAITING FOR GO |
| 206 | ![](206-host-heat-map.jpg) | Collision 卡的熱圖改由主機算（`POST /api/heat`，`space/heat.py` numba）：z −50、yaw 45 的 9 碰撞、3 近距；63633 個熱面、18 個零件，主機 954 ms（冷，含建表面；熱 0.66 s，舊的逐點 coal 35.7 s），紅橘落在連桿 × 馬達座 |
| 207 | ![](207-host-joint-inspect.jpg) | agent 頁 `await twin.inspectJoint(0, 'R1', -90)`：主機單獨轉一個關節，clamp_a × end_plate_a 相碰（紅），其餘淡化；−120° 已穿過、面不再相交，回報無碰撞（純網格判定，與 JS 版同義） |
| 208 | ![](208-host-simulate-heave.jpg) | agent 頁 `?sim=heave`：模擬改由主機跑（`POST /api/simulate`，`host/session/simulate.py`：主機把腳本串給驅動器、MuJoCo plant），頁面只播放；結尾 z 49.98（home + 20），對主機設定點誤差 0.021 mm；冷啟（含建 session）45 s（負載 ~13），同一腳本再跑直接回快取 |
| 209 | ![](209-balance-way-in-planning.jpg) | 733f694（felix）：yaw 38.75° 放手塌到 z −46.5、yaw 49.4，Enable 後按 Balance：Now 顯示「planning way out… 0 %」，way out 在背景認證，frame 照常更新（rt 0.30）；routing 階段一段 segment 是一次 engine 呼叫，所以百分比停在 0（之後改成每段分 4 片回報） |
| 210 | ![](210-balance-from-collapse-home.jpg) | 同一流程認證完成：Balance 進入，平台回到 home（z 29.98），沒有球所以顯示 no ball。之前所有 mode 從塌落姿態都會被拒（「rests outside the motion space」） |
| 211 | ![](211-move-way-out-planning-percent.jpg) | b3d0dc2，felix 上新 checkout（numba 快取是冷的）：同一個 yaw 49.4 塌落，Move → Home → Go。Move 卡片與 Now 顯示「planning way out… 3 % (the straight line)」，ghost 是目標。Go 0.2 s 後就進入佇列（修正前在 session 執行緒上要 9.4 s：numba 在第一次 `outside()` 裡編譯） |
| 212 | ![](212-move-way-out-at-home.jpg) | 認證完成後抵達 home（at target，z 29.98），T 1383 ms。這次 felix 負載平均 28–40（同時跑四套測試），認證共 ~60 s，walk 進行中 frame 最長間隔 4.75 s（coal 查詢持有 GIL） |
| 240 | ![](240-mobile-baseline.jpg) | 手機基準（390×844，改版前）：桌面版面直接縮進手機寬度 → 起點，三個方向（A／B／C）由此出發 |
| 241 | ![](241-mobile-a-sheet-half.jpg) | 方向 A（Sheet）原型：3D 全螢幕、底部 sheet 半高、Control｜Monitor 分段 → 使用者選定 |
| 242 | ![](242-mobile-a-sheet-menu.jpg) | 方向 A 原型：頂欄一行，⋯ 展開 SIM／VIEW／WINDOW |
| 243 | ![](243-mobile-b-tabs-status.jpg) | 方向 B（分頁）原型：狀態頁 |
| 244 | ![](244-mobile-b-tabs-charts.jpg) | 方向 B 原型：圖表頁 |
| 245 | ![](245-mobile-c-hud-target.jpg) | 方向 C（HUD）原型：目標控制疊在 3D 上；使用者選了 A |
| 246 | ![](246-pause-badge-desktop.jpg) | Pause（SIM 第一顆）：host 停在 t 5.55 s，頂欄 Resume 亮起、視圖上方徽章一鍵 Resume。暫停中有頁面連著：host 30 s 內 0.00 s CPU、頁面 3 s 內 0 次 requestAnimationFrame；Resume 從同一狀態接著跑 |
| 250 | ![](250-phone-sheet-half.jpg) | A 實作（390×844）：sheet 半高（422 px），視圖以 setViewOffset 置中在頂欄與 sheet 之間（camera.js frameIn），機器完整入框 |
| 251 | ![](251-phone-sheet-peek.jpg) | peek（168 px）：只露標題列與 Control｜Monitor，機器放大到可用寬度；點 grabber 依序 peek→half→most→peek |
| 252 | ![](252-phone-sheet-most.jpg) | most（86 %）：視窗全展開（Power、Pitcher 全寬、按鈕 ≥ 40 px），視圖退成頂端一條 |
| 253 | ![](253-phone-sheet-monitor.jpg) | Monitor 半：Now、時間圖。修正：sheet 頭的 pointer capture 吃掉分段按鈕的 click → 分段列上不開始拖曳 |
| 254 | ![](254-phone-more-menu.jpg) | ⋯ 展開：SIM（Pause + timescale 滑桿，24 px 拇指）、VIEW、WINDOW、說明；疊在視圖上不重新取景。修正：SIM 列溢出 1.4 px（box-sizing） |
| 255 | ![](255-phone-paused.jpg) | 手機上 Pause：頂欄 ▶ 亮起、徽章一鍵 Resume；暫停時 view cube 下移避開徽章（先前重疊） |
| 256 | ![](256-phone-landscape-paused.jpg) | 橫向（844×390）：視圖在左、視窗欄在右（min(360px, 46vw)）、view cube 移到左下。修正：取景加上頂欄高度（原本頂板跑到頂欄下） |
| 257 | ![](257-phone-landscape.jpg) | 橫向執行中：Resume 後徽章消失，頂欄回 ⏸ |
| 258 | ![](258-desktop-unchanged.jpg) | 桌面 1440×900：版面與改版前相同（無 ⋯、無 sheet；body.phone 只在 (max-width: 640px), (max-height: 520px) 生效） |
| 259 | ![](259-machine-sim-sway-torque.png) | `npm run sim -- sway:rate=800,skew=1`（已退役：script removed in 92f2ebd1） 改走 mech/sim.py（已退役：removed in 92f2ebd1）（主機腳本跑在模擬機器上：MuJoCo plant、時脈化驅動器、G474、USB；felix 1653823），每 1 ms 的轉矩包絡（逐 plant 步讀）：抖動到 ±0.3 N·m、峰值碰到 0.38 上限，JS 剛體模型同情境 0.140。拆解（mechanics.md §4 第 2 點）：驅動器 0.995 ms tick 對 1.25 ms F5 的拍頻 + USB 抖動；把兩者拿掉，plant 與 JS 的誤差同到 1 %、峰值轉矩 2 %（sway）／9 %（fast） |
| 260 | ![](260-machine-sim-fast-torque.png) | 同上，fast（z 15 mm、roll 8°、3 Hz）：抖動整段頂到 ±0.38 N·m（驅動負載 1.0），姿態誤差最大 2.02 mm（JS 1.18） |
| 261 | ![](261-felix-move-from-collapse-merged.jpg) | 816f47a（move-fix + 手機版面 + step-kernel 合併後部署 felix）：冷開機塌在 z −50.3，Enable → Move → Home → Go：arrived，T 545 ms，碰撞檢查 clearance > margin everywhere；頂欄 1.0×（max 2.4×，felix 同時跑測試套件） |
| 262 | ![](262-walls-bands-at-home.jpg) | Stream 在 home，主機回 ranges（oscar 首次約 14 s：含子行程啟動與 JIT；之後約 5 s）：每根滑桿畫出牆內區（綠）、離牆 2 mm／1° 的軟限區（琥珀）、牆外斜線；z、yaw 的牆在軌道外，整條綠、無軟限區（`why` 為 null 即畫到軌道端，不畫琥珀） |
| 263 | ![](263-walls-roll-clamped-at-wall.jpg) | 把 roll 拉到 −30°：本地夾在牆 −17.89°（`band.clamp` 向內取到 0.01），平台停在牆上；放開後重新要 ranges：roll 的下界就是目前值、y 只剩 ≥ 0（roll 的牆與 y 耦合）。數字框寬度只顯示 `-17.` 是既有樣式 |
| 264 | ![](264-hostik-cold-collapse-from-qpos.jpg) | host-ik（頁面不跑 IK）：控制頁冷開機，機台斷電塌在 z −50.3：實體機台直接由 frame 的 `sim.joints`（MuJoCo qpos，6×6 rad）組 FK 畫出，不再對 pose 解 IK；腿、萬向節、齒輪箱輪都在模擬的實際關節角 |
| 265 | ![](265-hostik-agent-inspect-via-place.jpg) | agent 頁 `await twin.inspect([0,0,−50,0,0,45])`：先 `twin.setPose` 問主機 `/api/place`（從上一個姿態 (−30,20,−10,−5,6,−40) 走過去出 reach → 自動改從零位解），畫出後主機 report：9 個碰撞、min clearance 0.00（與 `tests/test_host_inspect.py` 的 CLASH 計數相同）；setPose 兩次往返 4.3 ms（本機） |
| 266 | ![](266-hostik-agent-sim-joints.jpg) | agent 頁 `twin.simulate('heave')` 的 t 0.99 s 幀：每幀帶 `joints`（host/session/simulate.py），頁面依關節畫；頂座正好接在頂板上（z 49.98，對 setpoint −0.016 mm） |
| 267 | ![](267-hostik-replay-joints.jpg) | 回放頁 golf-flick t 1.227 s（tilt 6.7°）：機台由錄製的 `joints`、ghost 由 `setpoint_joints`（主機沿整段 run 追蹤分支解、時間上 unwrap）內插畫出；新錄製檔 143 → 566 kB |
| 268 | ![](268-hostik-ghost-preview-yaw25.jpg) | 控制頁 Move，yaw 滑桿以 16 ms 一步拖到 25°：ghost（Target 預覽）仍用頁面自己的 closed-form IK 即時跟手——同一拖曳問 felix 主機（WiFi）p50 26–43 ms、p90 71–139 ms、尖峰 1.3–3.9 s（web/control/ghostlat.js（已退役）），超過 50 ms 門檻，所以這是瀏覽器裡唯一保留的 IK（tests/test_ik_parity.py（已退役：removed in f4a4b872） 釘到 space/ik.py，1e-9 rad） |
| 269 | ![](269-hostik-move-arrived-joints.jpg) | Go 之後 arrived（T 420 ms）：實體機台（MuJoCo 關節）與 ghost（頁面 IK）在 yaw 25° 重合，兩條路徑畫出同一台機器 |
| 270 | ![](270-target-span-z-reach.jpg) | Stream、home 起把 z 欄輸入 61.98（滑桿右端 = motion_space.json extents 的 z max 91.99 − home 30）：Target 夾在牆內 58.61（絕對 z 88.61，含 2 mm 軟帶），機台到位、碰撞檢查無碰撞——滑桿端點是機器的最遠可達，不再是寫死的 ±40 |
| 271 | ![](271-startup-before-loading.jpg) | 改前：felix 控制頁啟動時只有漸層背景與底部一行 `loading…`，看不出在等什麼（實測：頁面程式 0.3–2.2 s、model.glb gzip 15.8 MB／解壓 37.1 MB 1.6–4.7 s、主機冷建 session 3.0–4.6 s，部署後每次都有） |
| 272 | ![](272-startup-cold-bytes-host-build.jpg) | 改後、冷載入（felix-serve 新埠＝無快取）：總條依實測時長加權；下載與主機建 session 同時進行（/ws 一開就連）——`model + rig 11.9 / 37.4 MB · 3/4 files`（解壓位元組對 X-Decoded-Length）與 `live session · building: falling onto the stops (3/6)`（主機 host/warming.py（已退役：removed in c4a3d68b） 逐步回報）並列 |
| 273 | ![](273-startup-host-motion-space-loaded-felix.jpg) | felix 負載 23–37（其他 session 的整套測試＋mediaanalysisd 164 %）時：主機冷建卡在 `motion space (6/6)` 共 31–34 s，條直接說出是哪一步在慢，而不是停在 loading…；無進度 15 s 轉琥珀色、失敗轉紅並停在該階段 |
| 274 | ![](274-one-mono-face-charts.jpg) | 啟動完成的控制頁；全站只剩 JetBrains Mono 一種字體（圖表軸 `0.05 mm`、`100 %` 也是），Computer Modern 的 CSS 與字型請求為 0（document.fonts 只有 JetBrains Mono 400/600） |
| 275 | ![](275-startup-local-cold-waiting-model-glb.jpg) | 本機預覽（oscar，新埠＝冷快取、冷 gzip、冷 session）：主機第一次請求 model.glb 要先 gzip（1–3 s 沒有第一個位元組），下載階段明說 `3/4 files · waiting for model.glb`，不是停在一個沒有總數的位元組；同時主機建 session 在 `falling onto the stops` |
| 276 | ![](276-startup-stalled-amber-motion-space.jpg) | oscar 被其他 session 佔滿時主機冷建 77.9 s（`motion space (6/6)` 一步就 60 s 以上）：15 s 沒進度轉琥珀色 `live session: no progress for 17 s · building: motion space (6/6)`，總條停在已完成的比例、不往前猜；完成後照常進頁（console `startup (ms)`：code 1240、download 10683、parse 92、scene 317、host 77880、ui 375、frame 849） |
| 277 | ![](277-startup-local-warm-reload.jpg) | 同一台主機重新整理（暖）：session 已建好，`live session · build f9503cb` 0.19 s 就完成，model 從瀏覽器快取串流（33.5 / 37.4 MB，0.39 s）；整段 code 508、download 462、parse 160、scene 251、host 195、ui 581、frame 98 ms，條單調前進後收起 |
| 278 | ![](278-disturb-push-arrow.jpg) | 控制頁 Disturb 窗（Balance）：Hand push 20 N 沿 +x 作用在板中心，紅箭頭頭在板面、長度依主機回報的力；平台照樣 BALANCED，回應 peak 0.71 mm、驅動 65 % |
| 279 | ![](279-disturb-slingshot-preview.jpg) | 彈弓：Aim 開著時在板上按下、往後拉，預覽箭頭從放開處指向按下點，提示「0.19 N·s」＝拉距對滑桿上限的線性比例；拉的時候視角不旋轉 |
| 280 | ![](280-disturb-slingshot-tap.jpg) | 放開即送出 Hammer tap 0.19 N·s（at 68, 6 mm，方向取拉的反向）：回應 ✓、peak 0.45 mm、球沒動；敲擊的圓環只閃 450 ms，截圖時延下拍不到 |
| 281 | ![](281-disturb-bug-weight-at-center.jpg) | Bug：0.4 kg 配重點在 (−22, −52) mm，畫面上卻畫在板中心、把球包在裡面——frame 的 `weight.xy` 是公尺、頁面當 mm 讀；改成主機一律送 mm |
| 282 | ![](282-disturb-weight-fixed.jpg) | 修好：0.5 kg 鋼塊（r 21.6 mm、h = 2r）立在 (80, 0) mm。機台斷電後重新 Enable 在 z −50 撐住，回應判「left the space」——inSpace 改成含網格間隙的動作空間後正確（原本只查運動學，實體 plant 幾乎永遠過） |
| 283 | ![](283-disturb-twist-arc.jpg) | Twist：繞 yaw 的 1.5 N·m、1 Hz 正弦力偶，畫成紫色弧與箭頭，方向跟著力矩當下的正負號翻轉；平衡不受影響（peak 0.58 mm） |
| 284 | ![](284-disturb-table-shake.jpg) | Table shake 6 m/s²、3 Hz（以重力 g − a(t) 施加）：板下藍箭頭是底座加速度；平衡器追球、球擺 ±14 mm，驅動飽和 100 %，最後仍判 ✓ |
| 285 | ![](285-disturb-card-charts.jpg) | 卡片最大尺寸：Wind 0.5 N rms 時，力（紅）與平台偏差（藍）的時間圖並列，下方是回應清單；這台 session 冷開機、斷電躺在 z −50，所以判 left the space |
| 286 | ![](286-disturb-phone-sheet.jpg) | 手機（390×844）：Disturb 窗原本不在 bottom sheet 的 Control／Monitor 任一組（`phone.js` GROUPS 漏列），補進 Control；view 裡看得到 wind 箭頭 |
| 287 | ![](287-disturb-unpowered-push.jpg) | felix 上冷開機、還沒上電的 session 推 20 N：機台沒出力，整個被推倒（x 120 mm、pitch 10°）——外力不看電源，世界照樣作用 |
| 288 | ![](288-disturb-balance-center-seen-tap.jpg) | 修好相機遮擋後（配重空幾何改 group 3）：冷開機 → Enable → Balance → Place，球在板中心被相機看到（Camera 窗中心有球）、BALANCED；Tap 0.05 N·s 回應 ✓（peak 0.48 mm、驅動 42 %）。修之前空幾何在板中心擋住球，felix 上 5 個平衡／相機測試失敗 |
| 289 | ![](289-pitcher-drop-1m-preview.jpg) | 新投球器卡（機器關著）：預設「drop 1 m」，主機解出的預覽：放手 0 m/s、飛 0.45 s、撞擊 4.4 m/s、落在板上；標籤「beyond Balance's verified drops」（DROP 只是標籤，不再拒絕）；場景裡琥珀色環是主機算的落點 |
| 290 | ![](290-pitcher-lob-preview.jpg) | 「lob」：手在 +x 3 m、1 m 高、頂點 3 m；主機帶阻力解出放手 6.7 m/s、飛 1.42 s、撞擊 7.8 m/s、落在板上；墊子上的虛線是手的方向（拖邊緣上的手改方位），場景裡的虛線是主機的預測弧 |
| 291 | ![](291-pitcher-lob-in-flight.jpg) | Balance 中丟出 lob：球在 x 2491 mm、2.4 m 高的空中（Ball 面板），主機的估測卻以為球在板上 140 mm 處，平衡器傾到上限 11.9° 去追它——Balance 沒為空中的球設計（接球模式是另一個 session 的 Part B），世界照實發生 |
| 292 | ![](292-pitcher-lob-bounced-off.jpg) | 同一球：撞上傾斜 11.9° 的頂板、彈到 x −1.9 m、1.9 m 高，頁面判 LOST；投球器不問主機接不接得住，彈開、失手都照物理發生 |
| 293 | ![](293-pitcher-phone-sheet.jpg) | 手機（375 px）：投球器在底部抽屜裡，高度、距離（對數滑桿）、發射方式、主機的預覽讀數與 Throw 都在；墊子在上方（捲動） |
| 294 | ![](294-pitcher-throws-vs-prediction.png) | 通電、零位的 plant 上三投（高爾夫；側視，沿投球方向）：主機預測的自由飛行（虛線，`host/world/pitch.py` describe：阻力、自轉）對 MuJoCo plant（實線）。lob（手在 3 m 外、1 m 高、頂點 3 m）：碰板前最大偏差 0.75 mm、頂點 3.21 m（頂面 0.19 m + 3 m），第一個碰到的是 plate，以 e≈0.8 彈起 1.9 m、再落到桌面；平飛 15 m/s 從 1.5 m 外打 0 號腿（rod 高度）：先撞上 `px_crank_yoke_b0`（同腿在 rod 前面），被斜面彈上 3.6 m、往回飛 12 m，1.83 s 落桌停放；瞄準離中心 450 mm（緣外 310 mm）：預測 onPlate false（0.96 s 穿過頂面高度），plant 不碰任何零件，1.00 s 碰桌即停放（`hits[2]`）。→ 投球器的預測與 plant 是同一個飛行模型；碰撞、彈開、落空都照物理，主機不擋（Plant + pitch.release／describe，逐 plant 步讀接觸） |
| 295 | ![](295-delivery-locked-sway-live.jpg) | 控制頁（本機 oscar、RTF 0.36×）：G474 改成每顆驅動器鎖自己的 tick 送 F5（host/fwsend.py（已退役：removed in 3f31b2b5），5 tick 送 4、目標取主機軌跡在保持中點的值）後，冷開機 → Enable → 走出擋塊 → sway 循環：六顆負載 3 %、追蹤 to target 0.03 mm、lag 峰 ~1 mm，伺服器沒有錯誤——即時 session（USB 帶時間標籤、snapshot、Way out）在新送達下照常運作；平順度數字見 `docs/hardware/g474-delivery.md` §6 |
| 296 | ![](296-delivery-snapshot-restored-sway.jpg) | 同一 session 在 t 38.94 s 按 Pause（寫快照）→ 重啟伺服器 → log「live session restored at t 38.942 s」→ Resume → Run sway：照常串流（負載 5–30 %、lag 峰 ~0.8 mm），沒有錯誤。修之前（6f76102）送達的每匯流排狀態以 `id(bus)` 當 key，快照還原出新物件，第一個送出就 KeyError（tests/test_host_snapshot.py（已退役：removed in c4a3d68b） 抓到）；現在以匯流排物件本身當 key（e651675） |
| 297 | ![](297-space-8f4908f6-crank-envelope.jpg) | 控制頁接上 8f4908f6（每項自己來源的比值 + 帳篷，SEARCH 7）的動作空間：Cranks 面板的極限帶是 +95.2／−150（4b465f53 是 +95.1／−152.0），hello 的 `balance.tiltMax` 11.88°（golf；舊 11.89）、home (0, 0, 30)：主機讀的是新空間 |
| 298 | ![](298-proxy-rod-yoke-mount-pitch-min.jpg) | SEARCH 7 空間的 pitch 最小點（29.0, −38.1, 28.0, 6.0, −40.1, 19.2），L2 的 `rod_yoke` 夾板 a（紅）、b（藍）與 `mount/plate_lower`（綠）：頂座的凸緣伸進兩片夾板圍出的 U 內角；網格相距 0.469／0.345 mm，夾板的凸包卻只距 0.015／0.004 mm（凸包填滿內角），代理再長大 PAD 後互穿 0.2 mm |
| 299 | ![](299-proxy-rod-yoke-mount-pitch-min-side.jpg) | 同一姿態另一側：每片夾板是 L 形（底座 + 帶軸承孔的臂），內角正是凸緣經過處——代理要分片，不是縮動作空間 |
| 300 | ![](300-noik-drag-plate-first.jpg) | 瀏覽器不再跑 IK（`web/control/target.js`）：Move、z 25 的牆已回，yaw 拖到 25°（只差牆的目標一軸、在 yaw 的新鮮區間內 → 確定可達）。頂板與頂座在同一幀轉到 25°（`placement.js` `bolted`：只由姿態擺），腿還是上一個答案的（落後一個答案）；`/api/place` 人為延遲 4 s 讓這一刻看得見 |
| 301 | ![](301-noik-legs-answer.jpg) | 4 s 後主機的答案到：腿換成 yaw 25° 自己的關節，接上頂板；讀值 yaw 25.0——確定的姿態在輸入時就成了目標，不等答案。沒有人為延遲時（measured on oscar, server local）：頂板同一幀，腿的答案 p50 7.4、p90 17.6 ms；felix 經 WiFi 未量測 |
| 302 | ![](302-noik-unsure-legs-hidden.jpg) | 接著拖 x 到 20（第二軸離開牆的目標，新牆還沒回 → 不確定）：頂板立即跟到 x 20，腿不畫（不拿別的姿態的腿充數），讀值仍 x 0.0：目標等主機答 |
| 303 | ![](303-noik-unsure-closed.jpg) | 答案閉合：腿出現、目標（讀值）變成 x 20.0 |
| 304 | ![](304-noik-unreachable.jpg) | 沒有牆（目標在停靠姿態，牆被拒）：x 110、roll 15 閉合，roll 30 被拒，再拖到 33（拖過可達邊界）：ghost 停在目標（讀值 x 110、roll 15.1）帶著它的腿，不在輸入與目標之間閃（輸入當下最近的判定不是 ok，不確定的輸入就不搬頂板、提示不閃，直到某個輸入閉合）；提示 unreachable: leg 1 out of reach on the way · the target stays at the last reachable pose |
| 305 | ![](305-fallen-rest-outside-not-past-wall.jpg) | oscar 預覽重現 felix 回報：Move 到 yaw 15 → Release（塌到 z −60、yaw 32.9，從 home）→ Enable → Move。Target 窗接手主機停住的靜止點，現在說「outside the motion space: the platform rests here (L1 R1 limit 25.7° − 1.4° error …) · Go or Stream takes the way out」，不再是「past the wall」：沒有 Go 開到這裡，是掉下來後 Enable 停住的 |
| 306 | ![](306-stream-way-out-then-target.jpg) | 同一個靜止點切 Stream：脫困回 home（RT 0.27 下幾秒內走完，沒卡在 starting），途中送的目標（z −3、yaw 32.14）保留到進空間後串流過去，AT TARGET z −3.0、yaw 32.1 |
| 307 | ![](307-plate-drag-slides-along-wall.jpg) | Phase 5：Stream 裡在 3D 視圖拖頂板（`web/control/drag.js`），指標的姿態 (318, −22) 腿到不了（Target 窗說 unreachable、留在最後可達處），仍串流給主機；主機沿牆滑（`space/project.py` `slide`），機器往 x 走到牆（AT THE LIMIT） |
| 308 | ![](308-plate-drop-target-snaps-to-host.jpg) | 放開後等 `host.walking` 變 false、目標停穩，Target 窗接手主機走到的那一點（x 88.3、y −12.9）：拖過牆放開，目標落在機器停的地方，滑桿與機器一致 |
| 309 | ![](309-watchdog-before-hello-loop.jpg) | 新的 `/ws` 看門狗（`web/control/link.js`，4 s 沒訊息就重撥）一開始在連線打開就計時：oscar 上伺服器建 session 要好幾秒才送 hello，頁面不斷 the host went away — reconnecting…，永遠連不上。改成收到 hello 才開始計時（建 session 與暫停時不算），`tests/control_link.test.mjs` 加 30 s 建置靜默 |
| 310 | ![](310-stream-enters-at-first-point-in.jpg) | 冷機（躺在 R1 擋塊）Enable 後切 Stream：只走到運動空間內的第一點（z −48.5，從 home），AT TARGET，不再整條路回 home（stall 報告 #4：Stream 只需要在空間內） |
| 311 | ![](311-drag-on-target-contract-adopted.jpg) | 合入 no-browser-ik（頁面不跑 IK）後，Stream 裡把頂板往 +x 拖到 (80.6, −18.8)：拖曳每個指標姿態都 `follow` 並自己串流，主機在這個低處沿牆走到 x 0.3（AT THE LIMIT），放開後 Target 窗接手主機停的那一點（x 0.3、y −0.2） |
| 312 | ![](312-catch-mode-waiting.jpg) | 控制頁 Catch 模式（本機預覽）：認證的路回 home，再升到等待高度 z 85（home + 55），Now 顯示 WAITING；相機面板是板下看到的空板 |
| 313 | ![](313-catch-mode-watching.jpg) | Pitcher Drop（高爾夫）、時間 1/8：估測器看到球（WATCHING，Ball 面板 7 mm in the air），還沒滿 3 幀與 σ_vz ≤ 80 mm/s，尚未規劃 |
| 314 | ![](314-catch-dock-at-f5-cap-saturates.jpg) | DOCK PLANNED，但規劃速度上限 = F5 速度欄位（2500 RPM）：六顆驅動 100 % 負載、追隨 4.65 mm、平台歪 x −2 mm／roll 0.7° → 規劃只用欄位的 0.8（catching/machine.py（已退役：removed in 3417ee79） SPEED_SHARE），試驗改用即時機器的時脈、F5 欄位與 USB |
| 315 | ![](315-catch-hold-planned.jpg) | 改成 0.8 之後重來：先 HOLD PLANNED（板子停住讓球彈一次）|
| 316 | ![](316-catch-dock-at-0.8-cap.jpg) | 同一球的 DOCK：負載 28–68 %、追隨 0.43 mm（對照 314 的 100 %、4.65 mm）|
| 317 | ![](317-catch-touch-planned.jpg) | dock 沒接穩（估測誤差）、球又起跳 9.9 mm：重規劃成 TOUCH，板子下到 home − 25 |
| 318 | ![](318-catch-handed-glide-cap.jpg) | 交接給 Balance（Now 改成 Balance 的 CATCHING）：基準在 home 下 31.6 mm，傾角上限 3°（glide cap，Ball 面板 3.0°／11.9°）|
| 319 | ![](319-catch-home-settling.jpg) | 基準滑回 home（z +0.1），SETTLING，球在板上、傾角 0.8°；之後拿走球，平台會回到等待高度接下一顆（`test_host_catch_live`）|
| 340 | ![](340-return-waiting.jpg) | Return 模式（第三種玩法）：控制頁多了 Return 卡（目標距離 1000 mm、方位 180°、高度 0），平台在 home 水平等球（waiting for a ball）|
| 341 | ![](341-return-lob-refused-reach.jpg) | Pitcher 預設 lob（撞擊 7.8 m/s、飛 1.42 s）：規劃器找不到打擊（binding reach：板子打擊帶內沒有可用的接觸點），平台不動 |
| 342 | ![](342-return-struck-live.jpg) | 1.85 m 外、0.8 s 的拋球（撞擊 4.9 m/s）：即時機器打中（Now：WAITING (1 STRUCK)）；Drives 負載打擊瞬間衝到 100 %，Pose 的 z 下行衝程 |
| 343 | ![](343-return-strike-readout.jpg) | 同一擊的 Return 卡：傾角 0.2° @ −48°、法向速度 −558 mm/s（往下吸能）、飛行 0.50 s、預測落點誤差 σ_L 52 mm |
| 344 | ![](344-return-reach-map.png) | Return 可達集（`returning.reach`，完美估測、提前 0.2 s）：6 種來球 × 目標（距離 0.25–4 m × 方位，投手在 0°）；藍 = 預測落點誤差 σ_L，灰字 = 擋住的限制。往前打（方位 ~180°）最遠 2.5–3 m，往回打給投手幾乎只有落下與 lob 可行（傾角 T）；多數不可達格是衝程牆 W |
| 345 | ![](345-return-lead.png) | 擊中 1 m 外（方位 180）需要的已知飛行提前量：lob／toss 0.06 s 即可，落下與 3 m 拋 0.13 s（加速度綁），高爾夫平拋 2 m 不可行（牆） |
| 346 | ![](346-return-frontier.png) | Return Monte Carlo（540 次，有計畫的 144 次）：落點誤差 p50／p90 對目標距離。0.5 m 時 32–71 mm，2 m 高爾夫 p50 164 mm；實際誤差約規劃器自己 σ_L 的 1.4 倍（σ_L 沒含夠球的 e 差異：沿射向誤差與真 e 相關 0.7）|
| 347 | ![](347-return-prior.png) | Return 可達集逐來球：完美估測（0.2 s）、只靠板下相機、加發射先驗提早承諾。發球機級先驗（1 %／0.5°）找回 2 m 拋 35／51 格（上界 47／54），平拋與 3 m 拋幾乎沒有；人手先驗（3 %／2°）只有乒乓 2 m 拋 13 格 |
| 348 | ![](348-return-off-line-bug.jpg) | 使用者回報的 bug 重現：Balance 放球 → 切 Return，卡在 off line（struck 0）。原因：approach 最後一 tick 差 home 一點點、host 的 setpoint 又比模式的命令落後 ~2e-3 mm，Return 把它當「不在中心線上」而永遠保持 setpoint |
| 349 | ![](349-return-resting.jpg) | 修正後同一操作：Return 從自己命令到的 approach 終點（home）開始打擊面；不在線上就平順滑回 home（session 的 planner）；球停在板上顯示 RESTING「throw it (Pitcher) to play」 |
| 350 | ![](350-return-throw-planned.jpg) | Pitcher 的 throws（6.7 m/s、1.42 s）丟出：Return 估測、規劃打擊（傾角 4.3°、tf 1.10 s、σ_L 90 mm） |
| 351 | ![](351-return-throw-struck.jpg) | 打擊一次（struck 1），回 home 等下一顆 |
| 352 | ![](352-return-planned-on-launch.jpg) | 目標 2380 mm、方位 180（使用者的設定）：相機只會提前 22 ms 看到 → 依 Pitcher 的發射先規劃（「strike planned on the launch」），打擊（struck 2） |
| 353 | ![](353-gesture-hover-plate.jpg) | Disturb 的手勢：游標移到板上，板亮起（琥珀色邊與淡色盤）並在游標旁提示「click: hit · drag: push」；左側 Disturb 卡只剩兩行圖例、「≈」行與 copy as command |
| 354 | ![](354-gesture-push-balance.jpg) | Balance 中按住板拖曳＝手推（Drag 26 N）：箭頭隨力變長變粗，游標旁標「≈ Drag 26 N」，驅動負載與追蹤誤差立刻反應；松手即結束 |
| 355 | ![](355-gesture-hit-charge.jpg) | 按住不動＝鎚擊蓄力：板上的環隨按住時間填滿（滿了轉紅），標籤「≈ Tap 2.12 N·s」，放開才送出（上限 2.5 N·s，電池驗證的邊緣下擊 2.69 以下） |
| 356 | ![](356-rethrow-first-caught.jpg) | 重投修正的驗證（Catch、Pitcher golf）：第一顆接住、交給 Balance，球停在板上（Ball「on the plate」、NOW「CAUGHT」） |
| 357 | ![](357-rethrow-touch-planned.jpg) | 球還在板上就再按 Throw：新球升到 163 mm 時 Catch 已重新武裝，NOW「TOUCH PLANNED」（修正前此時仍是 Balance，第一次接觸不緩衝，以 2410 mm/s 撞上、把球彈高；修正後 1623 mm/s，空板 1639） |
| 358 | ![](358-rethrow-caught-again.jpg) | 第二顆照常緩衝、接住並交回 Balance（NOW「CAUGHT」、球在板上），與空板投擲相同 |
| 359 | ![](359-gesture-ball-wind.jpg) | 拖曳球＝風（Nudge 0.301 N）：球亮黃色、黃箭頭隨拖曳變長，游標旁標「≈ Nudge」，右欄顯示「≈ Nudge … · acting」。 |
| 360 | ![](360-gesture-rim-twist.jpg) | 沿板緣繞一圈＝扭轉（Turn 3 N·m）：緣帶亮青色、青色彎箭頭隨掃過的角度變長；Alt＋拖曳在板上任何位置同效。 |
| 361 | ![](361-gesture-hold-pin.jpg) | 放開時按 Shift＝力留著（Wrench 3 N·m）：板上的彎箭頭不消失，箭頭處出現「✕ Wrench 3 N·m」，點 ✕ 結束；L 把擺動循環成 Sine，按住 L 加速成 Chirp（同樣有 ✕）。 |
| 362 | ![](362-gesture-table-slide.jpg) | 拖曳機台底座＝桌面滑動（Slide 8 m/s²，上限）：機台亮藍、藍箭頭、地板水波紋隨力度擴散；單擊底座＝Jolt。 |
| 363 | ![](363-gesture-weight-drop.jpg) | 從面板拖 ⚖ 圖示到板上放開（滾輪調質量）：圓柱砝碼立在放開處，右欄「≈ Weight 0.26 kg @ (2, −57)」。 |
| 364 | ![](364-dock-hover-wind.jpg) | Disturb 面板＝圖示 dock（使用者選定的方向 A）：一欄七個帶 CSS 循環小動畫的圖示（錘、推、扭、風、搖、砝碼、擺動循環），下方複製／全停／手開關／更多四個小圖示；指到風圖示，3D 裡的球亮黃色。 |
| 365 | ![](365-dock-hit-charge.jpg) | 按住板蓄力：錘圖示亮框，徽章「100%」，板上充能環轉紅（滿）。 |
| 366 | ![](366-dock-push-wiggle-cue.jpg) | 拖曳並擺動：推圖示亮起、徽章「2.0Hz」，擺動循環圖示出現紅色提示框（可按 L）。 |
| 367 | ![](367-dock-loop-chirp-pin.jpg) | L 循環成 Chirp：板上留著細箭頭與「✕ Chirp 15.4 N 2–3.79 Hz」，點 ✕ 結束。 |
| 368 | ![](368-dock-twist.jpg) | 沿板緣繞圈：扭圖示亮起、徽章「3」（N·m），青色彎箭頭與緣帶。 |
| 369 | ![](369-dock-table-shake.jpg) | 拖曳機台底座：搖圖示亮起、徽章「8」（m/s² 上限），藍色地板水波紋與箭頭。 |
| 370 | ![](370-dock-ball-wind.jpg) | 拖曳球：風圖示亮起、徽章「0.037」（N），黃色箭頭；球的串流上限改為驗證過的風 0.05 N（原 0.5 N 會把球吹飛，球 46 g ≈ 10 m/s²）。 |
| 371 | ![](371-dock-weight-drag.jpg) | 從 dock 拖砝碼圖示到板上，游標旁「⚖ 0.23 kg」，滾輪調質量，放開即立在該點。 |
| 372 | ![](372-dock-more-open.jpg) | 「更多」展開：圖示排成多列，下面是手開關、全停、「≈ Weight 0.23 kg @ (15, −113)」配方名稱與複製指令（Advanced、回應列表、圖表也在這裡）。 |
| 373 | ![](373-move-tool-drag-moves-pose.jpg) | 上方列新增 TOOL 開關（✥ Move pose 亮著）。Move 工具下拖板：Target 卡 x/y 變、半透明 ghost 跟著、「to target 32 mm」，實機板不動，也沒有任何力送出。 |
| 374 | ![](374-disturb-tool-drag-pushes-pose-stays.jpg) | 切到 ✋ Disturb 後拖同一塊板：只送出「≈ Push 21.5 N」，Target 仍是 x 61.2 y −17.8 不變（同位置再拖一次：Push 31.8 N，Target 還是不變）；板面橘色是 Disturb 的懸停高亮。 |
| 375 | ![](375-render-before-default.jpg) | 渲染改版前（agent 頁預設視角）：無色調映射、單色光、材質只依 CAD finish，整體偏平、金屬與塑膠質感相近。 |
| 376 | ![](376-render-after-default.jpg) | 改版後同視角：ACES 色調映射（藍、黃保持飽和，AgX 會洗淡零件色）、暖主光＋冷補光＋背光、依材質類別的 PBR（軸承鋼、黃銅保持架、鋁桿、列印塑膠）、螢幕空間 AO（腿根、齒輪箱縫隙、底座落地更實）。 |
| 377 | ![](377-render-before-close.jpg) | 改版前近景 `view(30,50,450,[0,0,120])`：壓克力板與腿零件灰階相近。 |
| 378 | ![](378-render-after-close.jpg) | 改版後近景：螺絲、軸承、旋臂的金屬與塑膠分得開；板子透明度由 0.3 降到 0.2（原值在強光下把下方零件洗成粉藍）。 |
| 379 | ![](379-render-before-top.jpg) | 改版前俯視 `view(0,89,900,[0,0,60])`。 |
| 380 | ![](380-render-after-top.jpg) | 改版後俯視：陰影邊緣更柔（PCF radius 5、12 取樣），AO 讓底座與落地圓盤接地。 |
| 381 | ![](381-render-after-control.jpg) | control 頁改版後預設視角（同一套 viewer；相機視窗走 direct 路徑不受 AO 影響）。 |
| 382 | ![](382-render-ao-only.jpg) | 只看 AO（`twin.look.uniforms.composite.debug.value = 1`）：half-res depth-only Alchemy AO，4×4 Bayer 旋轉＋4×4 深度感知模糊，無條紋；曾因半解析度像素落在深度圖像素邊上造成橫條，改 `texelFetch` 修掉。 |
| 383 | ![](383-render-colorize-ghost.jpg) | `twin.colorize('legs/leg_0/**', 0.12)` 仍可用：識別色把金屬度壓到 ≤0.3，色相不被環境反射吃掉。 |
| 384 | ![](384-proxy-motor-block-slot.jpg) | leg 0 在 roll −35° 極值（j13 動作空間）：motor_block（藍）兩端牆沿 A 伸出 ~12 mm，中段只到 x≈68，桿（紅）從兩牆之間的槽穿過；整塊一個 hull（虛線）填滿此槽，★ 處 px_rod0×px_motor_block0 重疊 1.26 mm，網格實距 2.0 mm（hull 面離 block 網格 6.6 mm）。修法：motor_block 沿 A 依台階切 10 片（同 4c93b06 的 rod_yoke）。 |
| 385 | ![](385-legs-crossed-overview.jpg) | 使用者回報「兩隻腳在上面交叉」：即時分身（冷開機、斷電，使用者以 60 N 拖平台數秒）的 plant 關節（`twin.simFrame`，無 IK），leg 4 紅、leg 5 藍：兩腿的連桿交叉、上萬向節疊在一起。精確網格（`space/trajectory.py` Walker）：曲柄、曲柄叉、連桿、端板、rod_yoke clamp_a 全部 d = 0；這些代理對都沒宣告（`evals/contacts.py` 只宣告放開掃描見過的對）。 |
| 386 | ![](386-legs-crossed-crank-yokes.jpg) | 同一狀態近看兩腿的曲柄叉：紅藍同佔一處（互穿），連桿從對方的叉中穿過。 |
| 391 | ![](391-rally-ball-rising-to-wall.jpg) | Wall rally 回放（rally/record.py（已退役：removed in 3417ee79） → `/replay.html?run=tennis-rally`，D 0.30 m、H 0.8 m、方位 270°，8 擊到上限）：網球剛被擊出、往牆上升；牆是半透明面（`run.wall`），右側的球高曲線每 0.77 s 一個週期。 |
| 392 | ![](392-rally-ball-at-wall.jpg) | 同一回放，側視：球在牆面瞄準高度附近（擊出後 ~0.33 s 撞牆），板維持 9.3° 打擊傾角回 home。 |
| 393 | ![](393-rally-strike.jpg) | 俯視擊球瞬間：球落回板心附近（下一次接觸偏差 rms 16 mm），陡下降讓整段牆→板在板下相機的視錐內。 |
| 394 | ![](394-rally-live-wall.jpg) | 控制頁 Rally 模式（live session，host/rallylive.py（已退役：removed in 3417ee79）；Pitcher 選 tennis → Enable → Rally → Serve）：Rally 卡（牆距 300／方位 270／高 800／tape error 0 的滑桿、Serve、hits 5／best 5、contact off 1.4 mm、wall +0.1 ±1.3 mm (5)、e_w 0.740）；場景是 host 相信的牆面（半透明含邊框）、瞄準環（H 0.8 m）與飛向牆的網球（牆面是 web/control/ret/rally.js（已退役：removed in 3417ee79） 加進場景的網格，不可點選，共用模組沒動）。 |
| 395 | ![](395-rally-live-wall-learned.jpg) | 同一頁、tape error 設 8 mm（模擬世界的真牆比捲尺量的近 8 mm，host 不知道）：35 擊後 host 學到 wall +8.1 ±0.5 mm (35)、e_w 0.757，contact off 6.4 mm；同一回合在 live session 連續 200+ 擊沒掉（模型 planner，RTF ~0.95）。 |
| 396 | ![](396-rally-replay-36-hits.jpg) | 原以 `host.record tennis/rally --hits 36` 錄製（rally 錄製已不在現行 `evals.record`，其場景為 `<ball>/<scenario>`）的回放（`/replay.html?run=tennis-rally`，t 20.55 s）：36 擊到上限、5518 個樣本、peak tilt 11.1°；牆面與瞄準環是 `run.wall`，球在回牆的路上。 |
| 397 | ![](397-hwc-p1-before-home.jpg) | hwc P1 搬遷**前**（origin/main 25a84a75）：agent 頁 `?pose=0,0,0,0,0,0&view=-60,25,900` 的 home 姿態（`host.server` 的 app，無 live session 預建；`/api/place` 解 pose）。 |
| 398 | ![](398-hwc-p1-before-flexed.jpg) | 同前，`twin.setPose([-30,20,-10,-5,6,-40])` 的彎曲姿態（crank° 42.0 25.5 21.3 88.8 12.9 69.6）。 |
| 399 | ![](399-hwc-p1-after-home.jpg) | 搬遷**後**（viewer/FK 在 hwc，`hwc/` importmap、v1 adapter）：同一 URL、同一機器同一 GPU 的 home；與 397 逐像素比對 mean abs 0.000/255（0 個像素不同）。 |
| 400 | ![](400-hwc-p1-after-flexed.jpg) | 搬遷後的彎曲姿態；與 398 逐像素相同（mean abs 0.000/255）。像素相同不是閘門（GPU 之間不保證），閘門是 scene 矩陣雜湊與 JS FK 對 Python 的 1e-9。 |
| 401 | ![](401-hwc-p1-walker-endless-ground.jpg) | hwc 通用 agent 頁（`hwc build` 建的 biped_lite 玩具，free base）：`setBase` 把它移到 (6000, 1200) mm 並轉 46°——無盡網格地面（100 mm 格線隨世界固定）、光與陰影跟著走、`?follow` 相機跟著機身（鏡頭與 target 一起位移 6000/1200 mm）。2.0 的 Stewart 不用這條路（pedestal）。 |
| 402 | ![](402-hwc-p3-control-stream.jpg) | hwc 第 3 階段（serve 在 hwc.serve、wire 為 hwc/1）後，`uv run python -m host.server 8791` 的控制頁（真機器、真 session）：連上、Enable 後 power on，模式切到 Stream（manual），NOW「AT TARGET」、Target「Stream: live」；console 無錯誤。 |
| 403 | ![](403-hwc-p3-control-balance.jpg) | 同一頁切到 Balance（hello.modes 的註冊表驅動模式列；經認證的路徑回 home）：frames 持續進來（SIM 條「max 3.1×」來自 frame 的 rtMax/k，tracking/drives 持續更新），Pitcher 卡（hello.sim）出現。 |
| 404 | ![](404-hwc-p4-replay-golf-flick.jpg) | hwc 第 4 階段（run／replay 在 hwc，錄製檔為 hwc.run/1）後，`uv run python -m host.server 8741` 的 `/replay.html?run=golf-flick`（新格式檔）：`startReplay` 開檔、傳輸卡、軌道相機；機台（真實姿態，由 `q`＋`base.pose` 經樹狀 FK 畫）、半透明 ghost（`extra.setpoint_joints`）、球、plot 與讀數都在，t 0.517 s。 |
| 405 | ![](405-hwc-p4-replay-old-format-refused.jpg) | 同頁開一個第 4 階段之前錄的舊格式檔（`?run=old-golf-flick`，沒有 `schema`）：拒播並說明——"schema" is missing (it has joints, pose, setpoint: recorded before hwc.run/1) … Record the run again: uv run python -m evals.record <ball>/<scenario>；選單裡該項灰掉。 |
| 406 | ![](406-hwc-p4-replay-rally-wall.jpg) | 對牆回合（原以 `host.record tennis/rally --hits 6` 錄製，`meta.wall`；現行 `evals.record` 無 rally 場景）：牆面在，Rally 讀數（6 hits · ended: cap）與 plot 的六個週期；t 0.522 s。球不在畫面內：高 770 mm，在視野上方，見 407／408。 |
| 407 | ![](407-hwc-p4-rally-ball-branch-zoomed-out.jpg) | 406 的球是不是 P4 的退步？`claude/hwc-p4` 的 `replay.html?run=tennis-rally`，t 0.300 s（球高 411 mm），預設視角看不到球；滾輪拉遠後球（黃綠色網球）出現在畫面上緣。 |
| 408 | ![](408-hwc-p4-rally-ball-main-da1c1608-zoomed-out.jpg) | 對照：origin/main da1c1608（舊頁面、舊格式檔，同一個 rally 的資料）同一幀同一操作：預設視角同樣沒有球，拉遠後同樣出現——不是退步，舊頁面本來就如此（rally 的球在機台上方飛向牆）。兩邊讀數逐字相同（ball 29.6 mm from target、tilt 7.4°）。 |
| 409 | ![](409-hwc-nits-replay-robot-hash-warning.jpg) | `claude/hwc-nits`：回放頁開一個 `robot_hash` 不同的 run（把 golf-flick 的 hash 改成全 0 的示範檔）：run 照播，狀態列警告 "recorded against a different robot build (run 00000000, loaded 593070a3)…"。頁面的 hash 來自 `GET /api/robot`（`web/shared/boot.js`；provenance.json 沒有 `robot_hash`）；同一頁開真的 golf-flick 沒有警告。 |
| 410 | ![](410-hwc-nits-control-page-boot.jpg) | 同一個 server 的控制頁（`/control.html`）：boot 先問 `/api/robot` 取 robot id，頁面照常開、連上 live session（console 無錯）。 |
| 411 | ![](411-playground-felix-rally-11-hits.jpg) | Playground 改在 felix 常駐（`http://100.118.39.104:8730/control.html`）：Pitcher 選 tennis → Enable → Rally → Serve，一次 Serve 連打 11 下沒失手（wall +0.4 ±0.9 mm）。golf 球選 Rally 會被主機拒絕（"the golf ball is not the rally's"），頁面只把按鈕亮起、沒顯示原因。 |
| 412 | ![](412-playground-perf-before-1470x956.jpg) | Playground 效能前：1470×956 @DPR2（2940×1912）、Script sway 迴圈；GPU 23 ms／render、rAF 37 fps（p99 50 ms）。幽靈（半透明目標機）與模型各 ~1 M 三角形。 |
| 413 | ![](413-playground-perf-after-1470x956.jpg) | 後：同場景，幾何簡化（0.3 %）＋像素預算 3.2 M＋2× MSAA；GPU 9.1 ms／render、rAF 59.9 fps（p99 16.8 ms）。1:1 對比看不出差別。 |
| 414 | ![](414-playground-emu-real-machine.jpg) | `--machine emu` 經 server 的 /control.html：Pitcher 面板寫 "Real machine: no simulation"、Power off（冷機躺在擋塊上，pose z −20.3 mm，六顆曲柄 ±19.6°）、console 無錯誤；host tick jitter p99 0.019 ms（頁面載入 model.glb 同時）。 |
| 415 | ![](415-replay-tape-legs.jpg) | 回放頁（`/replay.html?run=run-20261128-002032`）播 felix 舊 tape（tape/0 legs run，匯出為 `tape-legs`）：kind 面板顯示六腿的 cmd／read／err，最大誤差的腿高亮；facts 列 `verified crank mapping (max 0.0000°)`（G-E1 通過）。console 無錯。 |
| 416 | ![](416-replay-compare-tape-legs.jpg) | 比較（`?run=run-20261127-231252&vs=run-20261128-002032`）：B 的設定點以橘色幽靈在 B 自己的時間上畫出；facts 列 `vs run-20261128-002032`，兩份指令根不同，警告 `not the same command`。 |
| 417 | ![](417-shadow-A.jpg) | 影子 UI 草圖 A（推薦）：真機白色、影子為半透明琥珀疊加機、Compare 視窗放數字（rms、延遲、最大、偏差）、晶片 TRACKING。**草圖，數字是示意，未實測**；U11 方案 A。 |
| 418 | ![](418-shadow-B.jpg) | 影子 UI 草圖 B：不加第二個幽靈，真機各腿依 `res.now` 著色，旁邊逐腿條形。**草圖，未實測**；方案 B 只在使用者要求時切換。 |
| 419 | ![](419-shadow-C.jpg) | 影子 UI 草圖 C：分割視窗（Real \| Shadow）同步；兩份渲染成本加倍，純 sim 無意義。**草圖，未實測**；至多作為工作區模式。 |
| 420 | ![](420-shadow-compare-m.jpg) | Compare 視窗（`m`，桌面一欄）：狀態晶片 TRACKING、rms／delay、逐腿殘差條、最大／偏差／讀數／覆蓋率／錨定年齡、`shadow off` 按鈕、10 s 圖。**工作台示意**：以合成的影子幀在真實 desk 與 PLAN 上渲染（無硬體、無 3D 幽靈）；寬度不溢出（scrollWidth＝clientWidth）、高度不截斷。 |
| 421 | ![](421-shadow-compare-s.jpg) | 同一視窗的 `s` 尺寸：rms 與 delay 兩行完整（標籤縮成 `rms`／`delay`），詳細區隱藏（`data-min=m`），無溢出。**工作台示意**，同上。 |
| 422 | ![](422-u7-tabs-control.jpg) | 頂部分頁（草圖）：Control 分頁，只留 Power／Target／Script 三卡；舞台為真實 3D（agent 頁 iframe，`model.glb`），窗格為真實 `makeDesk`＋真實 CSS。**內容靜態、數字未實測**；截圖 800×520（窗格上限）。 |
| 423 | ![](423-u7-tabs-monitor.jpg) | 同一草圖的 Monitor 分頁：Now／Drives／Tracking／Time。**草圖，未實測**。 |
| 424 | ![](424-u7-rail-control.jpg) | 左側圖示欄（草圖）：60 px 欄（Control／Monitor／Cal.）切換群組，Control 群組展開。**草圖，未實測**。 |
| 425 | ![](425-u7-rail-calibrate.jpg) | 側欄 Cal.：Calibrate 卡（六腿列、Current／Zero 按鈕）與 History 卡。**草圖，未實測**。 |
| 426 | ![](426-u7-palette-open-cal.jpg) | 指令面板（草圖）：⌘K 開啟，輸入 `cal` 篩選，列出動詞與 free／lease 標記；舞台全幅，無常駐窗格。**草圖，未實測**。 |
| 427 | ![](427-u7-palette-picked.jpg) | 同一面板選 `calrun.trim` 後關閉，開出 Calibrate·trim 小卡與 Now 卡。**草圖，未實測**。 |
| 428 | ![](428-rb-a-rail-card.jpg) | runbook A（草圖）：左欄直立 6 步卡，每步標 ✓ 完成／進行中／下一步／gate 阻擋原因。**狀態為示意，未實測**。 |
| 429 | ![](429-rb-b-strip.jpg) | runbook B（草圖）：底列橫向 6 步磚取代 Now／Time 底列，阻擋原因直接寫在磚上。**示意，未實測**。 |
| 430 | ![](430-rb-c-next-card.jpg) | runbook C（草圖）：右側「Next」卡，大按鈕＋gate 說明＋前 4 步。**示意，未實測**。 |
| 431 | ![](431-console-sim-desktop.jpg) | 頂列改成右上固定 console 卡（sim）：機器徽章＋時鐘、DRIVER、E-stop＋End loads、MODE 分段、TIME、WORLD（Move／Hand、Pitcher／Disturb 視窗開關）、狀態行、tabs／Ghost／View ▾／⌘K；右欄排在卡片下。 |
| 432 | ![](432-console-emu-desktop.jpg) | 同一張卡在 emu（＝real 版面）：琥珀色徽章、head 顯示 link 狀態、LINK 列（裝置／計數器），沒有 TIME 與 WORLD。 |
| 433 | ![](433-console-phone.jpg) | 手機直式：卡片橫跨頂端，head＋E-STOP＋⋯ 一列、MODE 一列、狀態行。 |
| 434 | ![](434-console-phone-open.jpg) | 手機按 ⋯ 展開：DRIVER、TIME、WORLD、Ghost／View ▾。 |
| 435 | ![](435-hub-switch.jpg) | 正上方 SIM ｜ REAL 切換卡（`/api/hubs`）：本分頁的機器（SIM）以機器色點亮；REAL hub（:8731）尚未部署，顯示 not running、不可點。選擇是分頁自己的（URL），不跨瀏覽器同步。 |
| 436 | ![](436-pose-control-console.jpg) | Pose control（11-30）：模式切換搬進卡內，四組 Hold｜Streaming｜Position（Move、Script）｜Auto；console 拿掉 E-STOP 與 MODE（Power 卡釘選，全頁唯一 E-stop）。 |
| 437 | ![](437-calibrate-manual-vision.jpg) | Calibrate 兩模式 Manual｜Vision；SIM 沒有相機，Vision 灰掉（hello.verbs 無 cal.vision）。current mA 輸入框加了標籤。 |
| 438 | ![](438-components-waits.jpg) | Components：Collision 移到 Calibration；等待中的視窗改成琥珀色虛線框＋「waits: …」徽章（取代斜體），等待中的項目佔整列：Collision 等 Streaming 或 Move、Ball 等 Balance。 |
| 439 | ![](439-console-compact-desktop.jpg) | console 由 7 列收成 5 列：End loads 併進 TOOL 列尾、狀態併進 foot（user 11-30：「空間利用率差、層次感死亡」）；Pose control 的錯誤訊息（bad tone）不再截斷，整段顯示。1600×1000。 |
| 440 | ![](440-both-view-real.jpg) | Both 視圖（REAL hub `?view=both`，b1a94a77）：左＝shadow 雙生（琥珀，同一份實機指令位元組驅動的模擬機），右＝實機；兩台斷電垂下的姿態一致。之前雙生只有底座：頁面把判語 `off`（實機關機）當成不畫（f4046df8），且 felix lane 負載造成的 overrun 讓 shadow 永遠暫停（關機時不設閘）。 |
| 441 | ![](441-real-acceptance-gui.jpg) | REAL 5 姿態驗收（11-30，main 4ee11ba9）——GUI：Playground Move 5 段（x −10；y +10、z −3；roll −2°／pitch +2°；yaw −10°、z +3；Rest），實測對 setpoint 誤差 ≤ 0.052 mm、≤ 0.033°，無 fault。CLI：`move --target … --speed 0.3` 6 段（home、x+10、y−10/z36、roll2/pitch−2、yaw10/z30、home）≤ 0.05 mm、≤ 0.026°（首輪第 3 段出問題，已修；第二輪 leg 1 靜默掛起，Release/Enable 後重跑全過）。 |
| 442 | ![](442-vision-live-dark.jpg) | Vision Live（REAL，cc05f3d3，11-30 17:45 天黑）：每列說明為何不可判（「0 corners seen: ≥ 12 are needed」）、τ 狀態列、Measure τ；首列 0.10 s 出現（判官子行程隨 hub 預熱；先前每次 Live 冷啟動數秒無列）。 |
| 443 | ![](443-board-camera-day-75-corners.jpg) | camd `/snap`（16:50，白天）：75/88 角點。**`/snap` 會畫綠圈在角點上**：在它上面量偵測抖動會被圈汙染（11-30 誤判一次），量測要用 `/record` 的原始幀。 |
| 444 | ![](444-board-camera-dusk-default-9-corners.jpg) | 同一場景 17:10 黃昏（平均灰階 27）：OpenCV 預設偵測器 9 角點；改單一閾值窗 33 px、常數 2（`vision/target.py`）後 60 角點，白天 74.6 不變、每幀 56 → 19 ms。17:30 後平均灰階 17，任何參數都 ≤ 9 角點：板子要補光。 |
| 445 | ![](445-calibrate-manual-relayout.jpg) | Calibrate › Manual 重排（使用者 11-30「顯示效果極差」）：分 LEGS／HISTORY／FIT 三段、標題右側 Reload；腿表數字右對齊等寬、map／turns／mA 整數、zero 帶號 0.01°、trim 成小顆 − ＋；Zero all legs 與 Run current 一列；History 每列 rev｜原因（下行時間 · actor · keys）｜Restore，固定欄寬、超長省略；diff 逐鍵一行。左 340 px（m）、右 520 px（l）。 |
| 446 | ![](446-vision-follow-real-knock-healed.jpg) | 11-30 實機：使用者外力打歪後，Calibrate › Vision 的 Follow（`calrun.vision.follow`，`host/camera/visiontrim.py`）在通電保持中把 leg 1 的 −18.1° 以增量修回（ramp 2.9°/s、加速度 57°/s²），約 9 s 後六腿相機誤差 ±0.09°；回 pose 0 後 ±0.06°，zero.apply 併入整圈後 ±0.013°。時間軸左側尖峰即 −18° 事件；Follow 行列出修正次數與最後一次各腿增量。 |
| 447 | ![](447-real-collapse-near-singular-stuck.jpg) | 12-01 18:36 實機卡死：主機兩次在 move 中因 tick 被餓死被跳變守衛殺掉後，板子在 z 135 mm 被 release，落在 [-15.2, 4.1, 65.6, 8.4°, 29.0°, -43.7°]（σ_min 0.306 < 0.33），回家的 move 被拒（L2 × L3 rod yoke 需要 2.8 mm 含誤差）。快照中棋盤大幅傾斜旋轉（74 角點）。原因與修正：`docs/pitfalls.md#collapse-near-singular`、`#jump-per-elapsed-tick` |
| 448 | ![](448-real-collapse-recovered-home.jpg) | 同日 18:52 回收：同一個 hub 的 dry-run 改為可行（出路對 FK 姿態雜訊敏感），以 speed 0.2 開回 home，3.48 s，主機 FK 說終點 [0.03, 0.02, 32.52, -0.01°, -0.06°, 0.02°]。**更正**：主機 FK 用的是錯誤的 rev 90 零點，相機量到實際停在 [−28, 47, 47, −12°, 30°, −16°]（快照中棋盤仍傾斜即是此故）；見 `docs/pitfalls.md#collapse-near-singular` |
| 449 | — | 無圖（numbers only）。[Run／Go 認證延遲](449-run-latency.md)（felix，0d8ada52）：冷 worker 首次呼叫多約 7.7–9.9 s（組成未拆分；預熱 `7b396b97` 未量）；Run 做 2 次認證，script_check 占大宗（中位數 99.8 %）；Go 的非零長度規劃因缺 `delivery.json` 無法量到 |
| 450 | ![](smoke-20261202-ccb992af/run-feedback.jpg) | 瀏覽器煙霧測試（felix，ccb992af，PASS）：桌面表列出 14 個窗口與隱藏原因（8 個隱藏）；Run 首次可見回饋在第 +0 幀（4 ms）；page errors 0。**限制**：只看載入當下的窗口狀態，單一 rig；截圖時 loading 遮罩仍在。紀錄見 [smoke-20261202-ccb992af](smoke-20261202-ccb992af/)。|

## 2026-12-02 控制頁模組化：驗收量測（control-modularization §4）

基線＝`8593b2eb`（第一個縫 `f51f5f29` 的父提交）；之後＝`origin/main` `b6eb0cbe`（量測時的程式）。之後到 `681df4e3` 之間 `web/control` 與 `tests/control_*` 無變更（`git diff --stat b6eb0cbe origin/main -- web/control tests/control_*` 為空），故數字仍成立；量測時只改文件。每列附量測命令；「ad hoc」指當次寫的 acorn 語法樹掃描，腳本未入庫。

| 指標（計畫 §4 或 §3 的目標） | 之前 | 之後 | 量測命令／方法 | 結果 |
|---|---|---|---|---|
| 手寫 `{type:…}` 送出 | 25 | 0 | ad hoc：`Property` 鍵為 `type` 的物件，`web/control/**/*.js`；之後的 2 處是 `verbmsg.js` 建構子與校準卡（#1814 移除）的 Blob MIME 參數（非訊息） | 達成 |
| 進行中實作 | 4 | 1 | `grep -rn 'pending(' web/control \| wc -l`（只量到 `pending()` 一套；其餘三套未單獨計數） | 達成（以 `web/control/proto/inflight.js` 為唯一 store） |
| 回饋機制 | 17 | 5 | 之前：計畫盤點，未重量；之後：`grep -n 'FORMS = ' web/control/notice/index.js` | 達成（形式數） |
| 拒絕路由表 | 2 | 0 | `grep -rnE '^const (ROUTE\|WIDGET)' web/control \| wc -l` | 達成 |
| 視窗 API 變體 | ≥ 8 | 1 契約 | 之前：計畫盤點，未重量；之後：`MEMBERS = gate, refused, cancel, status`（`web/control/window/defineWindow.js`） | 達成（契約） |
| 「可按但被拒」控件類 | 6 | 未量測 | 需執行期掃描，靜態無法計數；代理：`why(` 呼叫 18（之前 `whyNot(` 9） | **未量測** |
| `main.js` 行數 | 294 | 9 | `wc -l web/control/main.js` | 達成（≤ 90） |
| 模組層 `let` | 3 | 0 | `grep -rnE '^let ' web/control \| wc -l` | 達成 |
| `build()` 頂層 `let` | 6 行（main.js） | 5 行（page.js） | `grep -cE '^  let '`；12 個名稱列於 `tests/control_lets_ast.test.mjs` `ALLOW_BUILD`，各附理由 | 達成（有理由者留）；「閉包變數 ≥ 10」的之前數字未逐一重量 |
| 重複 verb 控件 | End loads 3 處；Hand 1；Move 工具 1 | End loads 1 處；Hand 0；Move 工具 0（工具改名 Drag） | `grep -rn "'End loads'" web/control`、`grep -rn "'Hand'"`、`grep -rn "'Move'"` | 達成 |
| `fake_dom` 測試 | 43 檔參照 | 0（tests/fake_dom.mjs 已刪） | `grep -rl fake_dom tests \| wc -l` | 達成（計畫寫 41，量得 43） |
| ≥ 150 行檔（js＋css，`wc -l`） | 13（js 11、css 2）；有 Size 說明 0 | 12（js 11、css 1）；有 Size 說明 12 | `find web/control -name '*.js'`、`find web/look -name '*.css'` 逐檔 `wc -l`；此列為 2026-12-03 歷史量測。12-16 起移除手填行數與固定檔案數，控制台 JS 由 ESLint 提示檔案長度（#1195） | **未達**：12 ＞ 目標 ≤ 4；12 個皆有 Size 說明 |
| 螢幕閱讀器會播報的回饋 | 2 種（計畫盤點） | 拒絕全部播報；進度預設不播報（`web/control/notice/progress.js``:9` 的 `live = false`；全頁 0 處傳 `live: true`，里程碑無播報） | `grep -rnE 'progress\(\{ ?live' web/control`（僅定義，0 呼叫）；回饋 live region 的 role 只由 `web/control/notice/role.js` 寫（守門：`control_notice_ast.test.mjs`） | 部分達成（進度預設不播報，屬設計；無里程碑播報） |
| 計時器呼叫（`setTimeout`／`setInterval`） | 17 | 2（皆在 `policy.js`） | `grep -rnE 'set(Timeout\|Interval)\(' web/control \| wc -l` | 達成（Phase 7） |
| inline style 寫入（`.style.x =`） | 39 | 0（唯一寫入者 `style.js` 用 `setProperty`） | `grep -rnE '\.style\.[a-zA-Z]+ = ' web/control \| wc -l` | 達成（Phase 7） |
| 色碼字面量（js） | 7 | 0 | `grep -rhoE '#[0-9a-fA-F]{6}\b\|#[0-9a-fA-F]{3}\b' web/control --include='*.js' \| wc -l` | 達成（Phase 7） |

**未達與未量測的說明**
- ≥ 150 行檔（2026-12-03 重量，`wc -l`）：12 個（js 11、css 1），目標 ≤ 4；12 個皆有 Size 說明，皆為「經檢查、保留完整」。原表漏列 `web/control/disturb/draw.js`（164）、校準卡的 vision.js（160，#1814 移除）、`web/control/chart/timechart.js`（158）三個無說明的檔，已補真實說明（各為單一閉包或單一畫圖器，拆開需跨模組傳狀態）；其餘說明的行數多處過期（page、inflight、desk、arrange、panes.css、console.css），已改為實際行數。`web/control/disturb/gesture.js` 的說明移到檔首第一行（守門只看前三行）；行數 240（原記 228）。
- 修正（2026-12-02 拆分批次）：原表 10 個含 `console.css`（180 行），拆為 `console.css` 140／`viewmenu.css` 14／`console-phone.css` 30 後降為 9；`web/control/catch/pitcher.js` 171→165 行，仍 ＞150，保留完整（單一閉包）。本段之後 `web/control` 與 `tests/control_*` 已有變更，表內數字是 b6eb0cbe 的量測，以本修正為準。
- 「可按但被拒」控件：沒有靜態量法，未量測，只能靠 `tests/control_gate_table.test.mjs` 的表格式測試保證 gate 規則。
- 「之前」欄標註「計畫盤點」的三列（回饋 17、視窗 API ≥ 8、螢幕閱讀器 2）是 2026-12-02 計畫的盤點數字，當時未重新量測。
| 451 | ![](451-playground-desk-1440-light.jpg) | Playground 1440×900 light（p10-visual，commit 1c794e36，本機 emu 主機 :8720，乾淨狀態，Script 模式）：右上 console、左欄 POWER／POSE、Pitcher、Disturb、Now、Pose·Cranks 圖表。**缺陷**：「PLAYGROUND · LOADING／first frame · waiting for the host」載入列仍覆蓋桌面中央（截圖時 ≥ 5 s 無進度）。 |
| 452 | ![](452-playground-desk-1440-dark.jpg) | 同上，dark。載入列仍覆蓋桌面中央；console 與窗口文字對比可讀。 |
| 453 | ![](453-playground-desk-800-light.jpg) | 800×600 light：頂列「Components」按鈕蓋住 SIM·emu 切換的左半（字樣被截成「e … AL」）；console 卡蓋住 BOTH·real 切換的右緣；載入列蓋住整個桌面中段；底部中央一個深色小膠囊（未識別元件）。 |
| 454 | ![](454-playground-desk-800-dark.jpg) | 800×600 dark：同 453 的頂列重疊與載入列；POSE·CRANKS 停靠列在左下。 |
| 455 | ![](455-playground-pitcher-disturb-800-light.jpg) | Pitcher＋Disturb 放上桌（800×600 light）：**Pitcher 窗不可見**（左欄被載入列與 POWER 卡蓋住，應在左側）；Disturb 只露右欄按鈕群（Click/Push/Rim…），窗頭與 Hit/Hold 列被載入列與 console 蓋住。 |
| 456 | ![](456-playground-pitcher-disturb-800-dark.jpg) | 同 455，dark：Pitcher 仍不可見、Disturb 只露右欄，載入列「first frame: no progress for 13 s」。 |
| 457 | ![](457-playground-phone-390-light.jpg) | 手機 390×844 light（phone class 已套用）：頂部 SIM·emu／REAL／BOTH 三個切換被 console 卡蓋住下半（「drives off ·」列被截）；載入列蓋住 Monitor 區。POWER 與 POSE CONTROL 在下方可讀。 |
| 458 | ![](458-playground-phone-390-dark.jpg) | 同 457，dark：同樣的頂列截斷與載入列覆蓋；「no progress for 16 s」。 |
| 459 | ![](smoke-20261203-d50e93dd/desk-1440-light.jpg) | Playground 1440×900 light，修 #179–#182 後（d50e93dd）：載入列已消失，Pitcher、Disturb、POWER、POSE CONTROL、Now 皆在桌上，無覆蓋。 |
| 460 | ![](smoke-20261203-d50e93dd/desk-1440-dark.jpg) | 同 459，dark。 |
| 461 | ![](smoke-20261203-d50e93dd/desk-800-light.jpg) | 800×600 light：Components 與 SIM·emu／REAL／BOTH·real 切換分列兩行，切換不再被蓋住；console 卡在右上不蓋切換。 |
| 462 | ![](smoke-20261203-d50e93dd/desk-800-dark.jpg) | 同 461，dark。Components 的淡色為滑鼠停在其上的 hover，非覆蓋。 |
| 463 | ![](smoke-20261203-d50e93dd/pitcher-disturb-800-light.jpg) | Pitcher＋Disturb 放上桌（800×600 light）：Pitcher 完整可見；Disturb 因左欄放不下而最小化為標題列（⤢ 可再展開，無空間則說明並退回）。 |
| 464 | ![](smoke-20261203-d50e93dd/pitcher-disturb-800-dark.jpg) | 同 463，dark。 |
| 465 | ![](smoke-20261203-d50e93dd/phone-390-light.jpg) | 手機 390×844 light：三個切換完整顯示，console 在切換下方，不再截斷「drives off ·」。 |
| 466 | ![](smoke-20261203-d50e93dd/phone-390-dark.jpg) | 同 465，dark。 |
| 467 | ![](hub-b5d9-20261203/desk-1440-light.jpg) | SIM 主機 b5d9a96c（:8730，felix）桌面 1440×900 light：兩頁載入後皆 live，無首幀錯誤；首頁無載入遮罩。 |
| 468 | ![](hub-b5d9-20261203/desk-1440-dark.jpg) | 同 467，dark。 |
| 469 | ![](hub-b5d9-20261203/desk-800-light.jpg) | 800×600 light：SIM·emu／REAL／BOTH 切換的標籤換行成兩到三行，頂列比其他欄高（見 #224）。 |
| 470 | ![](hub-b5d9-20261203/desk-800-dark.jpg) | 同 469，dark。 |
| 471 | ![](hub-b5d9-20261203/pitcher-disturb-800-light.jpg) | Pitcher＋Disturb 800×600 light：Pitcher 完整可見（#182 已修）；Pitcher 的 preset 列右緣截斷（見 #224）。Disturb 最小化為標題列，是否為缺陷未定。 |
| 472 | ![](hub-b5d9-20261203/pitcher-disturb-800-dark.jpg) | 同 471，dark。 |
| 473 | ![](hub-b5d9-20261203/phone-390-light.jpg) | 手機 390×844 light：頂列無重疊（#181 已修）。 |
| 474 | ![](hub-b5d9-20261203/phone-390-dark.jpg) | 同 473，dark。 |
| 475 | ![](hub-b5d9-20261203/calibrate-record-running.jpg) | 校正卡：lens 錄製中（job lens-p10probe · recording · 5%），Stop job 按鈕可見（#194）。 |
| 476 | ![](hub-b5d9-20261203/calibrate-stopped.jpg) | 同 475，按 Stop job 後：卡列為「stopped · recording · 5%」，階段字仍殘留 recording（見 #225）；未見獨立的 job_stopped 結果行。 |
| 477 | ![](477-calplate-visibility-home.jpg) | 新校正板（Ø250、三平邊）在 home 的可視區：對相機位置沿針孔光線對全機網格（去掉頂板、蓋板、相機）做光線投射，紅 = 被擋、橘框 = 折射後視野（±141 × ±106 mm）、藍 = 平邊、綠 = 六個孔（板座標，+Y 向下）。馬達座都在平邊之外，板上沒有被擋的區域，只有視野切掉板的上下緣。 |
| 478 | ![](478-calplate-artwork.jpg) | 校正板圖案（`uv run python -m vision.plate`）：ChArUco 18×18、15 mm、4×4 字典，只印完整落在板內的方格；紅線 = 板外形與六個孔（孔周圍 4.5 mm 不上墨），藍線 = 板座標軸；這是鏡頭看到的那一面（x 向右、y 向下）。 |
| 479 | ![](479-calplate-home-detect.jpg) | 新板在 home 的合成畫面（針孔、PSF σ 0.7 px、雜訊 2 灰階）：偵測到 141 個角點（綠圈），對真值 rms 0.051 px、最大 0.082 px。 |
| 480 | ![](480-three-r160-agent-page.jpg) | three r160（升級前，hwc daaf4aeb）agent 頁 `?view=35,25,900`：升 r170 的對照基準（#327）。 |
| 481 | ![](481-three-r170-agent-page.jpg) | three r170＋hwc 5854153（每個標準材質明確掛舞台環境貼圖，保住各自的反射強度）：同一視角，平均亮度 40.6→41.1、差異 >20 灰階的像素 0.17%；698 個標準材質全掛環境、7 種強度保留，`stage.reflect()` 每次繪製 0.12 ms、75 fps。 |
| 482 | ![](482-three-r170-agent-page-whole.jpg) | three r170（hwc 5854153）agent 頁 `twin.view(35, 25, 900, [0,0,150])`：升 r187 的對照基準（#327）。 |
| 483 | ![](483-three-r187-agent-page-whole.jpg) | three r187＋hwc 72a0aad：同一視角平均亮度 26.94→26.27（−2.5%）；近距（`view(35,25,0.9,…)`，貼近外殼）139.54→148.25（+6%），來自 three 自己改的 RoomEnvironment（房間下移 3.5、盒子改 Lambert），屬上游變更、照收；698 個標準材質全掛環境、7 種強度不變；控制頁與回放頁正常。 |
| 484 | ![](484-monitor-real-no-motor-power.jpg) | `/` 實機監控頁（b4de3977，1440×900）：REAL 馬達電源關，板子狀態 **no motor power**（drives 層；host、connection 層 ✓），六腿全列；說明是機器原話（`power reboot` 沒回覆，G474 仍送 STATUS → `Unanswered` → legs unread）。左欄閱讀、3D 在右半置中。 |
| 485 | ![](485-monitor-off.jpg) | 同頁開關關閉：本頁斷開 `/ws/monitor`（最後一頁離開，relay 關掉對 REAL 的連線），狀態寫「Monitor off」，數值與 3D 淡化。 |
| 486 | ![](486-routines-page-sweep-ran-once.jpg) | `/script.html`（emu）：sweep（z 5 mm，0.1→2 Hz，20 s）編譯、存成 wobble、以 amp 1 跑完：預覽、曲柄檢查「21 / 938 °/s、246 / 4943 °/s²」、右欄 `ran × 1` 與該 run；run 共 4.3 MB／20 s（推算 120 s 約 26 MB）。 |
| 487 | ![](487-control-hub-switch-no-both.jpg) | 控制台（`/control.html`，本機 emu :8740，無 `?view=`）：機器切換只剩 SIM ／ REAL 兩段，「BOTH · real + sim」（`?view=both`）整個移除；頁面載入無 console 錯誤。 |
| 488 | （截圖未入庫） | `/control.html`（emu，800×600）Pose control 的 Script 卡：選已存的動作 `shake-0a730ca7a2`（6.0 s · excite）、`amp` 0.25、Run；機器在跑（「running routine」），卡上有「Plan routines →」連到 `/script.html`（此頁只規劃，不下令）。舊的 `hello.scripts` 清單已刪，卡片列的是 `runs` 訊息的已存 Routine。 |
| 489 | ![](theme-colors-20261207/menu-after-light.jpg) | Playground 1500×950，Components 選單開著（emu）：被選的列在亮色是墨色字配 --field 底（13.32:1；修前白字配近白底 1.12:1，`menu-before-light.jpg`），暗色 10.20:1（修前暗字配暗底 1.28:1，`menu-before-dark.jpg`）；`menu-after-dark.jpg`、Script 模式（深色 Script 段、Run、通知：`script-after-light/dark.jpg`）、Routines 頁（`routines-after-light/dark.jpg`）皆可讀。`npm run test:theme` 在亮／暗、靜止／懸停／聚焦、即時切換下掃每個文字 ≥ 4.5:1，PASS。 |
| 490 | ![](490-disturb-three-actions-light.jpg) | `/control.html`（emu，本機 :18741 從 worktree 起，淺色）：Disturb 工具的卡只剩三個動作 Drag／Rotate／Hit（加 More 工具）；選 Hit 後壓在頂板上，充能環與向下箭頭畫在板上，頂板姿態量到 roll 0.1。 |
| 491 | ![](491-disturb-three-actions-dark.jpg) | 同頁深色：同一張三動作卡，Hit 被選；剛做完 Rotate，狀態列「Rotate 3 N·m, peak 14.83 mm, at rest after 0.0 s」是主機回報的事件（拖動、旋轉、打擊三種都在 emu 上走通，頁面無新 console 錯誤）。 |
| 492 | ![](492-power-card-motor-switch.jpg) | `/control.html`（emu :8712，馬達電源未上，800×600）：Power 卡多了 `power motor on\|off` 的開關（#710）。冷機顯示「motor off」、Motor on 為主要按鈕；實點 Motor on → Enable → Motor off（兩次確認）→ Motor on，驅動器每次都開得起來，CLI `status.next` 一致。 |
| 493 | ![](493-ball-replay-rolling-error.png) | `bench.ballreplay`（2026-12-12 六卷 REAL 錄影：dist-1212-a、s2-1212-a/d/g/h/i；板面走實錄姿態、球開環 0.5 s，31 窗）：位置誤差中位／p90 舊模型（MuJoCo 滾阻）23.1／39.7 mm，新模型板面水平 23.1／42.1 mm，新模型加該校正下的水平偏差 (+1.82, +0.31)° 9.0／21.2 mm。 |
| 494 | ![](494-ball-replay-rests.png) | 同批：實機球靜止 ≥ 0.5 s 的 22 段，模擬球也全程靜止的段數舊模型 0、新模型加水平偏差 21（圖為仍靜止的比例）。 |
| 495 | ![](495-ball-replay-rests-current-calibration.png) | bal-1213a（2026-12-13 的校正）：11 段靜止，舊模型 0 段、新模型板面水平（不加任何偏差）10 段。 |
| 496 | ![](496-machine-window-position-lost.jpg) | `/control.html`（emu＋替身相機，1211×908）：原 NOW 與 POWER 兩個視窗合併為 Machine；滑齒警報就在受影響的 L2 與「Leg 2 position lost」，Calibrate 為主要按鈕（#1814）。 |
| 497 | ![](497-machine-window-calibrated.jpg) | 同頁按一次 Calibrate 之後 21 s：拍照 → 回 home → 再拍 → 保持在 home，「Calibrated」，六腿恢復綠色，模式解鎖。 |
| 498 | ![](498-page-while-disconnected.jpg) | `/control.html`（emu，1211×908，載入途中把主機停掉）：只有一行「Reconnecting…」與進度條；第一個姿態畫出來之前不畫機器（先前載入時會畫出 CAD 原始擺位、腿與頂板沒接上）。`/` 現在直接開這一頁，獨立的監控頁已移除。 |
| 499 | ![](499-machine-turned-warning.jpg) | `/control.html`（emu，1024×662，模擬整台機器被轉動）：停住但馬達仍撐著時寫「stopped, motors on」，警告「Machine turned, or a leg slipped」旁有 ×；按 × 後 Resume 即可再動，不必校準（#1830、#1831）。 |
