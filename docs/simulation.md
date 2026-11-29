# 物理模型（MuJoCo）

`npm run build` 會一併產生 `web/assets/stewart.xml` 和 `web/assets/meshes/*.stl`，跟 `rig.json` 出自同一份 CAD。build 前會先在暫存目錄編譯模型，並確認 qpos0 時六個迴路都閉合（< 1e-6 mm），通過才寫檔。生成器是 `twin/mjcf.py`；每腿 home 時的關節角由 `twin/home.py` 算，質量由 `twin/mass.py` 算（密度與剛體模型 `mech/model.py` 共用 `twin/materials.json`，經 `twin/materials.py`）。球平衡用的 plant 在 `balance/`，見文末。

## 拓撲

```
world ─A→ crank ─Rc→ crank_yoke ─R1→ rod ─Rr→ rod_yoke ─R2→ fork ─R3→ mount ●tip  ⇄ weld ⇄  ●up  plate（freejoint）
```

- 每腿完整的 6R 鏈，每個運動學剛體都是自己的 MJCF body（CAD 質量）；mount 由一條 site 對 site 的 `weld`（`bolt{i}`：mount 的 `tip{i}` 對頂板的 `up{i}`，6 列，solref `0.001 1` = 2 個步長）鎖在頂板上，就是頂座的螺栓。約束 36 列、nv 42。weld 只在 Rr∥R3（上萬向節 gimbal lock）時退化：動作空間內最近仍差 10.8°，layout home 38.78°（rig.json `home_Rr_vs_R3_deg`）。
- 以前把 rod_yoke 併進 rod、fork 與 mount 併進 plate（connect = 理想球關節），兩件的碰撞代理每步由 Python 擺正（`balance/riders.py`，已刪）；現在它們隨自己的關節轉，每步就是一個 `mj_step`，沒有逐步的 Python，可以批次（`mujoco.rollout`、MJX）。
- 每個剛體都在 home 位置建立，所以 qpos0 就是閉合的。

## 慣例

| 項目 | 內容 |
|---|---|
| 單位 | m、kg、rad（STL 是 mm，由 `scale` 換算） |
| 座標系 | 世界座標 = STEP 座標，Z 朝上 |
| 剛體座標系 | 等於把 CAD 座標系搬到 home，所以網格維持 CAD 座標 |
| 關節角 | joint `ref` 設成 home 角，因此 `A{i}`、`Rc{i}`、`R1{i}` 的 qpos 就等於 rig 的 q（主機 `space/platform.py` 的，頁面依它組 FK；frame 的 `q`（hwc/1 頂層，平鋪 36）就是直讀它，`balance/joints.py`） |
| plate 位姿 | 原點在平台中心，所以 `body('plate').xpos` = Tp·center |
| 控制 | `ctrl[i]`（actuator `crank{i}`）= 曲柄角，單位 rad，跟 IK（`space/platform.py` Report 的 `crank_deg`）相同（換成弧度） |
| 相機 | `eye` = rig.json 的 `camera`（位置、xyaxes、fovy = `fov_v_deg`），offscreen buffer 1280×960。跟 `twin.eye()` 一樣是針孔模型，不畫壓克力折射 |

```python
m = mujoco.MjModel.from_xml_path("web/assets/stewart.xml"); d = mujoco.MjData(m)
d.ctrl[:] = np.radians(crank_deg)            # Platform(rig).solve(pose).crank_deg（space/platform.py）
for _ in range(6000): mujoco.mj_step(m, d)   # 3 s
```

## 驗證（2026-10-17 CAD）

測試門檻（`tests/test_mjcf.py`）：關重力 < 1e-3 mm；開重力只測複合姿態，迴路間隙 < 0.05 mm；網格逐頂點比對 < 1e-3 mm；剛體旋轉 < 1e-6 rad。下表是實測值。做法：伺服目標設成主機 IK（`space/platform.py`）的曲柄角，模擬 3 s 後量測。測了 7 個姿態：heave +25／−18 mm（−25 已越過 R1 的 −20.3）、roll 10°、yaw 20°、x 20 mm，以及複合姿態 [15,−10,10,8,−6,12]。下表數值是 −18 改動前（−25 mm）量的，門檻測試在新姿態組上照跑。

| 條件 | 結果 |
|---|---|
| 關重力 | 平台上 6 個球心和 Tp·upper 的差 ≤ 1.0e-9 mm；crank、crank_yoke、rod、plate 的剛體位姿和主機 IK 一致 |
| 開重力（kp = 30） | 迴路間隙 ≤ 0.019 mm（隨 `twin/mjcf.WELD_SOLREF`）；球心下垂 0.08–0.24 mm、曲柄落後 ≤ 0.20°，主要是佔位伺服的 P 誤差（0.20° × 68.8 mm ≈ 0.24 mm），隨 kp 與佔位質量而變 |
| home 網格 | 76 個網格的世界座標頂點，全部落在主機 IK 算出的剛體變換上（誤差 < 1e-3 mm，STL 是 float32） |

## 佔位值與尚未建模的項目（不可據此下物理結論）

