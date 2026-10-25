# Wall rally：對牆連續擊球

> 第四種玩法：平台把網球打向牆、球彈回來落在板上、再打，永不結束（一個人對牆練排球）。今天的硬體：減速比 16、現有連桿／板／夾具、24 V、E 1.5／CLEAR 1.5、只有板下相機。不用 RL：模型式、事件式的週期軌道控制器，建在 Return 上（`returning/`、`host/returner.py`）。程式在 `rally/`、`host/rallier.py`、`host/wallflight.py`、`balance/wall.py`；數據 `design/out/rally/`；圖 `docs/process/` 391–393。所有網球與牆的物性是**文獻佔位值**（§5、bringup.md §5.2）。

## 0. 結論

- **主結果（held-out，live 時序）**：牆距板心 D 0.30 m、瞄準高度 H 0.8 m（§3），出貨設定（`--planner model`＝live host 的 tick 外規劃時序、plan_delay 40 ms、水平從發球學、牆位與 e_w 每擊學），**沒看過的 seed 2000–2049**、50 回合 × 上限 300 擊，機台隨機化含新加的牆位（±5 mm、±1°）與校準誤差（編碼器零點、pose 0 高度、相機座、J0），每擊都過 Catch 的驅動器 gate：**49/50 打到上限**；以回合為單位，P(300 擊內失敗) 的 95 % 上界 **9.1 %**（Clopper–Pearson；0/50 時就是 ~6 %——50 回合能說的就這麼多）；每擊失敗率 λ 6.7×10⁻⁵（次要數字；95 % 上界 2.0×10⁻⁴）。驅動器違規 0／14 932 擊；每擊最大跟隨誤差 p50 27.3°、max 41.0°（23° 以上最長 29 ms／100），最長飽和 14.8 ms／20；tick 執行緒 p99 每回合中位 301 µs，46/50 回合 < 0.85 ms，4 回合 1.3–3.0 ms（felix 同跑 4 回合時，§4.3）（預算 1.25 ms；Return 388 µs）。
- **舊的「15 000 擊 0 失敗」要怎麼讀**：那是 `--planner tick`（規劃在幀的呼叫裡做完，只模擬 plan_delay，不是 tick 外）、seed 0–49（之後被拿來診斷失敗，不是 held-out）、只看驅動器跳脫（模擬的 0x9D 在 129° 持續 0.202 s，46° 的峰值永遠不會觸發）。補上 Catch 的 `limits()` 重量那 50 回合：**15 000 擊 0 違規**（§4.6），所以那個數字在驅動器上站得住；但在 live 時序、300 擊長度、牆位誤差下它不成立——第一次 held-out（seed 1000 系列）11 回合 9 個在 0–285 擊失敗，原因見下兩點。
- **兩個在 300 擊、live 時序下才出現的缺陷，已修**：①板的路徑從不重來，每擊多 ~20 段，plan 呼叫在 tick 執行緒上的 pickle 隨擊數線性變大（250–300 擊時 tick p99 2.7–3.3 ms、規劃晚到 84–484 次），在 ~250 擊時打出 wall miss；現在每擊只留 2 s 歷史（`_trim`）：同 12 個 seed 8/12 → 12/12、tick p99 → 0.2 ms、晚到 ≤ 1。②牆位誤差：主機原本完全相信 setup 量的牆（牆偏 10 mm：8 回合 5 個 30 擊內失敗，下一次接觸 rms 57 mm）；主機現在每次撞牆從來球與往回飛的出球交點量牆面（`host/wallearn.py`），10 mm 偏差幾擊內收斂到 ±1 mm，5 mm 偏差 0/8 失敗。
- **控制器**：每擊 deadbeat 打「撞牆後的下一次接觸點」，回歸映射 J ≈ 0（特徵值 ±0.001），誤差逐擊不累積；held-out 下一次接觸偏差 rms 17.6 mm（p99.9 61、最大 153）。後備 dribble 從未觸發。
- **需要的校準**（§4.4、§5）：板的水平在發球時 ≤ 1°／軸（主機之後自己 trim）；相機像素雜訊 ≤ 1 px（2 px：8/8 失敗）；相機姿態轉角 ≤ ~0.25°（0.5°：rms 33 mm、1/8 失敗；1°：2/8）；牆距離捲尺 ±5 mm 即可（主機學）、方位 ±1°（學不到；5° 已 rms 48 mm）。不敏感：相機座位置 3 mm、編碼器零點 1°、pose 0 高度 3 mm、J0 ±20 %、延遲到 80 ms、球與牆的物性（§4.4）。
- **驅動器的餘量**（§4.6）：最緊的是飽和（最長 17.7–18.6 ms，gate 20 ms）；轉速需求最大 2010–2048 rpm／2500；23° 以上最長 28–42 ms／100。違規 0，所以規劃器預算、slew 濾波、換軌道這三個槓桿都沒動（D 0.3／H 0.8 本來就是 stage-1 使用率最低的格）。
- **RTF**：見 §4.3。所有網球與牆的物性是文獻佔位值（§5），閉環對它們不敏感。
- **即時（control 頁的 Rally 模式）**：第四個自動模式（`host/automodes.py` → `host/rallylive.py`），生命週期同 Return：進入先走 session 的 approach 到 home → 等球（Rally 卡的 **Serve** 或 Pitcher 丟）→ 每擊 deadbeat 打牆 → 後備 dribble → 一擊接不到（`miss`）或 2 s 沒有接上的擊（`lost`）就結束這個回合、回頭等下一顆（模式不退出）；驅動器安全與 Catch／Return 同一條（模式要先 Enable；驅動器 trip → 機台斷電 → 模式回 idle，`host/commands.py power`）。**只收網球**（軌道、律都是為它做的，換球 refuse）。牆設定走指令 `{type: rally, distance?, azimuth?, height?, offset?}`（**mm、deg、mm、mm**；預設 300／270／800／0，滑桿範圍 `rallylive.RANGE`＝D 250–600、H 400–1500、offset ±20 mm：**是外框，不是都可行或都驗過**——§3.1 的篩選涵蓋這個外框，但不是每格都有解（例：D 0.4 m 要 H ≥ 1.25 m），不可行的組合由規劃器自己拒絕；牆位誤差（offset）只驗到 ±5 mm（§4.4），±20 mm 是沒驗過的外插），hello 帶 `rally: {aim, range, ball}`；改任何一項＝新軌道，模式重新進入（先回 home，信念與計數重來）。`offset` 是**模擬世界自己的**牆位誤差（真牆比捲尺量的近多少 mm，與 `wallearn` 的 δ 同號）：host 不知道、要自己學（設 8 mm：35 擊後學到 +8.1 ±0.5 mm，process 395）。牆只在 Rally 模式存在於 plant（`rallylive.wall`：進出任何模式、斷電都經過它）。frame 的 `host.ret.rally`：`hits`（進入模式以來**所有**接上的擊，跨回合累計）、`streak`（目前這個回合的連續擊數）、`best`（最長回合）、`rallies`（已結束的回合數）、`last`＋`end`（上一個結束的回合的長度與結束方式）、`miss`（最近一擊的接觸誤差：host 自己讀到的、濾波的球離該擊接觸點的最近距離，mm）、`wall`（host 現在相信的牆面 `{n, d, aim, top}`，含學到的）、`learn`（牆面偏移 ±σ 與觀測數、e_w）。控制頁 Rally 卡（`web/control/ret/rally.js`）：四個滑桿＋Serve＋讀數；場景裡畫牆面（半透明、含邊框）與瞄準環（process 394–395）；只用 control 頁的模組，agent 頁不動。回放：`uv run python -m host.record tennis/rally --hits 36`（process 396）。
- **唯一的 held-out 失敗**（seed 2038，第 232 擊 camera lost）：抽到 0.96 px 像素雜訊（接近上限），最後四擊落點偏差 44 → 52 → 115 → 153 mm，basin 邊的連鎖（§4.5）。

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

