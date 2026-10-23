# Return：把拋來的球直接打向目標

> 第三種玩法（Balance、Catch 之後）。球從「來球空間」飛來，平台不接，一擊把它送進「去球空間」的目標。不用 RL：撞擊律實測 + 認證打擊面 + 批次軌跡最佳化 + 每幀重規劃（事件式 MPC）。程式在 `returning/`、`host/returner.py`，數據由程式產生（`design/out/return/`），圖在 `docs/process/` 340–346。**所有數字都在現行模型上量**（MuJoCo plant + 主機 + 虛擬 G474／SERVO42D／CAN／USB + 板下相機），佔位值見 §7。

## 0. 結論（phase 1，2026-10-21）

各數字的資料在哪、怎麼重現：[`results.md`](results.md)（headline 資料 `design/out/return/bench_{,ext3_fish180_}z300_p1b.json`）。

**成功 = 落在目標 300 mm 內**（使用者 2026-10-20 定；`returning/bench.py` ZONE、摘要的 `zone`、`pairs.py` 的預設），每一擲都算（沒規劃、多次接觸、沒落地＝不在內）；≤ 100 mm 的「精準」只當次要。數字都是 720 擲（2 球 × 6 來球 × 15 目標 × 4 機器抽樣，同 seed 配對），[ ] 為 bootstrap 95 % 區間（B 4000）。

| 配置 | P(≤ 300 mm) | 來源 |
|---|---|---|
| **今天的板下相機（後備）** | **0.332 [0.297, 0.367]**（範圍瞄準關：0.318） | 88387f21 `_p1b` |
| **fish180 頂板邊緣三顆魚眼（硬體需求 H1）** | **0.554 [0.518, 0.592]**（範圍瞄準關：0.550） | 88387f21 `_p1b` |
| oracle（被告知確切放手：感測上界） | 0.517 [0.481, 0.554] | 27dad0b |
| 校準後的水平誤差（σ 0.023–0.05°，同 Catch） | 與水平板分不出：0.25° 對 0 的配對 Δ 0.0 點（今天 0.322 vs 0.322，n 360）；fish180 在水平板 0.558–0.569 | 5746a937 S08／S00 |

