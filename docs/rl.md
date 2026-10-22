# 物理對齊 RL（第 3 階段）：Balance

模擬訓練、能搬到實機的策略。全虛擬機（host + 韌體 + 時鐘化 CAN + plant + 相機）是保真度的參考；RL 用一個可批次的模型，對它擬合、對它驗證，並以「離物理上限多遠」而非通過率衡量。

## 設計原則：與 LQR 去耦，殘差臂例外（使用者規則 2026-10-21；2026-10-22 修訂）

- RL 預設堆疊只依賴物理（plant 的擬合）、驅動模型、感測／主機 I/O、安全盾。不做行為複製（只當診斷）、不用 LQR 衍生的動作族；預設路徑不 import `balance/control.py`、不抄它的常數（SLEW、LIFT、S_MIN、煞車規則）。
- **2026-10-22 使用者決定（推翻 10-21 的「不做 LQR 殘差」）：全權限的 LQR 殘差 RL 是可能的突破口，不只是診斷**（原話：「要改 不要限制可能性；把高自由度的residual RL視為一個可能的突破口」）。依據是精度拆解：LQR 的 x/y 位移是繞球樞點的補償 c·θ（`balance/control.py` pivot），沒有任何 RL actor 學到；殘差臂從 LQR 出發，直接保有它。設計（Silver et al. 2018 Residual Policy Learning；Johannink et al. 2019）：`action: "res"`（`rl/residual.py`）每個主機 tick（800 Hz，Balancer 的原生速率，吃 env 自己的濾波估計）設定點 = clip(clip(u_LQR/BOX) + a·RES_SCALE)·BOX，u_LQR 在 Balancer 自己的 slew／煞車／上限規則之後，殘差加在盾之前，LQR 的限制不約束 RL；RES_SCALE = 2 箱：箱內任一 u 到箱內任一姿態都只要 |a| ≤ 1（1 箱到不了對側）。盾只罰殘差造成的裁切。動作頭權重與偏置歸零（`rl/sb3.py zero_head`）：第 0 步就是原生速率的 LQR（逐位元相等，`tests/test_rl_residual.py`）；σ 從小開始（0.05）；`critic_warmup` 步只更新 value（actor 與 σ 凍結，`rl/overlap.py`），免得隨機 critic 毀掉好起點。actor 另看 u_LQR 與 Balancer 的 w/w_cap（佔 enc 的觀測槽，res 不看編碼器）。主機端 `RLResidual`（Python Balancer + 同樣的合成，逐 tick 對 env 到 1e-9）。基準多一條 `lqr_native`（res env、零殘差 = 原生速率的 LQR）；頭條是 res − LQR 與 res − lqr_native 的成對遺憾（benign／前緣分開）、存活率，CI 不跨 0 才算。
- 其他臂：LQR 只出現在基準：`rl/baselines.py`（Balancer 原封不動當尺，100 Hz）、`rl/evaluate.py`（全機成對）、`rl/frontier.py RES_LQR`。
- 傾斜速率動作族（phase 1 的 Balancer 姿態族與其包裝）保留為**具名消融**（`rl/tilt.py`，自己的設定值，RL 預設路徑不讀）。
- 可訓練性靠課程、只有任務的獎勵、物理單位正規化、大批次，不靠控制器形狀的包裝（殘差臂除外）。

## 第一原理

**球在板座標**（滾動不滑、I = k·m·r²，高爾夫 k = 0.4）：m(1+k)·ẍ = −m·g_eff·n − m·a_p + F，摩擦 f = −k·m·ẍ。

- **傾斜通道**：n = 板法向的水平分量（|n| = sin θ），持續的權限：a = g·sin θ/(1+k)；8° → 0.97 m/s²。
- **平移通道**：板加速度 a_p 直接給 −a_p/(1+k)，暫態權限大（不滑上限 |ẍ| ≤ μ·g/k = 9.8 m/s²，μ 0.4），但行程有限：板速度最後回零，所以**平移不給淨速度改變**，只給位置偏移 ≤ 2P/(1+k)（P = 12 mm → 17 mm）。踢一下的速度只能靠傾斜收掉：停止距離 v²/(2a)。
- **垂直**：g_eff = g + a_pz − F_z/m 同時乘傾斜權限與摩擦上限；向上的衝量 Δv_z 讓球跳 2Δv_z/g，期間板管不到球。
- **板半徑 140 mm**（`plate.radius`）；球心過緣即掉。11.3° 只是 Balance 在 home 的樞軸 cap（home.cone 17.2°；z 變大時更大，別處可認證到 > 30°），不是板的極限。

## 動作與安全盾

- 動作 a ∈ [−1, 1]⁶ → 設定點 base + a·BOX（`rl/region.py`，x y z roll pitch yaw），100 Hz 保持。盾：裁到盒子；執行的動作進 actor 觀測；獎勵按裁掉的量扣。沒有 slew、煞車、θ̈ 上限：**驅動模型是唯一的限制**。
- **一個介面**：所有使用者（env、oracle 權限、基準、actor）只經 `rl/region.py` 的 `box()`／`unit` 讀區域（用到時才讀、快取；`import rl.*` 不需要盒檔），`SP2_REGION`（`kind()`，用到時讀）決定來源：`"interim"`（下述）或 `"certified"`（`space/box.py` certify_box 的盒，版本化在 `design/box_A.json`：每軸取 min(−lo, hi) 的對稱半寬，沒認證的軸固定在 home＝0）。actor 記著訓練時的盒子，換盒子就拒（`rl/policy.py`）；關卡庫的標註跟著權限變（`rl/bank.py` 的續跑鍵含權限）。**預設 certified**（盒 A）；`cert()`／`shrink()`／`box()` 依當下的 `SP2_REGION`／`SP2_BOX`／`SP2_SHRINK` 快取；interim 沒有自己的 SHRINK，要 `SP2_SHRINK`。
- **BOX = 12/12/8 mm、8/8/6°**（暫用，待碰撞 session 的 certify_box）：fast wall 從 home 走 64 角 + 12 面心 + 2048 個內部點，2124/2124 走到。**只驗角不夠**：15/15/8 mm、10/10/6° 的盒子 64 角全過，內部 1024 點有 3 個撞（leg–leg rod yoke，傾斜與平移疊加處）：空間不是凸的。部署時主機每 tick 再 project()（`host/wallgate.py`），實機不會離開認證空間。
- **驅動過衝**（`rl/overshoot.py`，env 自己的驅動模型）：設定點在盒內，板自己會衝出去，大致與跳動成比例：四分之一盒的角跳 1.12–1.25×、整盒角跳（從靜止）1.2–1.5×、對角擺動 1.4–2.0×；0.03–0.5 s 交替的擺動會打氣到 3.5×（全機在 12 mm 盒的整盒跳到 17–20 mm）。**選擇：盾的盒子 = 區域 CERT × SHRINK（每軸，由 rl.overshoot 量），讓「從靜止的角跳與穩定後的對角擺動」連同 DR 時板仍在 CERT 內；更快的打氣不擋，改由獎勵扣（板超出 CERT 的量，以盒計，同裁切）**；部署的每 tick project() 管指令姿態，不管這個過衝：要對任意動作流保證實際姿態，需要預測式安全濾波（以驅動模型預測峰值再收設定點），待做。

