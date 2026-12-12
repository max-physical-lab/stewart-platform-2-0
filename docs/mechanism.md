# 機構與運動學

所有數值都由 `twin/rig.py` 從 `cad/simplified.step` 抽出（web/assets/rig.json）。CAD 改了就重新 build，**不要在這裡手改數字**；本頁只記錄結構、慣例，以及 2026-10-17 那版 CAD 的量測值，方便對照。

## 拓撲：6 × R-U-S（等效 RUS）

每條腿是 6 個轉動關節串成的鏈（結構已用逐 solid 隔離渲染確認過，圖見 `docs/process/03–07`）：

```
frame ─A(馬達,主動)→ crank ─Rc→ crank_yoke ─R1→ rod ─Rr→ rod_yoke ─R2→ fork ─R3→ mount ═(3×M3)═ moving_plate
                         └── 下萬向節 (Rc⊥R1，交於 lower) ──┘   └──── 上萬向節 (Rr,R2,R3 交於 upper) ────┘
```

| 關節 | 位置 | 實體 |
|---|---|---|
| A | 馬達 → 減速箱 → hub，同軸 | 主動（兩級 GT2 皮帶，N = 16，[`mechanics.md`](mechanics.md) §1） |
| Rc | 曲柄的 6 mm 軸 ↔ 夾具的軸承 | 被動；繞曲柄臂自轉 |
| R1 | 夾具叉口的軸承 ↔ 連桿端板的舌片銷 | 被動；跟 A 平行（相差 0.46°） |
| Rr | 連桿 ↔ 上夾具的軸承 | 被動；連桿自轉 |
| R2 | 上夾具眼孔的軸承 ↔ 叉的銷 | 被動 |
| R3 | 叉軸 ↔ 頂座的軸承 | 被動 |

- 下關節 Rc+R1 = 萬向節（2 DOF），中心是 `lower`；上關節 Rr+R2+R3 = 球關節（3 DOF），中心是 `upper`。所以每腿 = R + U + S（6 DOF）。
- 運動學等效為經典旋轉式 RUS：決定曲柄角的只有 `pivot`、`lower`、`upper` 三個點加兩個長度。
- 實測：抽出的軸線都通過共同中心，**誤差 < 0.01 mm**（這是 build 時強制的閘門）。之後把各軸理想化成恰好穿過中心。

## 幾何（2026-10-17 CAD）

| 量 | 值 |
|---|---|
| 曲柄長 `crank_len`（pivot→lower，STEP） | 68.80 mm（六腿一致到 0.001 mm） |
| 目前 build 的曲柄（stand-in） | 108.6 mm（`cad/hardware.json`；待 STEP 重匯後刪除該欄）。零位曲柄 +16°（`crank_rest_deg`）：CAD 角度下 R1 為 −28.4°，越過 −25.66° 極限 |
| 連桿長 `rod_len`（lower→upper） | 165.02 mm |
| pivot | 半徑 163.2 mm（CAD 158.2 + 曲柄延伸 e=5），z=20；方位角 71.0° / 109.0° / 191.0° / 229.0° / 311.0° / 349.0° |
| 三對腿的中心 | 90° / 210° / 330°（鏡像對） |
| 頂板（現行設計 `cad/plate_design.json`） | upper 在半徑 r=117.5 mm、成對角 90°/210°/330° ±β，β=8.9°；圓盤 Ø280（工廠規格，頂座需要 ≥ Ø274.2）、厚 6 mm；設計的曲柄延伸 e=5 mm；**實作 hub（`cad/arm.step`，貼平輸出輪）的 e = −3 mm**（實機量 13 mm），見 [`mechanics.md`](mechanics.md) §5 末 |
| upper（球心，鎖上頂板後） | z=146.56（零位；rig.json，實作 hub e = −3 mm。設計值 e = 5 mm 時是 148.57） |
| 平台中心（6 個 upper 的形心） | (0, 0, 146.56) |
| 零位（pose 0） | 頂板水平、每支曲柄停在 CAD 角度（水平，lower z=20）；頂板比 CAD 匯出位置低 4.44 mm（rig.json `platform.home`；設計值 e = 5 mm 時是 2.43）。曲柄角 = 0，其他被動關節不是 0 |
| home（停靠姿態） | (0, 0, z0, 0, 0, 0)：傾斜錐最寬的高度；z0 只看 `web/assets/motion_space.json` 的 `home.pose`（建置產物，本文不抄數字，見下方〈Home〉） |

