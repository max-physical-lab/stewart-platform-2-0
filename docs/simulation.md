# 物理模型（MuJoCo）

`npm run build` 會一併產生 web/assets/stewart.xml 和 `web/assets/meshes/*.stl`，跟 `rig.json` 出自同一份 CAD。build 前會先在暫存目錄編譯模型，並確認 qpos0 時六個迴路都閉合（< 1e-6 mm），通過才寫檔。生成器是 `twin/mjcf.py`；每腿 home 時的關節角由 `twin/home.py` 算，質量由 `twin/mass.py` 算（密度與剛體模型 `twin/massmodel.py` 共用 `twin/materials.json`，經 `twin/materials.py`）。球平衡用的 plant 在 `plant/`，見〈球與平台〉。

## 識別後的機器（SIM）

emulator 與 SIM hub 的 plant 預設是識別後的機器：讀校準檔（store）裡已接受的幾何擬合（`host/emu/geomsim.py`，與 REAL 套用的是同一份，每次啟動讀取，不需匯出），沒有已接受的擬合就是 CAD。`--geometry cad`（emulator）改回 CAD。store 的 CAD 幾何戳記對不上現在的 `rig.json`，或背隙為負，載入就拒絕（`load_or_refuse` 說明該怎麼做），不會靜默用錯機器。

- `plant/identified.py` `overlay`：`kin/mech.py` `identified_rig` 的 body 位置、關節點與軸、螺栓 site 換成辨識後的值；質量與慣量仍是 CAD 的。
- `Plant(mech=, lash=)`：`host_ik` 是主機座標系的 IK（`kin/mech.py` `identified`）。`lash` 是每驅動器的背隙（弧度）：編碼器讀數 = 曲柄 − 背隙偏移，依頂板位姿每批更新（`Plant.sync_backlash`）。近似兩點：偏移在一批內固定、沒有死區遲滯；位姿無解時保留上一次的偏移。沒有 `mech` 而給 `lash`＝CAD 的腿加背隙（`host_ik` 是 CAD 的 reach 包 `LashIK`；`evals/perturb.py` 的 `lash` 旋鈕用它，並抽磁鐵，#306）；`crude` plant 不接受 `mech`。

## 拓撲

```
world ─A→ crank ─Rc→ crank_yoke ─R1→ rod ─Rr→ rod_yoke ─R2→ fork ─R3→ mount ●tip  ⇄ weld ⇄  ●up  plate（freejoint）
```

- 每腿完整的 6R 鏈，每個運動學剛體都是自己的 MJCF body（CAD 質量；位置與關節點見〈識別後的機器〉）；mount 由一條 site 對 site 的 `weld`（`bolt{i}`：mount 的 `tip{i}` 對頂板的 `up{i}`，6 列，solref `0.001 1` = 2 個步長）鎖在頂板上，就是頂座的螺栓。約束 36 列、nv 42。weld 只在 Rr∥R3（上萬向節 gimbal lock）時退化：動作空間內最近仍差 10.8°，layout home 38.78°（rig.json `home_Rr_vs_R3_deg`）。
- rod_yoke、fork、mount 各自隨自己的關節轉，每步就是一個 `mj_step`，沒有逐步的 Python，所以模型可以批次。MuJoCo 3.17.0 的批次 API 有兩個：`mujoco.batch`（`Batch(model, nsim)`，自己的執行緒池，結果與迴圈逐位元相同）與 `mujoco.rollout`（3.17 仍保留）。**本 repo 兩者都不用**：批次靠的是 plant/stepper.py 的 numba 核心在同一個 nogil 函式裡逐步呼叫 `mj_step`（`plant/multirate.py` 用 `mj_forwardSkip`，`plant/gate.py` 用 `mj_geomDistance`，皆經 llvmlite 按符號呼叫 libmujoco）。MJX 不行，見〈碰撞〉。
- 每個剛體都在 home 位置建立，所以 qpos0 就是閉合的。

## 慣例

| 項目 | 內容 |
|---|---|
| 單位 | m、kg、rad（STL 是 mm，由 `scale` 換算） |
| 座標系 | 世界座標 = STEP 座標，Z 朝上 |
| 剛體座標系 | 等於把 CAD 座標系搬到 home，所以網格維持 CAD 座標（識別後的機器只改 body、關節與 site 的位置，網格仍是 CAD 的） |
| 關節角 | joint `ref` 設成 home 角，因此 `A{i}`、`Rc{i}`、`R1{i}` 的 qpos 就等於 rig 的 q（主機 `space/tracked_platform.py` 的，頁面依它組 FK；frame 的 `q`（hwc/1 頂層，平鋪 36）就是直讀它，`plant/joints.py`） |
| plate 位姿 | 原點在平台中心，所以 `body('plate').xpos` = Tp·center |
| 控制 | `ctrl[i]`（actuator `crank{i}`）= 曲柄角，單位 rad，跟 IK（`space/tracked_platform.py` Report 的 `crank_deg`）相同（換成弧度） |
| 相機 | `eye` = rig.json 的 `camera`（位置、xyaxes、fovy = `fov_v_deg`），offscreen buffer 1280×960。跟 `twin.eye()` 一樣是針孔模型，不畫壓克力折射 |

```python
m = mujoco.MjModel.from_xml_path("web/assets/stewart.xml")
d = mujoco.MjData(m)
d.ctrl[:] = np.radians(crank_deg)  # Platform(rig).solve(pose).crank_deg（space/tracked_platform.py）
for _ in range(6000):
    mujoco.mj_step(m, d)  # 3 s
```

## 驗證（2026-10-17 CAD）

測試門檻（`tests/test_mjcf.py`）：關重力 < 1e-3 mm；開重力只測複合姿態，迴路間隙 < 0.05 mm；網格逐頂點比對 < 1e-3 mm；剛體旋轉 < 1e-6 rad。下表是實測值。做法：伺服目標設成主機 IK（`space/tracked_platform.py`）的曲柄角，模擬 3 s 後量測。測了 7 個姿態：heave +25／−18 mm（−25 已越過 R1 的 −20.3）、roll 10°、yaw 20°、x 20 mm，以及複合姿態 [15,−10,10,8,−6,12]。下表數值是 −18 改動前（−25 mm）量的，門檻測試在新姿態組上照跑。

| 條件 | 結果 |
|---|---|
| 關重力 | 平台上 6 個球心和 Tp·upper 的差 ≤ 1.0e-9 mm；crank、crank_yoke、rod、plate 的剛體位姿和主機 IK 一致 |
| 開重力（kp = 30） | 迴路間隙 ≤ 0.019 mm（隨 `twin/mjcf.py `WELD_SOLREF``）；球心下垂 0.08–0.24 mm、曲柄落後 ≤ 0.20°，主要是佔位伺服的 P 誤差（0.20° × 108.6 mm ≈ 0.38 mm 弧長上界，實測下垂較小），隨 kp 與佔位質量而變 |
| home 網格 | 76 個網格的世界座標頂點，全部落在主機 IK 算出的剛體變換上（誤差 < 1e-3 mm，STL 是 float32） |

## 佔位值與尚未建模的項目（不可據此下物理結論）