主機（`host/rallier.py` Rally＝Return＋WallFlight＋RallyPlanner＋重設＋e_w 學習＋dribble 後備）在模擬機台上 800 Hz 跑（`rally/trial.py`）：plant 有牆（`balance/wall.py`）、真球與真牆的參數另抽、相機有延遲與雜訊、板有隱藏的水平誤差。發球：球從板心上方落下，當一般來球規劃。**失敗分類**（`end`）：unplannable（球落到板下而沒有規劃）、off plate、drive limit（Catch 的 `limits()`：轉速、飽和、跟隨誤差、跳脫，§4.6）、camera lost、wall miss（擊出後 NO_WALL s 內沒撞牆）、dead；cap／time 是截尾。

### 4.1 主結果：held-out、live 時序（`rally/bench.py --planner model`，`bench_heldout_{a,b}.json`）

d1b8ed87，felix，seed 2000–2049（這次之前沒跑過），50 回合 × 上限 300，`--planner model`（catching/offtick.py：規劃在 worker 裡跑，牆鐘往返晚於 plan_delay 就丟掉——live host 的時序），gate 開（每擊過 Catch 的 `limits()`，§4.6）。機台隨機化（每回合一個樣本，`rally/draw.py`）：驅動器與 G474 時脈、USB；相機延遲 U(10, 40) ms、像素雜訊 U(0.2, 1.0) px；板水平 N(0, 0.05°)／軸；真球 e ×U(0.95, 1.05)、μ ×U(0.5, 1.5)；真牆 e ×U(0.95, 1.05)、μ ×U(0.7, 1.3)；發球偏移 N(0, 15 mm)；**新加**：牆距離 U(±5 mm)、方位 U(±1°)（捲尺，bringup.md §5.2）、編碼器零點 N(0, 0.14°)／曲柄、pose 0 高度 N(0, 0.3 mm)、相機座 N(0, 0.2 mm)／軸與 N(0, 0.1°)／軸、J0 ×(1 + N(0, 5 %))（catching/worlderr.py；截在 2σ）。主機用標稱球、擬合的律、setup 的牆。