## 慣例（程式依賴這些定義，改動必須同步改程式與測試）

- 單位 mm；Z 朝上；世界座標 = STEP 座標；關節角相對 CAD 匯出姿態（q=0）；**零位 = 頂板水平且曲柄角為 0**（rig.json `platform.home`）：Pose 的原點、IK 分支的參考。**home = 停靠姿態**（`motion_space.json` 的 `home`，見〈Home〉）：腳本、模擬與主機繞著它動。2026-10-17 以前的程式與文件說的 home 是零位（`Platform.reset`、關節表與夥伴表的置中、MJCF 的 qpos0、`host`／`balance` 的 `HOME`，現名 `ZERO`），提到 `motion_space.json` 的才是停靠姿態。
- **Pose** = `[x, y, z, roll, pitch, yaw]`（mm / deg），相對零位，繞平台中心旋轉，`R = Rz(yaw)·Ry(pitch)·Rx(roll)`。
- **腿編號**：依 pivot 方位角，從 +X 起逆時針排 `leg_0..leg_5`。CAD 裡沒有任何資訊說明哪顆 CAN 位址驅動哪條腿（`motor_id: null`）。
- **軸向號**（決定各關節角的正負號）：A 從減速箱指向 hub（朝外）；Rc 從 pivot 指向 lower；R1、R2 跟 A 同向；Rr 從 lower 指向 upper；R3 跟 Rr 同向；正角度依右手定則。
- **曲柄角**是減速箱輸出端的角度；馬達角 = N × 曲柄角，N = 16（同向）。

## 逆運動學（closed-form，沒有迭代）

解只在主機：`space/ik.py`（numba 核心）、`space/tracked_platform.py`（分支追蹤；性質測試 `tests/test_space_tracked_platform.py`）。頁面不跑 IK，依主機給的關節向量組 FK（`web/shared/kin/placement.js` `jointState`），控制頁 ghost 的頂板與頂座由姿態直接擺（`bolted`），見 [`architecture.md`](architecture.md)〈頁面不跑 IK〉。

1. A：`|T(upper) − L(θ)| = rod_len`，L 繞 A 旋轉 → `a·cosθ + b·sinθ = k`，有兩個解。
2. Rc、R1：讓連桿方向對準 upper（Paden–Kahan 子問題 2）。
3. Rr、R2：把 R3 軸方向映射到平台要求的方向（PK2）；R3 用 PK1 解出。
4. 每個子問題都有兩個分支。曲柄的兩支（base ∓ d）只在這腿伸到盡頭（d = 0）才相會，所以**依名稱保持零位的那支**（腿解的 `branch`；`Platform` 追蹤，`save`/`restore` 一起帶）：靠近分支點時「最接近上一次 q」的那支可能是另一支，粗步長就會無聲換支（曾讓一次極值搜尋停在曲柄 −180°，細步重走同一路徑是 −38°）。另一支比較近時記為 `flip`，跟「任何關節跳超過 20°」一樣把這步 pose 二分細分，細到底仍如此就算分支失敗。萬向節兩個子問題取最接近上一次 q 的那支（兩解差 π，只在 gimbal lock 相會）。
5. 閉合驗證：mount 必須與 `Tp·M_i` 重合（M_i = 頂座從 CAD 擺位到鎖上頂板的變換；位置 1e-6 mm、旋轉 1e-5 rad）。任何一步失敗就整個回滾（transactional），並回報哪幾腿失敗。

## 頂座與頂板的約束（`twin/mating.py`）

CAD 檔裡的頂座只是順著連桿擺著，**沒有組裝到頂板**。真正的約束是螺栓：頂座頂面有 3 個 M3 孔（r 1.6，等邊 25.98 mm，平行 R3），頂板有 6 組同形的通孔（r 1.8）。鎖合 = 頂面貼頂板底面、孔同軸，殘差 0 mm，六腿一對一。鎖上後 R3 = 頂板法向（垂直）。

## 約束全貌（由 3D 模型直接求出）