## 驅動模型（`rl/cascade.py`、`rl/drivekern.py`、`rl/fit.py`）

- 舊的每 DOF 二階擬合只在 Balancer 的平滑族裡成立；全箱跳動下殘差 1/3 訊號、x 的 ω 從 266 掉到 62：**飽和在曲柄，不在姿態 DOF**。
- 現在是 SERVO42D 的級聯（`balance/servo.py`：速度參考 clip(kp·(r − θ), v_cap)、α = kv·(w − ω) 在 dq 天花板內，F5 acc = 0 目標跳），每個曲柄一個，曲柄經 home 的曲柄空間慣量耦合：q̈ = M⁻¹(η·N·J0·α − g)（η = 0.95² = 0.9025 齒輪效率，與 plant 的致動器 gear η·N 相同；M 的電樞帶 η²；`tests/test_rl_drive.py`：靜態下垂 = plant 的 −g/K、無負載轉矩 = plant 的，2026-10-22 前漏了 η，驅動強 1.108×）；設定點經 Jq 線性化（IK 曲率誤差 0.00075 rad rms，訊號的 3 %）。單一無耦合驅動與 `Servo` 逐步相同（< 1e-9 rad，`tests/test_rl_parts.py`）。
- 五個共用修正（額外延遲、kp、kv、天花板、慣量倍率）在全機上擬合：kp ×0.65、有效 kv·ρ ×0.76、有效天花板／慣量 ×0.81（舊數字；見下條的規範對稱）；4 台機器樣本、全姿態激勵（`rl/excite.py`）殘差 7–14 %（最兇的一段 13.9 %）。
- **慣量倍率固定為 1（規範對稱，不是物理）**：kv、天花板、慣量同乘 s 時 α、它的夾限、1/M⁻¹ 一起乘 s，軌跡只經 g/s 依賴 s，而 g 只有轉矩的 ~2.6 %：一條平谷。只有盒 C 坐在 s ≈ 3（2.86/3.07/3.09），A/B/T 都在 s ≈ 1（A 0.59/1.25/1.32）。**275784b8 的「谷說 g ≈ 3×」是錯的**：g 是曲柄側 N·m、因子 1（Σ g_k·∂q_k/∂z = 12.0 N，在板重 4.3 N 與整個移動質量 15.97 N 之間，`tests/test_rl_drive.py`）。M 是五者中最確定的（CAD 質量＋實測 J0，與 plant 共用），所以釘它；DE 只搜其餘四個。
- **擬合是 differential evolution**（2026-10-22，`rl/fit.py` `fit_drive`）：成本對延遲以 0.1 ms 一格離散（有限差分沒有梯度）、對其餘四個在飽和處不光滑且多極小。舊的單起點 `least_squares` 停在起點（延遲永遠 0；cert 錄音上成本 13.6，最佳 7.07）；多起點在不同種子間給不同答案（td 2.0 對 2.7 ms）。DE（當時五個一起搜）兩個種子同一盆地（成本 7.07／7.10：td 2.9 ms、kp ×1.25、kv ×1.9、天花板 ×2.7–2.9、慣量 ×2.5–2.6——天花板與慣量互換：規範對稱，見上條；現在慣量釘 1，DE 搜四個），再在該延遲上以 least squares 磨光其餘三個倍率。DE 一律 `updating="deferred"`：law 與 worker 數無關（測試）。**此前所有 law（含 interim 1k 庫與全部消融）用的是延遲 0 的局部解**。測試：已知修正的合成資料能找回（舊單起點找不回）。
- **結構殘差的研究**（2026-10-23，η law、擬合 seeds 0–2、保留 seeds 10–27 共 18 個、每個結構從 law 的最佳點以最小平方重擬合，成對比較保留集 rel rms；基準 0.196，跨 seed 0.11–0.28，與運動大小無關）：每曲柄 kp/kv +0.006（過擬合）；每曲柄延遲 0.000；背隙 gap → 0；精確 IK 座標 +0.002；沿真實軌跡的 M(x)、g(x)＋科氏（上界）+0.001；每台機器自己的時脈與 tick 送達（machine_clocks，上界）+0.001；曲柄黏滯 −0.017（全機沒有阻尼：對沖，不採用）。**真因是速度上限**：簡化驅動的 vcap 用了 F5 速度欄位的範圍 3000 RPM（SPEED_RPM），機器送的是 RPM_MAX 2500（host/machine.py wired）：大跳的飽和段快 20 %，誤差最大的 seed 正是跳最大的。改成 2500：保留集 0.196 → 0.157（18/18），擬合集 0.151 → 0.101，修正變得像物理（kv ×0.48 → ×1.05、延遲 2.82 → 2.02 ms：舊的修正在吸收錯的上限）；`rl/fit.py drive_law`，零個新參數（`/private/tmp/claude-501/sp2/decomp/{drive_study,posedep,timing_study,vcap}.py`）。
- **區域 = 盒 A**（2026-10-22 盒子研究：每個候選盒自己的擬合、delta 族過衝迭代 SHRINK、300 關標註）：
  | 盒（boxrun limits x,y,z mm / roll,pitch °） | 認證半寬 | 因果可行 | mc 中位數 |
  |---|---|---|---|
  | C（25,25,25 / 12,12，預設） | 15.6, 15.6, 15.6 mm / 4.8°, 2.75° | 0.54 | 49.7 |
  | T（3.2,3.2,3.2 / 15,15） | 3.1, 3.1, 3.1 mm / 10.3°, 9.6° | 0.80 | 92.2 |
  | **A（8,8,5 / 15,15）** | 6.2, 6.2, 3.1 mm / 10.3°, 8.9° | **0.80** | **92.5** |
  | B（12,12,8 / 12,12） | 9.4, 9.4, 6.2 mm / 10.3°, 7.6° | 0.78 | 92.2 |
  平衡的權威是傾斜；C 為了 x/y/z 全範圍把 pitch 擠到 ±2.75°。A 的 SHRINK（delta 族）0.87/0.90/0.91/0.93/0.94，盾盒 5.4/5.6/2.8 mm、9.6°/8.4°；`design/box_A.json` 是 A 的（版本化；重現見 workflow.md：boxrun 預設 limits 已是 A，c9645d90）。A 上擬合的 rel rms 0.15/0.13/0.17（小盒 0.10/0.06/0.11：線性化的曲柄框在 ±9° 傾斜較不準）。