| 項目 | 現況 | 補齊條件 |
|---|---|---|
| 質量 | 識別後的機器仍用這份 CAD 質量。OCCT 體積 × `twin/materials.json` 的密度（剛體模型 `twin/massmodel.py` 讀同一份檔，`tests/test_balance_parts.py` 比對兩邊每個剛體 < 0.5 %）。列印件 = PLA 1.24 × 填充 0.5（零件的 infill；牆與上下層更密，實際等效密度偏高，要秤一個零件校正）；rod 與曲柄軸假設是鋁；608ZZ 軸承每顆 12 g（規格值）。目前結果：crank 42.2 g、crank_yoke 54.0 g、rod(+rod_yoke) 68.8 g、plate(+mounts+forks) 637.7 g，運動部件合計 1627.9 g（其中軸承 720 g） | 實秤零件後修改 `materials.json` |
| 不在 CAD 裡的東西 | 頂座螺栓、線材。608ZZ 軸承已由 build 裝入（`twin/bearings.py`：每腿 10 顆，[`process/128`](process/128-bearings-lower-joint.jpg)、[`129`](process/129-bearings-upper-joint.jpg)） | 秤重或查規格 |
| 致動器 | `stewart.xml` 本身仍是曲柄端的理想位置伺服（kp 30、kv 0.5，供 `test_mjcf` 驗運動學）；`plant/plant.py` 載入時換成擬合的 SERVO42D（`hw/servo.py`）＋ 1:16 皮帶（gear = η·N）；馬達已定 42D，擬合與逐資料集誤差見 `docs/mechanics.md` §2 | 帶齒輪箱＋曲柄重做步階與正弦（E4），改用 PID 時重擬（K6） |
| 驅動器的積分（Ki） | 擬合的串級只有比例（位置環 P → 速度環 P）：靜止時重力讓每個曲柄偏 g/K，K = η·N²·J0·KV·KP = 518 N·m/rad（`host/rules/dynamics.py` `stiffness`、`sag`）；yaw 38.75° 時 L1/3/5 偏 4.80e-4 rad，頂板 z −0.033 mm、yaw +0.009°，編碼器 FK 對上到 2e-6，另有 weld 軟度的 0.009 mm（`tests/test_sag_settled.py`：機器靜置後各軸與 pose + sag 的差，2026-12-01 felix 實測最大 8e-4 mm／deg；容差 0.01 是自設上限，不是量測得來）。**bench 定不出 Ki**：Ki = 0／10／100 三組步階（id3 raw）與 id3、n0 的串流共用 KI = c·Ki 一起擬合，c 從 3 到 13 誤差都相同（RMS 0.0796，比純 P 只少 0.2 %；有沒有積分，Ki = 0 與 Ki = 100 兩組誤差都是 0.120／0.100）：0.25–0.4 s 的步階窗看不到 τ ≈ 1 s 的積分；prot err39_decay 的殘差衰減（τ 0.8–1 s）要配死區／靜摩擦模型才解得開，這兩者都沒量 | 軸水平、臂上掛已知負載（E2／L1 的裝置），Ki = 0、10、100 各保持 ≥ 5 s，讀 0x39／0x31：Ki = 0 的靜差驗 KV·KP 的靜態剛度，Ki > 0 的衰減率（連同死區）定 Ki |
| 馬達轉矩上限（電壓） | 定功率 P/\|ω\|（加速 14.6 W、煞車 30.8 W，bench 擬合，預設）。dq 馬達模型（`hw/motor_dq.py`：規格書 R 1.575 Ω、L 3.0 mH、50 極對、3 A、弱磁；Kt 0.190 N·m/A 取 bench 1 A 的低速轉矩；上限 0.387 N·m）擬合 bench 的加速點得 **Vdc = 13.55 V**（RMS 2.5 %，`servo.json` 的 `dq`；規格書 Kt 0.235 得 11.8 V）；沒用到的煞車點低估 ~36 %（再生不在這個模型裡）。**機器預設 24 V**（使用者 2026-10-19，`MACHINE_VDC`）：plant 加速側換成 dq 上限表，煞車 = 擬合的 pbrk/|ω| × dq 煞車在 24 V 與 13.55 V 之比（只借模型的電壓敏感度；在 13.55 V 時與擬合在表的格點上逐位相同，格點間線性內插差 ~1e-5）；主機預算用 dq 上限從離開 A_MAX 到 1500 RPM 的定功率下包絡（27.6 W，`plan._power`）；`mech/rigid.py` 的設計變體也預設 24 V；`Plant(vdc=None)` 是 bench 的擬合上限（錄下的 JS 對照、`evals/validate.py` 對照用） 即時機器（host/session/simulate.py 的路徑，`Simulator.run`，現行預算）24 V：sway 峰值負載 0.96、飽和幀 0、峰值轉矩 0.371 N·m（抖動主導）、誤差 0.552 mm；fast 飽和幀 38.3 %、誤差 1.645 mm／0.876°、仍碰上限（13.55 V 時 sway 1.00、飽和幀 2.1 %；fast 54.9 %、1.685 mm／1.011°）；dq 13.55 V 與 bench 擬合的兩情境逐項相同（驗證） | bench 電源電壓（推定 12–14 V 級）；24 V 時 dq 給 770 / 1250 RPM 0.343 / 0.212 N·m，擬合的 0.181 / 0.111 |
| 1500 RPM 以上的速度環極限環（K8） | **不建模**：plant 照 dq 上限跑到任何轉速。bench（空載、12–14 V 級電源）：2000 RPM ±20 %（68 Hz）、3000 RPM ±25 %（28 Hz），頻率隨轉速降、電流越低越糟，id3 判讀為電壓飽和。主機上限因此取起點：`smooth_rpm` = 1500 × Vdc／bench 推定電壓（24 V：2657，**假設**起點隨電壓等比），`rpm_cap` 留 5 % = 2500 RPM；兩點數據（單一電源、空載）定不出負載下的頻率與幅度，所以不注入擾動 | servo42d-model L5：24 V、帶負載，F6 與 F5 串流掃 1500–3000 RPM，量極限環起點、幅度、頻率 |
| 反射慣量 | plant 把轉子、皮帶輪、皮帶的 N²·J 當 crank 關節的 armature（`hw/params.py`，與 `twin/massmodel.py` 的 `drive_inertia` 位元相同：3.07e-3 kg·m²，J0 128，`tests/test_balance_parts.py`） | J0 實測（`docs/mechanics.md` §6） |
| 阻尼 | `stewart.xml`：A 0.02、被動關節 1e-4 N·m·s/rad（佔位）；plant 全部歸零（驅動損失已在伺服擬合裡，關節摩擦未建模，與剛體模型相同） | 實機辨識 |
| 失能驅動的反驅 | 齒輪箱的乾摩擦撐住平台（#297）：`hw/params.py` `HOLD` = 0.35 N·m（曲柄端），用 MuJoCo 自己的 dof `frictionloss`（靜止撐得住負載、超過才滑，庫倫），只加在失能驅動的曲柄上（通電時的損失已在伺服擬合與 η 裡）；約束軟度 `HOLD_SOLREF`／`HOLD_SOLIMP`（MuJoCo 預設在撐住的負載下以 0.44 °/s 蠕動，現在 2e-4 °/s）。實測 2026-12-05 e5-1205b（REAL）：10 個姿態放開，每腿先因背隙一跳（≤ 4.9°，0.3 s 內結束）之後不動（蠕動 ≤ 7e-4 °/s）；撐住的最大重力矩 0.3463 N·m（yaw +15°），所以 HOLD 是**下界**取整（取 0.3463 時模擬在該姿態以 0.1 °/s 滑）：模擬會在實機可能仍撐住的姿態落下。背隙那一跳模擬裡沒有（背隙只在編碼器讀值，`sync_backlash`）。`DETENT`（步進定位力矩，每圈 200 個，以 N/η 折到曲柄）仍是佔位 0。接觸代理的驗證（`evals/collapse.py`、`evals/contacts.py`）用 `Plant(hold=0)` 的自由下墜，那是安全上的最壞情況 | 實際的撐住上限（加負載到滑動）、背隙那一跳 |
| 平台在腿上的晃動 | 編碼器看不到的彈性：腿的上端鎖在一塊「腳」上，平台用四根彈簧站在腳上（側移 x、y 各 4.0 N/mm，橫搖、俯仰各 33.6 N·m/rad，都過平台原點上方 26 mm；`plant/sway.py`）。REAL 12-25 量的：要求側移 1 mm，13.5 Hz 時平台真的走 3.6 mm、編碼器讀 0.8；傾斜在 20 Hz 附近響。這組彈簧解釋加速度計與陀螺儀 76 %／84 % 的能量（單看 x 94 %／96 %），剛體的平台只有 34 %／32 %。`Plant(give=None)` 是剛體的平台 | 上下與轉向仍和腿一樣硬：沒量 |
| 頂座鎖合軟度 | `weld` 的 solref `0.001 1`、solimp `0.99 0.999 0.001`（`twin/mjcf.py `WELD_SOLREF``、`WELD_SOLIMP`；MuJoCo 預設的 0.9／0.95 讓螺栓成了與驅動器串聯的彈簧：pose 0 靜載下平台位移的 31 %（驅動器單獨的 1.44 倍），近奇異姿態的下垂 9 倍（D：30 → 3.6 mm），`docs/impulse-singularity.md` §3；現在 3.9 %，plant 步 +1.6 %；決定開重力時的迴路間隙：靜止 < 0.01 mm；0.002 時 yaw 38.75° 斷電的靜止多沉 0.05 mm） | 需要時再調 |
| 關節極限 | `npm run space` 的 `space/constrain.py`（動作空間之後、平衡上限之前）把 `joint_limits.json` 封住的那一側寫成 `range`（R1 與 R2；R1 一側 ±25.66°、另一側 ±π；R2 −125.9…+125.7°；A、Rc、Rr、R3 自由），曲柄伺服的 `ctrlrange` = `motion_space.json` 的曲柄包絡（認證姿態與隨機樹（每棵各目標最佳的節點）上的曲柄角，連同在機器對稱（至多 6 個）下的像，再放寬 `CRANK_MARGIN` 10°：偶數腿 −152.0…+95.1°、奇數腿 −95.1…+152.0°；仍是搜尋的下界加餘量、不是證明，生成時沒用過的種子 30 棵隨機樹都到不了見過的範圍（最接近的差 6.35°；見過的極值來自認證的曲柄爬升，爬升本身是否收斂沒驗過，`mechanism.md`〈約束全貌〉的動作空間段）：曲柄關節沒有夥伴範圍，沒有便宜的嚴格上界；舊的包絡 L2 只到 +36.5°，可行的 +74° 會被夾；plant 關掉 `ctrllimited` 不受它夾，這是軟限位的來源，不可比可行指令窄，`tests/test_space_symmetry.py` 用另一個種子的隨機樹驗），`<custom><text name="motion_space">` 記簽章（`tests/test_constrain.py` 對照）。夥伴範圍只在指令層；Rr、R3 不設 range（它們的極限是零件接觸，由接觸代理擋） | — |
| 碰撞 | 指令層與物理分開：命令的間隙由動作空間在執行前認證（`host/safety/guard.py` → `space/runtime.py` → `space/`：numba 精確網格查詢（`space/nbmesh.py`），判定與查詢歷史無關）；物理只管沒人命令的運動（斷電、失能）。MuJoCo 的網格會被取凸包，所以不直接拿網格碰撞，而是用**接觸代理**（`twin/proxies.py`，group 3，contype／conaffinity 位元 DYN = 4：每個代理碰每個代理，見下）：每個代理是包住零件的凸形（零件網格頂點的凸包長大 PAD = 0.1 mm（網格弦差：真實曲面最多凸出頂點這麼多），由 `twin/outer.py` 以支撐平面圍成，與長大後的凸包相差 ≤ tol（Hausdorff；只沿面法向判會在尖角凸出 pad/sin(θ/2)，頂板細稜柱達 1.67 mm）；rod 是 Rr 軸上的膠囊（半徑 + PAD）；frame 的頂板不凸，拆成 40 個凸稜柱，凹弧處最多凸出 0.18 mm，L 形的牆各拆成 3 個，`twin/slab.py`；蓋板、mount 下板、馬達座、crank_yoke、end_plate_b、曲柄轂（`crank/hub`：斷電時撞上鄰腿連桿的 end_plate_b 與連桿本身）、齒輪箱輸出輪（`drive/gearbox/output`：4b4d1b18 的動作空間斷電時碰到鄰腿連桿的端板；現在與每個代理碰撞）各取凸包（凸包／零件體積 > 2 的零件 build 會拒絕，除非切開或標 `fat_ok`：crank_yoke 兩片 2.63× 留整塊；end_plate_b 2.40× 改切 3 塊（留整塊時在認證姿態與 leg 1 的馬達座互穿 1.07 mm，切後 ≥ 0.685 mm）；現在它們碰每個代理。motor_block 2.92×、rod_yoke 2.63× 依台階切）；**代理會提早相碰，這是設計**：每個代理比零件多長 PAD + 2·tol，兩個代理最多提早 `EARLY_MM` = 2·(PAD + 2·tol) 相碰；零件間隙比這小的對（同腿 `rod_yoke/clamp_a|b` × `mount/plate_lower` 設計間隙 0.287 mm）代理一定會碰，這是代理的保守量，不是錯（#298：曾用調 PAD 去分辨 0.287 mm，但網格弦差 0.1 mm、靜止接觸下陷 0.12 mm 與它同量級，兩頭不可能同時滿足）。`tests/test_contacts.py` `test_pairs_stay_apart_where_the_motion_space_reaches` 在零位、home 與每個認證姿態驗：零件（精確網格）不相交，且代理互壓不超過 `EARLY_MM`（超過代表零件相交或代理比規則胖）；靜止時代理互壓上限是 `plant/through.py` 的 `REST_MM`，測試不另設數字。代理互壓的上限（`SINK_MM`、靜止 `REST_MM`，`plant/through.py`）由 `evals/contacts.py` 驗。end_plate_a 不取整塊凸包，沿長軸等長切 3 塊（`Rule.split`，geom 名 `px_end_plate_a<i>.<k>`）：它是 60 × 22 × 5.4 mm 的折板，凸包是零件體積的 2.4 倍（5588 vs 2333 mm³），長大後的代理比零件多出 4.7 mm，在改版前的動作空間 pitch −36.6° 的認證姿態 (17.2, 47.0, 16.6, 0.9, −36.6, −23.1) 與馬達座末塊互穿 0.119 mm，網格相距 1.81 mm；切成 3 塊是零件的 1.67 倍（3885 mm³），4.7 mm 的超出沒了，認證姿態上同腿 end_plate_a 的各對 ≥ 0.36 mm（那時全部宣告的對 ≥ 0.21 mm；現在見上一個測試）；rod_yoke 每片夾板、fork 每半各取凸包（兩片共用一個凸包會填滿中間，正是鄰腿 yoke 穿過的地方：動作空間內一個網格相距 1.90 mm 的姿態，兩個代理互穿 0.01 mm；各自一個：1.65 mm），隨自己的關節轉；rod_yoke 的夾板沿 Rr 是 L 形，一個凸包填滿台階內角、頂座凸緣在改版前的動作空間 pitch 極值經過那裡（網格 0.345 mm，代理互穿 0.2 mm），所以在它自己垂直於 Rr 的每個面所在平面切成 8 塊，各自長大（`twin/cuts.py` `steps`：切面放在台階面空的那側 1 µm（依面的外法向），台階面與它下面的牆歸它圍住的那塊，過去那塊不會填回內角；切在面上的話切面就是面的浮點雜訊，取整曾讓 7 個切面全落在實料側 0.4 µm，臂那塊收進台階外緣、凸包大 22 %），`px_rod_yoke_a<i>.<k>`），測試驗證每個零件頂點都在代理內。**每個代理碰每個代理**（動態接觸，contype／conaffinity 位元 DYN；頂板圓柱也帶它），只排除設計上相連的：同一 body、父子 body（MuJoCo filterparent）、`<contact><exclude>` 的曲柄 × 自己的 drive（軸孔：曲柄轉軸穿過齒輪箱輸出輪，代理重疊 15.5 mm）、mount × 頂板、mount × mount（都 weld 在頂板上）；frame 與各腿 drive 的代理放在 world 下的靜態 body（`frame`、`drive<i>`），排除才能精確到腿（`<exclude>` 依 body id；同 weld、父子 weld 的過濾依 weld id）。每個不碰的 body 對都要有證明（`plant/through.py` `apart`）：剛性同體，或單一關節而模型把它限制在掃描表（`joint_limits.json`）封閉處；其餘一律碰撞，不准因為沒跑到而排除。以前只在宣告的 `<contact><pair>` 之間有接觸，哪些對要宣告由放開測試裡**見過**的接觸決定（483 對）：沒見過的對互相穿過——使用者在頁面上拖動斷電的機器，第 4、5 腿的曲柄、crank_yoke、連桿、端板交叉穿過（網格 d = 0，那些代理對沒宣告；`docs/process/385-legs-crossed-overview.jpg`、`docs/process/386-legs-crossed-crank-yokes.jpg`，[坑](pitfalls.md#contact-proxy-dynamic)）。現在 `evals/contacts.py`（按需執行，不在 `npm run space` 內）是**驗證**：只放開（`scenarios`，每組放開由 `evals/collapse.py` 跑到靜止），逐點交給精確網格碰撞器（`space/trajectory.py`，coal）：不同 MJCF 剛體的兩個零件網格相交時，包住它們的代理必須是模型會碰的（`plant/through.py` `collidable`，照 MuJoCo 的過濾規則重算）且在接觸中（`held`，`mj_geomDistance` ≤ 0），代理互壓不能超過 2 mm（`SINK_MM`；零件的相交不會更深，因為代理包住零件），靜止時不能超過 0.5 mm（`REST_MM`：接觸是軟的，機器自重下第 2 腿的 mount 下板壓在 rod_yoke 夾板上 0.26 mm；60 N 拖動最深約 1.6 mm；log 列出最深的壓入）；零件相交卻沒有代理包住就拒絕（加 `twin/proxies.py` 的規則）。通過才寫 `<text name="contacts">` = 動作空間簽章（`plant/fresh.py`）。成本（oscar，交錯 A/B）：plant 每步（多速率）放開 8.5 → 14.8 µs、靜置 7.9 → 11.6、拖動 15.1 → 16.9；`mj_step` 本身（原以已移除的 stepcost 工具量測，golf 平衡落下；移除於 3417ee799）46.2 µs，零件不碰時 24.4（broadphase 5.5、narrowphase 19 µs：home 時 31 248 個可碰的代理對裡 842 對包圍球重疊，最多的是各腿 drive × 自己的 rod、crank_yoke × drive、曲柄 × 鄰腿 drive、frame × 頂板，都不是剛性同體或單一關節，不能證明排除）。MJX 不行：它沒有動態 broadphase，每步算全部 31 248 對。驗證結果（動作空間 6bcf659f，`SEARCH`（`space/space.py`）改版前的記錄，現行 `SEARCH` 下尚未重跑）：236 種放開＋12 種拖動共 248 種全部通過（放開集合依動作空間的認證姿態與 `carried.json` 而定：較早的調查是 239 種）；代理最深壓入 1.44 mm（60 N 在 (−50, 86.6) mm 朝 (−0.5, 0.87) 拖動）；迴路最多開 0.25 mm（60 N 在 (50, 86.6) mm 拖動）；最低的靜止點 z −85.48（在 (0, 35.37, 40.83 mm, −27.77°, −0.02°, 0°) 斷電）；零位全部斷電落在 R1 頂點（`test_released_at_zero_it_lies_on_the_r1_vertex`）；靜止時最深 0.26 mm（第 2 腿 mount 下板壓在 rod_yoke 夾板，在 pitch −30° 斷電）。剛性同 R1 擋塊（solref 0.002 1），geom margin 0（`twin/proxies.py` `CONTACT`；代理已各自長大 PAD；MJX 不支援網格間的 margin），μ 0.3（**佔位**）。撞擊時接觸與 weld 都會讓 v·τ ≈ 0.5 mm（0.5 m/s × 2 ms），迴路約 50 ms 內合回；驗證拒絕開超過 1 mm 的。被動關節的阻尼是佔位的 1e-4 N·m·s/rad，248 種裡 22 種（全是放開）到 3 s 仍在擺（`npm run space` 的 log 逐一列出），所以只要求不穿透、迴路不開，不要求靜止。  | 摩擦實測 |
| rod_yoke、fork（原生剛體） | 各自是 MJCF body，隨自己的關節（Rr、R2、R3）轉，mount 以 weld 鎖在頂板上（見〈拓撲〉）；代理是每片夾板、每半的凸包，跟著轉。`test_pairs_stay_apart_where_the_motion_space_reaches` 把上萬向節的代理對和其他代理對一起驗（strict xfail，見上一列的例外） | — |
| 球撞頂板的切向（μ、e_x） | `hw/ball.py`：高爾夫 μ 0.18、e_x 0.1（Cross, Am. J. Phys. 70, 1093 (2002)：高爾夫球打在拋光花崗岩上，μ 是全程滑動的低角度彈跳平均，抓住時 e_x「約 0.1」）；乒乓 μ 0.25、e_x 0（Nakashima et al. 2010 的球桌定律，Conti et al. arXiv:2606.28805 (2026) 沿用：μ 0.25、抓到滾動為止）。頂板是 PMMA，不是花崗岩或球桌：**假設**相近（硬、光滑）。MuJoCo 接觸的靜摩擦 μ_s 0.4（佔位，≥ μ）：MuJoCo 只有一個係數，所以持續接觸中打滑（flick）以 μ_s 滑、不是 μ；μ_s 取 0.18 時高爾夫在平衡器的急動下微滑過多速率的 REST_S（細步 20 倍、Balance tick +6 %，`test_ball_state_follows_a_moving_plate` 超界），所以靜、動分開。 | [`bringup.md` §5](bringup.md#5-ball-restitution-and-friction-not-measured)：無自轉斜向投 θ 10–70°，邊緣相機讀進出的 v_n、v_t（自轉以畫線的球驗），每顆球擬合 μ、e_x |

馬達已定 SERVO42D；`stewart.xml` 本身的理想伺服只供運動學測試，力學結論一律用 plant（擬合的 42D）。開重力時 xml 理想伺服的力矩只是曲柄端、在佔位質量下的靜態保持力矩。

## 球與平台（`plant/`，球平衡的 plant）

`plant/model.py` 由 `stewart.xml`（MjSpec）建出控制器實際面對的機器，`plant/plant.py` 載入它編譯好的 `.mjb`（`plant/mjb.py`）（只有物理，沒有主機：驅動器收 F5、沒人下指令就停在零位）。主機與韌體在 `host/`，見下節「主機」：

| 項目 | 內容 |
|---|---|
| 驅動 | `hw/drive.py`：每顆一個虛擬 SERVO42D（`docs/hardware/servo42d-model.md` 與 protection bench 的實測行為）＝擬合的 vFOC 串級（`hw/servo.py`，DT 1e-4 s；MuJoCo 預設每 5 個 DT 一步，見〈多速率 plant〉）＋驅動器自己的邏輯：F5 經各自的延遲 td（lumped：擬合值 0.82 ms，bench 的 tick 相位），其他指令在服務時（0.65 ms）生效，依序；F5（跳脫中丟棄；F3 失能時也丟，假設）、F3 使能／失能（運轉中失能被拒；跳脫中使能無效；使能在現位、清掉的落後平移指令座標 Δ）、F7 約 0.1 s 煞停後保持（比它早送、還在延遲中的 F5 作廢：幀依到達順序生效，假設）、0x92 歸零（Δ = −0x39）、0x3D（解除跳脫旗標，1.32 s 後在現位自動使能、Δ 平移凍結的 0x39；+215–315 ms 失聰但照收）；監視器 0x9D（\|0x39\| 超過門檻持續 W → 失能、軸放鬆、0x39 凍結、**鎖存到 0x3D**）與 0x98（本顆沒有任何幀 → 現位硬停、保持使能、丟棄目標），各自一幀設定、都會回覆（`set_stall`、`set_silence`）：0x9D 寫進 flash，送出到回覆 5.4 ms（實測；模型裡是服務後 4.75 ms 回覆、加上一般回覆的 0.65 ms，這個拆法是 ASSUMED），期間不服務任何幀（照收、排隊，prot §5）；0x00 讀回（`stall_config`）；新驅動器出廠值是關（ASSUMED：每個 plant 的驅動器都是全新的，所以每次冷開機都要寫）；讀數 0x31／0x35（單圈絕對角，不受 0x92 與 Δ 影響）／0x39（= 實際 − 參考，目標領先時為負）。0x9D 在 W 之後再晚 `stall_lag` 跳脫（21 次跳脫擬合：從送出起 19.3 ms、RMS 10 ms，減掉擬合的 F5 td → 18.5 ms）。未建模（檔頭列出）：重新使能的 1.5–4° 抖動、讀數量化、0x98 比設定晚的約 2 ms、acc > 0 的超速追趕（K3）。兩種時序：lumped（驗證過的模型：F5 延遲 td、其他 SERVICE）；clocked（即時機器：幀從 `hw/can.py` 的匯流排到達後排隊，每顆自己的 0.995 ms tick 服務一幀（C1，讀取也算），F5 在送出後 td − 0.09 … td + 0.90 ms 生效（依 tick 相位，K7；同匯流排第二顆再晚 0.24 ms），0x3D 後失聰窗內不服務）。→ 馬達轉矩 J0·α → crank 關節（gear η·N）；轉子等的反射慣量是 armature。失能時沒有轉矩，曲柄由負載反驅（加上佔位的定位力矩與摩擦）。`Plant(powered=False)`：驅動器開機時失能（實機上電的狀態） |
| CAN | `hw/can.py` + 時鐘化的 drive（`clock`）：兩條 FDCAN + VP230（500 kbps，每條三顆：FDCAN2 = 腿 0–2 = ID 1–3 為 bus 0，FDCAN1 = 腿 3–5 = ID 4–6 為 bus 1；FDCAN3 不接驅動器，`firmware/g474/include/board.h`），幀長 = 位元填充後的精確位元數（`hw/can.py` `frame_bits`，與 G474 收端 `fw_can_bits` 同一計數，`tests/test_g474c_canbits.py` 逐幀核對；F5 122 bit 0.244 ms、讀取請求 66 bit 0.132 ms；每個讀取、設定各自一幀，位元組數照手冊：請求 2、0x31／0x35 回覆 8、0x3A／0x3E 回覆 3、0x00 讀 3 → 7、0x9D 7 → 3、0x98 6 → 3），同一條依序送（FIFO），兩條並行；回覆走同一條線。每顆馬達自己的時鐘：每 0.995 ms tick（±0.5 % 時脈偏差、相位隨機，ASSUMED 分佈）只服務一個本 ID 幀（C1，讀取也算；讀取的回覆在服務 tick 後 `REPLY_PROC` 0.202 ms 才上線（最短往返 0.55 ms 減請求與回覆兩段無填充的最短線上時間 63 + 111 bit；之前是 tick 當下，最短往返只有 0.38 ms）），F5 在服務 tick 後 dead = td − `BENCH_SERVE`（0.334 ms）才起步，所以送出到起步 td − 0.09 … td + 0.90 ms（依 tick 相位）。擬合的 td（0.82 ms）是 bench 那一個相位的值：bench 的 F5 都在 0x31 回覆後約 250 µs 送出、下一個回覆晚 1.75 ms（`raw/*steps*`、`track` 的時間戳；每個 F5 吃掉一個 tick），回覆在 tick 後 0.41 ms 離開（最短往返 0.55 − 請求 0.139 ms，全算處理時間是 ASSUMED）→ bench 的 F5 在送出後 0.334 ms 被服務；0x3D 後的失聰窗內不服務；等待服務的幀放在每顆的 RX FIFO（深 6：bench 依序服務過 6 幀深、更深沒測，上限 ASSUMED；滿了就丟最新到的那幀（ASSUMED：SERVO42D 用什麼 MCU、佇列怎麼丟，文件都沒寫；比照 bxCAN／FDCAN 非覆寫模式），線上照樣 ACK，驅動器看不到、也不算 0x98 的心跳（ASSUMED），`dropped` 計數；測試：10 個請求連發只服務前 6 個；800 Hz F5 + 100 Hz 讀取串流 2 s 一幀都沒丟）。即時 session 用時鐘化的 drive（`CMachine` 的 C 韌體走匯流排、讀取一問一答、最多一個未回請求）；其餘（validate、scenarios、JS 對照）保留集總延遲 td，結果逐位元不變（**未驗證**，同上）。匯流排負載的數字與公式只留在 `hardware/g474-delivery.md` §0.1（現行 `FW_FLAG_EVERY 5` 的值與量測方法也在那裡） |
| 球 | `hw/ball.py`：乒乓球（40 mm、2.7 g、薄殼 k≈0.66、e 0.87）、高爾夫球（42.67 mm、45.9 g、k 0.4、e 0.80）。撞擊的動摩擦 μ（高爾夫 0.18、乒乓 0.25）與切向恢復係數 e_x（0.1、0）只在事件映射（見〈撞擊的切向〉），MuJoCo 接觸（滾動、靜置）的靜摩擦 μ_s 0.4，滾阻（`plant/rolling.py`：靜止時有起動值 `roll_s`、滾動中 `roll`；高爾夫與乒乓兩者同為 2e-5 m；網球 0.98／0.6 mm，另有彈性段與不圓，見〈球的起動與滾阻〉）、扭轉 1e-4 m、空氣阻力 Cd 0.47 與自轉的 Magnus 升力（同 `hw/flight.py`）、剛性面上的 Hertz 接觸時間（乒乓 1.0 ms @ 8 m/s、高爾夫 0.45 ms @ 40 m/s，∝ v^−1/5）：除尺寸、質量外都是**佔位**，量測方法寫在模組檔頭 |
| 接觸 | 橢圓摩擦錐、condim 6；法向是線性彈簧阻尼（solref 直接式 −k, −b），阻尼比由 e 決定；1 m/s 以下固定 2000 rad/s（Balance 的落下逐位不變），2 m/s 以上剛度依接近速度鎖成 Hertz 接觸時間（下節）。球碰得到頂板圓柱、每個零件的接觸代理（`px_*`，球用位元 PARTS = 2，`plant/hit.py` 執行時開關；代理之間用 DYN = 4，常駐）與桌面（平面，在機器最低點：`Plant.table`）；代理與桌面只在球靠近機器、又不在頂板內側上方時才進碰撞（`plant/hit.py` `before`：那裡只碰得到頂板；常駐的話 37 個 body 進 broadphase，每步多 ~10 µs） |
| API | `f5(馬達角, speed, acc)`、`cranks()`（編碼器真值）、`take_load()`、`step()`/`advance(t)`、`pose()`、`place_ball(xy, height, v)`、`release_ball(p, v, spin)`（世界座標任意處放手：投球器）、`penetration()`、`ball_state()`（頂板座標：位置、相對頂板的速度與自轉）；mm、deg、s、rad/s。放球前球是「停放」的（無重量、無接觸），不會掉到頂板上。`mj_step` 後 MuJoCo 的剛體位姿還是積分前的，plant 讀狀態前先補算（`_sync`） |


驗證（測試 `tests/test_balance_plant.py`，量法在 `evals/validate.py`）：

| 對照 | 結果 |
|---|---|
| 主機串流同一串設定點，plant 與剛體模型（`mech/rigid.py`，獨立的閉鏈動力學）的平台位姿 | heave／tilt／sway／fast 繞 home（原本的振幅；兩邊都從零位靜止起跑、同一條 min-jerk 走到 home，`evals/validate.py` `rigid_trace`：零位 → home 那段也受同樣的 1 % 上限，heave z 0.0105 mm）最大差 ≤ 0.0153 mm、0.0040°（fast；其餘 ≤ 0.0108 mm、0.0023°；沒有任何關節碰到 range；[`process/172`](process/172-plant-vs-js-home.png)） |
| 頂板撐在 5°，球從中心以 30 mm/s 送出 vs g(sinθ − c_r cosθ)/(1+k) | 乒乓球 −0.51 %、高爾夫球 −0.49 %、圓的網球 −0.36 %（[`131`](process/131-ball-roll.png)） |
| 30 mm 落下的反彈 e | 乒乓球 0.878（設 0.87）、高爾夫球 0.783（設 0.80，頂板退讓）（[`132`](process/132-ball-bounce.png)） |
| 球靜置在水平頂板 1 s | 漂移 < 1e-4 mm |

已知限制：plant 沒有馬達以外的延遲；零件的接觸代理是長大 PAD 的凸包片（`twin/outer.py`），球撞到的是它不是網格；頂板是 6 mm 剛性圓柱。
- 零點誤差與延遲估計（P3.9，`tests/test_ident_latency.py`；sim 一次 shake 5 s，每腿 ±1° 零點誤差，真延遲 25 ms）：未修正的 τ 偏 +6 µs（σ 32 µs），用主機 trim 修正後 +10 µs（σ 24 µs）；零點對 τ 的影響低於雜訊，trim 的作用在 FK（腿的真角）。

### 高速撞擊（`plant/hit.py`；`uv run python -m evals.fidelity`）

投球器放手後的球可以是 Balance 落下（≤ 0.9 m/s）的幾十倍快：20 m 落下乒乓 8.6 m/s、高爾夫 18.2 m/s，終端速度乒乓 8.6、高爾夫 33.4 m/s。固定 2000 rad/s 的接觸彈簧與速度無關，33 m/s 的高爾夫球會壓進頂板 ~16 mm；真實的球是 Hertz 接觸，越快越短（τ ∝ v^−1/5）。做法：

- **剛度依接近速度鎖定**：每個沒接觸的步依接近速度選彈簧（1 m/s 以下 2000 rad/s，逐位不變；2 m/s 以上取 Hertz 的 τ(v)，之間幾何內插；阻尼比不變，所以 e 不變），接觸中沿用開始時的那一個。接近速度取法向：頂板內側上方是相對頂板（含它的 ω × r）沿頂板法向，桌面上兩步內是 |v_z|，其他（腿、連桿、緣下）取全速（擦過也加硬：保守）。
- **子步**：接觸時間不到 15 步就把 plant 步切成 k ≤ 8 個 mj_step（驅動器轉矩不變、空氣力每子步重算），只在球接近機器或桌面兩步行程內、在頂板內側上方時只在離頂面兩步內。
- **零件**：每個零件的接觸代理與桌面都碰得到；不可能碰到時（遠離機器、在頂板內側上方、停放）移出碰撞（常駐的話每步多 ~10 µs）。
- **自轉**：沒接觸時加 Magnus 升力（同 `hw/flight.py`）；接觸中不加。
- **空氣力自己算、不用 MuJoCo 的流體模型**（2026-10-19 量測：乒乓球帶自轉飛 0.3 s，MuJoCo `fluidshape ellipsoid` 把阻力與 Magnus 係數都擬合到 `hw/flight.py` 的定律，仍差 7.8 mm（擬合的 Cd 只剩一半，升力係數的尺度也不同）；plant 的空氣力與規劃器的 `fly` 差 < 0.5 mm）：規劃器與 plant 必須是同一個定律。投球解算器同理沒有用 `scipy.optimize.root`（慢 3–4 倍、沒有停滯／超速的拒絕：`host/world/launch.py` 檔頭）。

剛性面（桌面）上，設定值 e 乒乓 0.87、高爾夫 0.80（彈簧解析值 0.873、0.808）：

- 乒乓：v_in 0.91／3.08／8.93 m/s → e 0.879／0.874／0.878，接觸時間 1.563／1.206／0.972 ms，壓入 0.43／1.10／2.60 mm（彈簧解析：1.572／1.210／0.978 ms，0.43／1.11／2.60 mm）。
- 高爾夫：v_in 0.92／4.98／17.66／32.34 m/s → e 0.805／0.809／0.802／0.804，接觸時間 1.561／0.676／0.523／0.463 ms，壓入 0.41／0.97／2.66／4.30 mm（彈簧解析：1.575／0.683／0.530／0.470 ms，0.41／0.97／2.67／4.33 mm）。

通電、停在零位的頂板上 e 相同（乒乓 0.867–0.878、高爾夫 0.789–0.818），沒有一次穿透（球始終在頂面上方）；高爾夫 32 m/s 把頂板撞低 1.52 mm，驅動器飽和（load 1.0，17.7 m/s 起 ≥ 0.97）。零件：高爾夫 15 m/s 撞 rod 壓入 2.11 mm、以 7.7 m/s 彈開（連桿會動，吃掉動量），撞 rod_yoke 6.0 m/s，撞底座 `px_top_plate` e 0.80（12.0／15）；瞄準馬達座的球先擦到 crank_hub。測試：`tests/test_hit.py`（e、Hertz 時間、壓入、不穿透、零件、Magnus 對 `fly`、零件進出、桌面反彈、kernel 對 Python 逐位）。

成本（felix，`thread_time`，µs／plant 步，高爾夫、乒乓）：停放 33.2–34.2、34.2–35.6；靜置在頂板上 49.2–49.4、48.8–50.0；遠處飛行 37.1–37.9、32.9–33.1；撞擊窗（60 ms）3 m/s 37.2–39.4、34.9–39.5，9 m/s 44.2–47.0、39.9–42.3，18 m/s 50.5–50.6、42.8–46.0。零件移出與子步只在接觸時，成本與只碰頂板、固定彈簧的舊版持平。

### 撞擊的切向（`plant/impact.py`：事件映射）

MuJoCo 的軟接觸用 restitution 的阻尼 b = 2ζω 當摩擦列的參考加速度 −b·v_slip（摩擦沒有位置項，所以沒有切向彈簧）：每次觸板把接觸點滑動乘上 exp(−2πζ/√(1−ζ²))，與 ω、dt 無關——高爾夫去掉 36 %、乒乓 24 %。真實的球會抓住：滑動被停下並部分反轉（e_x = −滑動出／滑動入 ≈ +0.1–0.3，Cross, Physics Today 61(9) 84 (2008)），全程滑動的撞擊受 μ 限制。solreffriction 做不到（只有阻尼器不會反轉滑動）。

做法：球在頂板內側上方（球心在 RIN 內）、離開頂面、沿法向相對頂板接近 > V_EVENT 0.05 m/s、這一步會穿過間隙時，在那一步開始套 Routh–Coulomb：J_n = (1+e)|v_n|，切向衝量 P = −(1+e_x)·k/(1+k)·s，上限 μ·J_n（每單位質量；s 是接觸點相對頂板的滑動，含兩者的自轉）；球的速度 += P、自轉 += (−r n) × P/(k r²)，頂板在接觸點受 −m·P，平均分在接觸時間 π/ω_d 內（xfrc 逐子步加上、步後撤掉；一次放在一個子步是 12 µs、1–5 kN 的尖峰），球的 condim 降為 1（無摩擦：求解器只給法向）直到分離（間隙 > 0 且張開）或 2 個接觸時間。法向（e、Hertz 時間、頂板退讓）仍是 MuJoCo 的；低於 V_EVENT 的接觸（滾動、靜置、< 0.1 mm 的小跳）不變。頂板姿態取它的 free joint 的 qpos（xpos 落後一步：頂板以 0.3 m/s 下行時事件會早一步）。切向用剛性頂板（頂板的等效質量 ≫ 球）。

**Balance 不變**：MuJoCo 接觸的靜摩擦 μ_s 留 0.4（撞擊的動摩擦 μ 才是文獻值）。

已知限制：Hertz 的 τ_ref 是 ASSUMED；頂板與零件被當成剛性面算 τ（頂板是壓克力，實際會更長）；子步之間驅動器轉矩不變（≤ 0.1 ms）。

### 主機（`host/`）

唯一的控制器，模擬與實機共用；PC 與 STM32G474 之間傳曲柄角（IK 在 PC 上）。

| 模組 | 內容 |
|---|---|
| `machine.py` | USB 介面：`send(q)` 曲柄角（rad，IK 的 q[0]，零位 = 0）、`power(action)`（enable、release、stop、clear）、`status()` 每顆最近一次編碼器位置讀數（各自的時間、q，時間是 G474 自己的時鐘；附送出時刻 `now` 與 G474 對主機幀的最小偏移 `off`，主機以 NTP 的 θ = (off − 上行最小延遲)/2 換成自己的時間（`host/clock/model.py`；即時機器 seed 4、晶振偏 7 ppm：0.5 s 後誤差平均 −0.1 µs、最大 44 µs；lumped 的時鐘就是主機的，時間戳原樣）；速率由主機用每顆自己的兩次讀數與時間戳估，`host.Reading`）＋ 韌體狀態、每顆的狀態、故障訊息。驅動負載實機讀不到，只是 `CMachine.take_load()` 的模擬診斷，走 frame 的 `sim`。模擬機器是 `host/emu/cmachine.py` 的 `CMachine`：實機同一份 C 韌體（強化版）、六顆驅動器與 CAN 匯流排跑在 plant 上（E4，12-01 取代 Python 韌體）。通電的 plant 是開過機的機器（`boot()`：夾具扶在零位、CONFIG 後 Enable），沒通電的落下後 `configure()` 在原地冷開機（照 §6），主機只拿出廠校準（`calibrate_host`：磁鐵的零點誤差），開機讀到之前不知道任何位置（`status()` 的 q、t 是 NaN，主機視為 `lost`（沒有原點；控制頁顯示 booting），frame 的 q／qd／qTarget 送 null）；`set_zero`、`level(roll, pitch)` 設主機看不到的編碼器零點誤差（開機前才有效：磁鐵隨它動） |
| `host/emu/cmachine.py` | 模擬機器：實機同一份 C 韌體核心（`firmware/g474/core`，強化版；行為的規格在 [`controller-g474.md`](hardware/controller-g474.md) §3–§6 與 [`g474-delivery.md`](hardware/g474-delivery.md)），經 `host/emu/applib.py` 的 ctypes 綁定，在 `host/emu/world.py` 的六顆驅動器模型與 CAN 匯流排上跑，plant 是 `plant/plant.py`。行程內、自己的時間（`runner.py` 步進）；`boot()`／`configure()`、`calibrate_host`、`set_zero`／`level` 見 `machine.py` 一列 |
| `host.py` | 每 tick（800 Hz）：模式給設定點 → 每腿都要能閉合，否則保持上一個設定點並標 `unreachable` → 曲柄角（每 tick 不做幾何安全檢查：網格查詢一次 36 ms。安全在下指令前認證：串流目標走牆 `host/safety/wallgate.py`，Go、Script 回 home、way out 走 `host/safety/guard.py`／`host/safety/certify.py`，Balance 的傾斜受 home 認證的上限限制）（`kin/crank.py`，每腿依名稱保持零位的分支，與 `space/tracked_platform.py` 相同）。存最近 0.15 s 的設定點（`ticks`，`host/session/heard.py`），供晚到的相機幀查「曝光當時的頂板姿態」（`belief`；沒有 tick 說那一刻的設定點時，用送給 daemon 的目標推算，連同離最近的 tick 多遠一起給；這種幀計入 `unposed`）；編碼器讀數各自依速度外推到現在（`measured`）。模式：`Hold`、`Follow`（腳本軌跡原樣串流）、`Balance`、`Motion`。電源：機器不是 on 時不問模式，設定點跟著編碼器（送出的曲柄角 = 讀數，被韌體忽略）；每次轉成 on 就以量到的姿態 `Hold`（`resynced` 計數），不從舊目標跳過去。編碼器讀數沒有任何姿態對得上（FK 從上一個姿態、再從零位都不收斂）→ `lost`：只由 tick 判定，曲柄凍結在失去的那一刻，模式與 Enable 都被拒，找回來時以那裡 `Hold` |
| `modes.py` | `Balance`：相機 → 濾波器 → 平衡器（下兩節），圍繞 `base` 平衡（即時機器 = `motion_space.json` 的 home（`home.pose`，數值只看該檔）；零位的傾斜錐遠小於 home；平衡器的輸出是相對零位的平移與傾角，加上 base 的平移） |
| `dynamics.py` | 主機自己的動力學模型（同一份 `stewart.xml`，驅動慣量當 armature，無球）：樹（nv 42）的 M、bias 經 36 列 weld 約束（每腿位置 3 列 + 轉角 3 列：R_a·R_bᵀ 的四元數向量部 ×2·sign(w)）精確化約到曲柄座標，T = [I; X]，Jc_o·X = −Jc_a（LU，奇異時 lstsq），h 的 J̇c·v 用 `mj_jacDot`（含轉動部）；Jq 由 T 的頂板列換成姿態率。`place` 先從目前的被動關節、失敗再從 qpos0 做批次 Gauss–Newton（正規方程，退化時 pinv），被動關節以 arctan2 歸位：3000 個隨機遠跳、144 組動作空間極值間的跳躍全部閉合。對 `mech/dynamics.py`（另一套推導，`tests/test_rigid_model_match.py` 釘住：相對誤差 M ≤ 1.7e-3、g ≤ 2.6e-3、h ≤ 2.5e-3、Jq < 1e-4；2026-12-01 felix 實測最大 M 1.64e-3、g 2.52e-3、h 2.45e-3、Jq 7e-11）；felix 308 µs／次（含 qd 377 µs），串流 REFRESH 8 ms 內 |
| `plan.py`、`streambudget.py` | `plan_move`：直線 min-jerk，T_min 由轉速（`Dynamics.rpm_max`：主機參數，預設 2500 RPM＝`hw/servo.py` `rpm_cap`）與轉矩（含 F5 階梯抖動，佔上限 0.8）閉式求得。抖動 = KV·KP·ω·(1/rate + spread)/2：軸以迴路頻寬跟著，α_cmd 回應參考離它多遠；均勻送達時帶寬是一步 ω/rate（集總驅動器實測 112 對 109.5）。實際上幀經過 USB、G474 的送達（2026-10-19 起鎖每顆驅動器自己的 tick、5 tick 送 4，目標取主機軌跡在該幀保持中點的值：`fw_send.c`、[`hardware/g474-delivery.md`](hardware/g474-delivery.md)）、CAN 匯流排、各顆驅動器的 tick（讀取也佔 tick），參考值的陳舊度一直在變；手算各項會重複又漏算，所以 spread **在模擬機器上量**（`host/session/delivery.py` → web/assets/delivery.json，`npm run delivery`）：1 Hz yaw 掃到 ~330 RPM，3 組驅動器時脈抽樣 × 16 個 G474 相位各 2.5 s（48 次；只有 1 組 × 8 相位時峰值落在相位之間，少 2 %），漣波 = α_cmd 減它的 20 ms 平均（5 ms 平均會把時序拍出的 50–200 Hz 藏掉），取最差一次的峰值：48 次 196–199（馬達 rad/s² 每 rad/s，均勻步距 109.5 的 1.8 倍；空檔的兩 tick 保持，理論 KV·KP·tick = 174；與相位無關）→ spread 1.02 ms；驅動器碰到上限的一次會被拒絕（α 被截斷會讀低）；任何時序、CAN、驅動器服務、量測協定或伺服參數改了，資產即過期、拒用；USB 偶發延遲（LATE、PC tick 晚、掉幀，假設 1e-3/幀）不在內：疊起來的幀讓驅動器飽和一兩個 tick（舊預算 T 0.301 s 時，一次 LATE 讓移動到負載 0.98）。全是**假設**的時序，實機幀到達沒量過。效果（24 V、轉速上限 2500 RPM；均勻步距時 W 848 RPM、T 0.118 s）：串流 W 580 RPM，測試移動 T 0.156 s（兩者都被抖動綁住，轉速上限 1500 → 2500 不改變它們）；即時測試用量測沒用過的時脈抽樣（seed 4）在最差相位跑。`StreamBudget`：串流濾波器在當下姿態的關節空間預算：W、C，每腿加速度餘量 = W 處上限的一半 − 重力，濾波器限制的是伺服追趕的**峰值**而非穩態 A·a（`catch_up`：參考加速度階躍後 α_cmd(t) = H(t)·α_ss，H = V·diag(y_k)·Vᵀ，在馬達端慣量矩陣 Jr = per_torque·M/N 的模態上逐一閉式解；F5 acc = 0 時驅動器的 ṙ = 0，FF 不作用。峰值是穩態的 1.38–1.67 倍（`tests/test_catch_up.py`，2026-12-01 felix 實測：home 與動作空間各極值姿態；內部點沒掃，不是整個工作空間的極值）；六顆擬合伺服的實跑與 H(t) 差在 rtol 0.01 內（同檔）；有它時快速滑桿的峰值負載 0.68（沒有時 0.85 > 0.8；均勻步距抖動、12 V 時量） |
| `setpoint.py`、`setpoint_kernel.py` | 串流濾波器（臨界阻尼二階，加速度、速度依預算等比縮放）；每 tick 的純量算術是 numba 核心（`setpoint_kernel.py`，與 numpy 版逐位元相同：`A·u` 與 `(y∘c)·Vᵀ` 照 Accelerate BLAS 的加總順序手寫，`tests/test_setpoint_kernel.py` 釘住；800 Hz 下每 tick 55 → 6 µs），剩下的成本是每 REFRESH（8 ms）一次的 `StreamBudget.at`（~315 µs，約 48 µs／tick）；移動（`host/served/realmove.py`，認證經 `host/safety/guard.py` 的 `move`）：`move(start, target, speed)`（靜止才接受），move 結束交給濾波器，串流命令在移動中以原速度接手 |
| `runner.py` | 主機 + 模擬機器 + 相機跑在 plant 的時鐘上：擾動 → 主機 tick（若到期，同一步送出）→ 一步 → 收到的幀；有 `link`（`host/link/usb.py`，即時 session）時主機依 PC 自己抖動的時程 tick，曲柄角經 USB 管線到機器，讀到的是 G474 最後送出、已到達的狀態；沒有 link（lumped、驗證）照舊：同一步送到、讀機器的現況。模擬器停住（餓死、SIGSTOP）時，主機的連線時間停在世界 + `AHEAD`，見 architecture.md「主機端時間」；實機不會凍結。 |
| `host/link/usb.py` | PC ↔ G474 的 USB 連線與 PC 的 tick（即時 session 預設開、模擬組裝時由 `host/session/siminproc.py` 的 `assemble` 從 seed 抽；驗證類的 lumped 執行不用，結果不變）：兩個方向各一條依序的管線（bulk 端點），一幀在送出後 0.125 ms + U(0, 1 ms) 到（USB FS 等自己的 1 ms 幀），不會超車；每幀 1e-3 機率晚 1–5 ms（PC 沒輪到寫：後面的幀一起等）、1e-4 機率遺失；G474 每個 F5 計時器 tick 回報一次讀數（主機用已到達的最新一份）；PC 的 tick 偏離時程 σ 30 µs，1e-3 機率晚 0.3–2 ms。**數字全部 ASSUMED**（PC、作業系統、G474 的 USB 堆疊都還沒定）。亂數成塊預抽，沒有東西到期的步不做事。PC tick 落在 plant 的 0.1 ms 步格上（σ 30 µs 實際上量化成整步）；晚超過一個週期的 tick，下一個在下一步補上（不跳 tick）。G474 的 mode／power 檢查與 frame 的電源狀態仍直接讀機器（沒經過 link，差 ~1–4 ms）。測試：順序、延遲下限、晚到與遺失比例、tick 抖動、管線同種子同結果、上行每 tick 一份回報、主機讀數的年齡上限；沒有 link 時走原本的程式路徑。 |
| `host/served/reallive.py` | 即時 session（hub 的 session，`--machine emu` 或 `real:<dev>`）：一個行程擁有機器，頁面、腳本與 agent 都是它的客戶端；包 `host/served/realsession.py`（連線、主機 tick、電源規則），其 Stop（`host/served/realstops.py` 的 StopQueue）與驅動模式（`drive`、`_watch`）同在該類別內。emu 的機器是 `host/emu/emulator.py` 子行程（pty），real 是 G474。行程內組裝同一台模擬機器（給測試與 `host/session/simtrial.py` 用）是 `host/session/siminproc.py` 的 `assemble`。|
| `host/safety/`（包：`guard.py`、`wallgate.py`、`wayout.py`、`certify.py` 等，見 `host/safety/__init__.py`） | 幾何安全：操作者送的目標先在運動空間（`space/runtime.py` → `space/`，同一個行程內）認證才執行。串流一步 1.2 ms（安靜的 P 核，p99 1.4 ms；有負載時 5–9 ms；FAST 牆：網格只用下界，它放行的網格測試必放行；主行程裡的執行緒 `host/safety/wallgate.py`，結果每塊輪詢；以前只看運動學 1.27 ms，串流停點 12 % 名目互穿：`docs/architecture.md`〈一道牆〉），含網格的 20 mm move 0.31 s，每 tick 查不起，所以在執行前認證：串流目標從上一個認證點走直線，被牆擋住時沿牆一次一軸滑（`space/project.py` `slide`，每個轉角是一個依序交給主機的認證點）（進 Stream 時從主機的 setpoint 起算，含 move 中途切入；setpoint 必須在 FAST 牆內；不在時（剛 Enable、塌在零件上、停在極限後下垂）先走下面的脫困，只走到第一個 FAST 牆內的樣本（不繞行，見 `host/safety/wayout.py`），途中送來的串流目標只留最新一個（frame 的 `target` 就是它），進到空間後從那裡串流過去；設定點還在牆外移動（脫困途中）時，背景認證下選 Stream、Balance、Script 一律拒絕，不在 session 執行緒上就地走第二條脫困；同一個模式再選一次不取消它的進場、不丟保留的目標）（運動學：關節範圍，R1 範圍已含掃出的零件接觸），到不了就停在走得到的地方並回報原因；Move 在 Go 時以 FAST 牆（與串流、滑桿同一道）認證整條直線，離開就拒絕（判定只看這條線本身，與之前查過什麼無關：`space/probe.py`）；起點在空間外（冷機躺在 R1 擋塊上、放開後塌在零件上）時是「脫困」：目標要在空間內；從起點沿直線每 0.15 mm／0.15° 取樣名目幾何（`Space.report`，無誤差球），起點貼著的零件對（≤ 0.01 mm；實機上 FK 誤差還可能顯示略為互穿）最遲在起點之後第 2 個樣本離開（零件最多移 ~1 mm；或還在離開：每個樣本至少淺 0.01 mm、從未深於 0.25 mm、最多 40 個樣本，因為模擬機器陷進所靠的零件 0.18 mm、R1 0.49°），這之前也不能比它到目前最淺的時候更深（report 的 d 有號：互穿時 −d 是深度，`space/depth.py`，進棘輪，一壓就拒絕；但它是下界、只在淺時單調，所以 2 個樣本的上界留著）、之後不能再碰，其他零件對一碰（≤ 0.001 mm）就拒絕；不能有新的間隙不足或關節越界（margin 邊緣 0.01 mm／0.002° 內的雜訊除外，之後就不能再長）、每一項都不能比它到目前最好的值差超過 0.01 mm／0.002°（量測雜訊；棘輪，不會一步步累積；新出現的那一項沒有這份容差），直到某個樣本連誤差球都在空間內，其後整段照一般 move 認證（`host/safety/wayout.py`；取樣之間 ASSUMED：零件每段最多移 ~0.5 mm；誤差帶內只保證名目幾何變好）。每個樣本 ~0.18 s（`report` 要求每對的最近點），所以脫困要幾秒到十幾秒；即時伺服器在背景認證（`host/safety/certify.py`：在常駐子行程裡走（`host/base/worker.py`：自有 collider、kernel 先編好，default QoS（以前 utility：負載 30–50、plant 只剩 0.23 倍即時的 felix 上，脫困停在 8 % 好幾分鐘；脫困時總有人在等、機器只是靜止，所以改 default），沉默上限 120 s（子行程 120 s 沒說任何話才算卡住；walk 每 1 % 回報一次進度，所以長的 walk 不會被切，#416；`host/session/policy.py` `CERTIFY_S = 120.0`，釘住：`tests/test_certify_limit.py`，`host/served/realscripts.py` 的 `LIMIT = CERTIFY_S`，felix 無負載 4–19 s；暫停與沒人看時不計），超過就以卡住拒絕、後面排隊的指令照常處理，排隊中的串流目標只留最新一個；換模式、Script、Stop、Release 取消時工作立即丟掉（拒絕送給所有頁面：模式是每頁共有的），後面的指令同一輪處理，子行程在下個樣本停下，卡在一個查詢超過 5 s（`GRACE`）就重啟子行程，排在它後面的呼叫交給新的；子行程的閘是它輪詢的共享旗標（mp.Event 的 set 會無限期等每個停住的子行程醒來，子行程停住時被殺，伺服器的 event loop 就永遠卡住）；還沒開始走時 `certifying.stage` 說它在等什麼（建置中、paused、前一個呼叫；等著時被取消的呼叫直接略過，不再停在 starting）；以前在執行緒上，coal 查詢持有 GIL，plant 只剩約 40 % 速度）；主機照常 tick、畫面照送（`certifying` 帶階段與百分比）、機器停在原地，Stop／Release 立即生效），測試與錄製則就地認證；實機主機也不能在 tick 上這樣做；直線把它壓得更緊時（felix 部署的塌落：直線回 home 讓 L1 crank_yoke 一直壓著 rod），先沿缺口的梯度離開所靠的零件（`host/safety/escape.py`：每 4 個樣本解一次 LP，同一條規則判每個樣本），朝目標離不開就朝 home；進入空間後再繞到目標（直線、一次一組軸、或經 home，網格上逐段認證），路點逐一停駐走完（`host/rules/plan.py` `plan_path`）；實測冷機 → home 1.5 s、yaw 塌落 → home 7.5 s、部署的塌落 → home 14–19 s（7 個路點），冷機 → (z −19, yaw 25) 朝目標會壓回 L1 的 R1 擋塊，改朝 home 離開再經 home 過去（以前被拒）。以前起點會被吸到「從零位直線走得到的最近點」再認證，真正走的那段（塌落時前 8 %，L0 × L1 rod_yoke 間隙 < 1.8 mm）沒驗；腳本由 tests/test_space_assets.py 認證（host/session/scenarios.py 釘成同一份），開頭回 home 的直線在 Run 時像 Move 一樣認證，Balance 進場回 home 的直線亦同（move 在自己的一個平台上認證，被拒時串流的游標與 limit 不動）；平衡器繞樞軸傾斜的包絡依球認證過（`motion_space.json` 的 `home.balance`，`docs/mechanism.md`），Balance 的傾角上限 = min(規格 12°, 該球的上限)（`Plant.tilt_cap`，樞軸對不上就拒絕）。plant 的 MJCF 必須是同一個運動空間（signature）；`Plant` 另外拒絕：接觸沒有為這個運動空間驗過的（`plant/fresh.py`：`<text name="contacts">` 由 `evals/contacts.py` 在 `npm run space` 的最後一步、放開與拖動都沒有零件互穿才寫；驗證本身與它之前的認證用 `surveyed=False`）、`motion_space.json` 不等於旁邊 rig、catalog、joint_limits 現在算出的簽章（`space/signature.py`，只讀 JSON ~10 ms；SEARCH、CLEAR、ERR 動過卻沒重算）、`servo.json` 的 dq 擬合用的馬達常數與 `hw/motor_dq.py` 不同。串流整形在兩個認證點之間不是直線（ASSUMED 在 margin 內）；這層之下的網是驅動器的 0x9D：曲柄被送進擋塊會失速跳脫（實測：roll 30° 的 move 讓 L4 落後 5.3 rad 馬達角，202 ms 後跳脫） |
| `host/session/hostframe.py`、`host/served/realframe.py` | 頁面與 session 的協議（命令、回覆、hello、frame）。主機告訴頁面的：hello（`balance.{target, tiltMax}`、頂層 `judge.{settle, landed_mm, dwell, arm_mm, wait_s, bounce_mm}`（每台機器都送，來自 `hw/drop.py` `judge_table`，settle／landed_mm／dwell 與 `evals/scenarios.py` 同一份門檻，其餘三個是接球頁的階段門檻；實機 Balance 沒有球來源，所以不判接球）、`sim.{k, drop, throw, launch}`（`launch` = `host/world/pitch.py` `launch_table`：投球的滑桿範圍與包絡）：`drop` = `hw/drop.py` 抽過的方形內切圓（r ≤ 60 mm、高 10–40 mm；速度各分量 ±v/√2 ≈ ±141 mm/s，|v| 達約 200 mm/s，`hw/drop.py:26-27`，v = 200），只是投球的標籤；`throw`：最後一投；`you` 由 `server.py` 補上）與 frame：`host`（實機主機會回報的：編碼器 FK、setpoint、目標 `target` 與設定它的頁 `targetBy`、估計值、電源 `power {state, drives, fault}`、串流被運動空間截住的原因 `limit`、Balance 時相機最後一幀 `cam {t, px}` 與傾角上限 `tiltMax`（換球後以它為準）)與 `sim`（真實頂板姿態、球、驅動負載、`k`、rt） |
| `server.py` | aiohttp：靜態 web/（no-cache）、`/ws` 即時 session（伺服器啟動就建好（`make_app(prewarm=True)`；冷建構在 oscar 低電量模式 ~18 s：兩次 1.5 s 落下、運動空間的網格）；沒有頁面連著、或使用者按了 Pause 時停住（`hwc.serve.gate`），重新整理或新頁面接回同一台機器，不再重建；所有頁面看同一台機器，各有 id）、`/runs/` 錄製。每個請求先過 `hwc.serve.access`：本機（loopback）一律放行，其他裝置要列在 `SP2_ALLOW`（否則 403）；Host 必須是這台的名字且 Origin 要相符（擋 DNS rebinding）；命令裡的 NaN 拒收；寫給某頁的佇列超過 6144 位元組（`hwc.serve.app` `BACKLOG`）就跳過該頁的幀；fatal 時關掉所有連線，頁面自動重連到新 session |
| `hwc.serve.gate`（`admit` 在 `host/session/policy.py`） | 即時 session 跑不跑：沒頁面看（`watched`）或使用者的 Pause（`{type: sim, action: pause, on}`，所有頁面看到 frame 的 `paused`）任一成立就停。session 執行緒在 Condition 上等（不醒：實測暫停中有頁面連著，主機 30 s 0.00 s CPU，頁面 3 s 0 次 rAF），背景的 way-out 認證在下一個取樣點等；狀態原封不動，Resume 立刻從同一刻接著跑。暫停時只收 timescale、Stop、Release、停 script（Resume 時、模擬時間前套用），其餘拒絕；停住前送出一幀說明已暫停（`still`，頁面加入時補送、不會被 backlog 丟掉）。每次改變記版本：停住前做事期間又 Resume＋Pause，會再看一次 |
| `scenarios.py` | 情境（行程內的腳本，`SCENARIOS`；Script 模式：先 min-jerk 回主機的 home（`motion_space.json` 的 home，`Plant.home`；Run 時像 Move 一樣認證這段直線），再以回程的終點為中心跑軌跡（偏移量）；push 類的擾動是資料 `(wrench, t0, t1)`，腳本開始時就排定在 plant 時鐘上，停止腳本即取消；世界座標，不隨頂板轉） |
| `world.py`、`pitch.py`、`launch.py` | 模擬世界的手（實機上是人做的事，主機只看到效果）：球的 place／drop／throw／flick／push／remove，以及腳本的推力排程。投球是一次放手（世界座標的球心、速度、自轉），直接給或瞄準：落點、高度、方位、距離，加上速度（平飛／lob）、仰角、飛行時間、頂點其一，`launch.py` 用 `hw/flight.py` 的模型（阻力、Magnus）批次 Newton 解出（每次迭代一次 `fly`；速度夾在 80 m/s、殘差停滯或非有限即停，回傳實際飛過最好的那一投）。不問主機接不接得住：只拒絕非物理的輸入（非有限、> 80 m/s、> 30 m 高／遠、桌面下、在零件裡 > 1 mm、解不出）。DROP 只當標籤（`verified`）。投出時廣播 `{type: throw}`（含主機預測的自由飛行弧與落點），`preview` 只回給問的頁。球的底部到過桌面 5 mm 內就算離開機器（自上次看起的最低點 `hits[2]`，kernel 每步記：在兩塊 chunk 之間從桌面彈起的球也看得到；停放；Balance 時報 error） |
| `disturb.py`、`kinds.py`、`dstream.py`、`response.py` | 世界的外力（實機上來自外面，主機只看到效果；下節）：`{type: sim, action: disturb, kind: drag|rotate|hit, …}`／`stream`。三個種類與欄位、上限、拒絕（`Refused`）在 `kinds.py`，球與串流在 `dstream.py`，每個事件的回應在 `response.py`，frame 的 `sim.disturb` 給頁面畫 |
| `host/session/simtrial.py` | 平衡試驗的模擬側：`Trial` 與 `fit_lag`（平台的傾斜延遲，給 `Balance.lag`）。`Trial` 的細節見下方〈相機與估測〉表。與 `host/safety/trialmeter.py` 的 `Trial` 是兩個類別。 |
| `host/safety/trialmeter.py` | 一次有界的模式運行（真機或模擬機，`Trial`：模式、時限、記錄名）的取樣（`Meter`，只存摘要）與判定（`verdict`，依 `host/safety/ladder.py` 的檢查）；純函式，不做 I/O、不自帶時鐘。 |

