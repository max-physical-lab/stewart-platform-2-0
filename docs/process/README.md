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

## 結論

- 每腿等效為 RUS：曲柄 68.80 mm、連桿 165.02 mm；下關節兩軸、上關節三軸都交於一點（誤差 0.001 mm）。
- Rr 與 R3 在 home 位置近乎平行（0.05–0.16°）→ 上萬向節處於 gimbal lock：平台通過 home 附近時，叉會繞連桿軸快速旋轉。