- **過衝取決於動作族**（`rl.overshoot --family`，2026-10-22，cert 盒 SHRINK 1）：pose 族的角對角全盒跳讓板到 CERT 的 1.5–3.3×（pitch 3.26×、yaw 從 0 耦合到 6.6°：x/y 的跳經驅動飽和把板弄歪，per-axis 縮盒擋不住）；delta 族每步只能離讀到的姿態 0.25 盒，最兇的策略也只到 1.05–1.26×（yaw 0.65°）→ SHRINK 0.8–0.95 而非 0.3–0.66。SHRINK 以 delta 族迭代到不動點（每軸 ×1/over_cert、重擬合、重量）。
- 擬合的激勵是 `region.excite()` = min(`EXCITE`, OVER·cert())（OVER 2：板含過衝能到的地方；`EXCITE` 12, 12, 8 mm、15°, 15°, 6° 只是上限，低於 cert() 就拒）：激勵跟著區域，換盒子要重錄重擬合；只換 SHRINK（`SP2_SHRINK`）law 照用（`law.load` 比的是 excite，不是盾盒；改 `region.py` 的 `SHRINK_A` 常數則改了擬合的程式指紋，law 一樣作廢）。`--runs` 錄音快取帶 law 的 inputs 章（資產、機器、球、擬合程式、區域、seeds、duration）與激勵，任一不同就拒；law 的章也含 seeds／duration。主機到不了的角落它停在可達處，擬合看的是實際送出的。`SP2_BOX` 選盒子檔（law 的章雜湊其位元組），`SP2_REGION` 選 interim／certified。
- MuJoCo 的板是硬追蹤器（kp = M·ω_t²、kv = 2M·ω_t、ω_t 500 rad/s，目標加速度前饋 M·ẍ），接觸看到真的移動板；球對板的反作用不回饋驅動（46 g 對 ~5 kg 反射慣量）。
- **保真度**（`rl/fidelity.py`，擬合沒用過的種子）：板姿態誤差 5–13 % 訊號，六個 DOF 比例一致（無符號、單位錯）；開迴路球 0.5／1／2 s 誤差多數 < 1 mm、一段 4–11 mm。
- 驅動的 DR 是每 env 陣列（kp、kv、天花板、慣量、各曲柄延遲），每回合重抽；MuJoCo 變體只帶球參數。

## 擾動與 oracle（`rl/disturb.py`、`rl/oracle.py`、`rl/bank.py`）

- **關卡** = F(t) 的參數組（固定形狀陣列）：衝量（Poisson）、推（轉向）、OU 頻帶噪聲（0.2–10 Hz）、正弦／chirp、桌面震動（−m·a_b）；3-D；一個難度 d 縮放所有族。OU 的亂數是 counter-based（`rl/crng.py`：splitmix64，(種子, tick) 的純函數），任何後端、任何順序都重播同一個 F(t)。
- **oracle** = 每關一個 LP（HiGHS，20 ms 格點）：最大化離緣最近距離 m，滿足球動力學、盒子（每軸：x 對 pitch、y 對 roll）、驅動速率／加速度（耦合驅動的上界：Σ|M⁻¹|·η·N·J0·α_max + |M⁻¹g|，DR 取最有利的一端，經 Jq 映到各軸，偏樂觀）、不滑（軟：每 mm/s² 滑動扣 1 mm 邊際——推力超過摩擦時球就是會滑；計價讓計劃滑動處的 m 低於免費滑動的最佳）、跳；緣用外接 32 邊形（m 樂觀 ≤ 0.7 mm）。**衝量**：env 在球心施 m·Δv（一個子步），球先滑、摩擦把它轉成 Δv/(1+k) 的滾動；oracle 照這個（env 211.5 vs oracle 214.3 mm/s，300 mm/s 的踢；舊標註當 300：衝量關被標難約 1.4×，`tests/test_rl_oracle.py`）。關卡庫帶章（law、BOX、標註程式碼含 crng/dr），train 與 frontier 不符就拒；保留族不進任何抽樣路徑（anchor 亦然）；評估關卡從不訓練，最佳 actor 以「評估關卡去掉保留族」的面積（area_val）選，保留族是測試。
- **兩個邊際**：m（**先知**，主 session 的規格）會為已知要來的踢預先把球往上游送：726 mm/s 的踢在 0.5 s 時，先知 +96 mm、反應式閉式解 −130 mm——太鬆，幾乎每關都「可行」。mc（**事件因果**）在每個衝量／推的開始重規劃、事件發生前不反應：同一踢 −137.5 mm（多出的是驅動速率限制），300 mm/s 為 +90.9 mm 對閉式 93.8 mm。**課程與前緣都用 mc**。
- **mc 曾隨求解器而變（舊的因果標註沒有良好定義）**：每段的邊際最佳解不唯一（m 是時間上的最小值，過了那一刻計劃就自由；許多傾斜／平移的組合給同一個球加速度），而段尾就是下一段的起點，所以 mc 取決於求解器挑哪個頂點：10 s 關卡單純形 vs 內點 −220.8 vs −54.4、91.4 vs 81.3、−39.6 vs −3.6 mm（後者連可行與否都翻）。**修法**：每段 LP 加 EPS·Σ w·|z|，只罩標註讀到的量（到交接點的球路徑、交接的整個狀態 x v n p q w），權重加固定抖動（等權會讓 x/y 或兩步剛好互換而仍平手）且都高於 HiGHS 的對偶容差：同關 −121.9 vs −124.2（不可行關）、95.49 = 95.49、94.85 = 94.85、16.098 vs 16.100 mm；目標的偏移 ≤ `shift_bound`（10 s、R 140：0.40 mm，有測試）；每關 ~20 s（純 LP ~15）。內點不比單純形快（14 vs 15 s），方法不變。
- **球離板**（`rl/hop.py`，對 env 的 MuJoCo 球量過，2026-10-22）：向上衝量 Δv_z 飛 τ0 = 2Δv_z/g，再以恢復係數 e（golf 0.8）彈跳，共 τ0/(1 − e)；第一段飛行不到一格（20 ms）不算跳（env 的軟接觸吃掉 ~50 mm/s，只升 0.04 mm）。離板時水平衝量是整個 Δv，彈跳的各次接觸把它轉成滾動 Δv/(1 + k)（份額每次 ×e²）；跨因果段的飛行接著算。測試：kz 0／1e-3／1／50／200／500 mm/s 的水平速度與 env 在 0.12／0.21／0.42 s 差 < 35 mm/s、終值 < 3 %。
- 驗證：零擾動 m = 140；衝量對 v²/2a（一格內）；穩定推超過傾斜權限 → m < 0；因果 oracle 不能預先移位（`tests/test_rl_oracle.py`）。

## 課程（`rl/teacher.py`）

- 每回合抽：25 % ANCHOR（新的標稱關，d 0.2–1）、45 % FRONTIER（mc ∈ [m* ± 10 mm]，跨族分層；每 256 個前緣回合成功 ≥ 0.8 → m* −5、< 0.5 → +5，夾在 [0, 140]）、25 % REPLAY（PLR：遺憾 (mc − 智能體邊際)/R、rank 制 β 0.3、staleness 0.3）、5 % INFEASIBLE（mc < 0）。
- ADR 每軸（延遲、雜訊、水平、延遲抖動、kp、kv、天花板、慣量）：寬度 λ ∈ [0.25, 1] 乘物理可信範圍（bringup §7 的 2σ）；20 % 回合把一軸放在邊界，64 回合成功 ≥ 0.8 擴 0.05、≤ 0.5 縮。
- 狀態全是陣列字典，checkpoint 完整續跑。**尚未做**：ACCEL 變異的即時標註、從 oracle 軌跡的危機中途起始（Florensa 2017）、GRU（現在用 8 幀相機歷史 + 3 個動作歷史的 MLP）。

## 觀測、獎勵