FK（`kin/crank.py` `forward`）：Newton，Jacobian 是解析式：隱式微分腿方程 a·cosθ + b·sinθ = k（`kin/crankkernel.py` `fill_jacobian`），與中央差分相對差 < 1e-7（`tests/test_crankkernel.py`）。無快取、無 chord：`forward` 只依 (q, guess)，同輸入同位元（`test_forward_is_a_function_of_q_and_guess_only`）。曲柄解、Jacobian、Newton 迭代是 numba 核心（`kin/crankkernel.py`）；曲柄解逐位元等於原 numpy（`tests/test_crankkernel.py`）。零點出發的 Newton 迭代次數 4.0 平均（FD 與解析式相同）。

### 外部擾動（`plant/loads.py`、`host/world/disturb.py`）

世界對機器的外力，用來挑戰與驗證穩定性；不是主機的東西（`host/world/world.py` 的球之外的另一隻手）。

- **施加**：plant 每步的外力在步進核心裡加總（`loads.total`，Python 參考 `Plant.step_py` 逐位元一致）：4 個 profile 槽，每槽一張列表（F、M，每 K 步一列、零階保持），作用在頂板上固定的一點（頂板座標；F、M 取世界或頂板座標），和 `Plant.wrench` 合成一個對頂板原點的力螺旋，寫進頂板剛體的 `xfrc_applied`（力，與對質心的力矩；MuJoCo 的標準外力入口，MJX／RL 程式直接可用），不另呼叫 `mj_applyFT`。profile 表是自己的：MuJoCo／Playground 的隨機外力是每回合一個樣本，這裡要的是逐位元重播的時間序列（核心內、沒有逐步 Python，並有回應指標讀的計量器）。每步只多一個 4 槽的迴圈：felix（負載 ~30，雜訊 ±20 %）plant 步中位數 47 µs（加入前）／48（閒置）／43（三槽都在作用），即時 session ≥ 1.3 模擬秒／CPU 秒。
- **三個動作**（`host/world/kinds.py`）：**拖**（`drag`，持續力，頂板上的一點或球，沿手的方向，上限 60 N）、**轉**（`rotate`，持續力偶，繞頂板中心的 z 軸，上限 3 N·m）、**打**（`hit`，衝量，頂板向下或球水平，上限 2.5 N·s，半正弦脈衝 2 ms）。拖與轉由頁面即時送位準（`{action: stream, vec}`，`id` 省略 = 最新的一條，`end` 結束，靜默超過 `TTL` 1 s 自動結束）；打是一次性的。其餘（階躍、配重、正弦、chirp、風、桌搖、配方別名、原語）已刪除，plant 的底座加速度與配重機制（負載模組與 `load` 剛體）一併移除（#450）。
- **頁面的手**（`web/control/disturb/gesture.js`）：點板或球 = 打（按得越久越重，環填滿，上限 `HIT`）、在板或球上拖 = 拖（力 ∝ 拖長）、轉 = 繞板心掃過的角度（四分之一圈 = 滿格）；事後 Disturb 卡顯示「Hit 0.08 N·s @ (90, −30)」與 copy as command（`phrase`）。
- **回應**（`host/world/response.py`）：峰值偏差（mm、°）、settle（從擾動結束到最後一次離開帶：0.1 mm／0.05° 或擾動前 1.5 倍的基線；Balance 看球回到目標 5 mm 內；放著不拿的拖看它停下的偏差附近）、驅動轉矩佔比與是否飽和、韌體故障（0x9D、0x3E）、球的去向、是否留在動作空間（真實姿態、關節與網格 margin，不含操作誤差球）。即時 session 在模擬時鐘上每 2.5 ms 取樣：主機 tick 第一次越過 SAMPLE 的整數倍時（`runner.on_tick`，在該 tick 設新設定點之前，與舊的 `runner.at` 事件同位置：偏差減去的是上一個 tick 的設定點；主機本來就要回 Python 的那一步，不另開事件），取樣時刻只依模擬時間，與回應何時開始無關；一次讀一次姿態。frame 取走的驅動器負載峰值（`take_load` 會歸零）帶到下一次取樣。網格檢查每秒一次（每次 ~12–25 ms），交給 certify worker（`host/served/certjobs.py` 的 `Walks`，工作行程啟動時暖好，暖不起來只警告），session 執行緒不跑網格查詢（原本建好後第一次檢查 219 ms，之後每秒 12–13 ms）；答案晚到不擋回應結束，但要等到：worker 還在建或在走脫困時，回應要等答案（牆鐘最多 60 s）；等不到或失敗，`inSpace` 維持已知的、`survived` 為 null（未知不算存活，頁面顯示 ?）。快照不存在途中的檢查（Future 不能 pickle）：還原後重問。