**預設＝量到最好的**（`host/returnbits.py` ReturnSpec）：
- `zone = 300`：中心規劃不出時在範圍內找瞄準點（`host/retzone.py`，每次重規劃至多 BUDGET 2 個規劃）。配對 Δ（88387f21，現行預設全開）今天 **+1.4 點 [+0.1, +2.6]**（贏 15 輸 5）、fish180 +0.4 [−1.1, +2.1]（不輸）；代價是 ≤ 100 mm 少 1–3 點（瞄準點離中心）。規劃在 tick 外（見下）。
- `level = True`：主機由每段飛行的第一次接觸學頂板水平誤差並在等待時修 trim（`host/level.py`）。≤ 300 mm 今天 +0.3 點 [0, +0.7]、fish180 +0.6 [−0.4, +1.5]（不輸）；**≤ 100 mm 今天 0.221 → 0.260、fish180 0.257 → 0.381**，落點誤差 −22 mm。
- lagged belief：主機預設（Disturbance 的 371b366f）；Return 不變差（fish180 +0.6 點 [+0.1, +1.2]、≤ 100 mm +8.8 點）。
- σ_vz 150、κ 線上學習、提早承諾（`expect`）：沿用（§5.2、§6.1、§6.2）。
- **tick 外規劃**：Return 的 `_plan`（每幀、每個外部視角）送到 Catch 的規劃 worker（`catching/offtick.py`，ReturnOff 的掛鉤：tick 執行緒自留飛行濾波與學習器，planner 的速率表以鍵傳），live session 用 "model"（實測往返在模擬時鐘上套用，晚於 plan_delay 15 ms 的丟掉）。`proc` 與 tick 上規劃逐位元相同（`tests/test_return_offtick.py`）。oscar（`SP2_LOCAL=1 sh tools/rtf.sh … bench -n 1 --workers 1 --balls golf --planner model`，90 擲）：**每次呼叫的規劃 p99 14.9 ms（範圍瞄準關 13.9）**、往返中位 8.8 ms，late 20／busy 528（每幀至多 4 個規劃時 p99 20.2 ms、late 176 → 改 BUDGET 2）；≤ 300 mm 0.322 對 tick 0.333（n 90，差 1 擲）。雲端滿載（30 試驗 + 30 worker 擠 32 vCPU）的 model 只剩 0.11：時序是牆鐘的，只在 oscar 量。RTF（oscar，`host.perfmodes return`）6.73×、186 µs/tick。
- **主機執行緒（tick ≤ 1.25 ms）**：接觸的 κ／水平擬合（`Restitution.measure` 中位 1.8 ms、最大 5.8 ms，`Level.observe` 0.5 ms）移到第二個 worker（`catching/offwire.py` 的 "calls"：`host/retlearn.py learned`，一次一個、照 tick 的順序，在 κ 與水平的副本上算，結果照規劃的規則套用；新飛行開始時先取回再 new_throw）；被告知發射的提早規劃（`Return._early`，至多 1 + PER_TOLD 個規劃、oscar 最長 20 ms）送進規劃 worker，生效在發射後 `early_delay` 30 ms（原 plan_delay 15 ms）；試驗先在副本上暖飛行濾波（`catching/tickwarm.py warm_flight`：第一擲第一幀原 3.7 ms）。oscar、90 擲高爾夫、model：**每擲最大 tick 中位 2410 → 202 µs、p99 → 388 µs**（最大 398），≤ 300 mm 0.322 不變；被告知發射（`--told`）中位 240、p99 768 µs（oscar 負載 5）。`proc` 與 tick 逐位元相同（含 κ、水平、被告知的計畫：`tests/test_return_offtick.py`）。κ 的擬合讀的板是**接觸當下擷取的計畫**（原本讀擬合時的現行計畫，水平一直讀擷取的）：有意的修正（擬合的是那次接觸的板）；兩者在擬合窗 [t_b − 30, t_b + 9] ms 內值相同：之後的重規劃最早在偵測幀 + plan_delay 15 ms + lag 才生效、生效前的段落共用，所以 headline 逐擲不變。結果的送出時刻記主機時間（同規劃，model 在它 + 往返後套用；原記幀的曝光時間，往返等於沒算）。被告知發射的計畫在 model 被丟（busy／late／stale）時記在 `stats["lost"]["_early"]`；新飛行開始（濾波器重置、球不見）時 `gen` 加一，上一段飛行的規劃回來即 stale。tick 模式下 headline 不變：今天、fish180、oracle 各 720 擲落點逐擲相同（early_delay 15 → 30 ms 也不改 oracle：板子在準備段開始前本來就靜止等待）。

**剩下的瓶頸＝打擊包絡（衝程牆），不是感測**：fish180 已超過 oracle；有計畫的擲幾乎全落在 300 mm 內，限制是規劃得出與否。180 格裡 73 格在範圍內沒有可達瞄準點（`returning/envelope.py`，標稱飛行、提前 0.2 s）；先綁的是**衝程牆**：牆放寬 ±5／10／20 mm 救回 +0.056／+0.083／+0.128 的格，單放傾角（+10°）或曲柄速度（+100 %）≤ +0.006；三項合 +0.150／+0.217／+0.283。牆被誰綁（`returning/culprits.py`，d3bfb190）：每條線開 20 mm 時 **motor_block × end_plate_a（s_lo）+11 格**、clamp_b × clamp_b（s_hi，1.6 mm 間隙）+5、crank_yoke／clamp_a × motor_block +3、可達 +2、其餘 ≤ 1；誤差球（ERR）的份額 0。cert-chord 的認證放寬只還 2 格（105 → 107/180）。要拿這塊得改機構（馬達座與連桿端板的干涉），不是改演算法。

**校準需求**（`returning/sensitivity.py`，5746a937＋b4d56dae，每列 360 擲對同一 sweep 的標稱配對；Catch 的判準：損失 ≤ 2 點且不顯著）：

| 量 | 標稱 | 容許 | 不容許的第一步（Δ 點 [95 %]） | ≤ 100 mm（次要） |
|---|---|---|---|---|
| 相機延遲 | 20 ms | **≤ 30 ms** | 40 ms −1.9 [−3.3, −0.6]；60 ms −3.9 | 40 ms −1.9 |
| 頂板水平誤差（第一擲，還沒學） | 0 | **≤ 1.5°／軸** | 2.5° −2.5 | 0.5° −1.1、1° −6.4、1.5° −16.9 |
| 球的 e | ×1 | ±5 % 全容許 | — | 0.98 −2.5、0.95 −9.7、1.05 −6.9 |
| 球心像素雜訊 | 0.3 px | ≤ 1.5 px 全容許 | — | 1.0 −2.8、1.5 −6.1 |
| μ、接觸時間 | ×1 | ×0.5–1.5、×0.6–1.6 | — | ≈ 0 |
| 伺服 kp、kv、kp·kv、延遲 td、轉子 J0 | ×1 | kp／kv ×0.7–1.4、kp·kv ×0.7、td ×0.5–2、J0 ×0.7–1.5 | — | ≈ 0 |
| 曲柄歸零殘差 | 0 | ≤ 0.5° rms | — | −0.8 |