- actor（70）：主機濾波器估計（8）、最近 8 幀的讀數＋時戳年齡＋有效旗標（32）、最近 3 個執行的動作（18）、編碼器讀數的姿態（盒）與每顆讀數年齡（12；`rl/encoder.py`：每顆 100 Hz 讀取槽、0x31/0x3E/0x3A 輪替、服務抖動 ≤ 1 ms、USB 轉送 2 ms（ASSUMED）、0x31 量化、零點誤差看不到；部署由 host `reads` 經 Balance 交給 `RLPose.see`；`enc: false` 補零＝消融）。critic 再加（33）：真值位置與速度、板姿態、水平、延遲、雜訊、驅動 DR、真實擾動現在與 0.1／0.2／0.4 s 後、0.2 s 內的衝量。
- 獎勵只有任務／磨耗／安全：ALIVE·(½ + ½·exp(−|e|²/2·20²)) − 0.2·驅動轉矩使用率 − 0.5·(Σ|裁掉的量| + 板超出 CERT 的量)；每個動作族都付（rate 連同保持的設定點被裁的量；tilt 的 cap 是它自己的包裝）；非有限動作直接報錯。各項權重由 config `reward` 給（`rl/reward.py`：alive、precision、speed、wear、rate、shield；預設即上式），每項每活步記在 progress（`r_<項>`）。掉落終止（失去的未來就是懲罰）；10 s 截斷並 bootstrap。

## 探索與訓練診斷（`rl/diag.py`、`rl/profiles.py`）

- **o2 崩潰的原因 = gSDE 的實際噪聲**：SB3 gSDE 的 σ = latent 範數 × σ 矩陣，log σ −2、256 ReLU latent 起手就是 0.67 盒（≈5.4°、8 mm），0.2 M 步到 1.1 盒，隨特徵長大；PPO KL 0.1–1.2，均值變 bang-bang（|Δa| 0.6 盒／步），驅動負載 0.7。校準到 0.1 盒起手（d2）3 M 步後照樣崩。現用狀態無關的高斯頭。
- **σ 是第一階的旋鈕**（同關卡、同評估集，各 16 M 步）：0.05（d3）前緣 0、0.135（d1）0.08、0.25（d6）0.20、0.37（d7）0.15–0.16，LQR 在同集 0.18；m* 140 → 110（d6，33 M 步）。σ 0.25 為預設。**注意**：「0.20 對 0.18」只差約 2 關（10–20 mm 箱 7 關），而且標在求解器相依的舊因果標註上（下述），不算 RL 超過 LQR 的證據；續跑到 38 M 步在 0.16–0.18 平台。重新標註的庫上以成對遺憾重量。KL 調 lr（d5，target 0.01，rsl_rl 的規則）把 lr 推到 1e-2、σ 壓到 0.05，學不到：保留為選項、預設關。γ 0.995（d4）≈ 0.99。
- **訓練存活率是被噪聲壓低的**：d1 的確定性 actor 在 d = 0 存活 98–100 %（LQR 100 %），同時訓練回合存活近 0：老師拿行為策略判 m*，噪聲太大 m* 永遠升不了。
- 每個 progress 列：噪聲（盒、mm、°）、clamp 比例、|Δa|、SB3 的 value loss／EV／KL／lr、獎勵各項（每活步）、各來源（anchor／frontier／replay／infeasible）存活率。`OverlapPPO` 原本先裁再送 env，盾的扣分從不發生：現在 env 收原始動作。

## +15 mm 平台的二分（2026-10-22，interim 1k 庫、r2 的 law 與程式碼，成對 mm）

RL（r2）落後 LQR ~15 mm，全在 benign 關（mc ≥ 40）。依序排除：取樣動作比確定性均值差 +17.9（沒有與噪聲共適應）；~~只訓練 benign 關，10 M 步時與 r2 逐點相同（不是課程）~~（**無效**：`pool_mc [40, null]` 的上界 None 被當成 −∞，池子是空的，teacher 退回只用 anchor；b1 實際是「只用 anchor 關」訓練，與 r2 相同只說明 anchor 一個來源就夠到這平台。修正後 `train_pool` 上界 None = +∞、空池報錯；benign-only 待重跑）；γ 0.995 0.0、actor 3×256 +3.7、KF bias 通道歸零 −1.6（小、真）；關掉 level DR 只從 14.7 降到 12.9（不是零點誤差）。**行為複製 LQR**（同一 256×256 網路、RL actor 觀測、LQR 自己開的狀態）對 LQR −0.5 [−1.2, 0.3]、benign RMS 28.8、存活 0.68：**觀測與網路表示得出 LQR 等級的策略**；在 r2 自己的獎勵下 LQR 與複製品的回報比 r2 多 ~90（+30 %、88 % 的關較高）：**獎勵是對齊的**。→ 是 PPO 的最佳化沒找到。（β < 1 的 DAgger 輪變差：有狀態的 Balancer 不開車時內部 a、w 積分的是自己沒執行的指令，標籤失真。）

**複製只是診斷**（使用者的去耦規則）：證明表示力足夠，**絕不**當 RL 的初始化、輔助損失、示範緩衝或獎勵。

## 第 2 段：參數空間打磨（ES／ARS，`rl/ars.py`；從長訓練的 actor 起）

PPO 的每個旋鈕只買 2–3 mm（σ 退火 −2.7、bias 通道 −1.6），落差 ~15 mm；σ(s) 頭（+5.1）輸。expo（+20.6／+40.1）**撤回**：env 把 expo 曲線本身的改形 |raw − expo(raw)| 也當盾的裁切扣分（p 2、σ 0.25 約 −0.41／步），x2/x3 被汙染（p 1 不受影響）；已修（先裁、再算裁切、再 expo），待重跑。
病灶是**動作空間的探索**：σ 本身就是平靜關付不起的精度（取樣 vs 均值 +17.9）。部署與評分的都是確定性均值，
所以直接對它做零階搜尋：**ARS-V1-t**（Mania et al. 2018；不做觀測白化：起點 actor 的輸入尺度已訓練好；
OpenAI-ES，Salimans et al. 2017，同族）在 actor 權重上、確定性 rollout。仍是去耦的：目標只有任務本身。