### 步進核心與配對閘門

即時 session 的成本幾乎都在 plant 步，所以每步的 Python 全部移進 numba（`Plant(fast=True)` 是預設；`Plant(fast=False)` 保留原本的 Python 路徑當參考）。物理與模型語意不變，每一層都對參考逐位比對：

| 層 | 內容 | 對參考 |
|---|---|---|
| 驅動器（`plant/kernel.py`、`bank.py`） | 六顆 Drive + 伺服改成陣列（`DriveBank`；`DriveView` 保留 Drive 的全部介面）；同樣的 IEEE 運算、同樣的順序（Python 的 min／max 語意照抄），參數照 `servo.py` 從 `servo.json` 讀（`kernel.pack`：擬合值加 dq 上限的加速／煞車表，查表與 `servo.ceiling` 同一套運算；`tests/test_stepper.py` 驗 24 V 表與 bench 的 P/\|ω\| 兩條路），`Drive` 自己推出的延遲（clocked 的 dead、0x9D 的 lag）向一顆參考 `Drive` 取 | 逐位相同（`tests/test_bank.py`：每種幀的隨機 fuzz、bench 案例重跑） |
| plant 步（`plant/stepper.py`，由 `plant/stepbind.py` 呼叫） | 讀曲柄、驅動器、被動軸、阻力、外力（`xfrc_applied`）、`mj_step` 在同一個 nogil 函式（MuJoCo 的 C 函式經 llvmlite 載入同一份 libmujoco、numba `ExternalFunction` 直接呼叫）；非 F5 幀的 Python callback 由核心交回，同一步從那顆驅動器接續 | 逐位相同（`tests/test_stepper.py`） |
| 批次（`host/session/runner.py` `_idle`） | 主機 tick、事件、USB、韌體（`idle_until`）、相機都沒到期的步一次交給核心；每個門檻照原本那個檢查的比較式 | 即時 session 逐位相同（`tests/test_batch_parity.py`：兩次移動與回位後的 qpos、qvel、act、warmstart、各驅動器狀態、韌體狀態、setpoint；frame 不在內） |
| 配對閘門（`plant/gate.py`；代理為動態接觸、模型沒有宣告的對，閘門不作用） | 幾何體 g 從上次量測起最多移動 D_g = Σ\|Δq_j\|·R_jg（R_jg 與姿態無關：j 的軸到它下面第一個關節錨點的距離，加錨點到錨點、到幾何中心的連桿長，加 rbound；以前是沿樹的偏移總和，最大 2.8 m，機器才 < 0.3 m），一對的距離最多少 D_g1 + D_g2；量到的距離（`mj_geomDistance`）減掉它仍 > margin + gap + 1e-5 m 時，margin 設成 −(rbound1 + rbound2)，MuJoCo 自己的包圍球過濾就在 narrowphase 前丟掉這對。累加的界走到門檻時，先用兩件自量測以來的實際位移重新認證（量測時的姿態對 MuJoCo 最後算的姿態：\|Δ中心\| + rbound·‖ΔR‖₂，加這一步的 D；累加的是路徑長，平台來回一趟就花掉一趟，腿上每個鉸鏈還疊在一起），過不了才重量；量完要撐得過 LIFE = 5 步（照這一步的速度）才關，否則開著 RECHECK 步。Python 自己碰撞模型前（`Plant._forward`）全部打開 | 接觸相同，所以逐位相同（`tests/test_gate.py`）。 |
| 不找機器自身的接觸（`plant/apart.py`；`evals/scenarios.py`、`ident/sim.py` 用，槌擊除外） | 在認證的動作空間內零件互不相碰，而找這些接觸佔 `mj_step` 一半以上（1 600 個代理）：拿掉代理彼此的 DYN 位元，球的接觸照舊；同樣的位元（`tests/test_apart.py`）。不是假設：每 8 個主機 tick（10 ms）在狀態的副本上找一次，一碰到就停（`Touching`；balance 試驗改以完整接觸從頭重跑並記錄）；兩次之間開始又結束的碰觸看不到 |
| 進入核心（`host/session/runner.py`、`plant/stepbind.py`） | runner 的 Python 步與其後的批次合成一次核心呼叫（`force`：該步的韌體已跑，先走這步，再照門檻續走；步後的相機只在門檻擋下時才有事）；`steps` 直接呼叫已編譯的 overload（numba 的 dispatcher 每次呼叫都重判全部參數的型別（量時 73 個）：oscar 負載下 12 對 8 µs） | 同上 | 剩下的：閘門後的核心 plant 步幾乎全是 `mj_step`（驅動器 4 %、阻力 5 %），大頭是約束（Newton，nefc ~42；負載下 43 µs，narrowphase 從 49 µs 降到幾乎沒有）。不改結果的選項都量過，全部更慢（felix，對基準的成本倍數）：稠密 Jacobian 1.06、稀疏 1.37、關 island 1.07、關 midphase 1.21、2／4 執行緒 ~40（一步太小）、libccd 1.30；改結果的也沒有更快：關 warmstart 1.09（軌跡差 4.6e-8）、tolerance 1e-6 1.21（1.9e-4）、CG 1.17（1.1e-5）。solver 選項在核心上重量（felix，有電、golf 停放、從 home 串流 1 s 擺動，三輪輪流）：Newton 每步 1 次就收斂（沒有接觸時只剩 weld，代價是二次的，Newton 一步精確），所以 iterations 3、ls_iterations 5、tolerance 1e-6／1e-4 逐位不變，成本 0.87–1.13（負載 55–126 的雜訊內）；noslip 3（0.96–1.20）、關 warmstart（0.97–0.99，差 1e-13 mm）、pyramidal 錐（1.04–1.11；改變球的滾動）也都沒有更快：剩下的是那一次的 Hessian 分解，選項碰不到。把頂板鎖成 mount0 的子剛體（拿掉頂板的自由關節與 bolt0：nv 48 → 42、nefc 36 → 30）plant 步便宜 12 %，平台在 20–38 mm、5–8° 的擺動裡和 weld 版差 ≤ 9 µm、0.002°，但球的接觸變了：接觸點的切向滑動中位 0.07 → 7.8 mm/s（最大 0.23 → 13.3）、互穿 0.1 → 0.5 µm，`test_ball_state_follows_a_moving_plate` 不過。頂板掛在一條腿的開鏈末端，接觸在樹裡看到的頂板輕得多，直接式 solref 的剛度在加速度空間，等於接觸變軟；把 weld 版的 `body_invweight0`／`dof_invweight0` 搬過去沒有用。所以沒做。代理的容差也不再是槓桿：閘門後 narrowphase 幾乎不跑（不閘 78 µs → 50 µs），只有零件真的靠近（放開、落下）時才算。tick 其餘（Python 韌體時 ~19 %）：E4 後韌體與 CAN 是 C 核心，即時 session 的 RTF 從 2.64 降為約 1.66（12-01 量，oscar）；主機 IK 5 %、相機。