| 約束 | 來源 | 現行設計的情形 |
|---|---|---|
| 可達 | 腿長方程（RUS） | 純升降 −42.1～+97.5 mm（只算運動學，不含碰撞與關節極限） |
| 關節極限 | 每個關節單獨掃 360°（`npm run limits`） | R1 單側 25.66°（`crank_yoke/clamp_a` × `rod/end_plate_a`，成對鏡像）；R2 ±125.8°（`fork/half` × `rod_yoke/clamp_a`）；A、Rc、Rr、R3 整圈自由。夥伴範圍（曲柄繞 A 對所有靜止件、叉繞 R3 對頂板與所有頂座，鎖合的零位組裝、1.5 mm 間隙）：±180° 內全部自由 |
| 零件碰撞 | 零件級網格（`space/collide.py`），間隙要求 ≥ 1.5 mm | 零位無碰撞；最小間隙 2.00 mm（叉 ↔ 頂板，設計間隙） |
| 條件數 / 剛性 | Jacobian（曲柄角 ↔ 姿態，旋轉以 L=100 mm 正規化） | 零位 σ_min 1.82e-2、κ 1.96；可達範圍內最差 σ_min 1.41e-2、κ 2.78（212 條射線） |

**動作空間**（判定在 `space/`，見 [`architecture.md`](architecture.md#動作空間的-python-實作space)）是**機器的**：操作誤差球（`ERR` e = 1.5 mm、ρ 150，`space/error.py`）裡每個姿態都要可行（球上讀 27 個狀態，二階加每項自己來源的比值：`space/nbfall.py`、`space/error.py` `ratios`），還要守**條件邊際**：桿線的 σ_min(Ã) ≥ 0.25（`space/condition.py`，版本見 `space/space.py` 的 `SEARCH`；約等於線性重力下垂 ≤ 0.5 mm，[`impulse-singularity.md`](impulse-singularity.md) §6），姿態本身的 σ 須 ≥ 0.25 + 0.08（誤差球內 σ 最多掉 0.072，取樣）。用姿態本身的 σ 而不是球上取樣的狀態，因為後者固定在世界軸上，在機器對稱下不變性會破。`uv run python -m space.audit`（真實誤差球邊界取樣，每點 IK 加完整精確檢查）：現行極限 8f4908f6 的 210 個宣稱全部乾淨（699 萬個取樣）。

**現行邊界**（8f4908f6，`motion_space.json`；局部搜尋的下界，不是證明）。從零位單軸（`npm run reach -- 0,0,0,0,0,0`，認證，括號是 `--no-err` 的設計幾何）：x −105.4（L5 曲柄叉 × 馬達座）／+104.9 mm（L2 × L3 夾板）（±107.2）、y −42.8／+84.6（L0、L1 的 `rod_yoke` 夾板）（−44.5／+86.2）、z −18.6（R1 − 1.4° 誤差）／+88.5（夾板）（−20.3／+90.9）、roll −9.5／+15.6°（−10.4／+17.25）、pitch ±10.2°（R1）（±11.2）、yaw −56.4／+55.6°（夾板）（±57.1）。其他五軸自由時：x −125.4／+124.0、y −119.7／+132.9、z −47.5／+91.9 mm；roll −45.0／+33.5°、pitch −40.2／+39.5°、yaw −57.5／+56.1°，多停在跨腿夾板、曲柄叉 × 馬達座，−z 是 L1 R1。

**搜尋卡住，不是機器空間碎了**：−y 的牆是 L0、L1 的 `rod_yoke` 夾板間隙（y ∈ [−44, −98] 低於 `CLEAR` 1.5 mm，−65 處 0.98 mm），E = 0 一樣，牆是彎的。修法（`space/extent.py`、`pipeline.py`、`explore.py`、`symmetry.py`、`reseed.py`）：沿座標橫移時同時往反方向退（`back` 變體）；每個目標由對稱像重新起跑（腿 3 重對稱加 x 鏡像，`tests/test_space_symmetry.py`）；隨機樹的各目標最佳節點當種子。`probe` 的查詢歷史不影響判定（`tests/test_space_history.py`）。結果仍是下界。

曲柄包絡（MJCF 的 ctrlrange，軟限位，不是可行判定；plant 關掉了 `ctrllimited`）：認證姿態與隨機樹（含機器對稱像）上的曲柄角再放寬 10°：偶數腿 −150.0…+95.2°、奇數腿 −95.2…+150.0°（8f4908f6）。仍是下界加 10°，沒有證明：曲柄關節 A 沒有夥伴範圍，夾住它的是曲柄叉 × 馬達座（誤差下需 10–14 mm）。耦合很強：設計幾何在 [10, −5, 20, 3, −4, 8] 處 roll 可到 −19.5…+25.9°，零位只有 −10.4…+17.25°。

現行頂板（r=117.5、β=8.9°、e=5）只剩 R1 極限擋住：最差方向 s=0.52（212 條射線），各軸 z −20.3 mm、roll −10.4°、pitch ±11.2°，其餘超過任務空間（±25 mm / ±15° / ±20°，見 [`mechanics.md`](mechanics.md) §5）。

## Home（停靠姿態，`space/home.py`）

平台在動作之間停的姿態，取傾斜（roll、pitch：平衡球、瞄準相機要的）空間最大的地方。腿三重對稱，所以 home = (0, 0, z0, 0, 0, 0)（量過，z0 30、E = 1.5，`tilt(space, P, 30, {xy})`：基點 (5, 0)／(−5, 0) 17.22／17.08°、(0, 5)／(0, −5) 16.93／16.32°，都比軸上的 18.00° 窄）；z0 讓**傾斜錐**最寬：最大的 t，使每個方向 φ 都能從基點、在機器的動作空間裡走到 (roll, pitch) = t·(cos φ, sin φ)（24 個方向，每個方向認證地走到停）。錐差在 `TIE` 0.1° 內的基點，取傾斜面積 ∫t²/2 dφ 最大的（夾板綁住的那段 z0 上錐幾乎是平的；0.1° 比 24 個方向的取樣誤差還細，所以 z0 30 與 35 實際上由面積決定）。`npm run space` 掃 z0 = 0…60 mm（每 5 mm），再在最好的 ±1.25、±2.5 mm 細化 → `motion_space.json` 的 `home`。

| z0 (mm) | 0 | 5 | 10 | 15 | 20 | 25 | 30 | 35 | 40 | 45 | 50 | 55 | 60 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 認證錐 °（E = 1.5，`motion_space.json` 8f4908f6） | 9.41 | 12.08 | 14.82 | 16.90 | 17.34 | 17.68 | 17.89 | 17.98 | 17.94 | 17.78 | 17.48 | 17.10 | 15.85 |
| 認證面積 deg² | 392 | 656 | 1008 | 1377 | 1717 | 1982 | 2170 | 2148 | 1975 | 1679 | 1400 | 1156 | 919 |
| 運動學錐 °（IK 與表，E = 0） | 10.30 | 12.99 | 15.78 | 18.68 | 21.75 | 25.05 | 28.69 | 29.19 | 26.91 | 24.63 | 22.33 | 20.03 | 17.72 |

- 綁住的：z0 ≤ 10 是 R1（L3，φ 315°，含 1.4° 誤差）；15–55 是跨腿夾板 L0 `rod_yoke/clamp_a` × L1 `rod_yoke/clamp_a`（φ 180°，需 1.6 mm）；60 是 L0 `crank_yoke/clamp_a` × `motor_block`（φ 345°）。只看 IK 與關節表時 z0 35 最好（29.2°，reach 擋），網格與誤差把 15 mm 以上壓平在 ~18°：**傾斜的瓶頸是跨腿夾板的間隙**（CAD 槓桿）。
- **home = (0, 0, z0, 0, 0, 0)**：z0 由 `space/home.py` 搜出（傾斜錐最寬）；現值只看 `web/assets/motion_space.json` 的 `home.pose`。早期建置的錐與面積數字已不作現值，本文不再抄。
- 代價：home 的平移比零位窄（`npm run reach -- 0,0,30,0,0,0` 與 `0,0,0,0,0,0`，認證、E = 1.5、單軸，8f4908f6；括號是零位）：x −43.8／+43.8 mm（−105.4／+104.9）、y −34.7／+80.7（−42.8／+84.6）；z 往下 48.6、往上 58.5 mm；roll −17.9／+29.2°（−9.5／+15.6）、pitch ±26.9°（±10.2）、yaw −53.1／+53.1°（L3、L4 曲柄叉 × 馬達座，含誤差需 8.4 mm）（−56.4／+55.6）。x 是夾板擋（L2 × L3、L4 × L5 需 1.8 mm）：設計幾何（E = 0）的 home x 到 ±90.8（reach），夾板間隙在 x 44–90 mm 一路停在 1.5–1.8 mm，誤差的 ~0.3 mm 閉合剛好把它切掉。
- 24 個方向是取樣：最窄的方向可能落在取樣點之間（z0 30：45° 18.3°、60° 19.7°），錐是估計，不是保證。
- 誰用 home：腳本與模擬情境是相對 home 的偏移（`host/session/scenarios.py`；`ScriptRun` 以回程的終點為中心）；剛體模型從 home 靜止起跑（`mech/rigid.py` `simulate(home=…)`）；agent 頁的模擬是主機的 Script（`host/session/simulate.py`）；主機的 Script 先回 home、Balance 先到 home 再繞它平衡（`Plant.home`，連同簽章讀 `motion_space.json`）。plant 開機仍在零位（R1 頂點的放手姿態），plant 對剛體模型的交叉驗證（`evals/validate.py`）兩邊都從零位起跑、走同一條 min-jerk 到 home 再跑情境。情境是原本的振幅（tilt 12°／−8°、sway 15 mm／8 mm／6°／10°、fast 3 Hz z 15 mm／roll 8°）：繞零位會越過 R1，繞 home 可行，`tests/test_space_assets.py` 在 home 認證（從零位走到 home，再直線走到情境的兩端，E = 1.5）。
- **平衡器在 home 的傾斜上限**（`control/envelope.py` → `motion_space.json` 的 `home.balance`）：Balance 繞球的樞軸 c 傾斜（`control/balancer.py` `pivot`：頂面上 (1+k)·r，距 Pose 原點 golf 72.87、pingpong 76.07 mm），姿態 = home + [c − R·c, roll, pitch, 0]，比 home 的錐多出 (I − R)·c 的平移；上限管板法向量的傾角 θ。每顆球沿平衡器自己的姿態從 home 認證地走 72 個方向（θ 每 0.25° 一段折線），再在最窄方向兩側每 1° 細化；推球方向 `push` 211°（板座標）被 L2 × L3 `rod_yoke/clamp_a` 擋。區域證明 `control/cone.py` `certify_cone` 給的 `cap`：**golf 11.27°、pingpong 11.07°**（`home.balance.balls[*].cap`；走法取樣值 `sampled` 為 11.30／11.09），兩顆都低於平衡器規格 12°，所以實際上限是它們自己。`Plant` 拒讀沒有 `cone` 紀錄的檔（要跑 `uv run python -m control.envelope`），主機與 LQR 讀的都是這個值；`tests/test_balance_envelope.py` 驗證。
- 任務盒仍以零位為中心（±25 mm／±15°／±20°）；改以 home 為中心要重選頂板，屬使用者決定（見 [`CLAUDE.md`](../CLAUDE.md)「待使用者決定」）。

## 頂板（現行設計，`cad/plate_design.json`）

upper 半徑 r = 117.5 mm、成對半角 β = 8.9°、曲柄延伸 e = 5 mm（web/assets/rig.json `crank_extension`）。β 取門檻（0.1°）上最小的無碰撞值（剛性最高）；再在近似設計間用 Q = J·s_min² 選：r 117.5／β 8.9（Q 0.981）與 r 115／β 9.1（Q 0.986）差在 2 % 內，取較剛者。剛性 ×7、κ 2.8、最差方向工作空間 s = 0.52（212 條射線）。過程圖 `docs/process/36-study-coverage-vs-beta.png`、`37-study-stability-vs-beta.png`；頂板數字見 [`mechanics.md`](mechanics.md) §5。

## 已知的機構特性

- 上萬向節：鎖上頂板後 R3 垂直，零位時連桿與 R3 夾 38.8°（現行頂板，`rig.json` legs[].check.home_Rr_vs_R3_deg），任務空間內沒有 gimbal lock（舊結論「home 處 gimbal lock」來自未組裝的 CAD 擺位，已推翻）。
- **還沒建模**：減速箱背隙與皮帶彈性。Type-2（力傳遞）奇異：連桿線矩陣、曲柄力臂、條件數地圖與 plant 驗證見 [`impulse-singularity.md`](impulse-singularity.md)（認證空間 2.6 % 的姿態 σ_min(Ã) < 0.1，0.68 % 光重力就超過驅動器上限）。馬達力矩極限與動力學見 [`mechanics.md`](mechanics.md)。
- 傾倒（裝配分支翻越）的風險原理見 [`hardware/lessons-from-1.0.md`](hardware/lessons-from-1.0.md#d-機構與安全--原理適用數值要用-20-幾何重算)；2.0 的 Type-2 奇異分布見 [`impulse-singularity.md`](impulse-singularity.md)。