- 方向：對稱 θ ± ν·s_l·δ，N 32、取 max(r+, r−) 前 b 16（s_l = 該層權重的 std，bias 共用）；**只動最後兩層**（便宜、安全；`--layers`）。ν：`--noise`（預設 0.02）或 **`--action-rms`**（在起點自己走過的狀態上校準 ν，使動作移動該 RMS（盒），Gillen 2021）；步長 α 預設 = ν。**pilot 1**（ν 0.02、−遺憾）4 次迭代不動（低於噪聲底）；**pilot 2**（action-rms 0.1 → ν 0.92、回報）8 次後保留集 −6.56 mm，基準集（ARS 沒看過）對 dl −4.45 [−5.86, −3.16]、對 LQR 從 +15.48 到 +11.03，存活 +0.027 [+0.010, +0.046]。資料（主 checkout 的 `design/out/rl/ars_pilot2/`，gitignored）：`run/`（progress.jsonl 每次迭代、actor.json 選出的、ref.json 起點與 LQR 在保留集）、`benchmark.json`（基準集 480 關：dl、ars、LQR、hold 成對）、`pilot1/`、`start_dl_actor.json`、`bank_interim1k.npz`、`law.json`；程式是 0b236913 加 `wt-r2.patch`（二分 worktree 的鏡像補丁）與 `ars_at_pilot.py`（= 06890ea6 的 rl/ars.py）。
- **估計 vs 控制**（同上資料夾的 `truestate.py`／`.json`：pilot 2 的 ars actor 與 LQR 在基準集的 100 個 benign 關，同關同抽樣，各餵濾波器估計或真實球態（位置、速度；bias 照濾波器）於每次策略讀取）：RMS ars 36.8 → 35.4（真值 −1.39 [−2.34, −0.46]），LQR 26.0 → 22.5（−3.49）；**RL − LQR 的 RMS 差 +10.7 [8.7, 12.9] → +12.8 [10.9, 14.9]**，遺憾差 +13.05 → +13.33。真值沒有縮小差距：**槓桿是控制精度本身**（零點附近的動作解析度、σ），不是觀測／濾波（GRU、更長歷史）。限制：actor 是在濾波器輸入下訓練的（真值是分佈外），幀歷史仍是相機的。
- 目標：固定訓練集（128 關，mc ≥ 0，各 mc 箱輪流取，不含基準評估集與保留族）上的 −遺憾平均（`--objective return` 為回報）；每關的 DR 抽樣對所有方向、每次迭代都相同（`Tasks`：共同隨機數）。
- 選擇：每次迭代在 128 關不相交的保留集上量 θ；輸出保留集遺憾最低的迭代（防對訓練抽樣過擬合）；每列記對起點 actor 與對 LQR 的成對遺憾（LQR 只是尺，不進目標）與 benign RMS。`state.json` 精確續跑（方向由 (SEED, it) 生成）。
- 成本：2·32 × 128 關 × ≤ 1000 步 ≈ 8 M env-steps／迭代，~4 min（33k/s）；30 次 ~2 h。若 SAC（f3）在等步數下勝過 PPO，從它的 actor 起。

```bash
uv run --group rl python -m rl.ars --actor <run>/actor.json --run design/out/rl/runs/ars [--iters 30 --bank <bank.npz>]
```

## 長訓練（2026-10-23，10k 盒 A 庫 9999 關、law 8c20、成對遺憾 vs 原生 LQR）

六臂 60 M 步（r2 獎勵、delta、FOH、無編碼器；評估集 491 關，lqr_native 28.70、100 Hz LQR 28.96：**頭條一律對原生速率的 LQR**，主機實際跑的）：
- **σ 不是槓桿**：sA（學習 σ、下限 0.02）34.21 [31.7, 36.9]、sB（log 退火 + lr 衰減）34.70、sC（固定 0.1）34.89，CI 互相重疊；long（線性 0.25→0.03）30 M 時 35.5。
- **PPO 在 ~34–35 封頂後漂移**：long 35.5（30 M）→ 37.8（40 M），piv 36.0 → 38.0；40 M 停掉，兩者以 ~30 M 的驗證最佳為 PPO 參考。樞點座標（piv）沒有比 long 好。
- **res（LQR 殘差、零頭、critic 暖身）全程貼著 LQR**：28.8 → 28.4 [26.0, 30.9]（30 M）、res-s1 28.85（20 M）：PPO 沒有把殘差推離 LQR。下一步：從 res 做 ARS（return 目標、action-rms 0.1、對 lqr_native 成對）與 WM-BPTT 的殘差臂。

## 世界模型 + 一階策略學習（`rl/wm/`，2026-10-23 實驗）

依 SuperMimic（Liao, Shao, Long, Zakka, Horowitz, Abbeel, Sreenath，arXiv 2610.28480，CoRL 2026 oral）：學一個可微的確定性世界模型 f_ω，策略經它做短視野 BPTT（SHAC 式 actor–critic，Xu et al. 2022）。動機：差距在 PPO 的最佳化（BC 同網路到 LQR 等級、LQR 拿 RL 自己獎勵多 30 %）；精度要的是耦合方向（x = c·θ），一階梯度直接指過去，不靠逐軸探索；物理是 CPU 瓶頸（`sample`：每臂 ~75 % 在 mujoco + 主機步），MPS 閒著。
- **狀態**（`rl/wm/state.py`，48 維）：板關節與速率、球位置與速度、曲柄角與速率（驅動狀態）、上一設定點、編碼器讀值、球在板座標 xy 與間隙。**擾動是外生輸入**：每步作用在球上的平均力 F（N），論文丟掉推力是因為確定性模型預測不了；我們在模擬裡知道 F（oracle 也是），想像時用重播裡同一窗的 F。脈絡 ξ = 該回合的 DR 抽樣（13 維）。
- **模型**（`rl/wm/model.py`）：MLP 3×256（論文 3×2048），LayerNorm + SiLU，輸出正規化的 Δs、獎勵、終止 logit；動作夾在 ±1（盾）。擬合（`rl/wm/fit.py`）：k = 8 步自迴歸窗、狀態 MSE + 獎勵 MSE + 終止 BCE、Adam 2e-4、全域梯度範數 1。
- **G1**（256k 筆 LQR-as-delta + N(0, 0.1²)，64k 保留，20k 迭代，MPS）：球 xy 開迴路誤差 8 步中位 1.19 mm（p90 2.66）、32 步 5.17 mm（p90 13.0）；「保持上一步速度」5.5／30.7 mm。按窗內事件分：跳起（間隙 > 0.5 mm）8 步 1.89、32 步 9.1 mm（p90 18.9），衝量 1.51／6.0，平靜 1.08／4.5：跳是最難的部分（~2×）。想像速度 1.7 M 步/s（batch 4096，閒置時；負載下 0.56 M），對每臂 env ~5 k 步/s。
- **G2**（`rl/wm/shac.py`、`rl/wm/loop.py`）：零頭 actor，H = 32，目標 Σγᵗ·Ĉ_t·r̂_t + γᴴ·Ĉ_H·V(ŝ_H)（Ĉ = 預測存活），critic 擬合想像的 GAE(λ 0.95) 目標，梯度範數 1 後逐元 0.1；線上迴圈 UTD 0.4（每收一個 64 env 的 batch-step 做 0.4 次 WM 與策略更新）。G2 的 actor 先看狀態式觀測（球 xy、速度加感測噪聲、讀值、設定點、板速率、上一動作）而非 KF：先問「穿過模型的最佳化行不行」；行了才移植 KF 到 torch（G3 前）。記錄 ∂J/∂a_t 沿視野的範數（爆炸／消失）。
- **G2 第一輪**（1000 迭代、64 萬 env 步、預設獎勵）：100–500 迭代是模型被利用（想像回報 36 → 77、env 幾乎每回合掉）；600 起 on-policy 資料讓 WM 重學（WM loss 0.53 → 0.15）後掉落 196 → 2，RMS 30 mm（固定關 d 0.5；LQR-as-delta 9.0、long 臂 delta actor 26.0、它 2000 萬步以上）；之後 RMS 漂回 46：預設獎勵不付精度。**缺陷**：重播是 10 步的塊，32 步窗只在初始 LQR 資料找得到 → 想像一律從 LQR 狀態出發。G2b 修：每 env 連續串流（`rl/wm/replay.py`）、r2 的獎勵項由狀態重算（精度、速度、設定點變化率）、記錄 on-policy 的 WM 誤差、保存最佳檢查點。
- **G2c**（r2 獎勵、SELECT 選點、REPORT 成對；**負結果**）：1000 迭代，REPORT RMS 54.8–62.5 mm、487–968 次掉落，最佳 it300 54.8 mm／894 掉，對 LQR-as-delta 9.0 mm／0 掉、long 臂 delta actor 23.1 mm／0 掉。**失敗在梯度，不在資料**：想像視野上的 ‖∂J/∂a_t‖（t = 0、8、16、24、31，H 32，每 100 迭代）it100 [0.17, 0.013, 0.0015, 0.00096, 0.00021]、it400 [28.3, 12.5, 1.79, 0.039, 0.0042]、it700 [231, 67.3, 1.18, 0.11, 0.0083]、it900 [158, 18.8, 1.06, 0.099, 0.0054]、it1000 [48.1, 5.86, 0.33, 0.046, 0.0050]：a₀ 在 0.17 與 231 間跳（10³ 倍），沿視野衰減 10³–10⁴（遠端的動作幾乎沒梯度、近端爆）；策略資料上的 WM 平靜誤差是 LQR 資料的 1.24–2.0 倍。學到的 MLP 的雅可比不是物理的，BPTT 經它不穩定：G2 未過，G3 不做。下一個一階嘗試是混合 BPTT（前向真環境、反向解析代理，Song, Kim, Scaramuzza CoRL 2024），先過梯度閘。
- **WM-res**（`--family res`，方法測試；**負結果**）：同一配方在殘差族（Balancer 800 Hz + 殘差；零殘差 = lqr_native 起點）。狀態加 Balancer 側 26 維（上一殘差、u、a/a_cap、∫e、w/w_cap、hold、它用的估計）；解析獎勵 `analytic_res`；探索以盒為單位對齊 G2c（`SIGMA_BOX` 0.025：殘差的 σ 0.0125；σ 0.1 是 G2c 的 8 倍，資料 4090/4096 窗都跳起）。G1 8 步 0.87 mm（G2c 1.19），迴圈 it500：REPORT RMS 60.9 mm、180 掉，對 lqr_native 7.5 mm／0 掉；‖∂J/∂a₀‖ 尖峰 11 118（it300）、1 078（it500）：同 G2c 的梯度病，起點是 LQR 也沒救。
- **學習式世界模型這條線關閉**（2026-10-23）：G2c 與 WM-res 都在 ∂J/∂a₀ 爆掉，失敗在學到的 MLP 的雅可比，不在資料分布；一階方法只剩混合 BPTT（`rl/hybrid/`：真環境前向、解析代理反向），xy 的 cos 到 k16 都 ≥ 0.95 才訓練。
- 閘：G1 預測誤差 → G2 從零到 delta 族 PPO actor 的名義 benign RMS → G3 未見集成對 LQR_native（名義、前緣）。