風險：核心直接呼叫 `mj_step`，MuJoCo 的 `mju_error`（例如模擬發散）不經 Python 綁定的錯誤處理，行程會中止而不是丟 `FatalError`（未實測）。numba 快取的戳記含每個核心模組整個 import 閉包的雜湊（`source/jitcache.py`：任何被內嵌的模組一改就重編，仍在跑舊碼的行程存下的快取別的行程不會讀到）；乾淨 checkout 第一次編譯在負載 ~99 的 felix 約 2 分鐘，之後讀快取。

### 多速率 plant（`plant/multirate.py`、`plant/macro.py`）

plant 的步長 1e-4 s 只是因為 SERVO42D 在那裡擬合；MuJoCo 的剛體、weld（solref 1 ms = 5e-4 的 2 步：`stewart.xml` 本來就是 5e-4 設計的）、機器的接觸對（2 ms）在 5e-4 都解得開，而 `mj_step` 佔核心步的九成。所以**驅動器留在 DT、MuJoCo 每 K = 5 個 DT 一步**（`plant/plant.py` `MACRO_DEFAULT`；`SP2_MACRO=1` 或 `Plant(macro=1)` 回到單速率，逐位與舊版相同；`fast=False` 的 Python 參考永遠是單速率）。1e-3 沒做：weld 會被 refsafe 夾到 2 ms（本表〈佔位值〉：斷電多沉 0.05 mm），省下的只剩 ~20 µs／tick。