| | **held-out**（出貨 d1b8ed87） | pilot（同版，seed 100–111） | pilot，修路徑前（e1fd9583） |
|---|---|---|---|
| 回合 / 上限 | 50 / 300 | 12 / 300 | 12 / 300 |
| 打到上限 | **49** | 12 | 8 |
| 失敗 | camera lost @232（seed 2038） | — | wall miss @244、246、252、278 |
| 總擊數 | 14 932 | 3 600 | 3 420 |
| P(300 擊內失敗)，95 % 上界 | **9.1 %**（1/50） | 22 %（0/12） | — |
| λ（每擊）、95 % | 6.7×10⁻⁵，[0, 2.0×10⁻⁴] | 0，[0, 8.3×10⁻⁴] | 1.2×10⁻³ |
| 下一次接觸偏差 rms / p95 / p99.9 / 最大 | 17.6 / 31.7 / 61 / 153 mm | 16.3 / 31.6 / 62 / 82 mm | — |
| 牆上：橫向 rms；高度 rms（平均） | 11.8；47 mm（−19） | | |
| 規劃的 σ_L 中位；後備 dribble | 38 mm；0 | 38 mm；0 | |
| phantom／沒重設 | 1 / 0 | 0 / 0 | 0 / 0 |
| **驅動器違規**（Catch `limits()`，§4.6） | **0 / 14 932 擊** | 0 / 3 600 | |
| 每擊跟隨誤差 p50 / p99 / max | 27.3 / 36.9 / 41.0°（23° 以上最長 29 ms） | 27.2 / 36.6 / 40.8° | |
| 每擊最長飽和 p99 / max；需求轉速 p99 / max | 7.1 / 14.8 ms；1916 / 2048 rpm | 8.0 / 18.6 ms；1908 / 2001 rpm | |
| tick p99（每回合） | 中位 301 µs；46/50 < 0.85 ms，4 回合 1.3–3.0 ms | 199–243 µs | 2.7–3.3 ms |
| 晚到被丟的規劃（每回合） | ≤ 10（一回合 91） | 0–1 | 84–484 |
| 學到的牆面誤差 p50 / max | 1.3 / 6.0 mm | ≤ 3.3 mm | |

- 唯一的失敗（seed 2038：像素雜訊 0.96 px，接近抽樣上限）是 basin 邊的連鎖：最後四擊的落點偏差 44 → 52 → 115 → 153 mm，最後一顆沒估到可規劃（camera lost），中途一次 phantom。同 §4.5 的機制。
- tick p99 的四個 1.3–3.0 ms 回合出在 felix 同時跑 4 個回合（12 個行程、8 核）的時候；同版 pilot 12 回合（3 個回合並行）全在 243 µs 以下。這是牆鐘時間，受機器負載影響。