## 文獻掃描與遺憾分解（2026-10-23；全文 [`rl-survey.md`](rl-survey.md)，[R]／[A]／[S] 標示讀到哪一層）

- **沒有 RL 在球平衡上勝過調好的 LQR／MPC 的可信先例**；Agyei et al.（arXiv 2507.08196）[R]：近線性系統上 DRL 輸給 LQI（TMS ISE 6.04 vs 7.13–8.56、Crazyflie 0.83 vs 1.18–2.32），只在飽和、積分飽和（windup）、非最小相位時贏。RL 的空間在飽和／延遲／大擾動區，不在安靜精度。
- 排序（掃描 → 本專案）：結構化增益 ES（gain-K，`rl/gain.py`，Mania 2018、Fazel 2018）→ 重辨識的 CE-LQR（Tu & Recht 2019）→ 混合 BPTT（真模擬前向、解析球板模型反向，Song et al. CoRL 2024）→ 有界 ES 打磨（TD-ES，arXiv 2511.09923）→ 殘差 PPO 的輸入相依基線（Mao 2018）→ off-policy 殘差（ResFiT，arXiv 2509.19301）。不做：更多 PPO 步數／σ／熵、期待 SAC/TD3 更精確。
- **遺憾分解**（評估集 826 關、可行 578，盒 A 庫 91dc、law 8c20；lqr_native 30.81、lqr 30.48、long 36.48、piv 35.24、res 30.76）：
  - **掉落佔 lqr_native 遺憾的 81 %**：可行關 71 % 掉；benign（mc ≥ 40，248 關）存活 0.68，存活時遺憾 20.5、掉時 90；前緣帶（mc 0–40，330 關）每個策略存活 0.00–0.02、遺憾 ≈ mc + 掉落深度：oracle 的完美資訊，反應式策略多半追不到。可追的是 benign 的掉落與存活時的 20 mm。
  - 擾動類別不集中（衝量 66 %、推 21 %、「安靜」13 %，但只有 noise／sine／base 的關 RMS 也有 39 mm）；最近接近前 0.5 s 全部飽和。lqr_native 50 % 的步數設定點在盒邊、22 % 在自己的 12° 傾斜上限、24 % 在轉速上限；跳 0.9 %。
  - **基底的結構缺陷**：Balancer 繞球的樞點（c_z 72.87 mm）傾斜，平移 72.87·sin θ 在 **4.3°（軸向）–5.1°（對角）** 就出了盒的 x/y（±5.45／5.60 mm），但它的傾斜上限是 12°、盒的 roll/pitch 是 9.6°／8.4°：之後盾逐軸裁掉平移、旋轉照走，實際動作不再繞樞點（球受未建模的平移加速度），內部傾斜狀態 a 繼續積向 12°（windup）。盒是 `rl/region.py` 的暫用盒（待 certify_box），phase 1 的 `balance/` 沒有它；100 Hz LQR 同病。正是掃描說 RL 有空間的區域，也說明空間來自基底的結構缺陷（Residual MPC，arXiv 2510.12717）。
  - PPO 輸在 benign（long 存活 0.61 vs 0.68、存活時遺憾 33.4 vs 20.5），前緣帶持平；分類別 long − lqr_native：推 +12.2、安靜 +7.3、衝量 +3.1；PPO 跳 27 % 的步數（LQR 0.9 %）。res 與 LQR 差 ±0.1。
  - 重現：`/private/tmp/claude-501/sp2/decomp/{decomp,analyze}.py`（評估集同 `rl/frontier.py`，每步探測盒邊、驅動、跳、Balancer 的傾斜與轉速上限）。

## 區域的座標、基準與殘差族（2026-10-23）