**耦合怎麼選**。共模擬的兩種標準作法（Gear & Wells 1984 的多速率分割；Kübler & Schiehlen 2000、Arnold 2007、Schweizer et al. 2015 的介面 Jacobian 耦合）：(1) 零階保持轉矩：MuJoCo 一大步、驅動器在這一大步裡看到的是保持住的軸狀態——等於把 kp 450、kv 389 /s 的串級改成 2 kHz 取樣加半步延遲（ω_n·H ≈ 0.2，相位少約 6°，阻尼比從 0.47 掉），改的正是擬合出來的那個迴路；(2) 轉子慣量留在 MuJoCo（armature），電氣與控制器在快的那邊——但控制器要 10 kHz 的軸狀態，仍然要有人在大步裡推出軸。所以取 (2) 的形式加介面 Jacobian：大步裡每根曲柄在**整台機器的線性化響應**上前進，
q̈ = b + A·(τ − τ̄) + A_w·(w − w̄)，τ = η·N·J0·α + (N/η)·被動力矩（曲柄廣義力）、w = 頂板的 xfrc，
A = ∂q̈_crank/∂τ_crank（6×6，含 armature、平台、weld、接觸：對角 ~250 rad/s²/(N·m)，只算 armature 是 325）、A_w = ∂q̈_crank/∂w（6×6），由 MuJoCo 自己的加速度階段做有限差分（`mj_forwardSkip` 從速度階段，~4 µs 一欄，13 次 + 一次還原，每 4 ms 一次；不動 warmstart，所以全細步時逐位不變）；b、τ̄、w̄ 是上一個 MuJoCo 步的曲柄加速度與力。驅動器每個 DT 讀預測的軸（半隱式 Euler，同 MuJoCo 的積分器），大步結束 MuJoCo 用這一大步的**平均**轉矩、被動力、外力（各曲柄的衝量精確；外力每個 DT 照常計量）走 K·DT，它的狀態取代預測（corrector；`Plant.mr.stats()` 記差距：擺動與 tap 下最大 1–2e-3 馬達 rad、RMS 1–2e-4）。

**事件式細化**（`ball_coarse`，每個大步開始時判）：球離任何東西都遠（`hit.near`，兩個大步的行程）、在頂板內側上方而沒碰到，或**靜置**在板上——在板上、法向相對速度 < 5 cm/s 持續 3 ms（撞擊的法向速度只在接觸時間的一小段經過 0）、接觸點滑動 < 5 mm/s（頂板被敲得比摩擦能帶動的還快時，接觸要重新解析）——才走大步；其他（邊緣、零件、桌面、撞擊）走一個 DT，就是原本的單速率步（`hit.py` 的子步一起）。靜置的接觸不需要撞擊的 PER_CONTACT 步，只要彈簧穩：ω·h ≤ 0.34（5e-4 的大步裡 3 個 `mj_step`）。量過：0.5 時在搖擺頂板上滾的球滑動 2.6 % 速度、1.0 時 6 %，單速率 0.18 %，0.34 時 0.20 %（`test_ball_state_follows_a_moving_plate` 的門檻 2 %）。把靜置接觸的阻尼調高（ζ 0.5／1）試過：讀數更糟或發散，沒用。

**靜止時不步進**（#794，`multirate.py` `still`／`hold`）。模擬沒在動時大步照算驅動器，但省掉 `mj_step`：連續 200 個大步（0.1 s）速度、作用力與板載重都沒變（加速度以累積出的速度變化判，不看 qacc：省步後第一步的 weld 修正雜訊有 1–3e-3），之後每 20 個大步只步一個（10 ms）來複查；省掉的步裡位置仍以現有速度前進（斷電驅動器在軟摩擦上的蠕動 4.4e-5 rad/s 照走），速度全在 1e-5 rad/s 以下才不動（那是剛性約束的雜訊，積進去會讓 weld 漂、複查時讀到假加速度）。任何指令、力、接觸或球的變化在下一個大步就恢復步進，軌跡與從沒停過的機器差 < 2e-6（`tests/test_multirate.py` 三條）。

**讀與寫**。大步裡 `d` 是大步開始時的狀態（落後 ≤ 0.4 ms）：`cranks()` 回預測的軸（編碼器的真值）；`view()`（`pose()`、`ball_state()`、相機、`host/world/readout.py`）把 d 依它的速度推到現在（再加上一步的加速度試過：靜置接觸以彈簧週期振，讀數更糟）；直接讀 `p.d` 的（頁面的 frame）看到 ≤ 0.4 ms 前的狀態。軌跡與核心怎麼被分段呼叫、與誰讀都無關（`tests/test_multirate.py`）。Python 寫狀態前先 `flush()`（把未完成的大步依已有的 DT 走完）：放球、丟球、kick、收球、丟球的保存與還原（`host/world/world.py`）、配重、`set_j0`；`snapshot()` 也先 flush；`restore()`／`_forward()` 開新的大步、A 重量。

### 相機與估測（主機看到的球）

| 模組 | 內容 |
|---|---|
| `hw/camera.py` | 針孔（焦距由 rig.json `camera.fov_v_deg`）+ 兩片壓克力（固定的 cover、跟著姿態轉的頂板）：平板只讓光線側移 t·(d_in/cosθ_in − d/cosθ)。`project`（點→像素，固定點迭代）、`backproject`（像素→頂板上某高度的平面，閉式）。`Sightline`：mj_ray 從鏡頭到球心，打物理模型自己的幾何（每件零件的凸接觸代理 `twin/proxies.py` 與腿的基本形）；動板與 cover（`SEE_THROUGH`）和 alpha 0 的桌面穿過。不載視覺網格（group 2，模型 97 % 的面；另立的視線模型曾佔每個 hub +229 MB，#790）：對照網格 36,000 條視線，代理不會看見網格擋住的球，多擋 0.2 %（`tests/test_visual.py`） |
| `plant/sensor.py` | 模擬機器上的相機。`CameraSpec`：球的影像流（`ball_stream`）120 fps、延遲 24.6 ms、0.07 px 雜訊（後兩者**實測**，REAL 12-25 的 20 次：曝光到主機的中位每次 24.6–25.1 ms，95% 的幀最多 26.3 ms；靜止的球每軸散佈 0.014–0.046 mm，40 軸中有一軸 0.089，1 px 是 0.33 mm），畫面在 8 ms 一趟的 USB 傳輸結束時到達（`wire`；延遲是平均值）；標記的影像流是另一種相機模式，仍是假設的 20 ms、0.3 px（`host/session/simtrial.py` 的 `Trial` 要求 1 個主機 tick ≤ 延遲 < 濾波器歷史 0.15 s）。即時 session 的相機自己跑時脈（`Sensor.drawn`）：雜訊種子與第一次曝光的相位（一幀內）從 session 的 rng 抽，與驅動器、G474 的時脈同源；試驗（`Trial`）照舊傳自己的種子、相位 0。球還沒放上（停放）時幀沒有像素。用真實姿態成像，幀只帶像素；反投影是主機的事（`host/session/modes.py`），用它「以為」的姿態：`Host.pose_at(t)`（唯一的信念：當時生效的設定點往前 `LAG` 4 ms，即平台實際所在——驅動器跟隨設定點落後 ~4 ms；編碼器零點誤差看不到；原本另有 `command` 信念〔設定點本身，領先平台 4 ms〕，已於 #1341 移除） |
| `control/estimator.py` | 位置、速度、那一處的拉力、板的水平、滾阻、增益，以及看偏（球不是每一面都一樣時，球心被看到哪裡）；拉力與看偏隨滾過的路程變；另估球自己的拉力 `heavy`（重心偏一邊，跟著球轉：`h' = (z×v/r)×h`，加速度多 `h_x, h_y`，精確旋轉不淡化，過程雜訊只給垂直軸自轉與撞擊滑移；換球或被手拿過就忘記，靜止時保留）；輸入 a = g 在頂板的切向分量/(1+k)，用主機預期的姿態。幀晚到時倒回曝光時刻更新、再用存下的輸入重播到現在（歷史 0.15 s） |
| `host/session/simtrial.py` | `Trial`（平衡試驗，見上表）：主機（Balance 模式：每 tick 預測 → 策略（只看估計值）→ 設定點；幀到就反投影、更正）＋ 模擬機器 ＋ 相機，跑在 plant 的時鐘上（`host/session/runner.py`）；`events` 排程擾動，`level` 設零位水平誤差；`base` 是平衡的中心（≠ 0 時先像即時機器一樣以半速 min-jerk 從零位移過去，期間相機與濾波器照跑，`t_base` 到達）。機器沒在 on（stopped、fault、off）或姿態未知（lost）時主機不要姿態，但幀照來：濾波器以主機的 setpoint（沒在 on 時是編碼器讀到的姿態，lost 時是最後一個）預測到幀的時間（`host/session/modes.py`）；曾因此在接觸撞擊後崩潰（幀比濾波器新） |