- 牆是一個沒有邊的鉛直平面（`balance/wall.py`），所以主控說的「牆高」沒有可抽的量；抽的是距離與方位。
- 學到的牆面與真值差 ±3 mm 以內（pilot 12 回合 −1.6…+3.3 mm；相機座與轉角的誤差讓主機在自己的相機座標裡看到的牆略偏，規劃也在那個座標裡，所以一致）；ê_w 與真值差 ≤ 0.011。
- **第一次 held-out（seed 1000–1038，4f2730eb，停在 11 回合）**：9/11 失敗（wall miss @0、83、111、121、200、206、242、252、285）。同 seed 配對拆解：確切機台＋同版程式 6/6 打滿（tick）；機台誤差那組失敗；牆距離敏感度臂（下表 §4.4）指向牆位；再加上 live 時序下 ~250 擊才出現的 pickle 增長（§4.3）。兩者修好後 pilot（seed 100–111，同機台誤差、model）12/12（修路徑前 8/12，失敗都在 244–278 擊，失敗前的落點偏差只有 6–30 mm——不是 basin 邊，是打擊本身晚了）。1000 系列看過就不再當 held-out，最終主結果用 2000 系列。

舊主結果（f9a6329c、`--planner tick`、seed 0–49：40 ms 學習開 50/50、學習關 49/50、plan_delay 15 ms 48/50；表在 39440490 的本檔）仍可重現，驅動器重量見 §4.6；它的「0 失敗」只對 tick 規劃、300 擊以內的路徑長度與確切的牆位成立。

### 4.2 tick 外規劃（主控要求）

- `offtick(Rally)`：Return 的 ReturnOff 掛鉤，加 OFF_KEEP（`reseeded`、`ew_used`、`seeded`、`confirm`、`wd`：tick 執行緒自己的）、OFF_LOCAL（`planner`、`dribble`：worker 會改的 spin 留 tick 端）、COUNTS（`fallback` 計數送回）。
- **proc＝tick 逐位元**：`tests/test_rally_offtick.py`（3 擊；球與關節軌跡 `array_equal`、規劃數、失敗數、e_w 與 κ 學到一樣、late＝stale＝0）。
- **更正**：舊版 §0 把主結果寫成「tick 外規劃」——它其實是 `--planner tick`（規劃在幀的呼叫裡算完，sim 裡只模擬 plan_delay 這段延遲，計算本身不花模擬時間）。live 時序（model）的閉環當時只有 20 × 100 擊一組，而且跑在較舊的 b0e8e70f（水平學習關的版本），不是主結果那版。現在主結果本身就是 model（§4.1）。
- **為什麼晚到的規劃不掉球**：撞擊一過 `reseed` 4 ms，濾波器就以這一擊的規劃結果（接觸點、v′、σ 10 mm／120 mm/s、n_min 幀份量）重設，下一顆球在相機看到前 ~0.7 s 就已規劃好；之後每幀的規劃只是精修，晚到被丟掉就保留上一個。現在重設只在打擊確實接上時做：濾波器的球在打擊窗口內離接觸點 ≤ CONNECT 50 mm（只看 t_c 那一點會誤判：預測到 t_c 時可能已經從規劃的板面彈開）；重設後前兩幀若都離重設的球 > 60 mm 就當 phantom 忘掉（原本用 NIS 99.9 % 門檻，在打中的擊上誤觸發 15–119 次／300 擊，改距離後 0）；丟球後重抓的球轉速未知，不進水平擬合。
- **規劃時間**：一次規劃 p50 7–9 ms、p99 8–14 ms（felix；held-out 每回合 p99 12.6–13.3 ms）；plan_delay 40 ms 下每回合晚到 0–1 次（修路徑前 84–484 次，§4.3）。

### 4.3 tick 執行緒與 RTF

**tick 的 p99**（每 tick 的主機時間，不含等 worker；預算 1.25 ms）：

