# Wall rally：對牆連續擊球

> 第四種玩法：平台把網球打向牆、球彈回來落在板上、再打，永不結束（一個人對牆練排球）。今天的硬體：減速比 16、現有連桿／板／夾具、24 V、E 1.5／CLEAR 1.5、只有板下相機。不用 RL：模型式、事件式的週期軌道控制器，建在 Return 上（`returning/`、`host/returner.py`）。程式在 `rally/`、`host/rallier.py`、`host/wallflight.py`、`balance/wall.py`；數據 `design/out/rally/`；圖 `docs/process/` 391–393。所有網球與牆的物性是**文獻佔位值**（§5、bringup.md §5.2）。

## 0. 結論

- **今天的硬體能對牆連續擊網球，而且很穩**：牆距板心 D 0.30 m、瞄準高度 H 0.8 m（§3），現行設定（tick 外規劃、plan_delay 40 ms、水平從發球學），機台隨機化 50 回合、上限 300 擊：**50/50 打到上限，15 000 擊 0 次失敗**，每擊失敗率 λ 的 95 % 上界 2.0×10⁻⁴（rule of three）＝平均回合 ≥ ~5 000 擊；P(≥10)＝P(≥50)＝P(≥100)＝1.00，中位數 300＝上限（截尾，不是結果）。水平學習關的同 seed 那一組：49/50，14 949 擊 1 次失敗（λ 6.7×10⁻⁵）。
- **控制器**：每擊 deadbeat 打「撞牆後的下一次接觸點」（不是固定牆面點），回歸映射 J ≈ 0（特徵值 ±0.001），誤差逐擊不累積；每擊下一次接觸偏差 rms 16.4 mm、p95 30、p99.9 76（basin 邊 ~100 mm）。後備 dribble 在 150 個主結果回合裡 0 次觸發——規劃從沒失敗到需要它；改成「落點離中心 ≥ 70 mm 就 dribble」反而變差，已 revert（§4.5）。
- **綁住回合長度的**：每擊落點誤差的尾巴碰到 basin 邊（看過的兩次失敗都是：一擊落在 ~100 mm、下一擊打低、再下一擊沒到牆），而落點誤差來自來球速度估測（像素雜訊）與水平偏置。**需要的校準**：板的水平在發球時 ≤ 1°／軸（主機從發球學，之後自己 trim；學習關時要 ≤ 0.5°）、相機像素雜訊 ≤ 1 px（2 px：λ 2 %）。延遲到 80 ms、網球 e ±5 %、μ ×0.5–1.5、接觸時間 ×0.6–1.6、C_d ±20 %、牆 e_w ±10 %、μ_w ×0.5 全部無感（§4.4）。
- **tick 外規劃**：RallyPlanner 走 Return 的 worker（`offtick(Rally)`），proc 與 tick 逐位元相同（`tests/test_rally_offtick.py`）。一次規劃 p50 17–19 ms、p99 53–70 ms（oscar 滿載）；live 時序（model）下晚到的規劃被丟掉也不掉球：每顆球在撞擊後就由重設的濾波器先規劃好（§4.2）。
- **RTF 沒達 2–3×**：滿載的 oscar（load 13–21、4 P 核）上 0.8–1.1×；plant kernel 本身 ~2.2×，其餘是每幀規劃往返的序列化與相機（§4.3）。安靜機器的數字待量。
- 所有網球與牆的物性是文獻佔位值（§5），閉環對它們都不敏感；真正要量的是水平與像素雜訊。
- **沒做**：control 頁的 live session 沒有 Rally 模式（`host/automodes.py` 只有 balance／catch／return）；rally 只在 `rally/trial.py` 的模擬機台與回放頁上跑。

## 1. 文獻：用了什麼