驗證（測試 `tests/test_balance_sensing.py`）：

| 對照 | 結果 |
|---|---|
| 視野邊緣、10° 側移 vs twin（`twin/camera.py` 另一套公式） | 1e-6 mm、相對 1e-9 |
| 傾斜頂板上投影→反投影 | < 1e-8 mm |
| 晚 20 ms 的幀 vs 準時的幀（合成數據） | 估計值與共變異數相同（< 1e-9） |
| 未建模的 400 mm/s² 推力（`accel` 300） | 偏差 b 6 s 學到 ~90 %（`accel` 是白加速度的 √PSD，mm/s^1.5：速度 σ 每 √s 長這麼多；越大 b 學得越慢） |
| 開迴路（頂板 ±1.5° 搖、高爾夫／乒乓球；#1341 前的量測，當時用 command 信念，現在只有 lagged） | 單幀 0.08 mm rms；濾波器「現在」的位置 0.20 mm、速度 6.8 mm/s rms；直接拿最新一幀當現在是 0.64–0.97 mm（延遲補償 ~4×）。`accel` 300 時是 0.115 mm、3 mm/s（[`process/134`](process/134-sensing.png)，當時的預設），預設改 1000 是為了閉迴路（下節） |
| 遮擋與出畫（零位，5 mm 格點） | r ≤ 120 mm 全部看得到；被擋從 r ≈ 120 起、只在三組頂座方向（±10° 寬，如 −150° 附近）；出畫從 r = 125 起 |

已知限制：球像取球心投影（實際擬合輪廓在視野邊緣偏 ~1 mm）；沒有動態模糊、曝光時間、滾動快門。

REAL 的球相機（12-24 的 a–m 十三卷，中位與範圍）對 `CameraSpec`：相機每 8.33 ms 曝光一張，畫面到主機要等當時那趟 USB 傳輸結束（`wire`，8 ms），所以到達間隔是 23 次 8.0 ms 加一次 16.3 ms，每 0.2 秒一輪；兩邊的主機都把它還原成相機自己的均勻節拍（`hw/beat.py`，#2117），曝光到主機 24.6 ms（24.3–25.4，單卷 95 百分位 25.6–31.3；SIM 24.6），像素雜訊（對前後各 4 幀的二次曲線，每軸含離群值的 rms）慢於 600 px/s 0.22–0.25 px（0.06–1.16；SIM 0.07，是球靜止時兩次跳動之間的散佈，REAL 其餘的是跳動，#2019，SIM 沒有），更快時 1.1 px（0.7–2.5，含曲線跟不上的部分）。簡化迴路裡把延遲加到 45 ms 或缺幀加到 30%，盤面擺動仍在 0.6° 以下，所以 SIM 不缺幀。

### SIM 與 REAL 的相機欄位（錄製檔的 `frame` 事件，#423）

兩台機器的 tape 用同一個事件、同樣的欄位（只加不改：`sp2.tape/1`、`hwc.run/1` 不變；沒有這些欄位的舊 tape 照讀）：`{type: frame, t_ready, t_exp, px, pose, simulated}`。`px` ＝ 棋盤角點在各自 ChArUco id 的像素（`(N_IDS, 2)`，看不到或沒印的是 null）；`pose` ＝ 這一幀帶的頂板姿態（mm、deg，主機座標）；`simulated` ＝ 是否為模擬機器的。讀它們只有一條路：`RunLog.from_tape` 的 `frame_t`／`frame_px`／`frame_pose`／`frame_simulated`（錄的也只有一條：`tapeout.write_run`）。

| | REAL | SIM |
|---|---|---|
| 來源 | camd 的偵測，經主機唯一讀它的 `VisionStream`（`host/camera/visionstream.py`）；錄製在它的 `tap` 掛一個接收器（`ServedRecording.cam_tap`），不另開讀取器 | 存檔時由 `host/served/simcam.py` 在 certify worker 補：不在 tick 上 |
| `px` | camd 的原始角點像素 | 理想虛擬相機：孿生在曝光時刻的姿態，過視覺校正投影棋盤的印刷角點（無雜訊，取到 1e-4 px） |
| `pose` | 判定子（`VisionWork.judge`）從像素給的頂板姿態；擬合 > `TRUST_PX` 或沒定出就是 null | 編碼器讀數（含 trim）在曝光時刻內插，過 SIM hub 驅動的那組腿（有辨識檔（`host/emu/geomsim.py`）用辨識腿，否則 CAD）的 FK |
| `t_ready`／`t_exp` | 抵達與曝光（link s；曝光＝抵達 − τ，τ 在 `meta.camera.tau_s`） | 模擬相機的幀時間；曝光為真值 |
| `simulated` | false | true |
| `meta.camera` | `{source: camd, tau_s, tau_sd_s}`；超過 `CAM_MAX` 的幀計在 `meta.camera_dropped` | `{source: simulated, model: store \| cad, legs, frames, corners}` |

虛擬相機的模型：校正檔有已接受的幾何辨識（`sense.board`）就用它的鏡頭（含畸變）、相機外參、棋盤的 map 與 place（`host/sense/board.py` `VisionBoard`）；沒有就用 CAD 的相機（rig 的針孔加兩片壓克力）與印刷的棋盤。帶球的幀保留球的像素（一列），只補 `pose`。SIM hub 要有相機規格（`SP2_CAMERA=emu`）才有幀；REAL 要 camd 在跑且 `VisionCal` 的 stream 在跑（hub 啟動就跑）。

**已知缺口**（虛擬相機不是真相機）：沒有校正以外的鏡頭畸變（校正檔沒有的畸變項就沒有）、沒有動態模糊與曝光時間、沒有像素雜訊、沒有頂座對棋盤的遮擋；`pose` 是編碼器的 FK，不含平台在腿上的晃動（球感受得到，見〈佔位值與尚未建模的項目〉的晃動一列）。REAL 的 `pose` 只有判定子放行的幀；camd 偵測率（≤ 15 Hz）遠低於 SIM 的 120 fps，兩邊逐幀比對要以 `t_exp` 對齊內插。

### SIM 與 REAL 的 IMU 欄位（錄製檔的 `aux` 事件，#423）

兩台機器的錄製檔都保留 ESP32-C3 經 G474 AUX 送上來的原始行（`{type: aux, t, seq, text}`，`text` 是 `imu …` 樣本或 `ok imu …` 量程回答；心跳 `ESP,…` 不留）。SIM 的行來自模擬的 ESP（`host/emu/espwire.py`，經同一條韌體 AUX 隧道），REAL 的來自真的 ESP，同一個 `Heard` 接收器。讀回一律走 `host/tapes/imutape.py`：每行以 `host/sense/imumount.py` `parse` 在當下的量程解析（起點是 `meta.imu_cfg`，之後每個 `ok imu` 回答換量程）。

- IMU 串流由 daemon 一直開在 200 Hz（`rtcore/crates/sp2-daemon/src/imu_range.rs`），錄製只收行，不開也不關。
- 大小：200 Hz 樣本約 28.6 B/行（gzip 舊 tape 上量的；MCAP 較大，全部 tape 約 1.65 倍），即 5.7 kB/s；心跳 50 行/s 原本約 0.6 kB/s，已不留。AUX_MAX（30,000 行）＝ 200 Hz 的 150 s；130 s 的錄製放得下。
- 缺口（EspWire 的理想感測器）：沒有刻度、零偏、安裝誤差、濾波與 6.4 ms 延遲；白雜訊照 MPU-6500 的 0.002 g、0.02 °/s。

### 外部相機（頂板邊緣三顆，`plant/cameras.py`）

三顆相機裝在移動頂板的邊緣、隨板動（世界位姿 = 曝光時刻真頂板 × 安裝；主機用它相信的頂板還原射線），每顆一條射線進 `plant/cameras.py` 的濾波器（`ray`，Joseph 更新，晚到的觀測倒回重放，不用未來資訊）。未模擬：時脈偏差、曝光時間與動態模糊、時間戳同步誤差（模組文件逐項列出）。

### 平衡器（`control/balancer.py`）

律與模型的規格只在 `control/balancer.py` 模組文件（唯一來源）；本節只記結論與數字。量測來源與捨棄的路見 [`balance-limits.md`](balance-limits.md)。

| 項目 | 內容 |
|---|---|
| 模型 | 每軸 dp/dt = v、dv/dt = a + b，a 是傾斜給球的加速度（控制器的狀態，不是直接輸入）。a 跟隨命令狀態 x1：dx1/dt = ω(u − x1)、da/dt = ω(x1 − a)，ω 由曲柄推出（`control/feasible.py`）。平台跟上的延遲：`fit_lag` 在即時機器上（clocked 驅動器、G474 計時器、USB、F5 速度 2500，種子 0 依 `host/session/siminproc.py` 的順序抽）量到 4 Hz 增益 1.00、相位 −7.8°、τ 5.45 ms；繞零位量的，平衡在 home，主機與試驗都用它 |
| 律 | 每軸 LQR（連續 Riccati），狀態 [e, v, δ0, δ1, δ2]，δ0 = x0 + b（回授自己的一級低通，轉角 `calm`）、δ1 = x1 + b、δ2 = a + b，e 為位置減目標。權重：e 與 v 的誤差、u 的傾斜各取 1/最大容許值²（`ControlSpec` 預設 2.7 mm、120 mm/s、82 mm/s²），δ 不罰；u = −b − K·[e, v, δ0, δ1, δ2]。球沿路徑走時，K 隨球最近 3 s 偏離路徑的 rms 在兩組之間變：7 mm 以內用多罰平台轉速（`turn`，500 mm/s³）的那組，12 mm 以上用原本那組；定點與推球一律用原本那組（毛面球的每個小凸起都去追，平台會以 1.5–6 Hz 抖；沒用過的 384 對模擬裡網球少抖 21 %，過關 361 對 359）。`calm`（19 rad/s）讓回授在平台晃動的 13–20 Hz 不出力，球的凸起造成的拉力依走過的距離淡掉；卡住不動的球不經這一級；在毛面凹處來回搖、0.25 s 走不出 5 mm 的球也當成卡住，逐步加力推出來，力道以推出後收得回來為限。權重選在餘裕 ≥ 100 ms 的範圍內，用每次抽不同的機器比，不針對這一台。b（估計器的偏差）同時是積分作用：球被摩擦或水平誤差停在離目標幾毫米處時，它被讀成缺少的加速度，傾斜持續變化直到球到位。沒有球（還沒有球或球丟了）時，平台以 `level`（10 deg/s）回到上一顆球顯示為水平的傾角（`host/session/modes.py` `_learn`：濾波器偏差在最近 8 s 的平均，不超過 `KFSpec.b0`；還沒有球時就是基準姿態）。量測、基準與捨棄的路見 [`balance-limits.md`](balance-limits.md)；完整規格只在 `control/balancer.py` 模組文件 |
| 傾斜 → 姿態 | a = g/(1+k)·(sin pitch, −sin roll·cos pitch) 的精確反解。上限是該球在 home 認證的傾角錐 `home.balance.balls[*].cap`（`cap_certified`）；`sampled` 是取樣值，恆不小於 cap，不是上限。數字見 [`balance-limits.md`](balance-limits.md)：高爾夫 11.27°、乒乓 11.07° |
| **支點** | 球在繞「頂板下 h」的軸轉動的頂板上：(1+k)·s̈ = (h + (1+k)·r)·θ̈ + s·θ̇² − g sin θ（Lagrange）。姿態原點在頂面下 43 mm：快速傾斜會把球甩出去。改繞頂面上 (1+k)·r 的點轉（高爾夫球 29.9 mm），θ̈ 項消失。同一個 60 ms、6° 的斜坡：繞原點球被甩 94 mm/s，繞支點 2.9 mm/s（`tests/test_balance_control.py`；該斷言目前失敗，見 #1349，上列數字未在目前的球滾阻下重跑）。兩軸同時傾斜時 Ry·Rx 會讓頂板繞法向扭 −sin(roll)·θ̇_pitch：roll 10° 下同一斜坡，60 mm 外的球被甩 ~15 mm/s（仍遠小於 94）；改用無扭轉的傾斜可降成二階，目前不需要。代價：平移 (I − R)·c，12° 時 ~15 mm、23° 時 ~30 mm |
| 限制 | 只有三個（使用者 2026-12-14）：曲柄速度、曲柄加速度、可達性（認證傾角錐）。傾角速率上限 r 與整形器轉角 ω 都由曲柄推出（`control/feasible.py`）：水平時 r 用滿平衡准的曲柄速度（`balance_speed_max`，74.3 deg/s，daemon 的跳動檢查），它在加速度預算 A_PLAN 裡佔 H·r²（約 5 %），其餘全給 J·dw，dw＝2·ω·r（準時的 tick）；遲到的 tick 由 daemon 的濾波器守住，不在這裡留餘裕。推導見 [`balance-limits.md`](balance-limits.md)〈控制律的三個數字〉 |

擾動（`evals/scenarios.py` `run`；每次主機先從零位移到 home（`motion_space.json`）並在那裡平衡 0.3 s（沒有球；與即時機器相同，傾角上限 = 該球在 home 認證的上限：在零位傾斜會撞上自己的馬達座——接觸代理（MJCF）擋下之後才看得出來），再放球；「收斂」＝從此一直在目標 5 mm 內且貼著頂板（間隙 < 0.5 mm），且至少維持到結束前 0.5 s）：

下表是 2026-10-18 的舊律量測（commit `bb809145e3`，早於 `6fc3af0b6` 的律改寫），未在新律上重跑，只供歷史比較。

| 擾動 | 高爾夫球 | 乒乓球 |
|---|---|---|
| 從 (60, −40) 靜止放開 | 0.75 s 進 5 mm，最終 0.10 mm rms | 0.80 s |
| 中心，0.5 s 時彈 400 mm/s（無自轉：先滑，之後以 400/(1+k) 滾） | 0.88 s，最遠 55 mm | 0.87 s，49 mm |
| 中心，水平推力（世界固定）600 mm/s² 等效 0.5 s | 0.70 s，最遠 17 mm | 0.71 s |
| 從 30 mm 高落下、帶 170 mm/s 側向速度 | 0.71 s（彈跳停了才算；0.3 s 後最高仍彈 8.4 mm） | 1.21 s（21 mm） |
| 零位水平誤差 roll 1.5°、pitch −1°（編碼器零點誤差，主機不知道） | 真值停在 2.6 mm 外 | 2.5 mm |

水平誤差那一列不是控制誤差：主機用「自己以為的姿態」反投影，頂板實際偏 1.8°，球心在頂板座標裡就偏 ~64 mm × 1.8° ≈ 2 mm，相機看不出來。誤差在編碼器零點，所以編碼器 FK 也看不出來；要消掉只能量測水平（例如放球在中心時的靜態偏移、或頂板上的傾角計）再校正零點。這張表用的是主機唯一的信念（`Host.pose_at(t)`，`LAG` 4 ms 落後），與正式主機相同。