→ Return 對伺服鑑別沒有 Catch 以外的需求；要的是**延遲 ≤ 30 ms** 與**第一擲水平 ≤ 1.5°**（之後主機自己學；要精準則 ≤ 0.5°、e 到 ±2 %）。

**試過沒用**（數字在各節）：對稱的三顆頂板相機 ext3／best／listed（≤ 300 mm 0.34，比 fish180 差，近場還退化：§6.3）；換等待姿態（75 種最好也 +0.8 % 格：§5.1）；更快的相機（240 fps、延遲 10 ms）而不放寬 σ_vz（§6.2）；單放傾角或曲柄速度（§6.5）；認證保守度（cert-chord +2 格）；飛行預測核心換法（716/720 擲相同）；瞄準點一旦找到就整段飛行抱著（fish180 −3.2 點：現在每次重規劃先試中心，§6.4）。

| 項目 | 數字 | 來源 |
|---|---|---|
| plant 的撞擊律 | e(v_n)：高爾夫 0.89（0.5 m/s）→ 0.80–0.81（2–10 m/s），乒乓 0.97 → 0.87–0.88；切向 **λ = 1.12（高爾夫）／1.00（乒乓）**、μ 0.18／0.25（= 撞擊事件映射的 1 + e_x 與 μ，`balance/impact.py`；之前的 λ 0.36／0.24 是 MuJoCo 軟接觸摩擦的假象，見 simulation.md〈撞擊的切向〉）。擬合後出球速度殘差 **6–7 mm/s rms**；名目律（λ 1）錯 0.05–0.07 m/s rms。**本文其餘 Return 的數字是在舊律（假象）上量的，未重跑** | `returning/fit.py` → `returning/law.json` |
| 認證打擊面 | θ_max 17–30°（24 方位；最窄 φ 90°）；法向衝程水平時 [−48.6, +57.8] mm，傾到上限附近只剩幾 mm | `returning/sheet.py` → `motion_space.json` home.strike |
| 規劃器 | 一次 ~5 ms（失敗）～8 ms（成功）；20 接觸點 × 12 飛行時間 × 5 準備時長 | `returning/plan.py` |
| 牆（離線稽核） | 26/26 次實際打擊：計畫路徑、打擊面檢查、**板子真實位姿軌跡**每 1 ms 在 fast wall 上走完全部認證 | `returning/audit.py`，§3.1 |

**落點誤差預算**（σ_L 的組成，高爾夫、v_in (−2, 0, −4.5) m/s、tf 0.5 s）：來球速度估測 σ 50 mm/s → **34 mm**、e 的 2.5 % → 23 mm、λ ±0.05 → 13 mm、傾角追隨 0.15° → 12 mm、法向速度 20 mm/s → 10 mm；合 46 mm。σ_L ∝ 飛行時間 tf，規劃器偏好短 tf。

§5–§6.5 已收成各研究的結論與決定（不含舊數字的過程）；現行數字以本節為準。

## 1. 文獻：給這台機器什麼

