# 物理模型（MuJoCo）

`npm run build` 會一併產生 `web/assets/stewart.xml` 和 `web/assets/meshes/*.stl`，跟 `rig.json` 出自同一份 CAD。build 前會先在暫存目錄編譯模型，並確認 qpos0 時六個迴路都閉合（< 1e-6 mm），通過才寫檔。生成器是 `twin/mjcf.py`；每腿 home 時的關節角由 `twin/home.py` 算，質量由 `twin/mass.py` 算（密度與 JS 模擬共用 `web/sim/materials.json`）。球平衡用的 plant 在 `balance/`，見文末。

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
| 質量 | OCCT 體積 × `web/sim/materials.json` 的密度（JS 模擬讀同一份檔，`tests/test_balance_parts.py` 比對兩邊每個剛體 < 0.5 %）。列印件 = PLA 1.24 × 填充 0.5（零件的 infill；牆與上下層更密，實際等效密度偏高，要秤一個零件校正）；rod 與曲柄軸假設是鋁；608ZZ 軸承每顆 12 g（規格值）。目前結果：crank 42.2 g、crank_yoke 54.0 g、rod(+rod_yoke) 68.8 g、plate(+mounts+forks) 637.7 g，運動部件合計 1627.9 g（其中軸承 720 g） | 實秤零件後修改 `materials.json` |
| 不在 CAD 裡的東西 | 頂座螺栓、線材。608ZZ 軸承已由 build 裝入（`twin/bearings.py`：每腿 10 顆，[`process/128`](process/128-bearings-lower-joint.jpg)、[`129`](process/129-bearings-upper-joint.jpg)） | 秤重或查規格 |
| 致動器 | `stewart.xml` 本身仍是曲柄端的理想位置伺服（kp 30、kv 0.5，供 `test_mjcf` 驗運動學）；`balance/plant.py` 載入時換成擬合的 SERVO42D（`balance/servo.py`，與 `web/sim/servo.js` 逐步相同）＋ 1:16 皮帶（gear = η·N） | 馬達型號定案（42D / 42ES）後重新擬合 |
| 反射慣量 | plant 把轉子、皮帶輪、皮帶的 N²·J 當 crank 關節的 armature（`balance/params.py`，與 JS `driveInertia` 位元相同：3.10e-3 kg·m²） | J0 實測（`docs/mechanics.md` §6） |
| 阻尼 | `stewart.xml`：A 0.02、被動關節 1e-4 N·m·s/rad（佔位）；plant 全部歸零（驅動損失已在伺服擬合裡，關節摩擦未建模，與 JS 模擬相同） | 實機辨識 |
| 球關節軟度 | `connect` 的 solref `0.002 1`（決定開重力時的迴路間隙） | 需要時再調 |
| 關節極限 | 沒有 | 量測機構干涉 |
| 碰撞 | plate 圓柱（group 3）與 plant 加入的球，沒有其他 collider、沒有自碰撞。MuJoCo 的網格碰撞會用凸包，網格目前只有視覺用途 | 需要接觸時再加原始幾何體 |

在馬達確定之前，**不要用這個模型做馬達選型**。開重力時 actuator 的力矩只是曲柄端、在佔位質量下的靜態保持力矩。

## 球與平台（`balance/`，球平衡的 plant）

`balance/plant.py` 載入 `stewart.xml`（MjSpec），改成控制器實際面對的系統：

| 項目 | 內容 |
|---|---|
| 主機迴路 | 每 1/rate（預設 800 Hz）把最新指令姿態 → 曲柄角（`balance/kin.py`，web/kin 的曲柄解，測試比對 < 1e-9 rad）→ 每顆馬達一個 F5，排程與 `web/sim/sim.js` 相同 |
| 驅動 | `balance/servo.py`（擬合模型，DT 1e-4 s；MuJoCo 步長設成同一個 DT）→ 馬達轉矩 J0·α → crank 關節（gear η·N）；轉子等的反射慣量是 armature |
| 球 | `balance/ball.py`：乒乓球（40 mm、2.7 g、薄殼 k≈0.66、e 0.87）、高爾夫球（42.67 mm、45.9 g、k 0.4、e 0.80）。滑動 μ 0.4、滾動 2e-5 m、扭轉 1e-4 m、空氣阻力 Cd 0.47：除尺寸、質量外都是**佔位**，量測方法寫在模組檔頭 |
| 接觸 | 橢圓摩擦錐、condim 6；法向是固定 2000 rad/s 的線性彈簧阻尼（solref 直接式 −k, −b），阻尼比由 e 決定 |
| API | `command(pose)`、`step()`/`advance(t)`、`pose()`、`place_ball(xy, height, v)`、`ball_state()`（頂板座標：位置、相對頂板的速度與自轉）；mm、deg、s、rad/s。放球前球是「停放」的（無重量、無接觸），不會掉到頂板上。`mj_step` 後 MuJoCo 的剛體位姿還是積分前的，plant 讀狀態前先補算（`_sync`） |