- **尺：lqr_cone**（`rl/frontier.py --lqr`；殘差族 `"cone"`）＝主機今天實際跑的 Balance：傾斜上限 min(12°, home 認證錐)＝11.3°（golf，`motion_space.json` home.balance），不經盒盾（主機的盾是每 tick 的牆 gate）；只當尺，不收殘差。lqr_native（盒盾內）並列報。盒 A 上 lqr_cone 26.23 對 lqr_native 30.81：**−4.58 [−5.68, −3.58]**（benign −8.94、存活 0.76 對 0.68）：盒 A 本身就讓 LQR 少 4.6 mm。注意：它走出盒 A（驅動在擬合激勵外，樞點平移到 14.3 mm），oracle 的 mc 是盒 A 的權威：只是指標。
- **區域的座標**（`rl/region.py` frame）：box.json `"frame": "pivot"` + `"pivot": c`：盒的座標 u 經 pose = home + u + (I − R)·c，純傾斜繞 c（球的樞點）轉，x′/y′ 是球接觸點感到的平移（oracle 的 p：權威照讀 box()）。盒的樞點必須是 law 的球的（`box_of`，1e-9 mm，env 與主機都檢）。env、殘差核、主機 actor、critic 觀測、rl.overshoot 都經 unit/setpoint/over；擬合的激勵也在 u 裡抽（`rl/excite.py`）。pose 座標（盒 A）是恆等，逐位元不變。SHRINK 是盒旁的資料（`<stem>.shrink.json`，綁盒的雜湊；`rl.overshoot --fix` 迭代到不動點後寫），量它不動擬合的指紋（盒 A 仍用 SHRINK_A 常數）。
- **殘差族**（`rl/residual.py`）：`res`（盒盾）、`res_aw`（＋抗飽和：`ControlSpec.antiwindup`，`Balancer.executed` 把傾斜狀態設成**它自己的指令**被盒裁後的傾斜、轉速推向裁切的分量去掉；殘差不回授，保持可加，Silver et al. 2018；env 與主機共用 numba 核）、`cone`（上述的尺）。盒 A 上 res_aw（零殘差）−0.41 [−0.86, +0.02]：盒 A 先裁平移，抗飽和只管旋轉。
- **gain-K**（`rl/gain.py`，ARS 調 Balancer 的四個增益 K = K_LQR·exp(θ)；Mania 2018、Fazel 2018）：盒 A，it3 的 K 比 [0.89, 0.77, 1.07, 1.13]，未見集對 lqr_native −2.25 [−3.16, −1.42]（benign −4.93，前緣 −0.25 不顯著）；機制是少撞盒（盒邊 0.43 對 0.48、自己的傾斜上限 0.14 對 0.20）：盒 A 的病，樞點座標盒上要重跑（K + 傾斜上限 + 轉速）。`--caps` 把傾斜上限與轉速加進 θ（θ[4:6]，上限至多 12°；residual 的 ctl 逐 env），`Knobs.deploy(θ)` 是主機的 Balancer（測試逐 tick 對齊）。
- **未解：gain-K 的部署缺口**：主機沒有讀 gains.json 的程式；K 是在盒裁切下、沒有抗飽和調的。任何 K 上主機前，要在部署的限制下重調（主機的錐、牆 gate），除非主機改採同一個盒。

## 基準：成對遺憾與前緣曲線（`rl/regret.py`、`rl/frontier.py`）

- **主分數 = 對因果 oracle 的成對遺憾**（mm）：每關策略的實現邊際 m_pol = 回合中最近離緣 min(R − |x|)（掉落：掉落當步越緣多遠，最多 0），遺憾 = mc − m_pol；報平均（bootstrap 95 %；**只取可行關 mc ≥ 0**：infeasible 的 mc 是最佳計畫越緣多遠，到 −900 mm，對上掉落最多 0，會淹沒平均——第一次在 1k 庫上量 LQR 的全關平均是 −622 mm；infeasible 自成一類）、各 mc 箱的平均遺憾，頭條是 **RL − LQR 的逐關差**（同關、同 DR 抽樣，bootstrap）：平均、IQM、P(RL 較好)，整體與分三類（benign mc ≥ 40、前緣帶 0–40、infeasible < 0）；二元存活太粗（都接住的兩個策略差在留了多少空間，掉落差在掉多遠）。離中心 RMS 只報不計分（危機時讓球跑出去再拉回是對的，會被它罰）。最佳 actor 取驗證遺憾最低。評估集大小：逐關差的標準差 sd → 2 mm 可分（±1 mm）要 (1.96·sd)² 關（`levels_needed`），每個 mc 箱 ≥ ~30 關（10k 庫）。**第一次量**（舊小庫 86 關，d6 actor 對 LQR，同關同抽樣；逐關差 m_LQR − m_RL 與標註無關）：**RL − LQR = +4.6 mm [1.6, 8.4]：RL 顯著比 LQR 差**；RMS RL 52.7 vs LQR 45.2 mm；sd 16.3 mm → ±1 mm 要 ~1016 關：oscar profile 每格 6 關（10k 庫上 ~1100）。
- **評估集與訓練池分開**（2026-10-22 修）：`evalset` 是巢狀的（每格順序一次抽完，per_cell k 的集合在 K 的之內）；基準用 `EVAL_PER_CELL` 8，訓練池（`train_pool`）與 ARS 的集合都排除這 8 格，profile 的訓練中評估（oscar 6、cloud 2）取其子集。修之前基準用 8、訓練只排除 6 且不巢狀：**interim 1k 庫上所有消融的成對數字有一部分評在訓練過的關上**（actor 之間的比較同樣受影響；RL − LQR 偏向 RL）。
- 存活率前緣曲線保留為可讀的圖：
存活率對 mc 分箱（0–5、5–10、10–20、20–40、> 40 mm），每箱 × 每族分層抽樣；面積 = 各箱平均；mc < 0 的關只計損傷（越緣多遠）；保留族（sine/chirp）不進訓練。同關同 DR 抽樣下比 RL、LQR（Balancer）、hold。

## 一條線與三個 profile

```bash
uv run python -m rl.fit [--servo refit.json]          # 全機擬合驅動 → design/out/rl/law.json（蓋章）
uv run python -m rl.region                            # 動作盒子的 fast-wall 檢查
uv run python -m rl.bank --n 10000                    # oracle 標註關卡庫（oscar 全核；每 32 關一塊存在 bank.parts/，停了重跑同指令即續）
uv run --group rl python -m rl.train --profile oscar --run design/out/rl/runs/<名>   # 或 --resume <run>（任何機器）
uv run --group rl python -m rl.frontier --actor base=<run>/actor.json --actor p2=<run2>/actor.json --lqr [--bank <bank.npz>]  # 每個 actor 在自己訓練的 env（Actor.env_kw）；成對：各對 LQR、各對第一個
sh tools/lane.sh 16 uv run python -m rl.evaluate --actor <run>/actor.json      # 全機成對（RL 主機模式 RLPose vs Balancer）
SP2_LOCAL=1 sh tools/rtf.sh uv run --group rl python -m rl.bench [--learner]
uv run python -m rl.fidelity                          # 縮減模型 vs 全機
```

