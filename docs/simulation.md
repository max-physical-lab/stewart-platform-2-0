# 物理模型（MuJoCo）

`npm run build` 會一併產生 `web/assets/stewart.xml` 和 `web/assets/meshes/*.stl`，跟 `rig.json` 出自同一份 CAD。build 前會先在暫存目錄編譯模型，並確認 qpos0 時六個迴路都閉合（< 1e-6 mm），通過才寫檔。生成器是 `twin/mjcf.py`；每腿 home 時的關節角由 `twin/home.py` 算，質量由 `twin/mass.py` 算。

## 拓撲

```
world ─A→ crank ─Rc→ crank_yoke ─R1→ rod ●tip  ⇄ connect ⇄  ●up  plate（freejoint）
```

- RUS，自由度恰好約束：上萬向節（Rr、R2、R3）由 `connect` equality 代替，等於理想球關節。完整的 6R 鏈再加 weld 也能閉合，但約束在 Rr∥R3（上萬向節 gimbal lock；mount 栓上後距 home 約 43°，見 rig.json `home_Rr_vs_R3_deg`）處會奇異，所以不用。
- rod_yoke 併入 rod，fork 和 mount 併入 plate；質量跟著併入。視覺上 home 時完全正確，動起來後只差一個自轉角（rod_yoke 差 Rr，fork 差 R3）。
- 每個剛體都在 home 位置建立，所以 qpos0 就是閉合的。

## 慣例

| 項目 | 內容 |
|---|---|
| 單位 | m、kg、rad（STL 是 mm，由 `scale` 換算） |
| 座標系 | 世界座標 = STEP 座標，Z 朝上 |
| 剛體座標系 | 等於把 CAD 座標系搬到 home，所以網格維持 CAD 座標 |
| 關節角 | joint `ref` 設成 home 角，因此 `A{i}`、`Rc{i}`、`R1{i}` 的 qpos 就等於 web/kin 的 q |
| plate 位姿 | 原點在平台中心，所以 `body('plate').xpos` = Tp·center |
| 控制 | `ctrl[i]`（actuator `crank{i}`）= 曲柄角，單位 rad，跟 web/kin 的 `crankDeg` 相同（換成弧度） |
| 相機 | `eye` = rig.json 的 `camera`（位置、xyaxes、fovy = `fov_v_deg`），offscreen buffer 1280×960。跟 `twin.eye()` 一樣是針孔模型，不畫壓克力折射 |

```python
m = mujoco.MjModel.from_xml_path("web/assets/stewart.xml"); d = mujoco.MjData(m)
d.ctrl[:] = np.radians(crank_deg)            # 從 web/kin 的 solve(pose).crankDeg 取得
for _ in range(6000): mujoco.mj_step(m, d)   # 3 s
```

## 驗證（2026-10-17 CAD）

測試門檻（`tests/test_mjcf.py`）：關重力 < 1e-3 mm；開重力只測複合姿態，迴路間隙 < 0.05 mm；網格逐頂點比對 < 1e-3 mm；剛體旋轉 < 1e-6 rad。下表是實測值。做法：伺服目標設成 web/kin IK 的曲柄角，模擬 3 s 後量測。測了 7 個姿態，含 ±25 mm heave、roll 10°、yaw 20°、x 20 mm，以及複合姿態 [15,−10,10,8,−6,12]。

| 條件 | 結果 |
|---|---|
| 關重力 | 平台上 6 個球心和 Tp·upper 的差 ≤ 1.0e-9 mm；crank、crank_yoke、rod、plate 的剛體位姿和 web/kin 一致 |
| 開重力（kp = 30） | 迴路間隙 ≤ 0.019 mm（隨 `CONNECT_SOLREF`）；球心下垂 0.08–0.24 mm、曲柄落後 ≤ 0.20°，主要是佔位伺服的 P 誤差（0.20° × 68.8 mm ≈ 0.24 mm），隨 kp 與佔位質量而變 |
| home 網格 | 76 個網格的世界座標頂點，全部落在 web/kin 算出的剛體變換上（誤差 < 1e-3 mm，STL 是 float32） |

圖：[`process/115`](process/115-mujoco-combined-pose.jpg) 是複合姿態，[`process/116`](process/116-mujoco-eye-combined-pose.jpg) 是同一姿態的 `eye` 相機視角，取景和 viewer 的 [`process/114`](process/114-camera-eye-combined-pose.jpg) 一致。

## 佔位值與尚未建模的項目（不可據此下物理結論）

| 項目 | 現況 | 補齊條件 |
|---|---|---|
| 質量 | OCCT 體積 × 密度。列印件 = PLA 1.24 × `PRINT_FILL` 0.6（佔位）；shaft 與 rod 假設是鋼；壓克力 1.19。目前結果：crank 20.8 g、crank_yoke 11.7 g、rod(+rod_yoke) 38.0 g、plate(+mounts+forks) 323.0 g，運動部件合計 745.7 g | 實秤零件後修改 `twin/mass.py` |
| 不在 CAD 裡的東西 | 608 軸承、頂座螺栓、線材 | 秤重或查規格 |
| 致動器 | 曲柄端的理想位置伺服（kp 30 N·m/rad、kv 0.5 N·m·s/rad），**沒有馬達和減速箱模型**，也沒有力矩上限與 ctrlrange | 使用者確定減速比 N 和馬達型號（42D / 42ES）之後才建模 |
| 反射慣量 | 轉子與減速箱的 N²·J 沒有計入；gearbox 只是掛在曲柄上的視覺物件，不算質量 | 同上 |
| 阻尼 | A 0.02、被動關節 1e-4 N·m·s/rad，皆為佔位 | 實機辨識 |
| 球關節軟度 | `connect` 的 solref `0.002 1`（決定開重力時的迴路間隙） | 需要時再調 |
| 關節極限 | 沒有 | 量測機構干涉 |
| 碰撞 | 只有 plate 圓柱（group 3），沒有其他 collider、沒有自碰撞。MuJoCo 的網格碰撞會用凸包，網格目前只有視覺用途 | 需要接觸時再加原始幾何體 |

在減速比和馬達確定之前，**不要用這個模型做馬達選型**。開重力時 actuator 的力矩（複合姿態最大約 0.11 N·m）只是曲柄端、在佔位質量下的靜態保持力矩。