| 版本、量法 | tick p99 | 說明 |
|---|---|---|
| 舊（main 39440490），oscar 滿載，60 擊（舊 §4.3） | model 1.17 ms、proc 2.2 ms | |
| 舊，felix，cProfile 10 擊 | 615 µs | 同一腳本 A/B |
| ＋Newton 穿牆、fallback 共用物件，felix，cProfile 10 擊 | 333 µs | 穿牆分割：二分 7–12 次傳播 → Newton 2–3 次（與二分差 ≤ 0.23 mm、0.1 ms）；planner＋dribble 的 pickle 227 → 97 µs |
| 修路徑前（e1fd9583），felix，model，300 擊 × 12 | **2.7–3.3 ms** | 路徑每擊多 ~20 段、從不重來：250 擊時 ~4 600 段，plan 呼叫的 pickle 在 tick 上線性變大 |
| **出貨（d1b8ed87），felix，model，300 擊 × 12** | **0.20–0.24 ms** | 每擊只留 2 s 歷史（`_trim`，原地裁、Seg 共用） |
| 出貨，held-out 50 回合 | 每回合中位 301 µs；46/50 < 0.85 ms；4 回合 1.30 / 1.36 / 2.18 / 2.95 ms | |
| Return（`host.perfmodes return`，安靜機器，舊 §4.3） | 388 µs | |

`_reseed` 的 `strike()` 量過是 47 µs，每擊一次，不影響 p99，留在 tick 上。
**`rally.perf --hits 60`**（d1b8ed87、felix、標稱機台；含 §4.6 的逐步負載讀取；lane 上同時另有 5 槽在跑，不是安靜機器）：

| 規劃 | rt（模擬 s／CPU s） | rt（牆鐘） | 規劃 p50 / p99 / max ms | tick p99 / max | late / stale / busy | 下一次接觸 rms |
|---|---|---|---|---|---|---|
| proc | 1.89 | 1.29 | 7.2 / 8.5 / 18.0 | 237 / 743 µs | 0 / 0 / 0 | 8.8 mm |
| **model（live）** | 1.98 | **1.36** | 6.9 / 7.9 / 16.9 | **194** / 460 µs | 0 / 16 / 813 | 8.3 mm（60/60） |
| tick | 1.52 | 1.55 | 6.8 / 7.9 / 12.2 | — | — | 8.8 mm |

舊 §4.3（39440490，oscar load 13–21）是牆鐘 0.33–0.65、tick p99 1.17–2.2 ms；機器不同，只當參考。

RTF：上表 felix 牆鐘 1.3–1.55×，未達 2–3×。plant kernel 本身 ~2.2×（舊 profile）；trial 現在每個 plant step 讀一次驅動器負載（§4.6），這是量測工具的代價（同機 A/B ~2× 慢），不是主機的。安靜機器的 RTF 仍未量。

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

**機台誤差與牆位的臂**（主控要求；8 回合 × 上限 30、同 seed 配對、水平學習開。4f2730eb＝牆學習前、e1fd9583＝牆學習後；其餘同上）：

| 臂 | 4f2730eb：失敗 / 回合、下一次接觸 rms | e1fd9583 |
|---|---|---|
| 標稱 | 0/8、8.3 mm | 0/8、8.0 mm |
| 牆距離 5 mm | — | **0/8、8.5** |
| **牆距離 10 mm** | **5/8**（camera lost 4、wall miss 1）、56.9 | **2/8**（off plate 2）、37.9 |
| 牆距離 25 mm | 7/8、64.5 | 7/8、58.3（發球後幾擊內就失敗，學不及） |
| 牆方位 2° / 5° | 0/8、21.3 / 0/8、48.2 | — |
| 編碼器零點 0.3° / 1°（每曲柄） | 0/8、9.4 / 0/8、12.4 | — |
| pose 0 高度 1 / 3 mm | 0/8、8.7 / 0/8、10.7 | — |
| 相機座位置 1 / 3 mm（每軸） | 0/8、9.2 / 0/8、11.0（一回合 time 截尾） | — |
| **相機座轉角 0.5° / 1°（每軸）** | **1/8、32.8 / 2/8、55.4** | 1/8、32.7 / — |
| J0 ×0.8 / ×1.2 | 0/8、8.9 / 0/8、8.7（驅動器違規 0） | — |
| 像素雜訊 1 / 2 px | — / 8/8、51.5 | 0/8、22.7 / **8/8**、57.9 |