- **profile**（`rl/profiles.py`；機器差異只在這、在 run 的 config 檔）：oscar（utility QoS + nice 10、6 env 執行緒 + 2 torch、learner 在 MPS、collector 在 CPU、`caffeinate -i` 只在跑時、每 5 min checkpoint）、cloud（lane、run 目錄每次 checkpoint 同步到 S3）、gpu（MJX／Warp 後端，尚未做：env 的運算已是固定形狀陣列、step 無逐 env Python（reset 只剩 MuJoCo 模型清單的指派：rollout 收模型清單）、顯式 RNG 鍵）。
- **run 目錄**（`rl/run.py`）：config、manifest（git SHA、law 與 bank 的章、主機、續跑紀錄）、TensorBoard、`ckpt/latest`（SB3 模型含優化器 + teacher 與所有 RNG 的狀態，原子寫入）、progress／frontier jsonl、最佳 actor。續跑在迭代邊界，環境重開回合。
- **蓋章**（`rl/law.py`）：law 的 `inputs` = 資產 + 機器覆寫 + 球 + `rl/fit.py` import 閉包的程式指紋；env、evaluate 不符就拒；actor 帶 law 的章。

## Literature（每個選擇一列；消融以成對遺憾對 base 與 LQR 量）

| 選擇 | 依據 | 設定（`reward`／config） | 預設 |
|---|---|---|---|
| 精度梯度 −c·(\|e\|/R)²、速度 −c_v·\|v\|/1000 | Eschmann et al. 2024（RA-L, *Learning to Fly in Seconds*）、Kaufmann et al. 2023（Nature, *Champion-level drone racing*）：平方距離＋速度的稠密項；alive 鐘形在 ~2·20 mm 外是平的，板邊沒有梯度 | `precision`、`speed`（`rl/reward.py`） | 0（掃 2–3 個權重） |
| 動作變化率 −c·Σ\|Δa\|²·dt，配 FOH | Rudin et al. 2022（CoRL, *Learning to Walk in Minutes*）的 action-rate 項（0.25·dt 量級，三點掃）；不加事後低通（會改變 actor 看到的動作） | `rate`、`hold: foh` | 0 |
| CAPS：λ_T‖μ(s_t)−μ(s_{t+1})‖ + λ_S‖μ(s)−μ(s+ε)‖ | Mysore et al. 2021（ICRA, *Regularizing Action Policies for Smooth Control*）：平滑性加在策略本身，不在驅動前加低通；`rl/caps.py` 是 SB3 2.9.0 PPO.train（釘版本）加兩項，λ=0 時與 SB3 逐位元相同（測試） | `caps: {lt, ls, sigma}` | 關（λ≈0.002 起掃） |
| 學習的狀態無關 log-std，起手 0.5、下限 | SB3／rsl_rl 的狀態無關 σ；下限防止 σ 塌到學不動（d3：σ 0.05 前緣 0） | `log_std_init`、`std_floor`（每次更新後 clamp） | −1.386（σ 0.25）、無下限 |
| 報告：IQM、P(較好)、成對 bootstrap、分類 | Agarwal et al. 2021（NeurIPS, *Deep RL at the Edge of the Statistical Precipice*, rliable）；rliable 的 bootstrap 在 task 內重抽 run，這裡每設定一個 run、變異來自關卡，故重抽成對關卡（多種子時改 rliable 分層 bootstrap） | `rl/regret.py` `paired` | 開 |
| 觀測加編碼器讀數的姿態（含讀取路徑模型） | 1.0 與 G474 的實際資料流（controller-g474 §5：每顆最新 0x31 與時戳每 tick 上送）；不知板子實際在哪，策略只能從自己 30 ms 的動作歷史猜驅動的落後與過衝（實測 1.6–2×） | `enc` | 開（`false` 為消融） |
| 動作族 delta：設定點＝編碼器姿態 + a·0.25 盒 | 機械臂常用的 delta 位置動作（相對量測位置，非相對上一個設定點：既有的 rate 族是設定點的一步積分器） | `action: delta` | pose |
| σ 依排程退火（σ0 → σ1，線性） | Eschmann et al. 2024（RA-L）的遞減探索噪聲、Andrychowicz et al. 2021（ICLR, *What Matters in On-Policy RL*）：精密控制後期要低噪聲 | `std_anneal: [σ0, σ1, steps]`（第 4 項 `"log"`：對 log σ 線性）；`lr_decay: steps`（lr 線性降到 0，依步數設定，續跑一致） | 關 |
| SAC 的目標熵 | Haarnoja et al. 2018（自動熵調整）；低維連續控制上 off-policy 常較精細 | `algo: sac`、`target_entropy` | auto |
| 動作 expo 曲線 sign(u)·\|u\|^p | 使用者觀察：易關要細、難關才要大範圍；RC 遙控器的 expo：同一個 σ 在平靜時只是小抖動，±1 仍是全範圍 | `expo: p`（2、3） | 1 |
| 狀態相依 σ(s) 頭（PPO） | 平靜時安靜、危機時大膽；不是 gSDE（o2 崩過）；夾在 [0.02, 0.5] 盒防塌防爆 | `std_head: true` | 關 |
| 粉紅噪聲（低優先） | Eberhard et al. 2023（ICLR）：在 off-policy 驗證，PPO 未驗證 | `noise_beta` | 關 |

## 數字（2026-10-21）

**oscar 的 QoS**（1024 env，env-steps/s；6／8／10 執行緒）：預設 62k／72k／80k；nice 10 62k／70k／80k；utility 60k／68k／72k；`taskpolicy -b` 14k（E 核、節流，1/5）。**env**（全姿態、級聯驅動）：1 執行緒 15.2k（物理 55 µs、驅動核心 4.7 µs／env-step）、8 執行緒 72.8k：與舊 env 相同。**learner**（256² actor、512² critic）：CPU 401k samples/s、MPS 716k（1.8×）。端到端 oscar profile ≈ 31k env-steps/s（含 collector 推論、PPO 5 epoch）。

**LQR 尺**（env，DR 開）：d 0／0.5 → 存活 100 %、d 1 → 91 %；前緣（小庫）> 40 mm 箱 81 %、20–40 36 %、10–20 14 %、< 10 mm 0。

R2（舊 tilt env、per-DOF 驅動）的歷史數字見 git 歷史（7b53f2aa 的本檔）：全機 99/100 沉降、rms 1.14 vs 1.63 mm。

## 待辦

- gain-K 的部署：主機讀 gains.json 的路徑，且 K 在部署的限制（錐、牆 gate、或主機採用的盒）下重調後才上機。
- **已知風險：球的接觸在 RL 步長下解析不足**。`balance/ball.py` CONTACT_W 2000 rad/s 的註解假設 dt 1e-4（ω·dt 0.2）；RL 的 MuJoCo 步長 6.25e-4（`rl/model.py`），ω·dt ≈ 1.25，一次接觸（π/ω ≈ 1.6 ms）只有 ~2.5 個子步。落球、彈跳、撞擊的回彈在 RL env 與 1e-4 的 plant 可能不同：`rl.fidelity` 要加一組撞擊的對照（同撞擊、兩個步長的回彈速度與接觸時間）。
- certify_box（碰撞 session）→ 取代暫用盒子，並算入驅動過衝。
- ACCEL 變異即時標註、危機中途起始、GRU；PPO vs SAC；消融（傾斜族 vs 全姿態、速率 vs 設定點、煞車、SLEW vs 驅動限制、KF vs 歷史、100 vs 800 Hz）。
- 速度上限修正後剩下的保留集殘差（0.157，跨 seed 0.11 sd）：再量哪個區段（飽和、反轉、小幅追蹤）。
- JAX／MJX 後端與 parity 測試框架。