| 主題 | 文獻 | 用在哪 |
|---|---|---|
| 撞擊映射 | Brogliato 1999, *Nonsmooth Mechanics*, [10.1007/978-1-4471-0557-2](https://doi.org/10.1007/978-1-4471-0557-2)；Nakashima et al. 2010, ACC, [10.1109/acc.2010.5530520](https://doi.org/10.1109/acc.2010.5530520) | 恢復係數 + Coulomb 切向衝量的線性映射 = `strike.strike`；這裡的 λ = 1 + e_x（plant 的事件映射，`balance/impact.py`） |
| 鏡像律 | Bühler, Koditschek, Kindlmann 1994, IJRR, [10.1177/027836499401300201](https://doi.org/10.1177/027836499401300201) | 槳的速度是球狀態的函數：Return 是一次性的、指向目標的 3-D 鏡像律（法向 n ∥ Δv） |
| 槳的盲擊 | Reist & D'Andrea 2012, T-RO, [10.1109/tro.2012.2205493](https://doi.org/10.1109/tro.2012.2205493) | 撞擊在等速段：時間誤差不改出球速度 → 這裡的 WINDOW 30 ms 等速窗 |
| Reference spreading | Rijnen, Saccon, Nijmeijer 2020, TCST, [10.1109/tcst.2019.2898953](https://doi.org/10.1109/tcst.2019.2898953) | 撞擊前後參考各自延伸，時間誤差不造成尖峰：等速窗的理論依據 |
| 模型式 vs RL | Abeyruwan et al. 2023, L4DC, [arXiv:2306.08205](https://arxiv.org/abs/2306.08205) | 換人手拋：SQP 68.9 % vs 純 RL 2.0 % → 模型式骨幹，RL 只做殘差 |
| 時間最優 | Pham & Pham 2018, T-RO, [10.1109/tro.2018.2819195](https://doi.org/10.1109/tro.2018.2819195) | 速度／加速度上限下的時間參數化；這裡用閉式 quintic + 批次可行性（比每候選一個 NLP 快 10³ 倍，見 §3） |

## 2. 模型

### 2.1 撞擊律（`returning/strike.py`、`fit.py`）

板以剛體平移、沿自己法向 n 以 u 運動（打擊窗內傾角不變：接觸點沒有 ω×r）。接觸點相對速度 g = v − u·n − r·(w × n)；法向衝量 J_n = −(1+e(|g·n|))·(g·n)；切向要停住滑動需 k/(1+k)·|g_t|（Routh），plant 給 min(λ·那個, μ·J_n)。v' = v + J_n·n − J_t·t̂，w' = w + J_t·(n × t̂)/(k·r)。

**實測**：板在 pose 0 由驅動器撐住（打到會讓），球以法向 0.5–10 m/s × 切向 0–3 m/s × 旋轉 0／±100 rad/s 打板心，讀板座標的進出速度與旋轉（`ball_state`）：

| | e(0.5) | e(1) | e(2) | e(3–6) | λ | μ | v' 殘差 rms／max（擬合） | （名目剛體） | 旋轉殘差 |
|---|---|---|---|---|---|---|---|---|---|
| 高爾夫 | 0.880 | 0.824 | 0.804 | 0.797–0.810（3–10） | 1.12 | 0.18 | 7.0／19.8 mm/s | 71／194 mm/s | 1.2 rad/s（名目 6.0） |
| 乒乓 | 0.958 | 0.894 | 0.875 | 0.870–0.882（3–10） | 1.00 | 0.25 | 6.4／30.5 mm/s | 49／124 mm/s | 0.4 rad/s（名目 0.7） |

低速 e 高於名目（板子回彈把能量還給球）；MuJoCo 軟接觸的摩擦約束 1.6 ms 內只停住 24–36 % 的滑動，**名目剛體律（catching/impact.py mirror）在斜撞會錯 0.4–0.6 m/s**。planner 一律用 `law.json`；它蓋了 plant 的球–板接觸雜湊（stewart.xml 去掉零件的 px_* 代理、它們的 pair 與動作空間簽章；materials、ball.py、hit.py：碰撞重建不再動它，之前連三次重擬只變雜湊），不符或沒有時 `law()` 會警告（沒有時退回名目律）；法向來速超過擬合範圍（10 m/s）的打擊規劃器拒絕。

**逆問題**（`aim`）：給 v、w、要的 v'，解 (θ, φ, u)：無摩擦時 n ∥ v'−v、u = v·n + (v'−v)·n/(1+e)（閉式），再對有摩擦的殘差做批次 Newton（2–4 步到 1e-9 m/s）；要「拉」球的 v'（J_n < 0）無解，由 miss 標出。

### 2.2 出球彈道（`returning/nbfly.py`）

與 plant 同一條律（`catching/flight.py`：重力、二次阻力、Magnus），numba RK4，每球每步 ~0.05 µs（numpy 的 RK4 不論批次大小每步 ~50 µs）。`launch`：主機 launch 的 "time" 模式，N 個同時，Broyden 每球（乒乓 + 80 rad/s 旋轉時純量 secant 不收斂）。篩選時每個 tf 只在中間接觸點飛一次拿阻力修正，其他接觸點用無阻力 + 修正；選定的候選用打擊自己的出球旋轉（Magnus）精確再飛 3 輪。

### 2.3 認證打擊面（`returning/sheet.py`、`limits.py`）

打擊只在一族面上動：pose(θ, s; φ) = [s·n, z_b + s·n_z | roll, pitch, 0]，n 往 φ 傾 θ（繞 pose 原點），z_b = home z。θ = 0 是中心線（Catch 的 heave），固定 θ 時 s 是沿法向的平移（打擊衝程）。每個 φ（24 個）在 fast wall（含操作誤差球，主機每個指令位姿都守的牆）上走：s = 0 的傾斜線 → θ_max(φ)；每 2° 的 θ 線往 ±s → [s_lo, s_hi]。規劃用兩條相鄰 θ 線較窄的區間、兩個相鄰方位較窄者，再內縮追隨誤差（0.4 mm、0.2°）；線與方位之間是取樣、不是證明（同 home cone 與 Balance 上限）。

| φ (°) | 0 | 30 | 45 | 90 | 135 | 210 | 225 | 270 | 315 |
|---|---|---|---|---|---|---|---|---|---|
| θ_max (°) | 26.82 | 29.00 | 30.45 | **16.98** | 30.45 | 18.26 | 17.71 | 29.05 | 17.61 |
| 頂端 θ 線的 s (mm) | [−1.6, 11.0]@26 | [−16.8, 3.9]@28 | [−0.8, 1.2]@30 | [−7.7, 40.5]@16 | [−0.8, 1.5]@30 | [−1.6, 37.3]@18 | [−14.1, 33.9]@16 | [−16.7, 4.1]@28 | [−13.9, 34.9]@16 |

home.strike 存 {signature, version: `limits.SHEET`}，不符就拒用；sheet.py 的程式改了要把 SHEET 加一重走（`tests/test_return_core.py` 把 SHEET 釘在 sheet.py 的原始碼雜湊上，CLAUDE.md 的 SEARCH 規則）。速率表的快取鍵含 signature、格點與版本。

擋住的：馬達座 × 連桿端板（同腿，12/24 方位）、跨腿 rod_yoke 夾板（1.6 mm 間隙，8/24）、crank_yoke × 馬達座（4/24）。

**速度**：曲柄速率表 dq/da、dq/db、dq/ds（a, b = θ·(cos φ, sin φ)：規劃座標，θ = 0 處連續）在 (φ 5°, θ 1.5°, s 4 mm) 格上，IK Jacobian 算（一次 ~10 s，存 `~/.cache/sp2-return/<signature>.npz`），numba 三線性內插；上限 = catching 的 crank_rate（主機 2500 RPM 的 0.8）。

## 3. 規劃器（`returning/plan.py`）

座標 a(t)、b(t)、s(t) 各一條 quintic Path（C²，主機串流的就是它）。一擊 = 準備（從規劃生效時的狀態到 (a*, b*, s_c − u·W/2)、速度 (0, 0, u)）→ 等速窗 W 30 ms（傾角不動，球在窗內任何時刻到都一樣）→ 以 A_PLAN 煞車 → 停 50 ms → 0.35 s 回 home。

候選：來球（估測，nbfly）每 4 ms 一個接觸點（球在板 ±R、板頂 −60…+80 mm 帶內、下降中）≤ 20 個 × 出球飛行時間 0.3–1.4 s 12 個 × 從靜止的準備時長 0.07–0.28 s 5 個。每個候選：出球速度 → 逆撞擊 (θ, φ, u) → 衝程 s_c（板頂穿過球的接觸點）→ 準備段 14 點、窗兩端、煞車終點、回程 8 點：在面上、曲柄速率 ≤ 1、|s̈| ≤ 30 m/s²、|(ä, b̈)| ≤ 12000 °/s²（板緣 140 mm 處同 A_PLAN）、接觸 ≤ R − 25 mm、窗前板子與球的間隙 ≥ 閉合速度 × W/2（早到半窗也只撞在窗內）、準備 ≥ 40 ms。可行者取 σ_L 最小（+10⁻³·最大使用率），精確飛行後再驗一次。無可行者回報最接近可行那個的**最大使用率**所屬限制（binding）。

### 3.1 牆：取樣，不是證明（已稽核）

Catch 只在中心線上動（那條線本身是認證走過的），Return 的打擊路徑是 (a, b, s) 的 quintic：規劃器只在**取樣點**上查打擊面（準備 14 點、窗兩端、煞車終點、回程 8 點），打擊面本身在 θ 線與方位之間也是取樣。追隨落後由打擊面內縮 0.4 mm／0.2° 吸收。**離線稽核**（`returning/audit.py`，高爾夫 6 種來球 × 15 目標 × 1，AWS 8 workers 23 min）：26 次實際打擊，每 1 ms 的(1) 計畫位姿、(2) 打擊面檢查、(3) **plant 裡板子的真實位姿**（含追隨誤差）在 fast wall 上走 `certify_path`（含操作誤差球）：**26/26、26/26、26/26 全部認證**。規劃時逐點走牆每個候選要秒級，不放進 9 ms 的規劃；稽核每次改規劃器或打擊面就重跑。

為什麼不是 CasADi／acados：決策是「哪個接觸、哪個 tf、哪個時長」的組合，每個候選的軌跡是閉式 quintic；一個 NLP 一候選（~10⁴）要秒級，這裡一次 9 ms（Catch 的規劃器同理，`catching/plan.py`）。

## 4. 主機模式（`host/returner.py`）

home 水平等球。進入時先走 session 的 approach 到 home，打擊面從 approach **命令到的終點**開始（host 的 setpoint 比模式的命令落後 ~2e-3 mm：拿它判斷曾讓 Return 永遠卡在 "off line"，使用者回報，process 348）；不在中心線上（> 1e-3 mm/deg）就沿 session 的 planner 平順滑回 home（`glide`，沒有 planner 時 pose 空間 minimum-jerk，≤ 150 mm/s、40°/s），三次都到不了才保持（"off line"）；球停在板上：階段 "resting"（卡片：throw it (Pitcher) to play，process 349）。幀進 `host/flight.py` 估測器（Catch 的），一段飛行 ≥ 4 幀且 σ_vz ≤ 150 mm/s（ReturnSpec.sigma_vz，§6.2）就規劃；生效在幀到達後 15 ms（`plan_delay`，規劃預算），舊計畫切在那裡 + lag（5.5 ms）；離接觸 > 30 ms 前每 30 ms 重規劃一次（每幀重規劃一次 throw 要 0.5 s CPU），接觸前最後一幀必再規劃。等待中的計畫被取代時在它自己的時刻接手、切點不連續的不送（`stats.jumps`，Catch 的規則）。打完煞車、回 home；球不見（0.25 s 沒看到）且計畫走完 → 等下一顆。即時：`host/live.py` 模式 `return`，指令 `{type: return, distance, azimuth, height}`（目標在機器軸 distance mm、方位、home 板頂上方 height），frame 的 `host.ret`（階段、已擊數、目標、計畫或上一擊的 θ φ u tf v' σ_L、binding）。控制頁 Return 卡（`web/control/ret/card.js`）：三個滑桿 + 讀數 + 場景裡目標環與接觸點；球用 Pitcher 卡丟（任何模式都在）。

## 5. Monte Carlo（`returning/bench.py`）

以下 §5–§6.5 是研究紀錄，已收成結論；數字屬舊模型與 ≤ 100 mm 計分，現行以 §0 為準。

早期 540 擲 MC（2 球 × 6 來球 × 15 目標 × 3 抽樣，每次抽驅動／USB／相機延遲／像素雜訊／水平誤差／真球 e、μ）：沒規劃的球照樣從等待的板彈開，「碰到」不是「打擊」。誰綁：**相機視野**是打不到的主因（來球角度 < 50° 在板下相機視野外直到很近，估測成形時球已離開打擊帶；換外部相機解這類）；**精度的底是球的 e**（落點誤差與真 e 相關 0.70–0.72，e ±5 % → 1 m 目標約 ±60 mm）；速度、加速度、衝程牆綁住遠目標與大傾角。落點預算見 §0。

### 5.2 線上估 e（`returning/restitution.py`）

e = κ·law.e(v_n)，每顆球一個 κ，先驗 N(1, 2.5 %²)。主機每看到一次接觸（打擊或落在板上），用前後各 ≤ 0.1 s 的幀分兩段彈道加權最小二乘，求切點 t*，得 κ_obs；觀測方差含擬合、板速誤差 20 mm/s、接觸時刻 0.5 ms（一次接觸 σ 1.8–2.3 %）；拒收不相交／太慢／沒彈起／離群的接觸；strike 與 passive 各一個統計估計加不平均的 BIAS（1 %／3.5 %），每段新飛行加過程雜訊 0.5 %，後驗 σ 下限 ≈ 0.93 %。**結果（當時計分）**：第二擲命中學 κ − 不學，高爾夫 +7.0 點（+2.3..+12.4）、乒乓 +6.0 點；模型不符（接觸時間 ×0.6–1.6）仍有益。**決定：保留為預設**（κ̂ 對真球相關 0.57–0.65、rms 2.3–2.7 %）。

### 5.1 只彈開的 396 次：取樣，不是等待姿態（`returning/wait.py`）

沒規劃的主因是可達集外：衝程牆 230、曲柄速度／加速度 51／6；可達集內但相機太晚 106（52 次可由 §6.1 救回）。掃 75 個等待姿態（傾角 0–12° × 8 方位 × 法向 −20…+20 mm）：每格挑最好的（上界）只比 home 多 +0.8 % 格（794 vs 788），75 個姿態沒有一個比 home 多。**決定：不改等待姿態**（不可達絕大多數綁在打擊本身，與等待姿態無關）。

## 6. 下一步（已結案的研究與仍開著的方向）

仍開著：往回打給投手（方位 0）需要 > θ_max 的傾角，板加切向速度是唯一的機構內選項；衝程牆在大傾角只剩幾 mm，可繞接觸點而非 pose 原點傾斜（多一維打擊面）；打擊包絡與牆的來源見 §0。

### 6.1 選項：依投手的發射先驗提早承諾（`returning/prior.py`，不加相機）

主機知道 Pitcher 卡的指令，球到前 0.3 s 就照先驗飛行從 home 規劃並開動，相機估測一好就從計畫當下的狀態 refine（`Return.expect`、`returning/early.py`）；指令預測的相機提前量 < 0.1 s 才承諾（落下、lob、toss 不承諾）。**結果**：發球機先驗（±1 % 速度、±0.5°）可達集 +16 %（580 → 674／786 上界），人手先驗只 +2 %；plant 上告知 − 不告知命中，發球機 高爾夫 +7.0／乒乓 +11.9 點，人手 +2.2／+3.3 點。3 m 拋與平拋仍要外部相機。**決定：已進主機並預設開啟**。

### 6.2 相機排程：幀率、延遲、規劃閘（`returning/prior.py --fps --latency --n-min --sigma-vz`）

掃 120→240 fps、延遲 20→10 ms、n_min 3、σ_vz 閘。只靠相機時換相機幾乎沒用（低角度來球進視野時已太晚）；加提早承諾後，**免費的 σ_vz 80 → 150 mm/s 比換相機還多**（724 vs 674，240 fps 712），「全部合用」反而退（686：相機搶在承諾前又來不及規劃）。plant 上放寬 σ_vz 讓更多擲被規劃（命中 +1.5…+3.3 點），已規劃的落點不變差。**決定：σ_vz 150 為預設**（`host/returnbits.py` ReturnSpec；Catch 的 80 不動）；更快的相機／更短延遲不採用。

### 6.3 外部相機的感測階梯（plant 上，`bench --sensor`，`docs/hardware/extcam.md`）

比較今天（板下）、對稱三顆 ext3／best／listed、魚眼 fish160／fish180、oracle。**結論**：對稱三顆頂板相機看不到低角度來球，遠場只 +0.02，近場還退化；**fish180 救遠場**（遠場三種來球 +0.200 [+0.161, +0.242]，與 oracle 同級），fish160 在拋 2–3 m 仍不及 oracle。外部相機讓近場落點變差，主因是隱藏的頂板水平誤差（射線掛在相信的頂板下，`host/extfeed.py`；頂板水平時對稱環的近場退化幾乎消失），fish180 另有與水平無關的近場誤差（球靠近頂板時落在魚眼視野邊緣，未定論）。**決定：Return 若加外部相機選 fish180**；近場問題由主機線上估水平（`host/level.py`，§0）與 300 mm 計分大致消化（近場在 300 mm 時 fish180 = 今天）；fish180 近場射線模型仍未釐清。

### 6.4 以落點範圍計分（`returning/zone.py curve`）

使用者目標是落在範圍內就好。改用 P(落點 ≤ R)，每擲都算。**結論**：R ≥ 150 mm 時曲線貼著規劃率（有計畫的擲幾乎都在 300 mm 內），限制變成**有沒有計畫**而非準度；R 300 mm 時 fish180 已超過 oracle（魚眼看得到就修，oracle 只被告知一次）。中心規劃不出時在範圍內任選瞄準點（`zone.py relax`，Rayleigh 模型 K = 1.12）：標稱可規劃 0.439 → 0.572（R 300），收益集中在拋 2–3 m 與 toss。**決定：已進主機**（`host/retzone.py`，`zone = 300`）：環 150／200／100／250／50／300 mm × 8 方向，每幀至多 2 點、每段飛行至多 48 點；每次重規劃先試中心（抱著偏移瞄準點 fish180 −3.2 點）。

### 6.5 提高規劃率（以 300 mm 範圍計；`returning/envelope.py`）

把 720 擲依標稱飛行分類：今天的損失一部分是看得太晚（S 0.146，全在遠場；fish180 與 oracle 為 0），其餘主要是 **G：範圍內沒有可達點（0.40–0.43）**，綁的是牆 56、曲柄速度 20、傾角 1 / 77 格，集中在 3 m 目標與側向（方位 90°）；提前量給到 0.6 s 也只多 1 格，所以是打擊包絡不是時間；重規劃窗口（commit、every）收益 ~0。放寬規劃器的表（不動認證）：先綁的是衝程牆，牆放寬 ±5／10／20 mm 救回 +0.056／+0.083／+0.128，單放傾角或曲柄速度 ≤ +0.006，三項合 +0.150／+0.217／+0.283（數字與牆的元兇見 §0；cert-chord 認證放寬只還 2 格）。**決定：認證與演算法不動；要拿這塊得改機構（馬達座與連桿端板干涉）**。

## 7. 佔位值

e、μ、λ 是 plant 的（實測），不是實球的（球與壓克力的 e、μ 待實測，catching.md §5）；σ_L 的 Sigmas（估測 50 mm/s、追隨 0.15°、20 mm/s、e 2.5 %、λ 0.05）是假設，MC 的實際誤差檢驗它。驅動在打擊時負載到 1（扭矩上限）：plant 沒有極限環（catching.md §6），快打擊的實機追隨待驗。

## 8. 重現

```bash
sh tools/lane.sh 1 uv run python -m returning.fit          # 撞擊律 → returning/law.json（~10 s；CAD／材料／接觸改了要重跑）
sh tools/lane.sh 16 uv run python -m returning.sheet       # 認證打擊面 → motion_space.json home.strike（npm run space 的一步）
uv run python -m returning.reach                           # 可達集 → design/out/return/reach.json（~15 s）
sh tools/lane.sh 30 uv run python -m returning.bench -n 4 [--sensor ext3_fish180] [--zone 0] [--planner model]   # §0 的 headline
```

§0 的 headline 指令（720 擲，資料 `design/out/return/bench_{,ext3_fish180_}z300_p1b.json`，各數字的資料位置見 `docs/results.md`）：

```bash
sh tools/lane.sh 30 uv run python -m returning.bench -n 4 --tag _z300_p1b                          # 今天的相機，0.332
sh tools/lane.sh 30 uv run python -m returning.bench -n 4 --zone 0 --tag _z0_p1b                   # 範圍瞄準關的對照，0.318
sh tools/lane.sh 30 uv run python -m returning.bench -n 4 --sensor ext3_fish180 --tag _z300_p1b    # fish180，0.554
```

```bash
sh tools/lane.sh 30 uv run python -m returning.bench -n 2 --fix level=0 --tag _s_nom   # 敏感度 sweep 的標稱；每列 --fix KEY=VALUE --tag _s_<tag>（returning/sensitivity.py TAGS）
uv run python -m returning.sensitivity <sweep 目錄…> [-o sensitivity.json]   # 校準容許表（§0）
sh tools/lane.sh -m 0.5 16 uv run python -m returning.culprits   # 牆被哪對零件綁（§0）
sh tools/lane.sh -m 0.5 14 uv run python -m returning.envelope   # 放寬牆／傾角／曲柄速度各救回幾格（§6.5）
sh tools/lane.sh 8 uv run python -m returning.audit        # 實際打擊每 1 ms 走 fast wall → audit.json（§3.1）
sh tools/rtf.sh uv run python -m host.perfmodes return     # RTF
uv run pytest tests/test_return_core.py tests/test_return_host.py
```
