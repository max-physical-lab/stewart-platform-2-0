# 數位分身建構過程（2026-10-17）

來源：`cad/simplified.step`（Shapr3D 匯出，212 個 solid）。全部截圖出自 `web/` 唯讀 viewer（Z-up、mm）。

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
| 33 | ![](33-camera-parts-from-below.jpg) | 相機（`cad/camera.step`，ELP-USBFHD01M-L21）仰視逐件上色：板（PCB＋鏡座＋鏡頭為同一 solid，半透明）、2 顆鏡座螺絲、5-pin（藍）與 2-pin（橘）排針；另有 22 個 0.1 mm 的字樣碎片（面積 < 0.01 mm²，埋在排針裡）→ 濾掉 |
| 34 | ![](34-camera-under-cover-in-ring.jpg) | 只顯示 center_ring（半透明）＋ cover ＋ camera：鏡頭朝上，頂端距 cover 下表面 3.5 mm；PCB 頂面 z=23.0，比 ring 底面（z=24）低 1.0 mm，CAD 中沒有東西固定它 |
| 35 | ![](35-camera-top-view-through-plates.jpg) | 全機 CAD 色俯視：相機在中心，透過兩片透明板可見 |
| 36 | ![](36-camera-eye-home.jpg) | `twin.eye()`：從相機看出去（DECXIN-2633V2，102° 對角，4:3，針孔）。home 時頂板（Ø220）左右都在畫面內，上下超出；四角被頂座擋住。整個視野都穿過 cover 的實心區（cover 塗紅不透明時整片都是紅色） |
| 37 | ![](37-camera-eye-combined-pose.jpg) | 複合姿態 [15,−10,10,8,−6,12] 下的相機視角：頂板偏移，下方頂座和連桿進入畫面 |
| 38 | ![](38-mujoco-combined-pose.jpg) | MuJoCo（`stewart.xml`，offscreen）：伺服跟 web/kin 的曲柄角、複合姿態 [15,−10,10,8,−6,12]、開重力 3 s。腿與平台閉合，rod_yoke/fork 併入後外觀仍連續 |
| 39 | ![](39-mujoco-eye-combined-pose.jpg) | 同一姿態下 MuJoCo 的 `eye` 相機（1280×960）：頂板和頂座的取景與 viewer 的 #37 一致 → MJCF 相機 = rig.json camera |

## 結論

- 每腿等效為 RUS：曲柄 68.800 mm、連桿 165.016 mm，6 腿完全一致；下關節兩軸、上關節三軸都精確交於一點（殘差 < 1e-6 mm，原始未捨入的資料）。
- ~~Rr∥R3 → gimbal lock~~（已推翻）：CAD 裡的頂座沒有組裝到頂板，只是順著連桿擺放。用螺栓孔約束鎖上之後（頂座 3 孔 r1.6 等邊 25.98 mm ↔ 頂板 6 組同形孔 r1.8），R3 變成垂直，home 時連桿與 R3 夾 43.3°，整個測試工作空間內都沒有 gimbal lock。
- Home 定義：頂板水平、每支曲柄停在 CAD 角度（水平）；此時頂板比 CAD 低 10.88 mm（上萬向節中心 z=140.12）。純升降可達範圍約 −40 至 +80 mm（只考慮運動學，未檢查碰撞）。
- 曲柄眼孔軸 R1 和馬達軸 A 之間有 0.48° 的夾角（6 腿相同，CAD 原始幾何）。