| 主題 | 文獻 | 用在哪 |
|---|---|---|
| 鏡像律 | Bühler, Koditschek, Kindlmann 1994, IJRR, [10.1177/027836499401300201](https://doi.org/10.1177/027836499401300201) | 槳速是球狀態的函數：這裡每一擊都是一次性的 3-D 鏡像律（Return 的 `aim`），目標換成「撞牆後回到板心」 |
| 穩定撞擊雜耍 | Schaal & Atkeson 1993, ICRA, [10.1109/ROBOT.1993.292060](https://doi.org/10.1109/ROBOT.1993.292060) | 開環穩定要板在撞擊時減速；這裡不靠它：每一擊重規劃（deadbeat），撞擊在等速窗內（Reist & D'Andrea 2012），時間誤差不改出球速度 |
| 盲擊、等速窗 | Reist & D'Andrea 2012, T-RO, [10.1109/tro.2012.2205493](https://doi.org/10.1109/tro.2012.2205493) | Return 的 WINDOW 30 ms |
| 撞擊映射 | Brogliato 1999；Cross 2002, Am. J. Phys. 70, 482（網球水平恢復係數） | 牆的 Routh–Coulomb 事件映射（`balance/wall.py`），e_x 0 |
| 網球 | ITF Rules of Tennis App. I；Brody, Cross, Lindsey 2002（I = 0.55 m r²）；Mehta & Pallis 2001（C_d 0.55）；Cross 1999, Sports Eng. 2, 23（接觸 ~5 ms） | `balance/ball.py` tennis |

## 2. 模型

### 2.1 物理（`balance/ball.py`、`balance/wall.py`）

- **網球**：ITF type 2 中值（57.7 g、Ø 67 mm），I = 0.55 m r²，e 0.75（ITF 混凝土落球 0.73–0.76），板上 μ 0.5、e_x 0（毛氈抓地），C_d 0.55，接觸 ~5 ms（10 m/s；Hertz v^−1/5）。軟球的低速彈簧用它自己的 `contact_w` 400 rad/s（≈ π/τ(1 m/s)；高爾夫／乒乓仍 CONTACT_W 2000，逐位元不變）。plant 實測打板律（`returning/fit.py` → `law.json` tennis）：**e 0.76（2–10 m/s）、0.83（0.5 m/s），λ 1.01，μ 0.51**，擬合殘差 7.9 mm/s rms。
- **牆**：靜止剛性平面，**整個接觸是事件映射**（沒有 MuJoCo geom）：J_n = (1+e_w)|v_n|，切向 Routh–Coulomb P = −(1+e_x)·k/(1+k)·s 上限 μ_w·J_n，旋轉隨之（`balance/impact.py` 同一形式，板速為 0）。在 `impact.strike` 開頭呼叫：kernel 與 step_py 同一份程式；B 多 7 槽（0＝無牆）。事件在越過面的那一步之前觸發（早 ≤ |v_n|·h，< 1 mm）。佔位：e_w 0.75、μ_w 0.6、e_x 0。`tests/test_rally_wall.py`：step_py＝kernel 逐位元穿過反彈、映射＝numpy 參考＝規劃器的（`rally/nbwall.py`）、規劃器飛行與 plant 0.15 s 後差 < 1.5 mm、無牆無事件。
- **規劃器的飛行**（`rally/nbwall.py`）：nbfly 的 RK4（重力、二次阻力、Magnus）＋同一牆映射，越面那步在交點切開。

### 2.2 週期軌道與 deadbeat（`rally/orbit.py`、`rally/plan.py`）

**Setup**＝牆（距板心 D、方位、物性）＋瞄準高度 H（球心在牆上、home 板頂之上）。標稱接觸點＝板心上方、球剛碰板＋RISE 15 mm。**週期 1 軌道**：從接觸點出發、在牆面高度 H 處撞牆、回到同一接觸點；對每個 tf 用穿牆 launch 解 v′，再對 H 割線法解 tf；打擊＝Return 的 `aim`（實測律），來球旋轉＝上一擊的出球旋轉經飛行與牆，固定點疊代。

**Deadbeat 打在下一次接觸點，不是固定的牆面點**（偏離主控草案，證據見 §3.2）：每一擊從來球估測規劃，讓球撞牆後**落回板心**；牆上的瞄準點隨接觸偏差移動（約 0.57 倍），撞牆高度隨 tf。RallyPlanner＝Return 的 Planner 加飛行 hook（`returning/plan.py` `_screen`／`_spread`／`_exact`／`_spread1`／`_spin_in`、tfs；Return 逐位元不變，`test_return_core`）：
- 來球：估測（可在撞牆前）經牆往前推，**帶旋轉**（主機的提示：自己上一擊送出的旋轉，經牆映射），每個候選接觸點有自己的旋轉給 `aim`；
- 出球：展開（unfolded）的無阻力穿牆解＋中間候選精確一次的阻力／摩擦／旋轉修正；精確 3 輪 launch → aim；
- σ_L＝下一次接觸點的誤差（Return 的 strike_errors 經展開飛行的 Jacobian：沿牆法向 ×e_w、橫向 ×1、陡下降使 v_z 影響小，加 σ_ew 3 %）；
- tf＝標稱 ×(1 ± 12 %) 7 個，排序加 TF_COST 200 mm/s·|tf − 標稱|（σ_L ∝ tf，不罰就逐擊降低軌道）；
- 其餘（候選、打擊面、速率、加速度、間隙、binding）全是 Return 的。

**Dribble**（後備，`rally/plan.py`）：同一個規劃器但出球不經牆（Return 自己的飛行），直上直下回板心（tf 0.35–0.55 s）；下一顆就像發球一樣垂直落下。

## 3. Stage 1：可行性篩選（`rally/screen.py`、`rally/returnmap.py`）

### 3.1 牆的位置與瞄準高度

240 格：D 0.25–0.6 m × H 0.4–1.5 m × 8 方位（`design/out/rally/screen.json`，171 s）。每格：標稱軌道；相機（水平板）在牆→板這段的幀；**兩擊循環**（第一擊從靜止、第二擊從第一擊的煞車與回程開始——穩態）；basin：第二擊的球側移 0–120 mm × 8 方向能否規劃；p_hit＝接觸偏差為 σ_L 的 Rayleigh 時下一擊可規劃的機率。

| p_hit（最佳方位）/可行方位數 | H 0.4 | 0.6 | 0.8 | 1.0 | 1.25 | 1.5 |
|---|---|---|---|---|---|---|
| D 0.25 | 0.990/5 | 0.9997/8 | 0.9997/8 | 0.998/8 | 0.990/8 | 0.976/8 |
| 0.30 | — | 0.998/6 | 0.9986/8 | 0.998/8 | 0.988/8 | 0.971/8 |
| 0.40 | — | — | 0.32/2 | — | 0.985/8 | 0.966/8 |
| 0.50 | — | — | — | 0.963/4 | 0.973/8 | 0.959/8 |
| 0.60 | — | — | — | — | 0.826/5 | 0.940/8 |

不可行的綁定：衝程牆 60、傾角 31、曲柄速率 9、加速度 6 格。傾角 θ ≈ atan(0.5·D/H)（D 0.3／H 0.8：9.1°），法向速度 u 0.5–0.9 m/s（板要補回 e ≈ 0.76 的能量損失，牆只吃水平分量）。方位幾乎無關（同 D、H 各方位最差 p_hit ≥ 0.995）。basin：偏離 ≤ 100 mm 全可規劃，120 mm 剩 38 %（EDGE 25 mm）。陡下降讓球從牆到板**全程在畫面內**（45–60 幀；下降角離垂直 7–12°，相機半角 36.6°／44.7°）。

**選定 D 0.30 m、H 0.8 m、方位 270°**（`rally/bench.py` D、H、AZ）：最大使用率 0.52（曲柄速率）＝p_hit ≥ 0.998 各格中裕度最寬，8 方位全可行，鄰格（D 0.25、H 0.6／1.0）都 ≥ 0.99，牆離機台最大包絡半徑（0.218 m）80 mm。**敏感度**：H 可在 0.6–1.0 之間任選（主機設定）；D 是擺設：D ≤ 0.3 m 才在這個 H 可行（D 0.4 時 H 要 ≥ 1.25）。標稱軌道：tf 0.77 s、撞牆在 0.33 s、θ 9.1°、u 0.60 m/s、下降角 8.9°。

### 3.2 線性化的 hit-to-hit 回歸映射

`rally/returnmap.py`（D 0.3、H 0.8、270°；`returnmap_D0.3_H0.8_az270.json`）：規劃器照自己的模型規劃，真值用另一組參數飛／撞；狀態＝下一次接觸點 (ξ 沿牆法向, η 橫向)。

| 控制器 | J 的特徵值 | 零誤差的偏置 | 每擊散佈（下列 1σ 合成） |
|---|---|---|---|
| **deadbeat 打下一次接觸點（採用）** | **0.001、−0.001** | 0.2 mm | 54 mm |
| 固定牆面點（主控草案） | 0.697、−0.550 | −86.7 mm | 70 mm（穩態再 ×1/√(1−λ²) ≈ 1.4） |

固定牆面點的側向特徵值不是 −t₂/t₁（≈ −1.3）而是 −0.55：牆的摩擦咬住球、削掉 ~35 % 的側向速度——它靠一個未知的牆面參數才穩定，而且帶偏置。deadbeat 的 J ≈ 0：誤差逐擊**不累積**，只剩每擊的估測／模型誤差。

每擊誤差（mm per 1σ）：來球速度估測 50 mm/s：橫向軸 38、沿牆軸 23、豎直 2；κ（板 e）2.5 % → 15；旋轉模型 20 % → 15；水平誤差 0.25°／軸 → 13–17；e_w 3 % → 8；位置 2 mm → 1。**來球旋轉必須進規劃器**：規劃器若把旋轉當 0（Return 的做法），偏置 92 mm（D 0.3／H 1.0），補上主機推算的旋轉後 0.2 mm。

## 4. Stage 3–4：閉環與敏感度

主機（`host/rallier.py` Rally＝Return＋WallFlight＋RallyPlanner＋重設＋e_w 學習＋dribble 後備）在模擬機台上 800 Hz 跑（`rally/trial.py`）：plant 有牆（`balance/wall.py`）、真球與真牆的參數另抽、相機有延遲與雜訊、板有隱藏的水平誤差。發球：球從板心上方落下，當一般來球規劃。**失敗分類**（`end`）：unplannable（球落到板下而沒有規劃）、off plate、drive limit（驅動器跳脫）、camera lost、wall miss（擊出後 NO_WALL s 內沒撞牆）、dead；cap／time 是截尾。

### 4.1 主結果（`rally/bench.py`，`bench_h300L.json`）

機台隨機化（每回合一個樣本）：驅動器與 G474 時脈、USB；相機延遲 U(10, 40) ms、像素雜訊 U(0.2, 1.0) px；板水平 N(0, 0.05°)／軸（校準後）；真球 e ×U(0.95, 1.05)、μ ×U(0.5, 1.5)；真牆 e ×U(0.95, 1.05)、μ ×U(0.7, 1.3)；發球偏移 N(0, 15 mm)。

| | **現行**：40 ms、水平學習開（f9a6329c） | 40 ms、學習關（975883fe） | 15 ms、學習關（Return 的 plan_delay） |
|---|---|---|---|
| 回合 / 上限 | 50 / 300 | 50 / 300 | 50 / 300 |
| 打到上限 | **50** | 49 | 48 |
| 失敗 | — | wall miss @249（seed 40） | wall miss @17（seed 6）、off plate @269（seed 40） |
| 總擊數 | 15 000 | 14 949 | 14 686 |
| λ（每擊）、95 % | **0**，[0, 2.0×10⁻⁴] | 6.7×10⁻⁵，[0, 2.0×10⁻⁴] | 1.4×10⁻⁴，[0, 3.5×10⁻⁴] |
| P(≥10) / P(≥50) / P(≥100) | 1.00 / 1.00 / 1.00 | 1.00 / 1.00 / 1.00 | 1.00 / 0.98 / 0.98 |
| 下一次接觸偏差 rms / p95 / 最大 | 16.4 / 30.2 / 114 mm | 16.6 / 30.0 / 173 mm | 16.5 / 29.6 mm / — |
| 牆上：橫向 rms；高度 rms（平均） | 8.4；49 mm（−23） | 8.9；49 mm（−24） | 8.5；54 mm（−27） |
| 規劃的 σ_L 中位 | 38 mm | 38 mm | 38 mm |
| 後備 dribble（規劃／執行） | 0 / 0 | 0 / 0 | 0 / 0 |

三組的 seed 相同（同一組機台樣本）。隨機化的水平只有 σ 0.05°，學習開的差別落在雜訊裡（seed 40 這次沒失敗，不能歸因）；學習的效果在 §4.4 的大水平誤差上。合併 main 7933ffff（Balance 的 cover-certified cap、`Plant` 要求 `cone`）之後重跑標稱臂（8 × 30，oscar）：與合併前（felix）逐擊紀錄完全相同——rally 不讀 Balance 的 cap，主結果仍配對。

- **每擊瞄準誤差（牆上）**：相對標稱牆面點（板心正對的牆上、高度 H）。高度散得較大是設計的：deadbeat 讓撞牆點隨 tf 與接觸偏差移動（接觸偏差 ×~0.57），目標是落點不是牆面點。
- **下一次接觸偏差**的尾巴：p99 47、p99.9 76–77 mm。seed 40 在學習關的兩組都失敗：它的抽樣（延遲 30 ms、0.83 px）給 rms 26 mm；一擊落在 103 mm（2.7 σ_L）→ 下一擊打低（牆上 −177 mm）→ 再下一擊沒到牆。
- 規劃：每幀都重規劃，28.3 萬次中 15 % 不可行（綁定：reach 28 062、accel 9 344、wall 5 458、edge 342、rate 264）——是逐幀候選被拒，每一擊在 commit 前都有可行的規劃。
- 驅動器：每個回合負載都碰到飽和，跟隨誤差最大 46°（馬達側；FOLLOW_ERR 23°），沒有一次跳脫。
- felix 4 個 worker：每 worker 1.0–1.4 模擬 s／牆鐘 s，50 回合 ~50 min。

### 4.2 tick 外規劃（主控要求）

- `offtick(Rally)`：Return 的 ReturnOff 掛鉤，加 OFF_KEEP（`reseeded`、`ew_used`、`seeded`：tick 執行緒自己的）、OFF_LOCAL（`planner`、`dribble`：worker 會改的 spin 留 tick 端）、COUNTS（`fallback` 計數送回）。worker 拿不到的（Est 沒有 walls/nw、stats 沒有 fallback）改讀 setup 與 `stats.get`。
- **proc＝tick 逐位元**：`tests/test_rally_offtick.py`（3 擊；球與關節軌跡 `array_equal`、規劃數、失敗數、e_w 與 κ 學到一樣、late＝stale＝0）。
- **時間預算**：一次規劃 p50 17–19 ms、p99 53–70 ms、max 146–225 ms（oscar load 13–21；Return 的 p99 14.9 ms——rally 多一段穿牆飛行與精確 3 輪）。plan_delay 15 ms 時 model 模式每個發球的規劃都晚到、0 擊；**40 ms**：60/60 擊。為什麼晚到的規劃不掉球：撞擊一過 `reseed` 4 ms，濾波器就以這一擊的規劃結果（接觸點、v′、σ 10 mm／120 mm/s、n_min 幀份量）重設，下一顆球在相機看到前 ~0.7 s 就已規劃好；之後每幀的規劃只是精修，晚到被丟掉就保留上一個——接觸前 commit 30 ms＋plan_delay 40 ms 之前的最後一次精修才算數。
- **live 時序的閉環**（`--planner model`，felix，20 回合 × 上限 100，水平學習關的版本 b0e8e70f）：**19/20 打到上限**，1 次 unplannable（seed 11，第 76 擊：同 §4.5 的 basin 邊連鎖，該 seed 在 tick 模式打滿 300）；λ 5.1×10⁻⁴（95 % 上界 1.6×10⁻³）；落點 rms 16.2 mm（tick 16.6）。規劃 p50 10.3、p99 15 ms（felix 比滿載的 oscar 快）、往返最大 102 ms；35 029 個規劃中 144 個晚到、954 個過期被丟，74 643 幀因 worker 忙而沒送（每幀一個規劃的設計：worker 一次只做一個）。
- **同機的 proc＝tick 原本對 Return 不成立**（`tests/test_return_offtick.py` 在 felix 與 oscar、main 上都失敗，水平擬合差在第 10 位）：不是跨平台而是 `CrankIK.forward` 的 chord 法用 ik 上一次的 Jacobian，tick 的 ik 與 worker 的副本 FK 歷史不同。`host/level.py` 改用 `forward(..., chord=False)`（Newton，只依輸入），測試恢復逐位元（[pitfalls](pitfalls.md#fk-chord-history)）。rally 的測試現在也走水平學習（預設開），同樣逐位元。

### 4.3 RTF（`rally/perf.py`，`SP2_LOCAL=1 sh tools/rtf.sh`，60 擊）

oscar 等不到安靜（load 13–21 ≥ 4 P 核，rtf.sh 3 min 後照量）：

| 規劃 | rt（模擬 s／CPU s） | rt（牆鐘） | 規劃 p50 / p99 / max ms | tick 執行緒 p99 | late / stale / busy | 下一次接觸 rms |
|---|---|---|---|---|---|---|
| proc | 0.83 | 0.33 | 18.6 / 64.8 / 146 | 2.2 ms | 0 / 0 / 0 | 7.6 mm |
| **model（live）** | **1.07** | 0.57 | 17.0 / 52.6 / 172 | 1.17 ms | 77 / 31 / 3385 | 7.3 mm（60/60） |
| tick | 0.77 | 0.65 | 17.7 / 69.6 / 225 | — | — | 7.6 mm |

profile（proc、10 擊、cProfile，主行程）：plant kernel 每模擬 s 0.46 CPU s（**單獨就只有 ~2.2×**），送 worker 的序列化（pickle＋`offwire` persistent_id）0.23，相機可見性與濾波 ~0.2，主機其餘 ~0.2；proc 的牆鐘一半在等 worker（poll）。2–3× 的目標在滿載機器上沒達到；安靜機器上 Return 的 `host.perfmodes return` 是 6.73×，rally 沒有 live session 模式（見 Deviations），未在安靜機器量。

### 4.4 敏感度（`rally/sweep.sh`、`rally/sensitivity.py`，`sensitivity.json`）

表內是水平學習關（`--spec level=0` 的行為；水平的三列另附學習開，現行預設）。每臂：其餘全在標稱（相機預設延遲 20 ms、0.3 px、水平 0、標稱球與牆），只把一個量拿開，機台照抽；8 回合 × 上限 30（同 seed 配對）。240 擊全無失敗的 λ 上界是 1.25 %，所以「下一次接觸 rms」是更細的指標（basin 邊 ~100 mm）。

| 臂 | 失敗 / 擊 | λ | 下一次接觸 rms | 結束 |
|---|---|---|---|---|
| 標稱 | 0 / 240 | 0 | 9.2 mm | cap |
| 延遲 40 / 60 / 80 ms | 0 / 240 各 | 0 | 8.2 / 7.8 / 8.3 | cap |
| 像素雜訊 1.0 px | 0 / 240 | 0 | 22.1 | cap |
| **像素雜訊 2.0 px** | **4 / 194** | **2.1 %** | **53.1** | wall miss 3、off plate 1 |
| 水平 0.25° / 0.5°（每軸） | 0 / 240 各 | 0 | 30.4 / 59.0 | cap |
| **水平 1.0°（每軸）** | **8 / 45** | **18 %**（平均 6 擊） | **114** | unplannable 4、wall miss 2、camera lost 1、off plate 1 |
| 水平 2.0°（每軸） | 8 / 8 | 100 % | 171 | 發球那一擊就失敗 |
| 學習開：標稱 / 0.5° / 1.0° / 2.0° | 0 / 0 / 0 / 8（各 240、240、240、8 擊） | 0 / 0 / **0** / 100 % | 9.0 / 13.4 / **24.3** / 171 | 2°：發球失敗 |
| 學習開：像素雜訊 1.0 px | 0 / 240 | 0 | 25.7（關 22.1） | cap |
| 網球 e ×0.95 / ×1.05 | 0 / 240 各 | 0 | 8.1 / 10.3 | cap |
| 網球 μ ×0.5 / ×1.5 | 0 / 240 各 | 0 | 9.2 / 9.2 | cap |
| 網球接觸時間 ×0.6 / ×1.6 | 0 / 240 各 | 0 | 7.6 / 8.6 | cap |
| 網球 C_d ×0.8 / ×1.2 | 0 / 240 各 | 0 | 9.4 / 8.9 | cap |
| 牆 e_w ×0.9 / ×1.1 | 0 / 240 各 | 0 | 11.0 / 9.7 | cap |
| 牆 μ_w ×0.5 | 0 / 240 | 0 | 9.2 | cap |

- **水平是偏置**：學習關時每軸 0.25° → 30 mm、0.5° → 59 mm（~118 mm/°），每擊同方向；1° 把落點推出 basin。
- **水平學習（Return 的 `host/level.py`）原本在 rally 裡沒作用**（主控要求查證；學習開／關 8 回合逐位元相同）：①主機只在 `may_trim()` 時移 trim，Return 的條件是「沒有球在外」，rally 永遠有球；②擬合把來球旋轉當 0，rally 的球（除了發球）都在轉，觀測被 gate 拒掉或把估計推到發散重設。改法（`host/rallier.py`）：`may_trim` 改成兩擊之間（前一擊窗口過後、下一次接觸 TRIM_LEAD 0.35 s 之前）；只用不轉的球（‖ω‖ < SPIN0 1 rad/s：發球、丟球後的下一顆）觀測。結果：發球一次就把 1°／−1° 估成 1.03／−0.92（σ 0.085°），之後 trim 保持。**預設開**：1°／軸 λ 18 % → 0、落點 114 → 24 mm；0.5° 59 → 13 mm；標稱不變；1 px 雜訊下 22 → 26 mm（發球的那次觀測吃雜訊）。2°／軸發球那一擊就失敗，學不到。**所以水平的校準需求只剩發球那一擊：≤ 1°／軸**（1° 時第一擊仍可行）；之後由主機自己修。
- 發球之後的水平漂移學不到（只有不轉的球能觀測；要學就得把來球旋轉放進 `host/level.py` 的擬合——Return 的模組，沒動）。
- **像素雜訊是散佈**：0.3 → 1.0 → 2.0 px，rms 9 → 22 → 53 mm（來球速度估測，§3.2 的最大項）。
- 延遲對落點幾乎沒影響：重設讓規劃不等相機，延遲只延後精修。
- e_w 錯 10 % 無感：主機每次撞牆學 e_w（`_ew`：濾波器在牆後 12 幀的速度飛回撞牆時刻，比上撞牆前的），主結果 50 回合學到的 ê_w 比真值平均高 0.012（最大 0.028，~3 %；推回時不帶旋轉，可能是偏差來源，未查證；在 σ_ew 3 % 之內）。

### 4.5 綁住回合長度的是什麼

1. 每擊落點誤差的尾巴對 basin（偏離 ≤ 100 mm 全可規劃，§3.1）：標稱機台下 p99.9 77 mm，一次超過就可能連鎖（唯一失敗的機制）。誤差源依序：來球速度估測（像素雜訊）、水平偏置、κ 與旋轉模型（§3.2）。
2. 硬體的界線在規劃裡、不在失敗裡：逐幀被拒的候選綁 reach（衝程牆）與 accel；可行的打擊總是有。
3. 沒有因驅動器跳脫、相機丟失、規劃失敗而結束的回合（標稱與隨機化）；後備從未需要。

**試過沒進：recenter**（615be9c3，已 revert）：rally 規劃的接觸點離板心 ≥ 70 mm 就改打 dribble 回中，想切斷 basin 邊的連鎖。同 seed 的壓力臂全面變差——0.5°／軸 λ 0 → 4.2 %、1° 18 → 78 %、2 px 2.1 → 11.8 %（多是 wall miss）：偏置或雜訊大時 dribble 本身比 rally 那一擊更容易失敗，而且觸發得很頻繁。

## 5. 佔位值

全部待實測（量法與它設定什麼：[`bringup.md`](bringup.md) §5.2）：

| 量 | 佔位 | 來源 | 閉環對它的容忍（§4.4） |
|---|---|---|---|
| 網球 m、r、I | 57.7 g、33.5 mm、0.55 m r² | ITF type 2；Brody et al. 2002 | — |
| 網球在 PMMA 上 e | 0.75（plant 擬合 0.76） | ITF 混凝土落球 | ±5 % 無感 |
| 網球 μ、e_x（板） | 0.5、0 | 毛氈，文獻值 | ×0.5–1.5 無感 |
| 網球接觸時間 | ~5 ms＠10 m/s（`contact_w` 400 rad/s） | Cross 1999，Hertz 縮放 | ×0.6–1.6 無感 |
| 網球 C_d | 0.55 | Mehta & Pallis 2001 | ×0.8–1.2 無感 |
| 牆 e_w | 0.75 | 文獻（磚／混凝土上的網球） | ±10 % 無感（主機每擊學） |
| 牆 μ_w、e_x | 0.6、0 | 文獻 | μ_w ×0.5 無感 |
| 板的水平誤差 | 校準後 σ 0.05°／軸 | Catch 的假設（docs/catching.md） | **發球時 ≤ 1°／軸**（主機從發球學；學習關時 ≤ 0.5°） |
| 相機像素雜訊 | U(0.2, 1.0) px | Catch 的假設 | **≤ 1 px**（2 px 失敗） |
| 相機延遲 | U(10, 40) ms | Catch 的假設 | 到 80 ms 無感 |

## 6. 重現

```bash
uv run python -m rally.screen                                   # §3.1 牆位篩選 -> design/out/rally/screen.json（~3 min）
uv run python -m rally.returnmap --D 0.3 --H 0.8 --az 270       # §3.2 回歸映射
sh tools/felix-run.sh -m 1.2 4 <ref> 'uv run python -m rally.bench -n 50 -j 4 --max-hits 300 --tag _h300L' \
   design/out/rally/bench_h300L.json                            # §4.1 主結果（felix ~50 min；學習關：--spec level=0）
sh tools/felix-run.sh -m 1.2 4 <ref> 'uv run python -m rally.bench -n 20 -j 2 --max-hits 100 --planner model \
   --tag _model100' design/out/rally/bench_model100.json         # §4.2 live 時序
sh tools/felix-run.sh -m 1.2 3 <ref> 'sh rally/sweep.sh -n 8 -j 3 --max-hits 30 nom lat40 … muw05' design/out/rally
#   （§4.4 的學習關臂跑在 975883fe，學習開的水平臂在 a392fa99 用 bench --fix level=… --spec level=1；現行預設學習開）
uv run python -m rally.sensitivity design/out/rally -o design/out/rally/sensitivity.json   # §4.4
SP2_LOCAL=1 sh tools/rtf.sh uv run python -m rally.perf --hits 60 --planner proc|model|tick  # §4.3
uv run python -m rally.record && npm run serve                  # 回放 /replay.html?run=tennis-rally
uv run pytest tests/test_rally_wall.py tests/test_rally_core.py tests/test_rally_offtick.py
```

所有模擬堆疊的指令照 CLAUDE.md 包在 `sh tools/lane.sh` 或 `felix-run.sh`。`design/out/` 不進 git；bench JSON 帶 `rspec`（實際的 RallySpec）與 `planner`。