速度：實時的 ~4 倍（0.26 s／模擬秒，含球）。

驗證（`uv run python -m balance.validate` → `design/out/balance/`；測試 `tests/test_balance_plant.py`）：

| 對照 | 結果 |
|---|---|
| 同一串 F5 下，plant 與 JS 模擬（獨立的閉鏈動力學）的平台位姿 | heave／tilt／sway／fast 最大差 ≤ 0.015 mm、0.0032°（[`process/130`](process/130-plant-vs-js.png)） |
| 頂板撐在 5°，球從中心放開 vs g(sinθ − c_r cosθ)/(1+k) | 乒乓球 +0.19 %、高爾夫球 +0.08 %（[`131`](process/131-ball-roll.png)） |
| 30 mm 落下的反彈 e | 乒乓球 0.878（設 0.87）、高爾夫球 0.783（設 0.80，頂板退讓）（[`132`](process/132-ball-bounce.png)） |
| 球靜置在水平頂板 1 s | 漂移 < 1e-4 mm |

已知限制：plant 沒有馬達以外的延遲；球只和頂板圓柱接觸（滾出邊緣就掉下去，不會碰到頂座）。

### 相機與估測（主機看到的球）

| 模組 | 內容 |
|---|---|
| `camera.py` | 針孔（焦距由 rig.json `camera.fov_v_deg`）+ 兩片壓克力（固定的 cover、跟著姿態轉的頂板）：平板只讓光線側移 t·(d_in/cosθ_in − d/cosθ)。`project`（點→像素，固定點迭代）、`backproject`（像素→頂板上某高度的平面，閉式）。`Sightline`：mj_ray 從鏡頭到球心，透明件（alpha<1）穿過，頂座、連桿會擋 |
| `sensor.py` | `CameraSpec`：120 fps、延遲 20 ms、0.3 px 雜訊（後兩者**假設**；`Trial` 要求 1 個主機 tick ≤ 延遲 < 濾波器歷史 0.15 s）。球還沒放上（停放）時幀沒有位置。plant 用真實姿態成像，主機用它「以為」的姿態反投影：`pose="command"`（自己的指令；平台的落後、`Plant.offset` 的水平誤差都看不到）或 `"true"`（編碼器 + FK 的上限） |
| `estimator.py` | 每軸 [p, v, b]（b：加速度偏差，吸收水平誤差、滾動阻力）；輸入 a = g 在頂板的切向分量/(1+k)，用主機預期的姿態。幀晚到時倒回曝光時刻更新、再用存下的輸入重播到現在（歷史 0.15 s） |
| `loop.py` | `Trial`：每個主機 tick 預測 → 策略（只看估計值）→ `plant.command`；幀到就更正；`events` 排程擾動 |

驗證（`uv run python -m balance.sensing` → `design/out/balance/sensing.{json,png}`；測試 `tests/test_balance_sensing.py`）：

| 對照 | 結果 |
|---|---|
| 視野邊緣、10° 側移 vs twin（`twin/camera.py` 另一套公式） | 1e-6 mm、相對 1e-9 |
| 傾斜頂板上投影→反投影 | < 1e-8 mm |
| 晚 20 ms 的幀 vs 準時的幀（合成數據） | 估計值與共變異數相同（< 1e-9） |
| 未建模的 400 mm/s² 推力 | 偏差 b 6 s 學到 ~90 %（白加速度允許量先吃掉大部分：`accel` 是 √PSD 300 mm/s^1.5，速度 σ 每 √s 長 300 mm/s，保守值） |
| 開迴路（頂板 ±1.5° 搖、高爾夫／乒乓球，pose=command） | 單幀 0.08 mm rms；濾波器「現在」的位置 0.115 mm、速度 3 mm/s rms；直接拿最新一幀當現在是 0.64–0.97 mm（[`process/134`](process/134-sensing.png)） |
| 遮擋與出畫（home，5 mm 格點） | r ≤ 120 mm 全部看得到；被擋從 r ≈ 120 起、只在三組頂座方向（±10° 寬，如 −150° 附近）；出畫從 r = 125 起 |

已知限制：球像取球心投影（實際擬合輪廓在視野邊緣偏 ~1 mm）；沒有動態模糊、曝光時間、滾動快門；延遲與像素雜訊待實測。