- 牆距離是唯一要主機學的：學習前 10 mm 就 5/8；學習後 5 mm 0/8、學到的面 ±0.5 mm（標稱臂 0.0–0.5 mm）。10 mm 仍有 2/8：發球那一擊用的是 setup 的牆，學要從第一次撞牆才開始。捲尺 ±5 mm 是需求。
- 牆方位學不到（`host/wallearn.py` 只量法向距離）：2° 落點 rms 21、5° 48 mm（basin 邊 ~100），30 擊內 0 失敗但已近邊；量測 ±1° 夠用。
- 相機座轉角是新的校準需求：主機在自己的相機座標裡看球與牆，轉角把重力方向轉歪，等同沒被水平學習吃掉的偏置。0.5° 已有 1/8；需求 ≤ ~0.25°。
- **像素雜訊 2 px 的退步**：舊 §4.4 是 4/194 擊（舊主結果那版），這裡兩版都 8/8。262468a6（只加 gate）2/8、27284354 6/8，試過三種變體（連接判定、重設門檻）都沒回到舊數字，同 seed 跨版本的差在 30 擊、8 回合的雜訊內分不出來源。不論哪版 2 px 都不可用，需求仍是 ≤ 1 px；這一項記為**未定論**。
- 新加的六個量（牆距離／方位、零點、pose 0 高度、相機座位置與轉角、J0）都進了 held-out 的隨機化（§4.1，`rally/draw.py`，截在 2σ）。

### 4.5 綁住回合長度的是什麼

1. 每擊落點誤差的尾巴對 basin（偏離 ≤ 100 mm 全可規劃，§3.1）：held-out p99.9 61 mm（舊主結果 77），一次超過就可能連鎖（held-out 唯一的失敗、舊主結果的兩次都是）。誤差源依序：來球速度估測（像素雜訊）、水平偏置、κ 與旋轉模型（§3.2）。
2. 硬體的界線在規劃裡、不在失敗裡：逐幀被拒的候選綁 reach（衝程牆）與 accel；可行的打擊總是有。
3. 驅動器：held-out 與舊 seed 共 ~30 000 擊 0 次違反 Catch 的 gate（§4.6）；後備從未需要。
4. 只在 live 時序、長回合、牆位誤差下才看得到的兩個（已修）：路徑歷史讓 tick 上的 pickle 線性變大（§4.3）、牆面位置（§4.4）。

**試過沒進：recenter**（615be9c3，已 revert）：rally 規劃的接觸點離板心 ≥ 70 mm 就改打 dribble 回中，想切斷 basin 邊的連鎖。同 seed 的壓力臂全面變差——0.5°／軸 λ 0 → 4.2 %、1° 18 → 78 %、2 px 2.1 → 11.8 %（多是 wall miss）：偏置或雜訊大時 dribble 本身比 rally 那一擊更容易失敗，而且觸發得很頻繁。

### 4.6 驅動器的限制（`rally/drives.py`）

舊的 trial 只看 `log.tripped`：模擬驅動器的 0x9D 在 129° 持續 0.202 s 才跳，46° 的峰值永遠碰不到。現在每擊的窗口（前一擊撞牆→本擊撞牆：本擊的準備、cruise、煞車，加上前一擊的回程）都直接呼叫 Catch 的 `catching/trial.py limits()`（同一個函式，不是複本）：曲柄需求轉速 > RPM_MAX、飽和 ≥ SAT_MS 20 ms、跟隨誤差 > 23° 超過 OVER_MS 100 ms、跳脫，任一就算這擊失敗，失敗類 `drive limit`（`limit` 記哪一項，那一擊不計）。另記每擊的最大跟隨誤差、最長飽和、違規在打擊裡的位置（相對接觸：準備／cruise／之後）。