| 項目 | 現況 | 補齊條件 |
|---|---|---|
| 質量 | OCCT 體積 × `twin/materials.json` 的密度（剛體模型 `mech/model.py` 讀同一份檔，`tests/test_balance_parts.py` 比對兩邊每個剛體 < 0.5 %）。列印件 = PLA 1.24 × 填充 0.5（零件的 infill；牆與上下層更密，實際等效密度偏高，要秤一個零件校正）；rod 與曲柄軸假設是鋁；608ZZ 軸承每顆 12 g（規格值）。目前結果：crank 42.2 g、crank_yoke 54.0 g、rod(+rod_yoke) 68.8 g、plate(+mounts+forks) 637.7 g，運動部件合計 1627.9 g（其中軸承 720 g） | 實秤零件後修改 `materials.json` |
| 不在 CAD 裡的東西 | 頂座螺栓、線材。608ZZ 軸承已由 build 裝入（`twin/bearings.py`：每腿 10 顆，[`process/128`](process/128-bearings-lower-joint.jpg)、[`129`](process/129-bearings-upper-joint.jpg)） | 秤重或查規格 |
| 致動器 | `stewart.xml` 本身仍是曲柄端的理想位置伺服（kp 30、kv 0.5，供 `test_mjcf` 驗運動學）；`balance/plant.py` 載入時換成擬合的 SERVO42D（`balance/servo.py`，與已刪的 `web/sim/servo.js` 逐步相同：錄下的軌跡 ≤ 1e-9）＋ 1:16 皮帶（gear = η·N）；馬達已定 42D，擬合與逐資料集誤差見 `docs/mechanics.md` §2 | 帶齒輪箱＋曲柄重做步階與正弦（E4），改用 PID 時重擬（K6） |
| 驅動器的積分（Ki） | 擬合的串級只有比例（位置環 P → 速度環 P）：靜止時重力讓每個曲柄偏 g/K，K = η·N²·J0·KV·KP = 518 N·m/rad（`host/dynamics.py` `stiffness`、`sag`）；yaw 38.75° 時 L1/3/5 偏 4.80e-4 rad，頂板 z −0.033 mm、yaw +0.009°，編碼器 FK 對上到 2e-6，另有 weld 軟度的 0.009 mm（`tests/test_host_release.py` 以 `sag` 為準，不是手設容差）。**bench 定不出 Ki**：Ki = 0／10／100 三組步階（id3 raw）與 id3、n0 的串流共用 KI = c·Ki 一起擬合，c 從 3 到 13 誤差都相同（RMS 0.0796，比純 P 只少 0.2 %；有沒有積分，Ki = 0 與 Ki = 100 兩組誤差都是 0.120／0.100）：0.25–0.4 s 的步階窗看不到 τ ≈ 1 s 的積分；prot err39_decay 的殘差衰減（τ 0.8–1 s）要配死區／靜摩擦模型才解得開，這兩者都沒量 | 軸水平、臂上掛已知負載（E2／L1 的裝置），Ki = 0、10、100 各保持 ≥ 5 s，讀 0x39／0x31：Ki = 0 的靜差驗 KV·KP 的靜態剛度，Ki > 0 的衰減率（連同死區）定 Ki |
| 馬達轉矩上限（電壓） | 定功率 P/\|ω\|（加速 14.6 W、煞車 30.8 W，bench 擬合，預設）。dq 馬達模型（`balance/motor_dq.py`：規格書 R 1.575 Ω、L 3.0 mH、50 極對、3 A、弱磁；Kt 0.190 N·m/A 取 bench 1 A 的低速轉矩；上限 0.387 N·m）擬合 bench 的加速點得 **Vdc = 13.55 V**（RMS 2.5 %，`servo.json` 的 `dq`；規格書 Kt 0.235 得 11.8 V）；沒用到的煞車點低估 ~36 %（再生不在這個模型裡）。**機器預設 24 V**（使用者 2026-10-19，`MACHINE_VDC`）：plant 加速側換成 dq 上限表，煞車 = 擬合的 pbrk/|ω| × dq 煞車在 24 V 與 13.55 V 之比（只借模型的電壓敏感度；在 13.55 V 時與擬合在表的格點上逐位相同，格點間線性內插差 ~1e-5）；主機預算用 dq 上限從離開 A_MAX 到 1500 RPM 的定功率下包絡（27.6 W，`plan._power`）；`mech/sim.py` 走同一台 plant（24 V），`mech/rigid.py` 的設計變體也預設 24 V；`Plant(vdc=None)` 是 bench 的擬合上限（錄下的 JS 對照、`balance/validate.py` 對照用） 即時機器（host/simulate.py 的路徑，`Simulator._run`，現行預算）24 V：sway 峰值負載 0.96、飽和幀 0、峰值轉矩 0.371 N·m（抖動主導）、誤差 0.552 mm；fast 飽和幀 38.3 %、誤差 1.645 mm／0.876°、仍碰上限（13.55 V 時 sway 1.00、飽和幀 2.1 %；fast 54.9 %、1.685 mm／1.011°）；dq 13.55 V 與 bench 擬合的兩情境逐項相同（驗證） | bench 電源電壓（推定 12–14 V 級）；24 V 時 dq 給 770 / 1250 RPM 0.343 / 0.212 N·m，擬合的 0.181 / 0.111 |
| 1500 RPM 以上的速度環極限環（K8） | **不建模**：plant 照 dq 上限跑到任何轉速。bench（空載、12–14 V 級電源）：2000 RPM ±20 %（68 Hz）、3000 RPM ±25 %（28 Hz），頻率隨轉速降、電流越低越糟，id3 判讀為電壓飽和。主機上限因此取起點：`smooth_rpm` = 1500 × Vdc／bench 推定電壓（24 V：2657，**假設**起點隨電壓等比），`rpm_cap` 留 5 % = 2500 RPM；兩點數據（單一電源、空載）定不出負載下的頻率與幅度，所以不注入擾動 | servo42d-model L5：24 V、帶負載，F6 與 F5 串流掃 1500–3000 RPM，量極限環起點、幅度、頻率 |
| 反射慣量 | plant 把轉子、皮帶輪、皮帶的 N²·J 當 crank 關節的 armature（`balance/params.py`，與 `mech/model.py` 的 `drive_inertia` 位元相同：3.07e-3 kg·m²，J0 128，`tests/test_balance_parts.py`） | J0 實測（`docs/mechanics.md` §6） |
| 阻尼 | `stewart.xml`：A 0.02、被動關節 1e-4 N·m·s/rad（佔位）；plant 全部歸零（驅動損失已在伺服擬合裡，關節摩擦未建模，與剛體模型相同） | 實機辨識 |
| 失能驅動的反驅 | `balance/params.py` `DETENT`（步進馬達定位力矩，每圈 200 個）、`FRICTION`（庫倫摩擦，低速以 tanh 平滑：撐不住靜止負載，換實值前要改成靜摩擦模型），反驅時以 N/η 折到曲柄：**都是 0**（佔位，對安全最壞：放開就自由下墜）。home 時重力在每個曲柄 0.146 N·m，反驅到馬達端需超過 G·η/N = 0.0082 N·m；bench 的起動摩擦 40–70 mA × 0.19 N·m/A ≈ 8–13 mN·m（id3 §7，通電時量）正好跨過：**實機放開會塌還是撐住，未知**。規格書（三家 NEMA17 40 mm）定位力矩 0.0147 N·m → 曲柄端 ×N/η ≈ 0.25 N·m，大於 home 的重力 0.146 N·m；斷電時相線經驅動器的本體二極體短接，反電動勢還給一個隨速度的煞車力矩（Kt 0.19 N·m/A、R 1.6 Ω）：兩者都讓斷電塌落比模型慢，模型的 0 仍是安全上的最壞情況 | mechanics.md E5：斷電反驅扭矩實測 |
| 頂座鎖合軟度 | `weld` 的 solref `0.001 1`、solimp `0.99 0.999 0.001`（`twin/mjcf.WELD_SOLREF`、`WELD_SOLIMP`；MuJoCo 預設的 0.9／0.95 讓螺栓成了與驅動器串聯的彈簧：pose 0 靜載下平台位移的 31 %（驅動器單獨的 1.44 倍），近奇異姿態的下垂 9 倍（D：30 → 3.6 mm），`docs/impulse-singularity.md` §3；現在 3.9 %，plant 步 +1.6 %，`tests/test_weld_fidelity.py`；決定開重力時的迴路間隙：靜止 < 0.01 mm；0.002 時 yaw 38.75° 斷電的靜止多沉 0.05 mm） | 需要時再調 |
| 關節極限 | `npm run space` 的 `twin/constrain.py`（動作空間之後、平衡上限之前）把 `joint_limits.json` 封住的那一側寫成 `range`（R1 與 R2；R1 一側 ±25.66°、另一側 ±π；R2 −125.9…+125.7°；A、Rc、Rr、R3 自由），曲柄伺服的 `ctrlrange` = `motion_space.json` 的曲柄包絡（認證姿態與隨機樹（每棵各目標最佳的節點）上的曲柄角，連同在機器對稱（至多 6 個）下的像，再放寬 `CRANK_MARGIN` 10°：偶數腿 −152.0…+95.1°、奇數腿 −95.1…+152.0°；仍是搜尋的下界加餘量、不是證明，生成時沒用過的種子 30 棵隨機樹都到不了見過的範圍（最接近的差 6.35°；見過的極值來自認證的曲柄爬升，爬升本身是否收斂沒驗過，`mechanism.md`〈約束全貌〉的動作空間段）：曲柄關節沒有夥伴範圍，沒有便宜的嚴格上界；舊的包絡 L2 只到 +36.5°，可行的 +74° 會被夾；plant 關掉 `ctrllimited` 不受它夾，這是軟限位的來源，不可比可行指令窄，`tests/test_space_symmetry.py` 用另一個種子的隨機樹驗），`<custom><text name="motion_space">` 記簽章（`tests/test_constrain.py` 對照）。夥伴範圍只在指令層；Rr、R3 不設 range（它們的極限是零件接觸，由接觸代理擋） | — |
| 碰撞 | 指令層與物理分開：命令的間隙由動作空間在執行前認證（`host/safety.py` → `twin/space.py` → `space/`：coal 精確網格，判定與查詢歷史無關）；物理只管沒人命令的運動（斷電、失能）。MuJoCo 的網格會被取凸包，所以不直接拿網格碰撞，而是用**接觸代理**（`twin/proxies.py`，group 3，contype／conaffinity 位元 DYN = 4：每個代理碰每個代理，見下）：每個代理是包住零件的凸形（零件網格頂點的凸包長大 PAD = 0.1 mm（網格弦差：真實曲面最多凸出頂點這麼多），由 `twin/outer.py` 以支撐平面圍成，與長大後的凸包相差 ≤ tol（Hausdorff；只沿面法向判會在尖角凸出 pad/sin(θ/2)，頂板細稜柱達 1.67 mm）；rod 是 Rr 軸上的膠囊（半徑 + PAD）；frame 的頂板不凸，拆成 40 個凸稜柱，凹弧處最多凸出 0.18 mm，L 形的牆各拆成 3 個，`twin/slab.py`；蓋板、mount 下板、馬達座、crank_yoke、end_plate_b、曲柄轂（`crank/hub`：斷電時撞上鄰腿連桿的 end_plate_b 與連桿本身）、齒輪箱輸出輪（`drive/gearbox/output`：4b4d1b18 的動作空間斷電時碰到鄰腿連桿的端板；現在與每個代理碰撞）各取凸包（凸包／零件體積 > 2 的零件 build 會拒絕，除非切開或標 `fat_ok`：crank_yoke 兩片 2.63×、end_plate_b 2.40× 留整塊，舊的宣告對模型上它們的對在認證姿態最小 27.8／31.4／0.212 mm；現在它們碰每個代理，證據是 `test_pairs_stay_apart_where_the_motion_space_reaches`：零位、home 與每個認證姿態上沒有任何代理接觸——只涵蓋認證姿態，之間與斷電由 `balance/contacts.py` 驗；motor_block 2.92×、rod_yoke 2.63× 依台階切）；end_plate_a 不取整塊凸包，沿長軸等長切 3 塊（`Rule.split`，geom 名 `px_end_plate_a<i>.<k>`）：它是 60 × 22 × 5.4 mm 的折板，凸包是零件體積的 2.4 倍（5588 vs 2333 mm³），長大後的代理比零件多出 4.7 mm，在 SEARCH 13 空間 pitch −36.6° 的認證姿態 (17.2, 47.0, 16.6, 0.9, −36.6, −23.1) 與馬達座末塊互穿 0.119 mm，網格相距 1.81 mm；切成 3 塊是零件的 1.67 倍（3885 mm³），4.7 mm 的超出沒了，認證姿態上同腿 end_plate_a 的各對 ≥ 0.36 mm（那時全部宣告的對 ≥ 0.21 mm；現在見上一個測試）；rod_yoke 每片夾板、fork 每半各取凸包（兩片共用一個凸包會填滿中間，正是鄰腿 yoke 穿過的地方：動作空間內一個網格相距 1.90 mm 的姿態，兩個代理互穿 0.01 mm；各自一個：1.65 mm），隨自己的關節轉；rod_yoke 的夾板沿 Rr 是 L 形，一個凸包填滿台階內角、頂座凸緣在 SEARCH 7 空間的 pitch 極值經過那裡（網格 0.345 mm，代理互穿 0.2 mm），所以在它自己垂直於 Rr 的每個面所在平面切成 8 塊，各自長大（`twin/cuts.py` `steps`：切面放在台階面空的那側 1 µm（依面的外法向），台階面與它下面的牆歸它圍住的那塊，過去那塊不會填回內角；切在面上的話切面就是面的浮點雜訊，取整曾讓 7 個切面全落在實料側 0.4 µm，臂那塊收進台階外緣、凸包大 22 %），`px_rod_yoke_a<i>.<k>`），測試驗證每個零件頂點都在代理內。**每個代理碰每個代理**（動態接觸，contype／conaffinity 位元 DYN；頂板圓柱也帶它），只排除設計上相連的：同一 body、父子 body（MuJoCo filterparent）、`<contact><exclude>` 的曲柄 × 自己的 drive（軸孔：曲柄轉軸穿過齒輪箱輸出輪，代理重疊 15.5 mm）、mount × 頂板、mount × mount（都 weld 在頂板上）；frame 與各腿 drive 的代理放在 world 下的靜態 body（`frame`、`drive<i>`），排除才能精確到腿（`<exclude>` 依 body id；同 weld、父子 weld 的過濾依 weld id）。每個不碰的 body 對都要有證明（`balance/through.py` `apart`）：剛性同體，或單一關節而模型把它限制在掃描表（`joint_limits.json`）封閉處；其餘一律碰撞，不准因為沒跑到而排除。以前只在宣告的 `<contact><pair>` 之間有接觸，哪些對要宣告由放開測試裡**見過**的接觸決定（483 對）：沒見過的對互相穿過——使用者在頁面上拖動斷電的機器，第 4、5 腿的曲柄、crank_yoke、連桿、端板交叉穿過（網格 d = 0，那些代理對沒宣告；`docs/process/385-legs-crossed-overview.jpg`、`docs/process/386-legs-crossed-crank-yokes.jpg`，[坑](pitfalls.md#contact-proxy-dynamic)）。現在 `balance/contacts.py`（`npm run space` 的最後一步）是**驗證**：放開之外再加 12 種拖動（`DRAGS`：斷電、靜止後在頂板半徑 100 mm 每 60° 一點、徑向與切向各推 60 N 3 s 再放，`balance/collapse.py` `drag`），逐點交給精確網格碰撞器（`space/trajectory.py`，coal）：不同 MJCF 剛體的兩個零件網格相交時，包住它們的代理必須是模型會碰的（`balance/through.py` `collidable`，照 MuJoCo 的過濾規則重算）且在接觸中（`held`，`mj_geomDistance` ≤ 0），代理互壓不能超過 2 mm（`SINK_MM`；零件的相交不會更深，因為代理包住零件），靜止時不能超過 0.5 mm（`REST_MM`：接觸是軟的，機器自重下第 2 腿的 mount 下板壓在 rod_yoke 夾板上 0.26 mm；60 N 拖動最深約 1.6 mm；log 列出最深的壓入）；零件相交卻沒有代理包住就拒絕（加 `twin/proxies.py` 的規則）。通過才寫 `<text name="contacts">` = 動作空間簽章（`balance/fresh.py`）。成本（oscar，交錯 A/B）：plant 每步（多速率）放開 8.5 → 14.8 µs、靜置 7.9 → 11.6、拖動 15.1 → 16.9；`mj_step` 本身（`balance.stepcost`，golf 平衡落下）46.2 µs，零件不碰時 24.4（broadphase 5.5、narrowphase 19 µs：home 時 31 248 個可碰的代理對裡 842 對包圍球重疊，最多的是各腿 drive × 自己的 rod、crank_yoke × drive、曲柄 × 鄰腿 drive、frame × 頂板，都不是剛性同體或單一關節，不能證明排除）；只差 S 那側兩個關節以內的對可以掃描證明（`balance/sweep.py`：關節盒自適應細分，每格中心以 `mj_geomDistance` 量凸代理距離，減去格內任一點的位移上界 r·Δθ（兩關節同鏈：r_b·h_b + (r_a + r_b·h_b)·h_a），未限位的關節掃整圈、限位的放寬 10°（30° 仍分開）；`tests/test_balance_sweep.py`）：111 對裡 105 對證明分開（6 對曲柄 × 自己的連桿在 R1 限位放寬處相觸，留著），其中 307 個包圍球重疊的 geom 對；在本地建的 stewart.xml 加這 105 個 `<exclude>`，`mj_step` 46.0 → 44.4 µs（1.037×，交錯 A/B，軌跡雜湊逐位相同）——省下的對 narrowphase 早就以 AABB 擋掉，成本在其餘 535 對（經頂板的閉鏈，要頂板姿態，B2），所以沒接進 build（接進要重建資產與重驗接觸）；即時模式 RTF（`host.perfmodes --inline`，同負載）Balance 3.36 → 2.44、Catch 3.35 → 2.54、Return 6.07 → 5.02、disturb 2.29 → 2.17，digest 逐位相同（沒碰到零件的指令運動不變；Balance MC 120 次、Catch drop、Return bench 180 擲成對比較也逐位相同）。MJX 不行：它沒有動態 broadphase，每步算全部 31 248 對。驗證結果（現行動作空間 6bcf659f，SEARCH 13）：236 種放開＋12 種拖動共 248 種全部通過（放開集合依動作空間的認證姿態與 `carried.json` 而定：較早的調查是 239 種）；代理最深壓入 1.44 mm（60 N 在 (−50, 86.6) mm 朝 (−0.5, 0.87) 拖動）；迴路最多開 0.25 mm（60 N 在 (50, 86.6) mm 拖動）；最低的靜止點 z −85.48（在 (0, 35.37, 40.83 mm, −27.77°, −0.02°, 0°) 斷電）；零位全部斷電落在 R1 頂點（`test_released_at_zero_it_lies_on_the_r1_vertex`）；靜止時最深 0.26 mm（第 2 腿 mount 下板壓在 rod_yoke 夾板，在 pitch −30° 斷電）。剛性同 R1 擋塊（solref 0.002 1），geom margin 0（`twin/proxies.py` `CONTACT`；代理已各自長大 PAD；MJX 不支援網格間的 margin），μ 0.3（**佔位**）。撞擊時接觸與 weld 都會讓 v·τ ≈ 0.5 mm（0.5 m/s × 2 ms），迴路約 50 ms 內合回；驗證拒絕開超過 1 mm 的。被動關節的阻尼是佔位的 1e-4 N·m·s/rad，248 種裡 22 種（全是放開）到 3 s 仍在擺（`npm run space` 的 log 逐一列出），所以只要求不穿透、迴路不開，不要求靜止。歷史（舊的宣告對模型 4b465f53，對照用，沒有重跑）：迴路最多開 0.32 mm（併體 0.73）；yaw 38.75° 斷電停在 z −45.98、yaw 49.06°（併體 −46.51、49.4°）；home 只放開 0、1、2 腿停在 (55.96, 11.16, −15.55 mm, −16.26°, −17.60°, −20.13°)（併體 (48.64, 16.96, −13.66, −12.03, −19.04, −19.66)，見下一列）；最低的靜止點 z −85.20（併體 −85.31）；239 種裡 32 種 3 s 仍在擺（併體 75 種） | 摩擦實測 |
| rod_yoke、fork（原生剛體） | 各自是 MJCF body，隨自己的關節（Rr、R2、R3）轉，mount 以 weld 鎖在頂板上（見〈拓撲〉）；代理是每片夾板、每半的凸包，跟著轉。以前併體時代理要每步由 Python 擺正（`balance/riders.py`，已刪；plant 步的 27 %），擺正的代理是零件與它轉半圈的凸包，在認證姿態間讓相鄰兩腿的 rod_yoke 代理互嵌 0.06–0.15 mm（網格相距 2.04–2.17 mm）；現在沒有這個缺陷，`test_pairs_stay_apart_where_the_motion_space_reaches` 把上萬向節的代理對和其他代理對一起驗。放開（對併體模型）：零位 z −20.31（相同）；yaw 38.75° 停在 z −45.98、yaw 49.06°（併體 −46.51、49.4°：差在迴路的軟度內，併體開到 0.6 mm）；home 放開 0、1、2 腿停在 (55.96, 11.16, −15.55 mm, −16.26°, −17.60°, −20.13°)（併體 (48.64, 16.96, −13.66, −12.03, −19.04, −19.66)；推測是頂板以前壓在兩片夾板共用的凸包上、夾板之間其實是空的，**未經目視確認**）。成本見〈原生剛體的成本〉 | — |
| 球撞頂板的切向（μ、e_x） | `balance/ball.py`：高爾夫 μ 0.18、e_x 0.1（Cross, Am. J. Phys. 70, 1093 (2002)：高爾夫球打在拋光花崗岩上，μ 是全程滑動的低角度彈跳平均，抓住時 e_x「約 0.1」）；乒乓 μ 0.25、e_x 0（Nakashima et al. 2010 的球桌定律，Conti et al. arXiv:2606.28805 (2026) 沿用：μ 0.25、抓到滾動為止）。頂板是 PMMA，不是花崗岩或球桌：**假設**相近（硬、光滑）。MuJoCo 接觸的靜摩擦 μ_s 0.4（佔位，≥ μ）：MuJoCo 只有一個係數，所以持續接觸中打滑（flick）以 μ_s 滑、不是 μ；μ_s 取 0.18 時高爾夫在平衡器的急動下微滑過多速率的 REST_S（細步 20 倍、Balance tick +6 %，`test_ball_state_follows_a_moving_plate` 超界），所以靜、動分開。`catching/frontier.py` 的 μ ±50 % 抽樣現在動的是撞擊的 μ（main 動的是 MuJoCo 的） | [`bringup.md` §5.1](bringup.md#51-angled-drops-μ-and-e_x-the-impact-map-balanceimpactpy)：無自轉斜向投 θ 10–70°，邊緣相機讀進出的 v_n、v_t（自轉以畫線的球驗），每顆球擬合 μ、e_x |

馬達已定 SERVO42D；`stewart.xml` 本身的理想伺服只供運動學測試，力學結論一律用 plant（擬合的 42D）。開重力時 xml 理想伺服的力矩只是曲柄端、在佔位質量下的靜態保持力矩。

## 球與平台（`balance/`，球平衡的 plant）

`balance/plant.py` 載入 `stewart.xml`（MjSpec），改成控制器實際面對的機器（只有物理，沒有主機：驅動器收 F5、沒人下指令就停在零位）。主機與韌體在 `host/`，見下節「主機」：

| 項目 | 內容 |
|---|---|
| 驅動 | `balance/drive.py`：每顆一個虛擬 SERVO42D（`docs/hardware/servo42d-model.md` 與 protection bench 的實測行為）＝擬合的 vFOC 串級（`balance/servo.py`，DT 1e-4 s；MuJoCo 預設每 5 個 DT 一步，見〈多速率 plant〉）＋驅動器自己的邏輯：F5 經各自的延遲 td（lumped：擬合值 0.82 ms，bench 的 tick 相位），其他指令在服務時（0.65 ms）生效，依序；F5（跳脫中丟棄；F3 失能時也丟，假設）、F3 使能／失能（運轉中失能被拒；跳脫中使能無效；使能在現位、清掉的落後平移指令座標 Δ）、F7 約 0.1 s 煞停後保持（比它早送、還在延遲中的 F5 作廢：幀依到達順序生效，假設）、0x92 歸零（Δ = −0x39）、0x3D（解除跳脫旗標，1.32 s 後在現位自動使能、Δ 平移凍結的 0x39；+215–315 ms 失聰但照收）；監視器 0x9D（\|0x39\| 超過門檻持續 W → 失能、軸放鬆、0x39 凍結、**鎖存到 0x3D**）與 0x98（本顆沒有任何幀 → 現位硬停、保持使能、丟棄目標），各自一幀設定、都會回覆（`set_stall`、`set_silence`）：0x9D 寫進 flash，送出到回覆 5.4 ms（實測；模型裡是服務後 4.75 ms 回覆、加上一般回覆的 0.65 ms，這個拆法是 ASSUMED），期間不服務任何幀（照收、排隊，prot §5）；0x00 讀回（`stall_config`）；新驅動器出廠值是關（ASSUMED：每個 plant 的驅動器都是全新的，所以每次冷開機都要寫）；讀數 0x31／0x35（單圈絕對角，不受 0x92 與 Δ 影響）／0x39（= 實際 − 參考，目標領先時為負）。0x9D 在 W 之後再晚 `stall_lag` 跳脫（21 次跳脫擬合：從送出起 19.3 ms、RMS 10 ms，減掉擬合的 F5 td → 18.5 ms）。未建模（檔頭列出）：重新使能的 1.5–4° 抖動、讀數量化、0x98 比設定晚的約 2 ms、acc > 0 的超速追趕（K3）。兩種時序：lumped（驗證過的模型：F5 延遲 td、其他 SERVICE）；clocked（即時機器：幀從 `balance/can.py` 的匯流排到達後排隊，每顆自己的 0.995 ms tick 服務一幀（C1，讀取也算），F5 在送出後 td − 0.09 … td + 0.90 ms 生效（依 tick 相位，K7；同匯流排第二顆再晚 0.24 ms），0x3D 後失聰窗內不服務）。→ 馬達轉矩 J0·α → crank 關節（gear η·N）；轉子等的反射慣量是 armature。失能時沒有轉矩，曲柄由負載反驅（加上佔位的定位力矩與摩擦）。`Plant(powered=False)`：驅動器開機時失能（實機上電的狀態） |
| CAN | `balance/can.py` + 時鐘化的 drive（`clock`）：三條 FDCAN + VP230（500 kbps，每條一對腿：0–1、2–3、4–5），幀長 (47 + 8n) bit × 1.1（F5 0.244 ms、讀取請求 0.139 ms；每個讀取、設定各自一幀，位元組數照手冊：請求 2、0x31／0x35 回覆 8、0x3A／0x3E 回覆 3、0x00 讀 3 → 7、0x9D 7 → 3、0x98 6 → 3），同一條依序送（FIFO），三條並行；回覆走同一條線。每顆馬達自己的時鐘：每 0.995 ms tick（±0.5 % 時脈偏差、相位隨機，ASSUMED 分佈）只服務一個本 ID 幀（C1，讀取也算；讀取的回覆在服務 tick 後 `REPLY_PROC` 0.167 ms 才上線（最短往返 0.55 ms 減兩段線上時間，audit A30b；之前是 tick 當下，最短往返只有 0.38 ms）），F5 在服務 tick 後 dead = td − `BENCH_SERVE`（0.334 ms）才起步，所以送出到起步 td − 0.09 … td + 0.90 ms（依 tick 相位）。擬合的 td（0.82 ms）是 bench 那一個相位的值：bench 的 F5 都在 0x31 回覆後約 250 µs 送出、下一個回覆晚 1.75 ms（`raw/*steps*`、`track` 的時間戳；每個 F5 吃掉一個 tick），回覆在 tick 後 0.41 ms 離開（最短往返 0.55 − 請求 0.139 ms，全算處理時間是 ASSUMED）→ bench 的 F5 在送出後 0.334 ms 被服務；0x3D 後的失聰窗內不服務；等待服務的幀放在每顆的 RX FIFO（深 6：bench 依序服務過 6 幀深、更深沒測，上限 ASSUMED；滿了就丟最新到的那幀（ASSUMED：SERVO42D 用什麼 MCU、佇列怎麼丟，文件都沒寫；比照 bxCAN／FDCAN 非覆寫模式），線上照樣 ACK，驅動器看不到、也不算 0x98 的心跳（ASSUMED），`dropped` 計數；測試：10 個請求連發只服務前 6 個；800 Hz F5 + 100 Hz 讀取串流 2 s 一幀都沒丟）。即時 session 用時鐘化的 drive（`firmware.py` 走匯流排、讀取一問一答、最多一個未回請求）；其餘（validate、scenarios、montecarlo、JS 對照）保留集總延遲 td，結果逐位元不變。實測（測試）：串流時每條匯流排負載 0.46（旗標回覆 3 位元組，比 0.47 的預算略低；`controller-g474.md` §3），每條每秒 200 個讀取請求、其中 1/3 回旗標 |
| 球 | `balance/ball.py`：乒乓球（40 mm、2.7 g、薄殼 k≈0.66、e 0.87）、高爾夫球（42.67 mm、45.9 g、k 0.4、e 0.80）。撞擊的動摩擦 μ（高爾夫 0.18、乒乓 0.25）與切向恢復係數 e_x（0.1、0）只在事件映射（見〈撞擊的切向〉），MuJoCo 接觸（滾動、靜置）的靜摩擦 μ_s 0.4，滾動 2e-5 m、扭轉 1e-4 m、空氣阻力 Cd 0.47 與自轉的 Magnus 升力（同 `catching/flight.py`）、剛性面上的 Hertz 接觸時間（乒乓 1.0 ms @ 8 m/s、高爾夫 0.45 ms @ 40 m/s，∝ v^−1/5）：除尺寸、質量外都是**佔位**，量測方法寫在模組檔頭 |
| 接觸 | 橢圓摩擦錐、condim 6；法向是線性彈簧阻尼（solref 直接式 −k, −b），阻尼比由 e 決定；1 m/s 以下固定 2000 rad/s（Balance 的落下逐位不變），2 m/s 以上剛度依接近速度鎖成 Hertz 接觸時間（下節）。球碰得到頂板圓柱、每個零件的接觸代理（`px_*`，球用位元 PARTS = 2，`balance/hit.py` 執行時開關；代理之間用 DYN = 4，常駐）與桌面（平面，在機器最低點：`Plant.table`）；代理與桌面只在球靠近機器、又不在頂板內側上方時才進碰撞（`balance/hit.py` `before`：那裡只碰得到頂板；常駐的話 37 個 body 進 broadphase，每步多 ~10 µs） |
| API | `f5(馬達角, speed, acc)`、`cranks()`（編碼器真值）、`take_load()`、`step()`/`advance(t)`、`pose()`、`place_ball(xy, height, v)`、`release_ball(p, v, spin)`（世界座標任意處放手：投球器）、`penetration()`、`ball_state()`（頂板座標：位置、相對頂板的速度與自轉）；mm、deg、s、rad/s。放球前球是「停放」的（無重量、無接觸），不會掉到頂板上。`mj_step` 後 MuJoCo 的剛體位姿還是積分前的，plant 讀狀態前先補算（`_sync`） |

速度：各層的成本與 RL 可略過哪些，見下方「RL 迴圈：哪些層可以略過」。

驗證（`uv run python -m balance.validate` → `design/out/balance/`；測試 `tests/test_balance_plant.py`）：

| 對照 | 結果 |
|---|---|
| 主機串流同一串設定點，plant 與剛體模型（`mech/rigid.py`，獨立的閉鏈動力學）的平台位姿 | heave／tilt／sway／fast 繞 home（原本的振幅；兩邊都從零位靜止起跑、同一條 min-jerk 走到 home，`balance/validate.py` `rigid_trace`：與原 JS `balance/js_trace.mjs` 的軌跡差 ≤ 1.3e-11 mm，故下列數字不變；零位 → home 那段也受同樣的 1 % 上限，heave z 0.0105 mm）最大差 ≤ 0.0153 mm、0.0040°（fast；其餘 ≤ 0.0108 mm、0.0023°；沒有任何關節碰到 range；[`process/172`](process/172-plant-vs-js-home.png)） |
| 頂板撐在 5°，球從中心放開 vs g(sinθ − c_r cosθ)/(1+k) | 乒乓球 +0.19 %、高爾夫球 +0.08 %（[`131`](process/131-ball-roll.png)） |
| 30 mm 落下的反彈 e | 乒乓球 0.878（設 0.87）、高爾夫球 0.783（設 0.80，頂板退讓）（[`132`](process/132-ball-bounce.png)） |
| 球靜置在水平頂板 1 s | 漂移 < 1e-4 mm |

已知限制：plant 沒有馬達以外的延遲；零件的接觸代理是長大 PAD 的凸包片（`twin/outer.py`），球撞到的是它不是網格；頂板是 6 mm 剛性圓柱（壓克力的彎曲與破裂見 `catching/drop.py`）。
- 零點誤差與延遲估計（P3.9，`tests/test_ident_latency.py`；sim 一次 shake 5 s，每腿 ±1° 零點誤差，真延遲 25 ms）：未修正的 τ 偏 +6 µs（σ 32 µs），用主機 trim 修正後 +10 µs（σ 24 µs）；零點對 τ 的影響低於雜訊，trim 的作用在 FK（腿的真角）。

### 高速撞擊（`balance/hit.py`；`uv run python -m balance.fidelity` → `design/out/balance/impact.json`）

投球器放手後的球可以是 Balance 落下（≤ 0.9 m/s）的幾十倍快：20 m 落下乒乓 8.6 m/s、高爾夫 18.2 m/s，終端速度乒乓 8.6、高爾夫 33.4 m/s。固定 2000 rad/s 的接觸彈簧與速度無關，33 m/s 的高爾夫球會壓進頂板 ~16 mm；真實的球是 Hertz 接觸，越快越短（τ ∝ v^−1/5）。做法：

- **剛度依接近速度鎖定**：每個沒接觸的步依接近速度選彈簧（1 m/s 以下 2000 rad/s，逐位不變；2 m/s 以上取 Hertz 的 τ(v)，之間幾何內插；阻尼比不變，所以 e 不變），接觸中沿用開始時的那一個。接近速度取法向：頂板內側上方是相對頂板（含它的 ω × r）沿頂板法向，桌面上兩步內是 |v_z|，其他（腿、連桿、緣下）取全速（擦過也加硬：保守）。
- **子步**：接觸時間不到 15 步就把 plant 步切成 k ≤ 8 個 mj_step（驅動器轉矩不變、空氣力每子步重算），只在球接近機器或桌面兩步行程內、在頂板內側上方時只在離頂面兩步內。
- **零件**：每個零件的接觸代理與桌面都碰得到；不可能碰到時（遠離機器、在頂板內側上方、停放）移出碰撞（常駐的話每步多 ~10 µs）。
- **自轉**：沒接觸時加 Magnus 升力（同 `catching/flight.py`）；接觸中不加。
- **空氣力自己算、不用 MuJoCo 的流體模型**（2026-10-19 量測：乒乓球帶自轉飛 0.3 s，MuJoCo `fluidshape ellipsoid` 把阻力與 Magnus 係數都擬合到 `catching/flight.py` 的定律，仍差 7.8 mm（擬合的 Cd 只剩一半，升力係數的尺度也不同）；plant 的空氣力與規劃器的 `fly` 差 < 0.5 mm）：規劃器與 plant 必須是同一個定律。投球解算器同理沒有用 `scipy.optimize.root`（慢 3–4 倍、沒有停滯／超速的拒絕：`host/launch.py` 檔頭）。

剛性面（桌面）上，設定值 e 乒乓 0.87、高爾夫 0.80（彈簧解析值 0.873、0.808）：

- 乒乓：v_in 0.91／3.08／8.93 m/s → e 0.879／0.874／0.878，接觸時間 1.563／1.206／0.972 ms，壓入 0.43／1.10／2.60 mm（彈簧解析：1.572／1.210／0.978 ms，0.43／1.11／2.60 mm）。
- 高爾夫：v_in 0.92／4.98／17.66／32.34 m/s → e 0.805／0.809／0.802／0.804，接觸時間 1.561／0.676／0.523／0.463 ms，壓入 0.41／0.97／2.66／4.30 mm（彈簧解析：1.575／0.683／0.530／0.470 ms，0.41／0.97／2.67／4.33 mm）。

通電、停在零位的頂板上 e 相同（乒乓 0.867–0.878、高爾夫 0.789–0.818），沒有一次穿透（球始終在頂面上方）；高爾夫 32 m/s 把頂板撞低 1.52 mm，驅動器飽和（load 1.0，17.7 m/s 起 ≥ 0.97）。零件：高爾夫 15 m/s 撞 rod 壓入 2.11 mm、以 7.7 m/s 彈開（連桿會動，吃掉動量），撞 rod_yoke 6.0 m/s，撞底座 `px_top_plate` e 0.80（12.0／15）；瞄準馬達座的球先擦到 crank_hub。測試：`tests/test_hit.py`（e、Hertz 時間、壓入、不穿透、零件、Magnus 對 `fly`、零件進出、桌面反彈、kernel 對 Python 逐位）。

成本（felix，`thread_time`，µs／plant 步，高爾夫、乒乓）：停放 33.2–34.2、34.2–35.6；靜置在頂板上 49.2–49.4、48.8–50.0；遠處飛行 37.1–37.9、32.9–33.1；撞擊窗（60 ms）3 m/s 37.2–39.4、34.9–39.5，9 m/s 44.2–47.0、39.9–42.3，18 m/s 50.5–50.6、42.8–46.0；`host.perf`：plant 40.7–41.7 µs、tick 622–624 µs、即時 session 1.62–1.63 sim s／CPU s。零件移出與子步只在接觸時，成本與只碰頂板、固定彈簧的舊版持平。

### 撞擊的切向（`balance/impact.py`：事件映射）

MuJoCo 的軟接觸用 restitution 的阻尼 b = 2ζω 當摩擦列的參考加速度 −b·v_slip（摩擦沒有位置項，所以沒有切向彈簧）：每次觸板把接觸點滑動乘上 exp(−2πζ/√(1−ζ²))，與 ω、dt 無關——高爾夫去掉 36 %、乒乓 24 %（G0，`rl/impacts.py`，dt 1.25e-5–6.25e-4 都一樣）。真實的球會抓住：滑動被停下並部分反轉（e_x = −滑動出／滑動入 ≈ +0.1–0.3，Cross, Physics Today 61(9) 84 (2008)），全程滑動的撞擊受 μ 限制。solreffriction 做不到（只有阻尼器不會反轉滑動）。

做法：球在頂板內側上方（球心在 RIN 內）、離開頂面、沿法向相對頂板接近 > V_EVENT 0.05 m/s、這一步會穿過間隙時，在那一步開始套 Routh–Coulomb：J_n = (1+e)|v_n|，切向衝量 P = −(1+e_x)·k/(1+k)·s，上限 μ·J_n（每單位質量；s 是接觸點相對頂板的滑動，含兩者的自轉）；球的速度 += P、自轉 += (−r n) × P/(k r²)，頂板在接觸點受 −m·P，平均分在接觸時間 π/ω_d 內（xfrc 逐子步加上、步後撤掉；一次放在一個子步是 12 µs、1–5 kN 的尖峰），球的 condim 降為 1（無摩擦：求解器只給法向）直到分離（間隙 > 0 且張開）或 2 個接觸時間。法向（e、Hertz 時間、頂板退讓）仍是 MuJoCo 的；低於 V_EVENT 的接觸（滾動、靜置、< 0.1 mm 的小跳）不變。頂板姿態取它的 free joint 的 qpos（xpos 落後一步：頂板以 0.3 m/s 下行時事件會早一步）。切向用剛性頂板（頂板的等效質量 ≫ 球）。

驗證（G0 的 96 例：兩顆球 × 水平／傾 4°／8°／以 0.3 m/s 下行 × v_z 1.0／2.4／4.4 × v_h 0／0.5／1.0 與帶倒旋；完整 plant 對 `routh` 帶 e_x，平均 |誤差|，v_t、ω·r 以入射滑動為單位）：

| | \|Δv_n\| | \|Δv_t\| | \|Δω·r\| | 滑動去除 | 任一 > 5 % |
|---|---|---|---|---|---|
| main（軟接觸摩擦） | 1.8 % | 24.6 % | 47.8 % | 0.30（應 1.02） | 88 % |
| 事件映射 | 1.7 % | 0.9 % | 0.1 % | 1.02 | 2 %（2/96） |

兩個超過的都是高爾夫傾 8°、v_h 0.5：入射滑動只有 0.12–0.16 m/s，v_t 差 9–14 mm/s（v_n 的 0.3 %），是 4.4 m/s 的撞擊讓頂板轉動；v_n 最大 5.0 %（高爾夫、下行 v_z 1.0：頂板在接觸中減速，法向、與 main 相同）。測試：`tests/test_plant_impact.py`（抓住與滑動各一、傾 4°；滾動 0.3 s 不觸發）。

**Balance 不變**：MuJoCo 接觸的靜摩擦 μ_s 留 0.4（撞擊的動摩擦 μ 才是文獻值）。`host.perfab` balance 的 digest 與 main 逐位相同；`balance.validate` 滾動加速度、彈跳 e 與 main 相同；`balance.montecarlo -n 200` 成對：200／200 對 200／200，offset／flick／push 逐項相同（141／200 次逐位相同），只有 drop（落下觸板）變：peak tilt、hop 的中位差 ≤ 0.2 mm／0.001°。

**Catch 重新基準**（main abd89741 的規劃器、同抽樣成對，水平 × 0.0577；拋接每列 112 次、落下 432 次／球；Δ 配對 bootstrap 95 %，括號贏 −輸；`catching/frontier.py` 的 μ ±50 % 抽樣現在動的是撞擊的 μ）：

| 列 | golf main → 映射 | Δ | pingpong main → 映射 | Δ |
|---|---|---|---|---|
| 落下 | 98.6 → 98.6 % | +0.0 [−1.2, +1.2]（+3 −3） | 99.3 → 98.8 % | −0.5 [−1.4, +0.5]（+1 −3） |
| vh 500 ψ 90 | 90.2 → 88.4 % | −1.8 [−7.1, +3.6]（+3 −5） | 93.8 → 90.2 % | −3.6 [−8.9, +1.8]（+3 −7） |
| vh 500 ψ 180 | 99.1 → **91.1 %** | **−8.0 [−13.4, −3.6]**（+0 −9） | 98.2 → **92.0 %** | **−6.3 [−11.6, −1.8]**（+1 −8） |
| vh 1000 ψ 180 | 33.9 → **44.6 %** | **+10.7 [+4.5, +17.0]**（+13 −1） | 37.5 → 44.6 % | +7.1 [+0.0, +14.3]（+13 −5） |

vh 500 ψ 180 的損失全是驅動器極限（saturated／follow：golf 1 → 10、pingpong 2 → 9），vh 1000 的增益是驅動器極限少了（33 → 10、23 → 12；off the plate 41 → 52、47 → 50）。假象把每次觸板的滑動只去掉 36／24 %：球保住較多水平速度、幾乎不帶自轉；真的抓住後水平速度掉得多、帶著頂旋進下一次觸板，規劃器（只看位置、不估自轉）在 vh 500 要追更猛、在 vh 1000 反而少跑。這是推論，**未經單次時序確認**。頂板份額一次給（尖峰）與分散在接觸時間的成對差：vh 500 ψ 180 golf −2.7 [−6.3, 0]、pingpong +0.9：不顯著。

成本：映射本身（μ_s 0.4，交錯 A/B，oscar 負載 2–4）`host.perfab` balance −2.0 [−5.6, +4.7] µs/tick、catch +1.1 [−1.9, +4.2]：不變。

已知限制：Hertz 的 τ_ref 是 ASSUMED（`catching/drop.py`）；頂板與零件被當成剛性面算 τ（頂板是壓克力，實際會更長）；子步之間驅動器轉矩不變（≤ 0.1 ms）。

### 主機（`host/`）

唯一的控制器，模擬與實機共用；PC 與 STM32G474 之間傳曲柄角（IK 在 PC 上）。

| 模組 | 內容 |
|---|---|
| `machine.py` | USB 介面：`send(q)` 曲柄角（rad，IK 的 q[0]，零位 = 0）、`power(action)`（enable、release、stop、clear）、`status()` 每顆最近一次編碼器位置讀數（各自的時間、q，時間是 G474 自己的時鐘；附送出時刻 `now` 與 G474 對主機幀的最小偏移 `off`，主機以 NTP 的 θ = (off − 上行最小延遲)/2 換成自己的時間（`clocksync.py`，audit A30a；即時機器 seed 4、晶振偏 7 ppm：0.5 s 後誤差平均 −0.1 µs、最大 44 µs；lumped 的時鐘就是主機的，時間戳原樣）；速率由主機用每顆自己的兩次讀數與時間戳估，`host.Reading`）＋ 韌體狀態、每顆的狀態、故障訊息。驅動負載實機讀不到，只是 `SimMachine.take_load()` 的模擬診斷，走 frame 的 `sim`。`SimMachine` = `firmware.py` 的 G474 跑在 plant 上；通電的 plant 是開過機的機器（已設定、已致能、零點在零位），沒通電的照 §6 冷開機，只帶出廠校準（`calibrate`：平台在零位時各顆的 0x35、出廠時一次落下讀到的曲柄角；`Calibration`），開機讀到之前不知道任何位置（`status()` 的 q、t 是 NaN，主機視為 `lost`（沒有原點；控制頁顯示 booting），frame 的 q／qd／qTarget 送 null），韌體不碰 plant 的真值（測試：開機期間 `cranks()` 一被叫就失敗；校準的 0x35 偏 0.2 rad，原點就偏 0.2/N）；`level(roll, pitch)` 設編碼器零點誤差（主機看不到） |
| `firmware.py` | 虛擬 STM32G474（`controller-g474.md` §5–6），只經 drive 的幀與讀數認識馬達。每顆一個原點 c：讀數 r ↔ 曲柄 r/N + c，目標 q ↔ F5 N·(q − c)，每次送 0x92 都把原點搬過去（送出後 2 ms 內不讀；匯流排上 0x92／0x3D 之前發出的讀取回覆也作廢（epoch））。匯流排上 F5 由 G474 自己的 800 Hz 計時器送最新目標（§5：與 USB 解耦，多 0–1.25 ms，兩個時脈會拍頻；晶振 ±50 ppm）；讀取一次一個未回、150 ms 放棄、放棄後 3 ms 不送、連 3 次 → fault（C2、§6）；on 時某顆失能（0x3A = 0）也是 fault。狀態與命令在 `fwpower.py`：fault 的出口是 release（先 F5 到各自現位再 F3 0，免得落後被拒）；clear 只解純失速跳脫（0x3D、300 ms 內不讀、1.4 s 後 0x92 重同步 → stopped；沒重新使能或期間又出事 → 回 fault）；enable 要靜止；stop 在 fault／clearing 也有效（停掉保持心跳、煞住）；開機失敗沒有原點，只能重新上電。狀態：booting（設 0x9D 129°/202 ms（`fwboot.py` `stall_err`：上限 2500 RPM 穩態落後的 3 倍，待 bench 驗證）、0x98 0.3026 s；讀 0x35，依降落位的已知曲柄角 ±半圈馬達決定圈數 → 原點；0x92）→ off（失能、照讀）→ enabling（每顆 0x92 → F3 1 → F5 0：就地致能不跳）→ on（主機的曲柄角 → F5；主機沒送時以 800 Hz 重送目前目標當 0x98 心跳；主機靜默 0.25 s → fault）；stop = F7 全煞住保持（stopped，enable 從原地續行）；release 在 on／stopped 須靜止（曲柄速率 < 0.02 rad/s），在 fault 不必，先 F5 到現位、10 ms 後 F3 0，被馬達拒絕就轉 fault；某顆 0x9D 跳脫 → fault，其餘以現位保持（E-stop 之後的 fault 不送 F5：煞車做完），clear 對跳脫的送 0x3D，1.4 s 後在原地 0x92 重同步 → stopped（其餘沒在跑就 → off，F3 0 並檢查）；開機（`fwboot.py`，每顆各自、一次一個未回請求，收到回覆就送下一步）：0x00 讀回 0x9D → 不同才寫 0x9D（C4：寫 flash，回覆晚 5.4 ms）→ 0x98（每次開機都寫：ASSUMED 不存 flash）→ 0x35 → 原點、0x92；放棄的請求在該顆的讀取時槽重問（連 3 次 → fault；0x9D 的寫入放棄了就從讀回重來，3 次 → fault）。實測（測試，三條匯流排）：要寫 0x9D 的開機約 10 ms，已寫過的 3.8 ms；lumped 的開機在第一步就完成（請求都立即回覆）。讀取（`fwreads.py`）的時槽在匯流排上是 F5 計時器的 tick（TIM 中斷發出，每顆每 8 個 tick 一次、六顆錯開；lumped 仍是 plant 步；audit A30b），每個時槽只問一個暫存器、各自一幀：輪替 0x31、0x31、0x3E、0x31、0x31、0x3A（0x31 每顆 66.7 Hz、旗標各 16.7 Hz；輪替樣式 ASSUMED。§3 寫「0x31 為主，0x3E/0x39 穿插」，這裡用 0x3A 取代 0x39：§6 的跳脫判定要 0x3A，韌體沒有用到 0x39 的決策）；檢查 F3 是否生效（enable、release、clear）時，要等「F3 之後才發出的」0x3A 回覆才判定（沒到就插隊問 0x3A、10 ms 後再看）；on 時讀到 0x3A = 0，先問 0x3E 分辨是跳脫（可 clear）還是單純失能，才進 fault；clear 的檢查從 0x3D 後 1.40 s（實測重新使能 1.28–1.38 s 之後）才發的 0x3A 算起，最多等 0.5 s（`CHECK_FOR`：超過一顆失聯腿連 3 次放棄的時間）；等不到的腿不判、不送 0x92（不拿舊讀數當原點），標 off，fault「no 0x3A after 0x3D」。未建模：F3、0x92、F7 的回覆（各 3 位元組，`8C 00 00` 也照回）不上線、也不算未回請求。實測（冷開機、無誤差）：躺在擋塊上 z −20.32 mm、原點誤差 1.7e-16 rad；致能時位移 2.5e-10 mm；放開後 0.13 s 落回擋塊 |
| `host.py` | 每 tick（800 Hz）：模式給設定點 → 每腿都要能閉合，否則保持上一個設定點並標 `unreachable` → 曲柄角（每 tick 不做幾何安全檢查：網格查詢一次 36 ms。安全在下指令前認證：串流目標走牆 `host/wallgate.py`，Go、Script 回 home、way out 走 `host/safety.py`／`host/certify.py`，Balance 的傾斜受 home 認證的上限限制）（`balance/kin.py`，每腿依名稱保持零位的分支，與 `space/platform.py` 相同）。存最近 0.15 s 的設定點與編碼器讀數，供晚到的相機幀查「曝光當時的頂板姿態」（`belief`；編碼器讀數各自依速度外推到曝光時刻）。模式：`Hold`、`Follow`（腳本軌跡原樣串流）、`Balance`、`Motion`。電源：機器不是 on 時不問模式，設定點跟著編碼器（送出的曲柄角 = 讀數，被韌體忽略）；每次轉成 on 就以量到的姿態 `Hold`（`resynced` 計數），不從舊目標跳過去。編碼器讀數沒有任何姿態對得上（FK 從上一個姿態、再從零位都不收斂）→ `lost`：只由 tick 判定，曲柄凍結在失去的那一刻，模式與 Enable 都被拒，找回來時以那裡 `Hold` |
| `modes.py` | `Balance`：相機 → 濾波器 → 平衡器（下兩節），圍繞 `base` 平衡（即時機器 = `motion_space.json` 的 home (0, 0, 30)：傾斜錐 18.0°，零位只有 9.4°；平衡器的輸出是相對零位的平移與傾角，加上 base 的平移） |
| `dynamics.py` | 主機自己的動力學模型（同一份 `stewart.xml`，驅動慣量當 armature，無球）：樹（nv 42）的 M、bias 經 36 列 weld 約束（每腿位置 3 列 + 轉角 3 列：R_a·R_bᵀ 的四元數向量部 ×2·sign(w)）精確化約到曲柄座標，T = [I; X]，Jc_o·X = −Jc_a（LU，奇異時 lstsq），h 的 J̇c·v 用 `mj_jacDot`（含轉動部）；Jq 由 T 的頂板列換成姿態率。`place` 先從目前的被動關節、失敗再從 qpos0 做批次 Gauss–Newton（正規方程，退化時 pinv），被動關節以 arctan2 歸位：3000 個隨機遠跳、144 組動作空間極值間的跳躍全部閉合。對 `mech/dynamics.py`（另一套推導，原 `web/sim/dynamics.js` 的移植，`tests/test_host_motion.py`）：M ≤ 1.2e-3、g、h ≤ 2.7e-3（相對），Jq < 1e-4；felix 308 µs／次（含 qd 377 µs），串流 REFRESH 8 ms 內 |
| `plan.py`、`streambudget.py` | `plan_move`：直線 min-jerk，T_min 由轉速（`Dynamics.rpm_max`：主機參數，預設 2500 RPM＝`balance/servo.py` `rpm_cap`）與轉矩（含 F5 階梯抖動，佔上限 0.8）閉式求得。抖動 = KV·KP·ω·(1/rate + spread)/2：軸以迴路頻寬跟著，α_cmd 回應參考離它多遠；均勻送達時帶寬是一步 ω/rate（集總驅動器實測 112 對 109.5）。實際上幀經過 USB、G474 的送達（2026-10-19 起鎖每顆驅動器自己的 tick、5 tick 送 4，目標取主機軌跡在該幀保持中點的值：`host/fwsend.py`、[`hardware/g474-delivery.md`](hardware/g474-delivery.md)）、CAN 匯流排、各顆驅動器的 tick（讀取也佔 tick），參考值的陳舊度一直在變；手算各項會重複又漏算，所以 spread **在模擬機器上量**（`host/delivery.py` → `web/assets/delivery.json`，`npm run delivery`）：1 Hz yaw 掃到 ~330 RPM，3 組驅動器時脈抽樣 × 16 個 G474 相位各 2.5 s（48 次；只有 1 組 × 8 相位時峰值落在相位之間，少 2 %），漣波 = α_cmd 減它的 20 ms 平均（5 ms 平均會把時序拍出的 50–200 Hz 藏掉），取最差一次的峰值：48 次 196–199（馬達 rad/s² 每 rad/s，均勻步距 109.5 的 1.8 倍；空檔的兩 tick 保持，理論 KV·KP·tick = 174；與相位無關）→ spread 1.02 ms；驅動器碰到上限的一次會被拒絕（α 被截斷會讀低）；任何時序、CAN、驅動器服務、量測協定或伺服參數改了，資產即過期、拒用；USB 偶發延遲（LATE、PC tick 晚、掉幀，假設 1e-3/幀）不在內：疊起來的幀讓驅動器飽和一兩個 tick（舊預算 T 0.301 s 時，一次 LATE 讓移動到負載 0.98）。全是**假設**的時序，實機幀到達沒量過。效果（24 V、轉速上限 2500 RPM；均勻步距時 W 848 RPM、T 0.118 s）：串流 W 580 RPM，測試移動 T 0.156 s（兩者都被抖動綁住，轉速上限 1500 → 2500 不改變它們）；設計比較 `host/delivery_study.py`；即時測試用量測沒用過的時脈抽樣（seed 4）在最差相位跑。`StreamBudget`：串流濾波器在當下姿態的關節空間預算：W、C，每腿加速度餘量 = W 處上限的一半 − 重力，濾波器限制的是伺服追趕的**峰值**而非穩態 A·a（`catch_up`：參考加速度階躍後 α_cmd(t) = H(t)·α_ss，H = V·diag(y_k)·Vᵀ，在馬達端慣量矩陣 Jr = per_torque·M/N 的模態上逐一閉式解；F5 acc = 0 時驅動器的 ṙ = 0，FF 不作用。峰值是穩態的 1.25–1.40 倍；六顆擬合伺服耦合在偏心姿態上的實跑與 H(t) 差 < 1 %，`tests/test_host_motion.py`）；有它時快速滑桿的峰值負載 0.68（沒有時 0.85 > 0.8；均勻步距抖動、12 V 時量） |
| `setpoint.py`、`setpoint_kernel.py`、`motion.py` | 串流濾波器（臨界阻尼二階，加速度、速度依預算等比縮放）；每 tick 的純量算術是 numba 核心（`setpoint_kernel.py`，與 numpy 版逐位元相同：`A·u` 與 `(y∘c)·Vᵀ` 照 Accelerate BLAS 的加總順序手寫，`tests/test_setpoint_kernel.py` 釘住；800 Hz 下每 tick 55 → 6 µs），剩下的成本是每 REFRESH（8 ms）一次的 `StreamBudget.at`（~315 µs，約 48 µs／tick）；`Motion` 模式：`stream(pose)`、`move(start, target, speed)`（靜止才接受），move 結束交給濾波器，串流命令在移動中以原速度接手 |
| `runner.py` | 主機 + 模擬機器 + 相機跑在 plant 的時鐘上：擾動 → 主機 tick（若到期，同一步送出）→ 一步 → 收到的幀；有 `link`（`usb.py`，即時 session）時主機依 PC 自己抖動的時程 tick，曲柄角經 USB 管線到機器，讀到的是 G474 最後送出、已到達的狀態；沒有 link（lumped、驗證）照舊：同一步送到、讀機器的現況 |
| `usb.py` | PC ↔ G474 的 USB 連線與 PC 的 tick（即時 session 預設開、可給 `Live(seed=…)` 重現；驗證類的 lumped 執行不用，結果不變）：兩個方向各一條依序的管線（bulk 端點），一幀在送出後 0.125 ms + U(0, 1 ms) 到（USB FS 等自己的 1 ms 幀），不會超車；每幀 1e-3 機率晚 1–5 ms（PC 沒輪到寫：後面的幀一起等）、1e-4 機率遺失；G474 每個 F5 計時器 tick 回報一次讀數（主機用已到達的最新一份）；PC 的 tick 偏離時程 σ 30 µs，1e-3 機率晚 0.3–2 ms。**數字全部 ASSUMED**（PC、作業系統、G474 的 USB 堆疊都還沒定）。亂數成塊預抽，沒有東西到期的步不做事。PC tick 落在 plant 的 0.1 ms 步格上（σ 30 µs 實際上量化成整步）；晚超過一個週期的 tick，下一個在下一步補上（不跳 tick）。G474 的 mode／power 檢查與 frame 的電源狀態仍直接讀機器（沒經過 link，差 ~1–4 ms）。測試：順序、延遲下限、晚到與遺失比例、tick 抖動、管線同種子同結果、上行每 tick 一份回報、主機讀數的年齡上限；沒有 link 時走原本的程式路徑。綁在 banked 機器上時（`usbring.py`），兩條管線是陣列環（`balance/usblink.py`），韌體 on 且 playout 在跑時，主機 tick 之間的回報與下行幀由 plant 的 kernel 處理（每 tick 少一次 kernel 出口），其餘 Python 用同一組 numba 函式；亂數多預抽一塊，kernel 照生成器的順序取；`SP2_KLINK=0` 回到 Python 管線（參考實作，`tests/test_klink.py` 逐位元對照） |
| `live.py` | 即時 session：主機 + 模擬機器（clocked 驅動器：每顆時脈 ±0.5 %、相位隨機，F5 延遲 td − 0.09 … td + 0.90 ms 依相位；G474 計時器 ±50 ppm）+ PC 的 tick 與 USB 連線（`usb.py`，抖動、延遲、偶爾晚到或遺失）+ 相機，在執行緒裡跟牆鐘跑（每 ~4 ms 一塊、最多 50 ms 模擬時間，也最多半個畫面週期的牆鐘能推進的量（`clock.py` `chunk`：慢機上一塊 50 ms 模擬要 180 ms 牆鐘，畫面曾只剩 5 Hz）；跟不上就放慢，rt < 1，不跳步）。一個 session 一台機器：各顆磁鐵角 abs0 只抽一次，出廠校準在第一次冷建構時量一次（落下前零位的 0x35、第一次落到 R1 擋塊（1.5 s）讀到的曲柄角），之後每次冷開機（重置、換球）都用這份，不讀當下的真值；機器冷開機（`firmware.py`）後關著、躺著（ASSUMED：校準本身沒有誤差；誤差要另給 `calibrate(zero=…)`）；Enable 之後才有模式，機器離開 on 就回 idle。訊息分兩類：主機命令（power、mode、stream、move、script、stopScript：實機一樣有）與 `sim` 動作（`world.py`：放球、落球、彈、推、拿走；換球、時間倍率、重置：實機上是手做的事或不存在）。命令來自某一頁，回覆（`refused {re, message}`、`planned`）只給那一頁；hello、frame（內容在 `report.py`）、`error`（session 或世界的事）給每一頁。Stream ↔ Move 不重設整形；壞命令只回 refused、什麼都不改（模式切換與重建都是全有或全無）；步進或組幀失敗就照原樣重建（on 則在零位、保留模式；否則冷開機），重建也失敗或 RETRY 內再失敗即 fatal。實測 rt 1.01（Stream 58 幀/s，Balance 含球與相機 39 幀/s） |
| `safety.py` | 幾何安全：操作者送的目標先在運動空間（`twin/space.py` → `space/`，同一個行程內）認證才執行。串流一步 1.2 ms（安靜的 P 核，p99 1.4 ms；有負載時 5–9 ms；FAST 牆：網格只用下界，它放行的網格測試必放行；子行程 `host/wallgate.py`，結果每塊輪詢；以前只看運動學 1.27 ms，串流停點 12 % 名目互穿：`docs/architecture.md`〈一道牆〉），含網格的 20 mm move 0.31 s，每 tick 查不起，所以在執行前認證：串流目標從上一個認證點走直線，被牆擋住時沿牆一次一軸滑（`space/project.py` `slide`，每個轉角是一個依序交給主機的認證點）（進 Stream 時從主機的 setpoint 起算，含 move 中途切入；setpoint 必須在 FAST 牆內；不在時（剛 Enable、塌在零件上、停在極限後下垂）先走下面的脫困，只走到第一個 FAST 牆內的樣本（不繞行，`host/live.py`），途中送來的串流目標只留最新一個（frame 的 `target` 就是它），進到空間後從那裡串流過去；設定點還在牆外移動（脫困途中）時，背景認證下選 Stream、Balance、Script 一律拒絕，不在 session 執行緒上就地走第二條脫困；同一個模式再選一次不取消它的進場、不丟保留的目標）（運動學：關節範圍，R1 範圍已含掃出的零件接觸），到不了就停在走得到的地方並回報原因；Move 在 Go 時以 FAST 牆（與串流、滑桿同一道）認證整條直線，離開就拒絕（判定只看這條線本身，與之前查過什麼無關：`space/probe.py`）；起點在空間外（冷機躺在 R1 擋塊上、放開後塌在零件上）時是「脫困」：目標要在空間內；從起點沿直線每 0.15 mm／0.15° 取樣名目幾何（`Space.report`，無誤差球），起點貼著的零件對（≤ 0.01 mm；實機上 FK 誤差還可能顯示略為互穿）最遲在起點之後第 2 個樣本離開（零件最多移 ~1 mm；或還在離開：每個樣本至少淺 0.01 mm、從未深於 0.25 mm、最多 40 個樣本，因為模擬機器陷進所靠的零件 0.18 mm、R1 0.49°），這之前也不能比它到目前最淺的時候更深（report 的 d 有號：互穿時 −d 是深度，`space/depth.py`，進棘輪，一壓就拒絕；但它是下界、只在淺時單調，所以 2 個樣本的上界留著）、之後不能再碰，其他零件對一碰（≤ 0.001 mm）就拒絕；不能有新的間隙不足或關節越界（margin 邊緣 0.01 mm／0.002° 內的雜訊除外，之後就不能再長）、每一項都不能比它到目前最好的值差超過 0.01 mm／0.002°（量測雜訊；棘輪，不會一步步累積；新出現的那一項沒有這份容差），直到某個樣本連誤差球都在空間內，其後整段照一般 move 認證（`host/wayout.py`；取樣之間 ASSUMED：零件每段最多移 ~0.5 mm；誤差帶內只保證名目幾何變好）。每個樣本 ~0.18 s（`report` 要求每對的最近點），所以脫困要幾秒到十幾秒；即時伺服器在背景認證（`host/certify.py`：在常駐子行程裡走（`host/worker.py`：自有 collider、kernel 先編好，default QoS（以前 utility：負載 30–50、plant 只剩 0.23 倍即時的 felix 上，脫困停在 8 % 好幾分鐘；脫困時總有人在等、機器只是靜止，所以改 default），牆鐘上限 60 s（`host/certify.py` `LIMIT`，felix 無負載 4–19 s；暫停與沒人看時不計），超過就以 overloaded 拒絕、後面排隊的指令照常處理，排隊中的串流目標只留最新一個；換模式、Script、Stop、Release 取消時工作立即丟掉（拒絕送給所有頁面：模式是每頁共有的），後面的指令同一輪處理，子行程在下個樣本停下，卡在一個查詢超過 5 s（`GRACE`）就重啟子行程，排在它後面的呼叫交給新的；子行程的閘是它輪詢的共享旗標（mp.Event 的 set 會無限期等每個停住的子行程醒來，子行程停住時被殺，伺服器的 event loop 就永遠卡住）；還沒開始走時 `certifying.stage` 說它在等什麼（建置中、paused、前一個呼叫；等著時被取消的呼叫直接略過，不再停在 starting）；以前在執行緒上，coal 查詢持有 GIL，plant 只剩約 40 % 速度）；主機照常 tick、畫面照送（`certifying` 帶階段與百分比）、機器停在原地，Stop／Release 立即生效），測試與錄製則就地認證；實機主機也不能在 tick 上這樣做；直線把它壓得更緊時（felix 部署的塌落：直線回 home 讓 L1 crank_yoke 一直壓著 rod），先沿缺口的梯度離開所靠的零件（`host/escape.py`：每 4 個樣本解一次 LP，同一條規則判每個樣本），朝目標離不開就朝 home；進入空間後再繞到目標（直線、一次一組軸、或經 home，網格上逐段認證），路點逐一停駐走完（`host/plan.py` `plan_path`）；實測冷機 → home 1.5 s、yaw 塌落 → home 7.5 s、部署的塌落 → home 14–19 s（7 個路點），冷機 → (z −19, yaw 25) 朝目標會壓回 L1 的 R1 擋塊，改朝 home 離開再經 home 過去（以前被拒）。以前起點會被吸到「從零位直線走得到的最近點」再認證，真正走的那段（塌落時前 8 %，L0 × L1 rod_yoke 間隙 < 1.8 mm）沒驗；腳本由 tests/test_space_assets.py 認證（host/scripts.py 釘成同一份），開頭回 home 的直線在 Run 時像 Move 一樣認證，Balance 進場回 home 的直線亦同（move 在自己的一個平台上認證，被拒時串流的游標與 limit 不動）；平衡器繞樞軸傾斜的包絡依球認證過（`motion_space.json` 的 `home.balance`，`docs/mechanism.md`），Balance 的傾角上限 = min(規格 12°, 該球的上限)（`Plant.tilt_cap`，樞軸對不上就拒絕）。plant 的 MJCF 必須是同一個運動空間（signature）；`Plant` 另外拒絕：接觸沒有為這個運動空間驗過的（`balance/fresh.py`：`<text name="contacts">` 由 `balance/contacts.py` 在 `npm run space` 的最後一步、放開與拖動都沒有零件互穿才寫；驗證本身與它之前的認證用 `surveyed=False`）、`motion_space.json` 不等於旁邊 rig、catalog、joint_limits 現在算出的簽章（`space/signature.py`，只讀 JSON ~10 ms；SEARCH、CLEAR、ERR 動過卻沒重算）、`servo.json` 的 dq 擬合用的馬達常數與 `balance/motor_dq.py` 不同（`npm run servo`）。串流整形在兩個認證點之間不是直線（ASSUMED 在 margin 內）；這層之下的網是驅動器的 0x9D：曲柄被送進擋塊會失速跳脫（實測：roll 30° 的 move 讓 L4 落後 5.3 rad 馬達角，202 ms 後跳脫） |
| `report.py` | 頁面與 session 的協議（命令、回覆、hello、frame）。主機告訴頁面的：hello（`balance.{target, settle, tiltMax}`、`sim.{k, drop, landed_mm, dwell, throw}`：`drop` = `balance/scenarios.py` DROP 抽過的方形內切圓（r ≤ 60 mm、高 10–40 mm、|v| ≤ 141 mm/s），只是投球的標籤，接球判定門檻同檔；`throw`：最後一投；`you` 由 `server.py` 補上）與 frame：`host`（實機主機會回報的：編碼器 FK、setpoint、目標 `target` 與設定它的頁 `targetBy`、估計值、電源 `power {state, drives, fault}`、串流被運動空間截住的原因 `limit`、Balance 時相機最後一幀 `cam {t, px}` 與傾角上限 `tiltMax`（換球後以它為準）)與 `sim`（真實頂板姿態、球、驅動負載、`k`、rt） |
| `server.py` | aiohttp：靜態 web/（no-cache）、`/ws` 即時 session（伺服器啟動就建好（`make_app(prewarm=True)`；冷建構在 oscar 低電量模式 ~18 s：兩次 1.5 s 落下、運動空間的網格）；沒有頁面連著、或使用者按了 Pause 時停住（`hwc.serve.gate`），重新整理或新頁面接回同一台機器，不再重建；停住或關機時寫進 `design/out/live/snapshot.pkl`，重啟後從那一刻接著跑（`snapshot.py`）；所有頁面看同一台機器，各有 id）、`/runs/` 錄製。每個請求先過 `hwc.serve.access`：本機（loopback）一律放行，其他裝置要列在 `SP2_ALLOW`（否則 403）；Host 必須是這台的名字且 Origin 要相符（擋 DNS rebinding）；命令裡的 NaN 拒收；寫給某頁的佇列超過 6144 位元組（`hwc.serve.app` `BACKLOG`）就跳過該頁的幀；fatal 時關掉所有連線，頁面自動重連到新 session |
| `hwc.serve.gate`（原 `host/gate.py`；`admit` 在 `host/policy.py`） | 即時 session 跑不跑：沒頁面看（`watched`）或使用者的 Pause（`{type: sim, action: pause, on}`，所有頁面看到 frame 的 `paused`）任一成立就停。session 執行緒在 Condition 上等（不醒：實測暫停中有頁面連著，主機 30 s 0.00 s CPU，頁面 3 s 0 次 rAF），背景的 way-out 認證在下一個取樣點等；狀態原封不動，Resume 立刻從同一刻接著跑。暫停時只收 timescale、Stop、Release、停 script（Resume 時、模擬時間前套用），其餘拒絕；停住前送出一幀說明已暫停（`still`，頁面加入時補送、不會被 backlog 丟掉）。每次改變記版本：停住前做事期間又 Resume＋Pause，會再看一次 |
| `snapshot.py` | 即時 session 跨伺服器重啟：停住（沒頁面、Pause）與伺服器關閉時，把 session 的一切（MuJoCo 狀態、驅動器韌體與匯流排上還在路上的命令（closure 用 cloudpickle 依值寫）、主機模式與運動、相機、亂數流、timescale、Pause）寫到 `design/out/live/snapshot.pkl`（~9 MB、~0.1 s），重啟時讀回。**逐位元相同**：還原後與沒停過的 session 各跑 1 s（含推力、落球、新目標），qpos、qvel、整個 frame、下一個亂數都相同（`tests/test_host_snapshot.py`）。不寫的是由程式與資產建出來的：MuJoCo 模型（依指紋對到新 session 的；球的接觸／重力旗標是執行中會改的，當狀態隨模型參照寫入）、運動空間、認證執行緒。MjData 寫積分狀態加所有固定大小陣列（一步會先讀舊的 xpos 才重算）。只給同一份程式與資產用（`signature`：host/ balance/ space/ twin/ 的 .py、uv.lock、植物的資產）：部署別的 commit、重建模型 → 照舊冷開機。串流的認證游標與截停原因也寫入，還原時在新運動空間重新認證該姿態（不從 pose 0 走）。停住期間只在狀態變了才重寫（page 進出不寫；Pause 中收下的 Stop／timescale 會寫）；恢復執行即刪檔（崩潰不會退回停住那刻）；fatal 死掉的 session 不留快照。安全：檔案 0600、只讀本人且非 group/other 可寫的檔、JSON 標頭帶 body 的 blake2b 與程式簽章，先驗再 unpickle；壞檔、他版、被改過 → 印出原因、刪檔、冷開機；還原失敗也冷開機並關掉半建的 session。頁面不跨重啟：`target_by`、等 way-out 的命令、認證中的 way-out、`held` 都丟掉 |
| `scripts.py` | 腳本情境（原 `web/sim/scenarios.js`，錄下的取樣仍比對：`tests/test_space.py`；Script 模式：先 min-jerk 回主機的 home（`motion_space.json` 的 home，`Plant.home`；Run 時像 Move 一樣認證這段直線），再以回程的終點為中心跑軌跡（偏移量）；push 類的擾動是資料 `(wrench, t0, t1)`，腳本開始時就排定在 plant 時鐘上，停止腳本即取消；世界座標，不隨頂板轉） |
| `world.py`、`pitch.py`、`launch.py` | 模擬世界的手（實機上是人做的事，主機只看到效果）：球的 place／drop／throw／flick／push／remove，以及腳本的推力排程。投球是一次放手（世界座標的球心、速度、自轉），直接給或瞄準：落點、高度、方位、距離，加上速度（平飛／lob）、仰角、飛行時間、頂點其一，`launch.py` 用 `catching/flight.py` 的模型（阻力、Magnus）批次 Newton 解出（每次迭代一次 `fly`；速度夾在 80 m/s、殘差停滯或非有限即停，回傳實際飛過最好的那一投）。不問主機接不接得住：只拒絕非物理的輸入（非有限、> 80 m/s、> 30 m 高／遠、桌面下、在零件裡 > 1 mm、解不出）。DROP 只當標籤（`verified`）。投出時廣播 `{type: throw}`（含主機預測的自由飛行弧與落點），`preview` 只回給問的頁。球的底部到過桌面 5 mm 內就算離開機器（自上次看起的最低點 `hits[2]`，kernel 每步記：在兩塊 chunk 之間從桌面彈起的球也看得到；停放；Balance 時報 error） |
| `disturb.py`、`kinds.py`、`profiles.py`、`response.py` | 世界的外力（實機上來自外面，主機只看到效果；下節）：`{type: sim, action: disturb, kind, …, seed?}`／`undisturb`。種類與欄位、上限在 `kinds.py`（拒絕是 `Refused`），時間形狀在 `profiles.py`，每個事件的回應在 `response.py`，frame 的 `sim.disturb` 給頁面畫 |
| `trial.py`、`battery.py`、`frf.py` | 穩定性電池（`npm run battery`）：同一份即時 session 程式，偏差對同種子的無擾動參考；每種擾動在 Balance／Stream-hold／Move 的裕度、chirp 的頻率響應 |
| `record.py` | 平衡情境錄成回放檔：`design/out/runs/<球>-<情境>.json`（hwc.run/1：`q`、`base`〔真實姿態〕、`extra`〔設定點、球的世界位置與四元數、估計值〕、`meta`〔主機讀到的每一幀等〕，格式見檔頭與 hwc/run.py）+ `index.json` |

FK（`balance/kin.py` `forward`）：以 IK 的有限差分 Jacobian 做 Newton，之後沿用上次的 Jacobian（chord，每次一個 IK）。曲柄解與 Newton 迭代是 numba 核心（`balance/kinkernel.py`，逐位元等於原 numpy：`tests/test_kin_kernel.py`）：一次 FK ~0.26 ms → ~14 µs，`reach`（每 tick 一次）20 → 1.4 µs。

### 外部擾動（`balance/external.py`、`host/disturb.py`）

世界對機器的外力，用來挑戰與驗證穩定性；不是主機的東西（`host/world.py` 的球之外的另一隻手）。

- **施加**：plant 每步的外力在步進核心裡加總（`external.total`，Python 參考 `Plant.step_py` 逐位元一致）：4 個 profile 槽，每槽一張列表（F、M、a，每 K 步一列、零階保持），作用在頂板上固定的一點（頂板座標；F、M 取世界或頂板座標），和 `Plant.wrench` 合成一個對頂板原點的力螺旋，寫進頂板剛體的 `xfrc_applied`（力，與對質心的力矩；MuJoCo 的標準外力入口，MJX／RL 程式直接可用），不另呼叫 `mj_applyFT`。profile 表是自己的：MuJoCo／Playground 的隨機外力是每回合一個樣本，這裡要的是逐位元重播的時間序列（核心內、沒有逐步 Python，並有回應指標讀的計量器）。每步只多一個 4 槽的迴圈：felix（負載 ~30，雜訊 ±20 %）plant 步中位數 47 µs（加入前）／48（閒置）／43（三槽 + 配重都在作用），即時 session ≥ 1.3 模擬秒／CPU 秒。
- **桌面搖晃**：底座以 a(t) 平移 ≡ 每個物體的重力 g − a(t)（等效原理），寫進 `m.opt.gravity`，結束時還原；不改拓撲，MJX 可用。
- **配重**：頂板的子剛體 `load`（無關節、立在板面上），執行期改質量、質心、慣量與幾何（鋼圓柱 h = 2r），再在暫存 MjData 上 `mj_setConst` 重算 invweight0、M0、meaninertia；接觸只對球。沒放時幾何在 group 3（相機的射線略過；曾經在板中心遮住球，平衡器失球），放了回 group 0（真的會擋相機）。這些模型欄位都在快照的 MUTABLE 裡。
- **種類**（`host/kinds.py`）：敲擊（衝量）、推、階躍負載、配重、正弦、chirp（對數掃頻）、風（帶限雜訊，種子決定）、繞軸力偶、桌面搖晃；每個時間形狀可套在力、力偶或底座上。上限高於機器失敗處（敲擊 20 N·s、力 300 N、力偶 30 N·m、底座 50 m/s²、配重 10 kg），讓電池的梯子找得到失敗。
- **一個原語**（`host/primitive.py`）：`{target: plate|ball|base, kind: force|torque|accel|mass, profile: impulse|hold|stream|periodic|noise, size, point, dir}`；九種配方是它的別名（`lower`／`expand`，`tests/test_host_primitive.py` 證明每個配方 = 它的原語，限制是同一組，電池走原路徑）。新的 profile：hold（按著不放直到停）、stream（頁面即時送位準 `{action: stream, vec}`，`id` 省略 = 最新的一條，`end` 結束；夾在手勢上限 `STREAM`，頁面靜默超過 `TTL` 1 s 自動結束）；球上的力（kick = 衝量、nudge/blow = `plant.push`）。頁面的手勢（`web/control/disturb/gesture.js`）：點板 = 鎚擊（按得越久越重，環填滿，上限 `HIT` 2.5 N·s）、在板上拖 = 手推（力 ∝ 拖長，上限 60 N），事後 Disturb 卡顯示「≈ Tap 0.04 N·s @ (30, −12)」與 copy as command（`phrase`）。
- **回應**（`host/response.py`）：峰值偏差（mm、°）、settle（從擾動結束到最後一次離開帶：0.1 mm／0.05° 或擾動前 1.5 倍的基線；Balance 看球回到目標 5 mm 內；放著不拿的配重看它停下的偏差附近）、驅動轉矩佔比與是否飽和、韌體故障（0x9D、0x3E）、球的去向、是否留在動作空間（真實姿態、關節與網格 margin，不含操作誤差球）。即時 session 在模擬時鐘上每 2.5 ms 取樣：主機 tick 第一次越過 SAMPLE 的整數倍時（`runner.on_tick`，在該 tick 設新設定點之前，與舊的 `runner.at` 事件同位置：偏差減去的是上一個 tick 的設定點；主機本來就要回 Python 的那一步，不另開事件），取樣時刻只依模擬時間，與回應何時開始無關；一次讀一次姿態。frame 取走的驅動器負載峰值（`take_load` 會歸零）帶到下一次取樣。網格檢查每秒一次（每次 ~12–25 ms），交給 certify worker（`host/nominal.py`、`Walks.inside`，工作行程啟動時暖好，暖不起來只警告），session 執行緒不跑網格查詢（原本建好後第一次檢查 219 ms，之後每秒 12–13 ms）；答案晚到不擋回應結束，但要等到：worker 還在建或在走脫困時，回應要等答案（牆鐘最多 60 s）；等不到或失敗，`inSpace` 維持已知的、`survived` 為 null（未知不算存活，頁面顯示 ?）。快照不存在途中的檢查（Future 不能 pickle）：還原後重問。

### RL 迴圈：哪些層可以略過

`sh tools/rtf.sh uv run python -m host.perf`（計時一律經 rtf.sh：獨占、不 nice、等安靜）：即時機器的組態（clocked 驅動器走匯流排、固定種子）的三個總數（plant 步、800 Hz tick、即時 session 的模擬秒／CPU 秒）；`uv run python -m host.perfsplit`：各層分開計時、換成佔比。都是 CPU 時間，但忙碌的 Mac 會把工作排到較慢的核心，絕對值仍會放大 1.5–4 倍，**比佔比、或同一時間交錯跑**。一個 tick = 12.5 個 0.1 ms plant 步。條件：Hold 零位、球停放（沒有球的接觸、相機沒有視線檢查、沒有 Balance 的濾波與控制器；平衡時 `mj_step` 與主機的佔比會變）。以下表格是 Python plant 的佔比；換成步進核心與配對閘門之後見下〈步進核心與配對閘門〉。

| 層 | 成本 | RL 可略過？ | 略過的誤差／代價 |
|---|---|---|---|
| MuJoCo `mj_step` | plant 步的 75–86 %（原生剛體；併體時 41 % + riders 30 %，見下〈原生剛體的成本〉）；配對閘門之後的核心 plant 步（批次 37.4 µs）除了驅動器 4 %、阻力 5 % 幾乎都是它 | 不可 | 物理本身 |
| 驅動器（`drive.py` + `servo.py`，六顆 Python） | 9 %；numba 核心（`kernel.py`、`bank.py`）4 %（含每次呼叫 ~1 µs 的開銷） | 不可 | 它就是致動器動態（落後、速度上限、轉矩上限、F5 延遲）；換成理想位置伺服，平台對設定點的 ~4 ms 落後就沒了。0x9D 跳脫要保留當 episode 的失敗條件；0x98 在 800 Hz 串流下不會觸發 |
| 球的空氣阻力（`ball.py` `Drag`；Cd 0.47 是佔位） | id 與係數建 plant 時查一次（以前每步依名稱查 joint／body，負載下一步 195 µs、整個 plant 最貴的一行）；oscar 上 3 %（4 µs） | 乒乓球不可；高爾夫球勉強 | 推球的是重力在頂板面內的分量 m·g·sinθ：0.5 m/s 時阻力是它的乒乓球 19 %（傾 1°）／4 %（5°）、高爾夫球 1.3 %（1°） |
| 相機（`sensor.py`，120 fps） | 2 %（球停放時；放著球要算視線） | 不可（policy 看相機時） | 20 ms 延遲與雜訊是觀測模型的一部分 |
| plant 步其餘的 Python（迴圈、轉矩上限、numpy） | ~22 %；已移進核心（`stepper.py`） | — | — |
| G474 韌體 + 三條 CAN（clocked：匯流排、每顆的 tick、RX 佇列） | 閒置的機器步（沒有主機的 F5，只有輪替讀取）比 plant 步多 10 %，偏低；整個 tick 換成 lumped 只省 5–6 %（韌體是事件驅動，沒事的步不做事） | 可（episode 只在 on 狀態時） | 改 lumped 驅動器（每腿 td 在一個 tick 的相位內抽）、每 tick 直接 F5：少了每幀 ±0.5 ms 的 tick 相位抖動、F5 計時器與 USB 的拍頻（0–1.25 ms）、讀數的取樣（0x31 每顆 66.7 Hz、各自時間戳）——觀測要自己補上取樣與延遲；開機、電源狀態、故障、匯流排負載就不在了 |
| 主機 IK（`host.tick`） | tick 的 3 % | 可（policy 直接輸出曲柄角時） | 輸出姿態就要 IK；運動空間的安全認證本來就不在 tick 上 |
| PC tick + USB 連線（`usb.py`） | 量不到（< 1 %） | 可 | 換成固定 1 tick 延遲：少了 0.125–1.125 ms 的延遲分布、σ 30 µs 抖動、1e-3 晚 1–5 ms、1e-4 遺失（全部 ASSUMED，做 domain randomization 比較好） |

結論：plant 步佔 tick 的 82–85 %（`mj_step` 佔 plant 步的 75–86 %），協議層（韌體、CAN、USB、IK）全部略過最多省 ~15 %。更大的速度要靠批次化（MJX）——每步的 Python（驅動器、riders、plant 迴圈）是它的阻礙。

### 步進核心與配對閘門

即時 session 的成本幾乎都在 plant 步，所以每步的 Python 全部移進 numba（`Plant(fast=True)` 是預設；`Plant(fast=False)` 保留原本的 Python 路徑當參考）。物理與模型語意不變，每一層都對參考逐位比對：

| 層 | 內容 | 對參考 |
|---|---|---|
| 驅動器（`balance/kernel.py`、`bank.py`） | 六顆 Drive + 伺服改成陣列（`DriveBank`；`DriveView` 保留 Drive 的全部介面）；同樣的 IEEE 運算、同樣的順序（Python 的 min／max 語意照抄），參數照 `servo.py` 從 `servo.json` 讀（`kernel.pack`：擬合值加 dq 上限的加速／煞車表，查表與 `servo.ceiling` 同一套運算；`tests/test_stepper.py` 驗 24 V 表與 bench 的 P/\|ω\| 兩條路），`Drive` 自己推出的延遲（clocked 的 dead、0x9D 的 lag）向一顆參考 `Drive` 取 | 逐位相同（`tests/test_bank.py`：每種幀的隨機 fuzz、bench 案例重跑） |
| plant 步（`balance/stepper.py`） | 讀曲柄、驅動器、被動軸、阻力、外力（`xfrc_applied`）、`mj_step` 在同一個 nogil 函式（MuJoCo 的 C 函式經 llvmlite 載入同一份 libmujoco、numba `ExternalFunction` 直接呼叫）；非 F5 幀的 Python callback 由核心交回，同一步從那顆驅動器接續 | 逐位相同（`tests/test_stepper.py`） |
| 批次（`host/runner.py` `_idle`） | 主機 tick、事件、USB、韌體、讀取時槽、相機都沒到期的步一次交給核心；每個門檻照原本那個檢查的比較式 | 即時 session 逐位相同（`tests/test_live_parity.py`：qpos、qvel、act、warmstart、驅動器、韌體、frame） |
| CAN 上的 F5（`balance/canbank.py`） | 三條匯流排改成陣列，F5 幀是資料，韌體沒事時核心自己送達（照 `_events` 的比較式，送達後更新 wake）；其他幀仍是 callback | 同上 |
| 配對閘門（`balance/gate.py`；代理改為動態接觸後模型沒有宣告的對，閘門不作用，待移除） | 幾何體 g 從上次量測起最多移動 D_g = Σ\|Δq_j\|·R_jg（R_jg 與姿態無關：j 的軸到它下面第一個關節錨點的距離，加錨點到錨點、到幾何中心的連桿長，加 rbound；以前是沿樹的偏移總和，最大 2.8 m，機器才 < 0.3 m），一對的距離最多少 D_g1 + D_g2；量到的距離（`mj_geomDistance`）減掉它仍 > margin + gap + 1e-5 m 時，margin 設成 −(rbound1 + rbound2)，MuJoCo 自己的包圍球過濾就在 narrowphase 前丟掉這對。累加的界走到門檻時，先用兩件自量測以來的實際位移重新認證（量測時的姿態對 MuJoCo 最後算的姿態：\|Δ中心\| + rbound·‖ΔR‖₂，加這一步的 D；累加的是路徑長，平台來回一趟就花掉一趟，腿上每個鉸鏈還疊在一起），過不了才重量；量完要撐得過 LIFE = 5 步（照這一步的速度）才關，否則開著 RECHECK 步。Python 自己碰撞模型前（`Plant._forward`）全部打開 | 接觸相同，所以逐位相同（`tests/test_gate.py`：四種放開，最多 6 個代理對同時接觸，與 ±30 mm 4 Hz 起伏；~97 % 的 pair-步被閘掉）。移動中每步的量測（550 對）：起伏 20.7–33.7 → 0.2–0.7 次，Catch 接觸窗 44 → 1.4 次；核心 µs/步（oscar 有負載、lane nice 10，背靠背取 3 次最佳）：起伏 ±20 mm 2 Hz 63.6 → 34.1、Catch 接觸 68.6 → 42.3、反彈 63.1 → 40.0、接觸後 56.0 → 39.0、Table shake 71.4 → 48.8，靜止 25.7 → 26.0 |
| 鎖定送達的時槽（`balance/f5slots.py`、`host/fwkernel.py`） | 韌體的時槽狀態改成陣列（Python 經 view 讀寫，匯流排最近的幀是環形緩衝，Playout 的幀寫穿）。兩顆都鎖定、都 on、沒有保留幀的匯流排：例行 F5、不讀取的空檔（`_partner_read`、`_yields` 照抄），以及六顆都鎖定時 F5 計時器的 tick 與讀取時槽（`_lock`、`_slots` 那時什麼都不做），都由核心照 `_dispatch`／`_slot`／`Playout.at` 的運算與順序處理。某步若有空檔讀取（請求幀與帳務是 Python 的）或某顆的 tick 擬合過期，`ready` 先在副本上試跑派送，把整步交回 Python；Python 自己的步裡到期的時槽也走同一個 njit 派送（`send_bus`） | 逐位相同（`tests/test_fwsend_pin.py`：即時機器與忙碌機器（每個空檔讀取、幀瞄 0.35 tick：略過、等回覆、讓讀），各在兩種 plant 上，digest 與移植前（e91e63d）相同；`npm run delivery` 重跑，`delivery.json` 逐位元組相同；它跑的是 Python plant（`fast=False`），核心那一路的逐位相同只由 pin 測試證明） |
| 進入核心（`host/runner.py`、`balance/stepper.py`） | runner 的 Python 步與其後的批次合成一次核心呼叫（`force`：該步的韌體已跑，先走這步，再照門檻續走；步後的讀取時槽與相機只在門檻擋下時才有事）；`steps` 直接呼叫已編譯的 overload（numba 的 dispatcher 每次呼叫都重判 73 個參數的型別：oscar 負載下 12 對 8 µs） | 同上 |

鎖定送達的成本（oscar，heavy lane，2026-10-19）：tick 420 µs、即時 session 2.95 模擬秒／CPU 秒（`host.perf 6`）；每 tick 的 `_events` 3.1 次，剩下的是主機 tick、空檔讀取、讀取的請求與回覆（CB 幀）；integration 的 plant 步 23.2 µs。

即時 session 的 A/B（`perfsplit`；felix 重開機後安靜時，2026-10-19，負載 2–3，前三輪）：Python 參考 1.58–1.62×、不閘 1.91–1.98×、核心 + 閘門 **2.73–2.86×** 實時；每輪對參考 1.78、1.76、1.69，對不閘 1.44、1.48、1.41；plant 步 核心 + 閘門 51.2 µs（批次 43.3）、不閘 77.5、Python 90.7。負載 45–58 時（nice 10）：核心 + 閘門 1.83–2.10×，中位對參考 1.60、對不閘 1.38；plant 步 49.0 µs（批次 37.4）、不閘 70.8、Python 86.8。

剩下的：閘門後的核心 plant 步幾乎全是 `mj_step`（驅動器 4 %、阻力 5 %），大頭是約束（Newton，nefc ~42；負載下 43 µs，narrowphase 從 49 µs 降到幾乎沒有）。不改結果的選項都量過，全部更慢（felix，對基準的成本倍數）：稠密 Jacobian 1.06、稀疏 1.37、關 island 1.07、關 midphase 1.21、2／4 執行緒 ~40（一步太小）、libccd 1.30；改結果的也沒有更快：關 warmstart 1.09（軌跡差 4.6e-8）、tolerance 1e-6 1.21（1.9e-4）、CG 1.17（1.1e-5）。solver 選項在核心上重量（felix，有電、golf 停放、從 home 串流 1 s 擺動，三輪輪流）：Newton 每步 1 次就收斂（沒有接觸時只剩 weld，代價是二次的，Newton 一步精確），所以 iterations 3、ls_iterations 5、tolerance 1e-6／1e-4 逐位不變，成本 0.87–1.13（負載 55–126 的雜訊內）；noslip 3（0.96–1.20）、關 warmstart（0.97–0.99，差 1e-13 mm）、pyramidal 錐（1.04–1.11；改變球的滾動）也都沒有更快：剩下的是那一次的 Hessian 分解，選項碰不到。把頂板鎖成 mount0 的子剛體（拿掉頂板的自由關節與 bolt0：nv 48 → 42、nefc 36 → 30）plant 步便宜 12 %，平台在 20–38 mm、5–8° 的擺動裡和 weld 版差 ≤ 9 µm、0.002°，但球的接觸變了：接觸點的切向滑動中位 0.07 → 7.8 mm/s（最大 0.23 → 13.3）、互穿 0.1 → 0.5 µm，`test_ball_state_follows_a_moving_plate` 不過。頂板掛在一條腿的開鏈末端，接觸在樹裡看到的頂板輕得多，直接式 solref 的剛度在加速度空間，等於接觸變軟；把 weld 版的 `body_invweight0`／`dof_invweight0` 搬過去沒有用。所以沒做。代理的容差也不再是槓桿：閘門後 narrowphase 幾乎不跑（不閘 78 µs → 50 µs），只有零件真的靠近（放開、落下）時才算。tick 其餘 ~19 %：韌體與 CAN 的 Python（讀取請求與回覆、F5 的送出）、主機 IK 5 %、相機。

風險：核心直接呼叫 `mj_step`，MuJoCo 的 `mju_error`（例如模擬發散）不經 Python 綁定的錯誤處理，行程會中止而不是丟 `FatalError`（未實測）。numba 快取的戳記含每個核心模組整個 import 閉包的雜湊（`source/jitcache.py`：任何被內嵌的模組一改就重編，仍在跑舊碼的行程存下的快取別的行程不會讀到）；乾淨 checkout 第一次編譯在負載 ~99 的 felix 約 2 分鐘，之後讀快取。

### 原生剛體的成本（對併體 + riders）

felix 上 A/B 交錯三輪（A = main 31d1162 併體 + riders、`web/assets` 4b465f53；B = 原生剛體 e6f40a4、同一個動作空間的新資產；兩邊都 nice 10，負載 7–35，別的 session 的測試同時在跑），取中位數與每輪的比值（比值才穩）：

| 量 | A 併體 | B 原生 | B/A（每輪 → 中位） |
|---|---|---|---|
| plant 步（`host.perfsplit`） | 46.3 µs（`mj_step` 41 %、riders 30 %） | 51.5 µs（`mj_step` 75–86 %） | 1.09、1.14、1.18 → 1.14 |
| 即時 session（`Live`，有電，3 s） | 1.78× 實時 | 1.65× 實時 | 0.94、0.92、1.01 → 0.94 |
| `mj_step`（擺動、無球） | 21.5 µs（nefc 18、nv 24） | 41.6 µs（nefc 36、nv 42） | 1.94、3.05、1.74 → 1.94 |
| `mj_step`，接觸全關（golf 落下） | 10.7 µs | 24.0 µs | 2.24、3.81、2.16 → 2.24 |
| 同腿代理對（golf 落下：只留同腿 − 不宣告） | 6.8 µs（24 對） | 12.8 µs（30 對） | — |
| `mujoco.rollout`，8 執行緒，B = 64／1024 | 62–80k／55–69k 步/s | 28–32k／33k 步/s | 0.40–0.60 |
| MJX（JAX CPU；felix 沒有 GPU） | 載入失敗（網格間 margin 0.2 未實作） | 可載入；B = 1 每步 133 ms（負載 28，jit 119 s；負載 ~3 時 132 對的前一版 22 ms）、B = 64 每步 0.95 s（68 步/s，負載 ~3；負載 250 時被 SIGKILL）、B = 1024 沒有跑完：162 個網格對在 JAX CPU 上比 C 慢三個數量級，批次走 `mujoco.rollout` | — |

原生剛體每步的 `mj_step` 是併體的 ~2 倍：約束 36 列、nv 42 讓 Newton 的稠密分解變貴（`fwdConstraint` 12 vs 4 µs；CG、PGS、稀疏 Jacobian 都量過，更慢），代理（Hausdorff 0.1 mm 的凸包頂點比只沿面法向的多，馬達座 264 個）與多出的 mount 下板 × 兩片夾板讓碰撞多 ~7 µs；省掉的 riders（~14 µs）只補回一部分，所以即時 session 慢 ~6 %（仍 > 1.6× 實時；負載 22 時兩邊都 0.88×）。換到的是物理：沒有幻影接觸（`test_pairs_stay_apart_where_the_motion_space_reaches` 全部代理對一起過）、放開時迴路最多開 0.32 mm（併體 0.73）、3 s 仍在擺的斷電 32 種（併體 75）、沒有逐步的 Python（可以 `rollout`、MJX）。批次時併體沒有 riders 就是錯的模型（代理不隨 Rr、R3 轉），所以 rollout 那一列只是速度參考。把同腿的馬達座、端板放寬到 tol 1 mm 會讓認證姿態上 end_plate_b × 馬達座互穿 0.14 mm（tol 0.1 時只剩 0.21 mm），所以沒做；馬達座拆成 3 片時端板各碰到其中 2 片，配對反而多（同腿 42 vs 30），量不出變快，也沒做。end_plate_a 切成 3 塊（`px_end_plate_a<i>.<k>`，宣告的對仍 483）的 `mj_step`，同一行程裡切前（整塊凸包，其餘相同）與切後的 plant 交錯，每窗 500 步、先後輪流，中位數成對差：靜置在零位 53.10 → 54.13 µs（+1.1，40 窗），零位斷電 1 s 76.16 → 69.62 µs（−6.5，60 窗；兩邊 1 s 內都沒有接觸），即量不出代價（差在雜訊內；多 2 個 geom，對的數目不變）。

### 多速率 plant（`balance/multirate.py`、`balance/macro.py`）

plant 的步長 1e-4 s 只是因為 SERVO42D 在那裡擬合；MuJoCo 的剛體、weld（solref 1 ms = 5e-4 的 2 步：`stewart.xml` 本來就是 5e-4 設計的）、機器的接觸對（2 ms）在 5e-4 都解得開，而 `mj_step` 佔核心步的九成。所以**驅動器留在 DT、MuJoCo 每 K = 5 個 DT 一步**（`balance/plant.py` `MACRO_DEFAULT`；`SP2_MACRO=1` 或 `Plant(macro=1)` 回到單速率，逐位與舊版相同；`fast=False` 的 Python 參考永遠是單速率）。1e-3 沒做：weld 會被 refsafe 夾到 2 ms（本表〈佔位值〉：斷電多沉 0.05 mm），省下的只剩 ~20 µs／tick。

**耦合怎麼選**。共模擬的兩種標準作法（Gear & Wells 1984 的多速率分割；Kübler & Schiehlen 2000、Arnold 2007、Schweizer et al. 2015 的介面 Jacobian 耦合）：(1) 零階保持轉矩：MuJoCo 一大步、驅動器在這一大步裡看到的是保持住的軸狀態——等於把 kp 450、kv 389 /s 的串級改成 2 kHz 取樣加半步延遲（ω_n·H ≈ 0.2，相位少約 6°，阻尼比從 0.47 掉），改的正是擬合出來的那個迴路；(2) 轉子慣量留在 MuJoCo（armature），電氣與控制器在快的那邊——但控制器要 10 kHz 的軸狀態，仍然要有人在大步裡推出軸。所以取 (2) 的形式加介面 Jacobian：大步裡每根曲柄在**整台機器的線性化響應**上前進，
q̈ = b + A·(τ − τ̄) + A_w·(w − w̄)，τ = η·N·J0·α + (N/η)·被動力矩（曲柄廣義力）、w = 頂板的 xfrc，
A = ∂q̈_crank/∂τ_crank（6×6，含 armature、平台、weld、接觸：對角 ~250 rad/s²/(N·m)，只算 armature 是 325）、A_w = ∂q̈_crank/∂w（6×6），由 MuJoCo 自己的加速度階段做有限差分（`mj_forwardSkip` 從速度階段，~4 µs 一欄，13 次 + 一次還原，每 4 ms 一次；不動 warmstart，所以全細步時逐位不變）；b、τ̄、w̄ 是上一個 MuJoCo 步的曲柄加速度與力。驅動器每個 DT 讀預測的軸（半隱式 Euler，同 MuJoCo 的積分器），大步結束 MuJoCo 用這一大步的**平均**轉矩、被動力、外力（各曲柄的衝量精確；外力每個 DT 照常計量）走 K·DT，它的狀態取代預測（corrector；`Plant.mr.stats()` 記差距：擺動與 tap 下最大 1–2e-3 馬達 rad、RMS 1–2e-4）。

**事件式細化**（`ball_coarse`，每個大步開始時判）：球離任何東西都遠（`hit.near`，兩個大步的行程）、在頂板內側上方而沒碰到，或**靜置**在板上——在板上、法向相對速度 < 5 cm/s 持續 3 ms（撞擊的法向速度只在接觸時間的一小段經過 0）、接觸點滑動 < 5 mm/s（頂板被敲得比摩擦能帶動的還快時，接觸要重新解析）——才走大步；其他（邊緣、零件、桌面、撞擊）走一個 DT，就是原本的單速率步（`hit.py` 的子步一起）。靜置的接觸不需要撞擊的 PER_CONTACT 步，只要彈簧穩：ω·h ≤ 0.34（5e-4 的大步裡 3 個 `mj_step`）。量過：0.5 時在搖擺頂板上滾的球滑動 2.6 % 速度、1.0 時 6 %，單速率 0.18 %，0.34 時 0.20 %（`test_ball_state_follows_a_moving_plate` 的門檻 2 %）。把靜置接觸的阻尼調高（ζ 0.5／1）試過：讀數更糟或發散，沒用。

**讀與寫**。大步裡 `d` 是大步開始時的狀態（落後 ≤ 0.4 ms）：`cranks()` 回預測的軸（編碼器的真值）；`view()`（`pose()`、`ball_state()`、相機、`host/readout.py`）把 d 依它的速度推到現在（再加上一步的加速度試過：靜置接觸以彈簧週期振，讀數更糟）；直接讀 `p.d` 的（頁面的 frame）看到 ≤ 0.4 ms 前的狀態。軌跡與核心怎麼被分段呼叫、與誰讀都無關（`tests/test_multirate.py`）。Python 寫狀態前先 `flush()`（把未完成的大步依已有的 DT 走完）：放球、丟球、kick、收球、丟球的保存與還原（`host/world.py`）、配重、`set_j0`；`snapshot()` 也先 flush；`restore()`／`_forward()` 開新的大步、A 重量。

**驗證**（`uv run python -m balance.mrvalidate`，雲端 24 workers ~12 min；每個 case 在自己的行程裡以 `SP2_MACRO` 跑 1 與 5；有種子的取 1–6（Balance 電池 1–3）的中位數，容差至少是舊版種子之間的半全距：那些跑只差機器的抽樣——相機雜訊、時脈、USB）：**338/338** 在容差內（`design/out/multirate/report.md`）。摘要：

- validate 對剛體模型（sway x／fast z 最大誤差 mm）：0.0032／0.0066 → 0.0029／0.0047（容差 ≤ 舊 + 0.02；測試 1 % 振幅）。
- validate 解析：roll 加速度相對誤差 golf／pingpong 0.08 %／0.12 % → 0.08 %／0.20 %（±0.5 %，測試 1 %）；反彈 e golf／pingpong 0.783／0.878 → 0.778／0.873（±0.02，測試 ±0.04 對目標）；移動頂板上的球 fd−vel、滑動（÷ 速度）0.28 %、0.18 % → 0.58 %、0.20 %（測試 ≤ 1 %、≤ 2 %）。
- fidelity（122 項撞擊）：剛性面 golf 33 m/s e、接觸 ms、深 mm 0.804、0.463、4.30（兩者相同）；頂板 golf 2 m/s 0.798、0.802、0.485 → 0.795、0.802、0.484；容差 e ±0.02、時間與深度 ±5 %。
- mech.sim sway／fast（±5 %）：追蹤 x 最大 mm／z 最大 mm 0.503／1.533（兩者相同）；峰值轉矩 N·m、峰值負載、dτ/dt RMS 0.1355、0.350、133.7／0.2776、1.00、380.9 → 0.1356、0.350、134.0／0.2773、1.00、381.6（±5 %、±5 %、±10 %）。
- catch 100 mm 落下（6 種子）：掉球、land_v_rel mm/s、hop mm、settle s 0／6、273、2.42、0.40 → 0／6、268、2.12、0.38（種子半全距 111、1.7、0.29）；Disturb shake 5 m/s² 3 s（6 種子）：存活、peak mm、peak °、球最遠 mm 6／6、14.63、11.45、38.95 → 6／6、14.63、11.44、39.03（±5 %）。
- 電池 Balance（9 梯 × 3 階 × 3 種子）：tap 側 0.2／0.4 N·s peak ° 0.211／0.325 → 0.204／0.341（種子半全距 0.017／0.030）；push 20 N、step 20 N、wind、table shake 4 m/s² 0.255 mm、0.102 mm、0.225 mm、11.41° → 0.255、0.102、0.221、11.42°（±5 %）。
- delivery.json（`npm run delivery`）spread、峰值 α 漣波 /(rad/s)：1.0247 ms、199.24 → 1.0304 ms、199.74。

Balance 裡側敲的傾角峰值是平衡器對球被敲動的反應（純平台 Stream 只有 0.02°），它放大了球的差異：沒有滑動規則時差 −30 %，加上後 −3 %／+5 %（球最遠位移相同到 1 %）。`follow fd-vel, every DT` 2.8 %：大步裡的讀數是外推的，大步結束時跳 ≤ 1 µm，逐 DT 差分就放大；在 MuJoCo 自己的狀態上差分是 0.58 %。

**速度**（oscar、`sh tools/rtf.sh uv run python -m host.perfmodes`，獨佔、同一份程式 SP2_MACRO=1 對預設）：

| 模式 | rt 單速率 | rt 多速率 | 倍數 | 核心 µs／tick（單 → 多） | Python µs／tick |
|---|---|---|---|---|---|
| balance | 2.10 | 2.55 | 1.21× | 408 → 309 | 186 → 182 |
| catch（落下前，球在板上） | 2.10 | 2.54 | 1.21× | 403 → 303 | 193 → 189 |
| disturb（shake） | 1.91 | 2.34 | 1.23× | 454 → 338 | 201 → 197 |
| return | 2.61 | 4.26 | 1.63× | 317 → 138 | 162 → 156 |
| stream | 3.57 | 5.77 | 1.62× | 250 → 117 | 100 → 99 |
| script | 2.94 | 5.43 | 1.85× | 323 → 127 | 103 → 103 |
| hold | 3.56 | 5.83 | 1.64× | 251 → 117 | 100 → 97 |

沒有球（或球在空中遠處）的模式核心少一半多（每 tick 12.5 → 2.5 次 `mj_step`，加 A 的差分 ~10 µs／4 ms），1.6–1.85×。**球在板上的模式只有 1.2×**：Balance 實測 100 % 的大步都是 coarse（法向相對速度中位 0.7 mm/s、滑動中位 1.1 mm/s），但靜置接觸每個大步要 3 次 `mj_step`（ω·h ≤ 0.34，上面的滾動滑動量測），每秒 6000 次，核心剩 ~300 µs／tick。2–3× 在這些模式要再往下：球的接觸要細步、平台不用，下一個槓桿是把球拆成自己的細步子模型（球 + 頂板的運動學，~µs 一步），只把接觸反力的平均交回平台的大步；或量出球的真實靜置剛度後改 CONTACT_W（現在的 2000 rad/s 是撞擊時間的選擇，不是量的）。Python 每 tick 100–200 µs 沒動（核心歸零的上限：balance 3.2×、stream 3.5×）。

### 相機與估測（主機看到的球）

| 模組 | 內容 |
|---|---|
| `camera.py` | 針孔（焦距由 rig.json `camera.fov_v_deg`）+ 兩片壓克力（固定的 cover、跟著姿態轉的頂板）：平板只讓光線側移 t·(d_in/cosθ_in − d/cosθ)。`project`（點→像素，固定點迭代）、`backproject`（像素→頂板上某高度的平面，閉式）。`Sightline`：mj_ray 從鏡頭到球心，透明件（alpha<1）穿過，頂座、連桿會擋；visual meshes（group 2，模型 97 % 的面）不在 plant 的物理模型裡，視線另打 `balance/visual.py` 的視覺模型（同一棵樹、只含這些網格，第一條視線才編譯；qpos 照抄後 mj_kinematics），兩邊取最近：與整模型逐條相同（12 500 條、25 組隨機構型；`tests/test_visual.py`） |
| `sensor.py` | 模擬機器上的相機。`CameraSpec`：120 fps、延遲 20 ms、0.3 px 雜訊（後兩者**假設**；`Trial` 要求 1 個主機 tick ≤ 延遲 < 濾波器歷史 0.15 s）。即時 session 的相機自己跑時脈（`Sensor.drawn`）：雜訊種子與第一次曝光的相位（一幀內）從 session 的 rng 抽，與驅動器、G474 的時脈同源；試驗（`Trial`）照舊傳自己的種子、相位 0。球還沒放上（停放）時幀沒有像素。用真實姿態成像，幀只帶像素；反投影是主機的事（`host/modes.py`），用它「以為」的姿態：`belief="lagged"`（預設：當時生效的設定點往前 4 ms，即平台實際所在——驅動器跟隨設定點落後 ~4 ms；編碼器零點誤差看不到）或 `"command"`（當時生效的設定點本身，領先平台 4 ms：對照用） |
| `estimator.py` | 每軸 [p, v, b]（b：加速度偏差，吸收水平誤差、滾動阻力）；輸入 a = g 在頂板的切向分量/(1+k)，用主機預期的姿態。幀晚到時倒回曝光時刻更新、再用存下的輸入重播到現在（歷史 0.15 s） |
| `loop.py` | `Trial`：主機（Balance 模式：每 tick 預測 → 策略（只看估計值）→ 設定點；幀到就反投影、更正）＋ 模擬機器 ＋ 相機，跑在 plant 的時鐘上（`host/runner.py`）；`events` 排程擾動，`level` 設零位水平誤差；`base` 是平衡的中心（≠ 0 時先像即時機器一樣以半速 min-jerk 從零位移過去，期間相機與濾波器照跑，`t_base` 到達）。機器沒在 on（stopped、fault、off）或姿態未知（lost）時主機不要姿態，但幀照來：濾波器以主機的 setpoint（沒在 on 時是編碼器讀到的姿態，lost 時是最後一個）預測到幀的時間（`host/modes.py`）；曾因此在接觸撞擊後崩潰（幀比濾波器新） |

驗證（`uv run python -m balance.sensing` → `design/out/balance/sensing.{json,png}`；測試 `tests/test_balance_sensing.py`）：

| 對照 | 結果 |
|---|---|
| 視野邊緣、10° 側移 vs twin（`twin/camera.py` 另一套公式） | 1e-6 mm、相對 1e-9 |
| 傾斜頂板上投影→反投影 | < 1e-8 mm |
| 晚 20 ms 的幀 vs 準時的幀（合成數據） | 估計值與共變異數相同（< 1e-9） |
| 未建模的 400 mm/s² 推力（`accel` 300） | 偏差 b 6 s 學到 ~90 %（`accel` 是白加速度的 √PSD，mm/s^1.5：速度 σ 每 √s 長這麼多；越大 b 學得越慢） |
| 開迴路（頂板 ±1.5° 搖、高爾夫／乒乓球，belief=command） | 單幀 0.08 mm rms；濾波器「現在」的位置 0.20 mm、速度 6.8 mm/s rms；直接拿最新一幀當現在是 0.64–0.97 mm（延遲補償 ~4×）。`accel` 300 時是 0.115 mm、3 mm/s（[`process/134`](process/134-sensing.png)，當時的預設），預設改 1000 是為了閉迴路（下節） |
| 遮擋與出畫（零位，5 mm 格點） | r ≤ 120 mm 全部看得到；被擋從 r ≈ 120 起、只在三組頂座方向（±10° 寬，如 −150° 附近）；出畫從 r = 125 起 |

已知限制：球像取球心投影（實際擬合輪廓在視野邊緣偏 ~1 mm）；沒有動態模糊、曝光時間、滾動快門；延遲與像素雜訊待實測。

### 外部相機（頂板邊緣三顆，`balance/extcam.py`）

三顆相機裝在移動頂板的邊緣、隨板動（世界位姿 = 曝光時刻真頂板 × 安裝；主機用它相信的頂板還原射線），每顆一條射線進 `host/flight.py` 的濾波器（`ray`，Joseph 更新，晚到的觀測倒回重放，不用未來資訊）。不開 `ext=` 時 Catch/Return 位元相同於沒有此功能。細節、假設與全部表格（驗證、水平誤差、佈局研究、慣量與間隙、天花板、接縫）在 [`docs/hardware/extcam.md`](hardware/extcam.md)。

驗證摘要（球在水平頂板上方，領先量 = 閘門 n ≥ 4 條觀測且 σ_vz ≤ 80 mm/s 成立後到觸板剩下的時間，ms；中位數 4 seeds，`uv run python -m design.extcam_validate` → `design/out/extcam/validation.{json,md,png}`）：

領先量（ms），板下（今天）／ext3／ext3_fast／ext3_ideal／ext3_best：0.5 m 落下 152／274／295／304／290；1 m 127／367／404／422／388；2 m 48／446／529／570／478；4 m 0（看不到）／174／241／282／171。

三角化 σ（300 mm 高）：ext3 0.12/0.12/0.26 mm（x/y/z），ideal 0.02/0.02/0.03；對 `Stereo` 閉式深度比 1.01。最佳佈局（`uv run python -m design.extcam_layout`，322 個，無 plant 代理）：仰角 ~45°、直式、2.4 mm/102° 鏡頭（`ext3_best`：az 7.5°，320×240@480 為**假設的模式**；`ext3_listed`：規格表模式 1280×960@120，3 條 USB）；預設（瞄上方 300 mm）最後 100 mm 只有 36 % 被 ≥ 2 顆看到，最佳 98 %。三顆 20 g 使傾斜慣量 +25 %、質量 +10 %（`design/extcam_hw.py`；stewart.xml 未改）；機身到腿/連桿最小距離 18–35 mm（258 個可解姿態）。

### 平衡器（`balance/control.py`）

| 項目 | 內容 |
|---|---|
| 模型 | 每軸積分器鏈 ṗ = v、v̇ = a + b、ȧ = w；a 是傾斜給球的加速度（控制器自己的狀態，平台 ~5.5 ms 跟上：`fit_lag` 在即時機器上（clocked 驅動器、G474 計時器、USB、F5 速度 2500，種子 0 依 `host/live.py` 的順序抽）量到 4 Hz 增益 1.00、相位 −7.8°、τ 5.45 ms；繞零位量的，平衡在 home，主機與試驗都用它），w 是輸入 |
| 律 | LQR（連續 Riccati），狀態 [∫e, e, v, a + b]，Bryson 權重 i 3 mm·s、e 10 mm、v 200 mm/s、a 1000 mm/s²、j 5000 mm/s³；積分只在離目標 40 mm 內、球慢於 60 mm/s、且不在傾斜上限時累積（風的極限 0.48 → 1.13 m/s²）；`_guard` 在大偏置下依傾角速率上限提早煞車（60 mm 沉降 0.70 → 0.46 s）；量測、基準、沒用的路見 [`balance-limits.md`](balance-limits.md) |
| 傾斜 → 姿態 | a = g/(1+k)·(sin pitch, −sin roll·cos pitch) 的精確反解，上限 12° |
| **支點** | 球在繞「頂板下 h」的軸轉動的頂板上：(1+k)·s̈ = (h + (1+k)·r)·θ̈ + s·θ̇² − g sin θ（Lagrange）。姿態原點在頂面下 43 mm：快速傾斜會把球甩出去。改繞頂面上 (1+k)·r 的點轉（高爾夫球 29.9 mm），θ̈ 項消失。同一個 60 ms、6° 的斜坡：繞原點球被甩 94 mm/s，繞支點 2.9 mm/s（`tests/test_balance_control.py`）。兩軸同時傾斜時 Ry·Rx 會讓頂板繞法向扭 −sin(roll)·θ̇_pitch：roll 10° 下同一斜坡，60 mm 外的球被甩 ~15 mm/s（仍遠小於 94）；改用無扭轉的傾斜可降成二階，目前不需要。代價：平移 (I − R)·c，12° 時 ~15 mm |
| 限制 | 傾斜速率 100°/s（速率與 θ̈ 限制用小角度斜率 g/(1+k) 換算，12° 時鬆 ~2 %）；θ̈ ≤ 0.5·g/max(s, 10 mm)（頂板在離中心 s 的球下以 s·θ̈ 下墜，超過 g 球就離板：沒有這條，回轉與撞上限時跳 0.7–1.2 mm）；接近 12° 上限前先煞車 |

擾動（`uv run python -m balance.scenarios`；每次主機先從零位移到 home（`motion_space.json`）並在那裡平衡 0.3 s（沒有球；與即時機器相同，傾角上限 = min(12°, 該球在 home 認證的上限)：在零位傾斜會撞上自己的馬達座——接觸代理（MJCF）擋下之後才看得出來），再放球；「收斂」＝從此一直在目標 5 mm 內且貼著頂板（間隙 < 0.5 mm），且至少維持到結束前 0.5 s）：

| 擾動 | 高爾夫球 | 乒乓球 |
|---|---|---|
| 從 (60, −40) 靜止放開 | 0.75 s 進 5 mm，最終 0.10 mm rms | 0.80 s |
| 中心，0.5 s 時彈 400 mm/s（無自轉：先滑，之後以 400/(1+k) 滾） | 0.88 s，最遠 55 mm | 0.87 s，49 mm |
| 中心，水平推力（世界固定）600 mm/s² 等效 0.5 s | 0.70 s，最遠 17 mm | 0.71 s |
| 從 30 mm 高落下、帶 170 mm/s 側向速度 | 0.71 s（彈跳停了才算；0.3 s 後最高仍彈 8.4 mm） | 1.21 s（21 mm） |
| 零位水平誤差 roll 1.5°、pitch −1°（編碼器零點誤差，主機不知道） | 真值停在 2.6 mm 外 | 2.5 mm |

水平誤差那一列不是控制誤差：主機用「自己以為的姿態」反投影（belief=command），頂板實際偏 1.8°，球心在頂板座標裡就偏 ~64 mm × 1.8° ≈ 2 mm，相機看不出來。誤差在編碼器零點，所以編碼器 FK 也看不出來；要消掉只能量測水平（例如放球在中心時的靜態偏移、或頂板上的傾角計）再校正零點。

Monte Carlo（2026-10-18 以前、繞零位、上限 12° 量的；尚未在 home 重跑）（`uv run python -m balance.montecarlo -n 200`，種子 0）：擾動（偏置 r ≤ 90、彈 200–600 mm/s、推 300–800 mm/s² 0.2–0.8 s、落 10–40 mm）× 球 × 延遲 10–40 ms × 雜訊 0.2–1.0 px × 水平誤差每軸 ±1.5°：**200/200 收斂、無一掉落**；中位 0.74–0.99 s、p90 1.02–1.44 s、最慢 1.81 s（乒乓球落下，彈跳拖長）；最遠 114 mm（600 mm/s 的彈，板緣 140）；非落下的跳 ≤ 0.19 mm；穩態 rms 中位 1.4 mm（水平誤差造成，見上）。延遲、雜訊與收斂時間的相關係數 0.01、0.03：延遲補償有效（圖也是繞零位時的：[`process/138`](process/138-balance-scenarios.png)、[`139`](process/139-balance-montecarlo.png)）。

尚未做：落下時「接」（球著地瞬間頂板往下讓、吸能，消掉反彈）；用平移加速度輔助；目標軌跡追蹤；相機延遲與雜訊、球的摩擦與滾動阻力、真實水平誤差的實測。