Monte Carlo（2026-10-18 以前、繞零位、上限 12° 量的；尚未在 home 重跑）（`evals.montecarlo -n 200`，種子 0；工具已移除，在 `623397365` 的樹上重跑）：擾動（偏置 r ≤ 90、彈 200–600 mm/s、推 300–800 mm/s² 0.2–0.8 s、落 10–40 mm）× 球 × 延遲 10–40 ms × 雜訊 0.2–1.0 px × 水平誤差每軸 ±1.5°：**200/200 收斂、無一掉落**；中位 0.74–0.99 s、p90 1.02–1.44 s、最慢 1.81 s（乒乓球落下，彈跳拖長）；最遠 114 mm（600 mm/s 的彈，板緣 140）；非落下的跳 ≤ 0.19 mm；穩態 rms 中位 1.4 mm（水平誤差造成，見上）。延遲、雜訊與收斂時間的相關係數 0.01、0.03：延遲補償有效（圖也是繞零位時的：[`process/138`](process/138-balance-scenarios.png)、[`139`](process/139-balance-montecarlo.png)）。

尚未做：落下時「接」（球著地瞬間頂板往下讓、吸能，消掉反彈）；用平移加速度輔助；真實水平誤差的實測。

### 球的起動與滾阻（`plant/rolling.py`，#644／#605／#1917）

MuJoCo 的滾動摩擦只有一個係數，軟約束在受力下還會蠕動（本球的接觸設定、橢圓錐：低於閾值仍以 6–26 mm/s 滾），實機的球卻能停住數十秒。所以球 geom 的滾動摩擦是 0，改在每個 mj_step 對球心施力；kernel 與 Python 步逐位相同（`tests/test_rolling.py`）。力有四份，數值屬於球（`hw/ball.py`）：

- **彈性段 `give`**：滾阻的 85% 不是一動就有，而是像彈簧隨滾過的距離長出來（30% 在 0.2·give 內、55% 在 1.0·give 內；並聯的有限滑移彈簧，generalized Maxwell-slip：Lampaert、Al-Bender、Swevers，ACC 2003；IEEE TAC 50, 1883 (2005)）。球掉頭時先被往回拉，擺幅越大，等效的彈簧越軟。
- **停留 `roll_s`**：其餘的滾阻是 µm 級的硬黏著點。停下後它多撐一段，連同彈性段最多到 `roll_s/r`：停 0.1 s 就有，不再隨停留時間變大（量測見下表）。離開時不是一滑就沒有，而是滾過 0.3 mm 才消失（速率–狀態摩擦的狀態變數：Ruina, JGR 88, 10359 (1983)）。以小於 10 mm/s 接觸板面的球（放上去的）一開始就是久放。
- **不圓 `relief`**：球心隨它站在自己表面的哪一點而起伏，等於腳下多一個斜坡（每軸標準差 `relief`，滾 `relief_len` 換一個，`relief_seed` 決定是哪一顆球）。它是位能，不耗能。
- **陡處 `steep`**：同一個起伏裡，表面的一部分（`steep_share`）另有坑與凸起，最陡處的斜率是 `steep`，離它的中心 `steep_len`；位置隨 `relief_seed` 亂排。其餘的表面只有 `relief`。0＝沒有。
- **重心偏 `heavy`**：同一個高程裡再加一項，h＝`heavy`·（它偏的那一面·上）——重心離球心 `heavy` 公尺（實機乒乓球量到 0.44 mm，#2123），往哪一面隨 `relief_seed` 抽；拉力最大 N·`heavy`/r，滾動球的加速度 g·`heavy`/(r(1+k))。0＝重心在球心。
- **看偏 `sight`**：球各面長得不一樣（接縫、印字），相機認的球心隨它露出哪一面而偏（每軸標準差 `sight`，滾 `sight_len` 換一個，隨 `relief_seed` 抽）；球本身沒動。實機空心扭蛋球：6 Hz 以上的讀數抖動靜止時 0.11 mm、滾 30–100 mm/s 時 0.21 mm，傾角只給得出這種加速度的五十分之一。0＝各面一樣（型錄的球都是 0）。

網球（REAL 12-24 與 12-25）。彈性段與停留的樣子來自 34 卷錄影；滾阻、起動、不圓、陡處是 12-25 的球測試（main 85aa8fc69 的控制律，G1 六次、G2 五次）用八顆模擬球比出來的，六次拿來選、五次留著驗：

| 量 | 值 | 來源 |
|---|---|---|
| 滾阻（運動中） | 1.4°（`roll` 8.2e-4 m） | 同一處來回各滾過一次，相減就沒有斜坡：REAL 20–40 mm/s 0.91 ± 0.13°、40–80 mm/s 1.20 ± 0.13°；模擬球 1.4° 讀到 0.95 與 1.12°，1.25° 讀到 0.74 與 1.01°，1.5° 讀到 0.93 與 1.27° |
| 起動 | 2.1°（`roll_s` 1.25e-3 m），停 0.1 s 後就有，不再變大 | 停下就有、不隨時間變大：155 次停留（≥ 0.2 s）走實錄的盤面傾角（那時的球不圓 1.6°、沒有陡處，最合的是 1.7°）。隨時間對數變大到 7.2° 的律不合沒拿來擬合的 51 次 |
| 掉頭 | 不被抓住 | 盤面傾 2–4° 時 128 次停頓有 124 次在 0.1 s 內繼續走 |
| 彈性段 | 1.0 mm（`give`） | 球在擺動中被拉回的彈簧與損失，對擺幅（下表） |
| 不圓 | 每軸 0.7°、滾 4.2 mm 換一個（`relief` 0.0122） | 與陡處一起選出 |
| 陡處 | 表面的 30%，最陡 4.0°（`steep` 0.07）、離中心 3.5 mm | 沒有陡處的球漏掉的點只有 2%（REAL 24%）、被推開的力 0.95°（REAL 1.62°），離 REAL 五倍遠（下表） |

推開球的力跟著球表面的位置，不跟著盤面：同一處 2 s 內再滾過，兩次的力相關 +0.85（271 對）；從球上看，滾過 160–320 mm 之後回到球的同一點仍有 0.68，隨機兩點 0.04。所以它是球的，球也沒有繞垂直軸亂轉。陡處是不是網球的縫線，沒有證明：縫線曲線解釋 41% 的力（95% 26–48），沒有縫線的模擬球也有 22%，六種別的曲線 26–37%。

擺動中球被拉回的彈簧（s⁻²）與每秒損失，對球的擺幅。彈性段是用這張表定的；SIM 兩列是那時的球（滾阻 1.0°、不圓 1.6°、沒有陡處）。SIM 閉環是部署版（267bb617e）的控制律與 daemon 濾波器、水平盤面，讀法與 REAL 相同（1.5 s 窗、鎖在盤面的主頻）；穩態是圓的網球在以 REAL 那個擺幅的頻率（2.9–2.0 Hz）正弦傾斜的盤面上：

| 擺幅（mm） | 0.11 | 0.73 | 1.4 | 2.6 | 3.6 |
|---|---|---|---|---|---|
| REAL | 155／7.1 | 106／6.5 | 84／6.4 | 53／4.0 | 47／3.1 |
| SIM 閉環 | — | 93／6.5 | 63／4.2 | 48／3.0 | 45／2.6 |
| SIM 穩態 | 149／6.7 | 94／4.9 | 57／4.1 | 27／3.2 | 14／2.8 |

REAL 對 SIM（12-25，控制律相同；G1 與 G2）。離 REAL 多遠＝到「衝過目標多遠」為止那九個量的平均平方差，以 REAL 各次之間的散佈為單位；REAL 自己的兩半相差 1.8：

| | REAL 11 次 | 這顆球，`evals.scenarios` 16 次 | 這顆球，經 hub 與 daemon 8 次 | 沒有陡處（不圓 1.0°、滾阻 1.25°）16 次 |
|---|---|---|---|---|
| 離 REAL 多遠：拿來選的六次／留著驗的五次 | — | 5.7／4.9 | 6.6／6.7 | 29.7／24.6 |
| 漏掉的點（1.5 s 後還離目標 10 mm 以上） | 24% | 17% | 27% | 2% |
| 停在目標旁時球不動的時間 | 68% | 78% | 39% | 79% |
| 停著時盤面的擺動，中位 | 0.54° | 0.48° | 0.86° | 0.50° |
| 擺動超過 1° 的點 | 26% | 28% | 45% | 20% |
| 滾動中被推開的力，每軸均方根 | 1.62° | 1.58° | 1.58° | 0.95° |
| 滾動阻力 16–64 mm/s／128 mm/s 以上 | 1.49／1.13° | 1.62／1.33° | 1.55／1.26° | 1.41／1.25° |
| 停下時盤面傾角在各點之間的散佈 | 0.95° | 1.27° | 1.18° | 1.03° |
| 衝過目標多遠（90%） | 12.6 mm | 10.3 mm | 18.4 mm | 7.2 mm |
| 推力的峰度（不在「離多遠」裡；3 是常態） | 3.6 | 4.5 | 5.0 | 3.4 |
| 漏掉的點裡，在同一處來回擺的 | 8/18 | 8/19 | 5/15 | — |

研究用的球（`evals.balltests`、`evals.servedbalance` 的 `tennis`）每次抽一顆：滾阻、不圓、陡處的比例在 REAL 還容許的範圍內（`hw/ballsample.py` 的 `OWN`），陡處換位置。`pingpong` 也每次抽：偏重、滾阻、不圓（目錄裡的乒乓球是完美的球，實機那顆不是）。機器也每次抽：盤面傾（橫搖 −0.8–2.1°、俯仰 −0.9–0.8°：校準量過水平與沒量過都在內）與相機（延遲 24–26 ms、雜訊 0.04–0.15 px），都是 12-25、12-26 的錄影量的（`evals/machines.py` 的 `MACHINE`）；還有機器本身（`BUILD`）：平台晃動的軟硬與阻尼、驅動器的增益、延遲、轉子慣量，範圍刻意比量到的寬。控制律要在抽到最差的那台也站得住，不是對這一台調到最好。REAL 各次之間推力的散佈（0.12°）不比同一顆模擬球換陡處位置的（0.20°）大，所以差別主要來自陡處落在哪裡。`tennis:relief=0` 是圓的、平的球，看的是機器與程式有沒有壞；`tennis` 看的是控制律接不接得住真的球。

學控制（RL）用的機器不是量一次就定的那一組：`evals/machines.py` 的 `learned` 從實機錄影還容許的機器裡抽，`training` 每五台混一台範圍全開的 `wide`，給沒錄過的情況。容許的機器由 `evals/allowed.py` 學，不把模擬硬調到像某一趟。12-26 的驗證：學的時候不看 H，再用 H 的實機錄影考（乒乓球 6 趟、網球 9 趟），16 個數字兩種球都蓋住或抽得偏寬 15 個；沒蓋住的是要求的傾角在 15–40 Hz 的抖動，實機比模擬大。所有數字一起看時，15 趟裡 13 趟因此不像任何一趟模擬；不算這一項，15 趟都像。盤面怎麼晃（`side`、`tilt`、`kp` 等）錄影分不出來，仍是原來抽的寬度。

沒有重現的：
- G2 比 REAL 容易：20 顆陡處位置不同的球、機器照 `MACHINE` 抽，G1 漏 21/120（REAL 8/36），G2 漏 12/160（95% 4–11%；REAL 10/40，12–40%）。
- 停下時盤面的傾角散得比 REAL 開；快滾時阻力偏大；推力比 REAL 集中在少數幾處。
- 經 hub 與 daemon 時，同一顆球停得比 REAL 不安穩（上表）；`evals.scenarios` 不會。不是驅動的延遲（指令到盤面從 7 ms 改 5 ms，四次比對一樣不安穩）；相機的雜訊還沒試。所以球停得多靜不能只看其中一個。
- 相機的球讀數在 REAL 會跳：靜止的球有 15–29% 的影格偏離 0.2 mm 以上，在兩個值之間跳 0.35–0.9 mm（#2019）；模擬的相機沒有。
- REAL 有些地方能撐 4.6–7° 超過 1 秒（球在 1–4 mm 內慢慢挪，然後衝出去）；12-24 開始前就放在板上的球到 6.6–7.2° 才離開（1 顆）；放著好幾分鐘的停留沒有資料。

盤面水平不屬於球模型：hub 的模擬機是水平的。

### 未知的球（`hw/ballsample.py`，零校正換球）

球用**規格字串**命名，旗標、環境變數、hub 動詞與錄製檔都帶同一段文字：`tennis`（`hw/ball.py BALLS` 的名字）、`rand:7`（`sample_ball(7)`：同種子同球，各機一致）、`tennis:roll_s=3e-3,mass=0.05`（目錄球改幾個欄位）、`tennis:draw=7`（網球的第 7 抽：量到會變的才抽，`OWN`）。`resolve(spec)` 是唯一的讀取者；每個抽樣範圍在 `RANGES` 寫明來源（起動角 1.0–4.2°：REAL 網球 2.1°，上界是它的兩倍（假設值）；這只算表面自己的，網球放在板上到 6.6–7.2° 才走是連凹凸一起（2.1 + 0.7 + 4.0），凹凸與偏重另外抽；滾阻 0.15–3.2°、不超過起動角，上下界是假設值：`control/estimator.py` 的 `bias_max` 只留了這麼多；彈性段 0–2.0 mm、不圓 0–1.5°、陡處 0–5.0°，各約兩到三成的球是 0，也就是平滑、圓、沒有陡處的球；起動阻力停下就有或隨停留時間變大的份量 0–1；半徑、密度、阻力係數取自目錄；`k` 0.4–0.86：實心球到薄殼 0.667，再到 REAL 乒乓球與軟式棒球讀值的誤差上緣；恢復係數與摩擦係數仍是假設值，沒量過）。水平偏差屬於板面（IMU z 偏置，±1.3°），不在球裡。

主機相信的球與物理上的球分開：`--ball`（`SP2_BALL`）是主機的信念（`BALLS` 的名字，它的 twin 與 Balance 用），`--truth-ball`（`SP2_TRUTH_BALL`）是模擬機實際放的球（任何規格）；沒給就是同一顆。hub 動詞 `sim kind`：給 `BALLS` 的名字＝主機也認識這顆球（舊行為）；給其他規格＝只換物理，主機照舊相信自己的球。球編進 MuJoCo 模型，所以換球是開新的模擬機（`sim place` 只擺球，不換球）。模擬機的 `tilt_cap` 對非 `BALLS` 的球是 None（`plant/plant.py _certified_cap`）：主機自己的 twin 用它相信的球，所以上限仍是認證過的值。

訓練控制用的環境（`evals/ballenv.py` 的 `BallEnv`）預設抽 `machines.training`（五台裡四台 `learned`、一台 `wide`），走球測試同一個模擬器與主機路徑，動作是加在控制律傾角上的殘差；obs 除了 sighting 與問過的傾角，還有目標在 0.1／0.2／0.4 秒後的位置（`Balancer.goal`：路徑在開始時整條告訴主機，目標點逐個告訴，所以沒說到的下一步不會出現在預覽裡）與這次決策控制律想要的傾角（殘差加入之前）；給 critic 的 `info["privileged"]` 是真狀態加上抽到的每個數字——`machines.range_of` 認得的全部名字（含重心、起伏與 sight 誤差），依各自範圍縮放到 −1..1（log 範圍依對數），抽不到的數字讀 0 並附旗標。速度與上一輪同法量（G1、seed 0、零動作、不含 reset）：240 steps／12.75 s，約 18.8 steps/s／core，上一輪同窗測得 20.9；新增的每決策工作只有三次 `goal()` 與一次傾角換算。