- **飽和要逐 plant step 讀**（0.1 ms，Catch 的 trial 就是這樣讀）：rally 每 1 ms 取一次真值，驅動器負載是兩次取樣之間的峰值；驅動器在天花板邊緣抖進抖出，1 ms 峰值把它讀成連續飽和——標稱機台 40 擊裡 26 擊「飽和 ≥ 20 ms」（中位 29 ms），逐步讀時最長 1.6–13 ms。所以 rally 現在每個 plant step 一次讀負載（`DriveLog.fine`），只留一個窗口的資料；代價是 trial 慢 ~2×。
- **舊設定重量**（262468a6＝只加 gate，`--planner tick`、seed 0–49 × 300、`--no-gate` 全計）：**50/50 打滿、15 000 擊 0 違規**。每擊：跟隨誤差 p50 27.8°、p99 37.0°、max 42.5°（出現在接觸後 +7 ms，煞車開始）；23° 以上最長 p99 18 ms、max 42 ms（gate 100）；最長飽和 p50 1.6、p99 7.5、max 17.7 ms（gate 20；> 15 ms 只有 1 擊）；需求轉速 p50 1478、p99 1914、max 2010 rpm（gate 2500；301 擊 > 75 %）。
- 最緊的是飽和（17.7／20），其次轉速（0.80）。違規為 0，所以主控列的三個槓桿（規劃器的 u／加速度／準備時間預算、`rl/slew.py` 的可行性濾波、換 D/H）都沒用上：stage-1 篩選裡 D 0.3／H 0.8 本來就是使用率最低的可行格（0.52，§3.1），換軌道只會更緊；slew 濾波會改打擊瞬間的板速，等於改出球速度，在 deadbeat 下是要避免的。
- 機台誤差下（pilot、held-out）的餘量見 §4.1 的表；J0 ±20 % 的敏感度臂也 0 違規。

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
| 牆距離 | 0.30 m，捲尺 ±5 mm | bringup.md §5.2 | **±5 mm**（主機每次撞牆學；10 mm 2/8 失敗） |
| 牆方位 | 270°，±1° | 同上 | ±1°（學不到；5° rms 48 mm） |
| 相機座轉角 | N(0, 0.1°)／軸 | catching/worlderr.py | **≤ ~0.25°**（0.5° 1/8 失敗） |
| 相機座位置、編碼器零點、pose 0 高度、J0 | 0.2 mm、0.14°、0.3 mm、5 % | catching/worlderr.py | 3 mm、1°、3 mm、±20 % 無感 |
| 相機像素雜訊 | U(0.2, 1.0) px | Catch 的假設 | **≤ 1 px**（2 px 8/8 失敗；舊版 4/194，§4.4 未定論） |
| 相機延遲 | U(10, 40) ms | Catch 的假設 | 到 80 ms 無感 |

## 6. 重現

```bash
uv run python -m rally.screen                                   # §3.1 牆位篩選 -> design/out/rally/screen.json（~3 min）
uv run python -m rally.returnmap --D 0.3 --H 0.8 --az 270       # §3.2 回歸映射
sh tools/run.sh -m 1.6 4 -i web/assets/motion_space.json -i returning/law.json -o design/out/rally/bench_heldout_a.json \
   uv run python -m rally.bench -n 25 -j 4 --max-hits 300 --planner model --seed0 2000 --tag _heldout_a
#   §4.1 主結果，seed 2000–2024；另一半 --seed0 2025 --tag _heldout_b。gate 預設開；--no-gate 只記不停、
#   --exact-machine 關掉新加的機台誤差（§4.1 的 1000 系列 A/B）
sh tools/run.sh -m 1.2 3 -o design/out/rally uv run python -m rally.bench -n 50 -j 3 --max-hits 300 --no-gate --tag _old50  # §4.6 舊設定（tick、seed 0–49）
sh tools/run.sh -m 1.2 3 -o design/out/rally sh rally/sweep.sh -n 8 -j 3 --max-hits 30 nom wd5 wd10 wd25 wa2 wa5 zero03 zero1 \
   z1 z3 cam1 cam3 camd05 camd1 j0_08 j0_12 px10 px20       # §4.4 機台誤差與牆位的臂（舊臂見下）
#   （§4.4 舊表的學習關臂跑在 975883fe，學習開的水平臂在 a392fa99 用 bench --fix level=… --spec level=1）
uv run python -m rally.sensitivity design/out/rally -o design/out/rally/sensitivity.json   # §4.4
sh tools/run.sh -m 1.2 3 -o design/out/rally/perf_model.json uv run python -m rally.perf --hits 60 --planner model  # §4.3（proc、tick 同）
uv run python -m host.record tennis/rally --hits 36 && npm run serve   # 回放 /replay.html?run=tennis-rally（同 rally.record；36 擊 ~1 min）
npm run serve                                                   # 即時：/control.html，Pitcher 選 tennis → Enable → Rally → Serve
uv run pytest tests/test_rally_wall.py tests/test_rally_core.py tests/test_rally_offtick.py tests/test_rally_host.py \
   tests/test_rally_wallmr.py tests/test_law_stamp.py tests/test_host_rally_live.py
```

所有模擬堆疊的指令照 CLAUDE.md 包在 `sh tools/lane.sh`、`tools/run.sh` 或 `felix-run.sh`。`design/out/` 不進 git；bench JSON 帶 `rspec`（實際的 RallySpec）、`planner`、`gate`、`machine_err` 與 seed。
