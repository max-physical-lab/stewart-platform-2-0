# RL 第一輪（Balance，2026-10-21～23）：結論與保留物

完整的過程記錄（設計細節、每個消融、文獻掃描）封存在 tag `archive/rl-round1/main-docs`（`docs/rl.md`、`docs/rl-survey.md`），資料在 felix 冷藏碟 `/Volumes/TOSHIBA EXT/sp2-archive/rl-round1-2026-10-23/`。本檔只留會改變之後決定的東西。

## 結論

**Balance 上 RL 贏不了 LQR，而且瓶頸根本不在控制器。** 同一個安全範圍內，每種學習方法都只追平或輸給 LQR；把範圍拿掉，LQR 自己就大幅進步。限制成績的是機構可用的傾斜範圍，以及疊在上面的安全餘量。文獻一致：球盤這類近線性、模型清楚的問題，找不到 RL 勝過調好的 LQR 的可信先例（Agyei et al., arXiv 2507.08196：近線性系統 DRL 輸給 LQI；只在飽和、windup、非最小相位才贏）。

分數＝對事件因果 oracle 的成對遺憾（mm，越低越好，只計可行關），評估集與訓練集不相交。

| 範圍 | LQR（盾內） | 主機 Balance（錐 11.3°，無盒） | 學習方法最佳 |
|---|---|---|---|
| 盒 A（逐軸方盒） | 30.8 | 26.2 | PPO 34–35 封頂；殘差 PPO 28.4（= LQR）；gain-K −2.25（少撞盒） |
| 盒 P（繞球樞點） | 23.4 | **14.8** | 殘差 PPO 22.6（30 M 步）；gain-K 25.0；encoder belief +0.96（更差） |

- **差距 100 % 來自傾斜上限**：lqr_cone 在 3.74 M 個 tick 裡平移恆為 0（繞樞點轉）；94.6 % 的關卡傾斜超出盾。留在盾內的 47 關兩者相同（0.00 [−0.05, 0.06]）。
- **傾斜上限的價值 ≈ 2.1 mm／度**（lqr_cone 加上限，同 623 關）：6.31° 25.2、7.16° 23.1、8° 21.2、9° 18.9、10.1° 16.8、11.3° 14.8。
- **學習方法排除過的方向**：
  - σ 排程／學習 σ／gSDE：gSDE 會崩；σ 不是槓桿。
  - PPO 步數：約 30 M 步後漂移變差。
  - 世界模型＋BPTT（SuperMimic 式）：模型被利用，梯度爆炸。
  - 相機 encoder belief：無益。
  - 以下兩項證明網路與觀測本身夠用，差在最佳化：行為複製 LQR 能追平 LQR；餵真值狀態也沒縮小差距。
  - 殘差 PPO 從零殘差出發，全程貼著 LQR。

## 機構與安全餘量（所有模式共用）

- **可證明安全的傾斜（golf 樞點、純傾斜、FAST 牆）**：每姿態各自證明（own）10.11°；整個錐（cover）11.27°。綁住的是相鄰腿的 `rod_yoke/clamp_a`（L0×L1 在 push 85.8°、L2×L3 在 211°）：11.32° 時實際間隙約 1.7 mm，但餘量預算要 E 1.5 + CLEAR 1.5。
- **餘量的代價**（own）：E/CLEAR 1.5/1.5 → 10.11°；1.0/1.5 → 10.93°；1.5/1.0 → 13.75°；1.0/1.0 → ≥ 14°。**使用者 10-23 決定維持 1.5/1.5**；要放寬只能靠新證據（實機歸零殘差、或重新設計 clamp_a）。
- **方盒浪費並聯機構的空間**：工作空間是耦合、非凸的；逐軸方盒（盒 A 的 roll/pitch 盾 9.6°/8.4°，但平移在 4–5° 傾斜就出盒）、樞點方盒（盒 P 盾約 7.2°）都比真正的傾斜圓盤小。區域要用任務的形狀（圓盤）去證，不要用乘積盒。
- **繞樞點傾斜時平移通道打不開**：大傾斜跳動下，板在樞點座標的平移自己就到約 1.2 mm（驅動耦合），±0.5 mm 的平移盾讓 SHRINK 不收斂。要開平移，得改 SHRINK 的判準（板對設定點的偏差算進誤差球），而且平移範圍至少要約 1.2 mm。
- **工作高度不是槓桿**（2026-10-24 篩過，home 上下移 Δz −30～+40 mm，`certify_cone`，E/CLEAR 1.5/1.5）：最佳 Δz −10 mm 時，own 10.32°、cover 11.53°，只比今天多 0.2–0.3°（外推約 0.5 mm 遺憾）。往下降先被 L0×L1、往上升先被 L2×L3 的 `rod_yoke/clamp_a` 綁住，兩者在 −15～−5 mm 交叉，形成約 10.3° 的平台。讓 z 隨方向自由變化，最差方向也只到 11.57°。`catching.md` §2.3 的 33–40° 主要靠 x、y 平移（約 −24 mm），而且是繞 pose 原點轉，不是繞球樞點。剩下的槓桿：x、y 平移排程（未量）、clamp_a 重新設計、或有新證據時調 E/CLEAR。腳本：`/private/tmp/claude-501/height-screen/`。
- **已修的安全缺口**（`claude/balance-next`）：主機 Balance 的傾斜上限原是 72 方位取樣的走法（golf 11.30°），比 cover 證明的 11.27° 高。現在 `home.balance.cap` 就是 `certify_cone` 的 `cap_certified`（`docs/mechanism.md`、`docs/balance-limits.md`）。

## 可重用的部分

- **驅動模型**（`rl/cascade.py`、`rl/drivekern.py`、`rl/fit.py`）：
  - 每個曲柄是 SERVO42D 級聯，經曲柄空間慣量耦合，η = 0.9025。
  - **速度上限 2500 RPM**（機器送的 RPM_MAX，不是 F5 欄位範圍的 3000）。
  - 慣量倍率釘 1（規範對稱：kv、天花板、慣量同乘 s 只經 g/s 影響軌跡）。
  - 其餘四個修正用 differential evolution 擬合（成本對延遲離散、多極小）。
  - 保留集相對 RMS 0.157（跨 seed 0.11–0.28）。
  - 試過沒用的結構項：每曲柄增益、每曲柄延遲、背隙、精確 IK、M(x)／g(x)、時脈。
- **oracle**（`rl/oracle.py`、`rl/bank.py`）：
  - 每關一個 LP，最大化離緣邊際；mc 是事件因果版（事件前不反應）。
  - 每段加 EPS·Σw·|z| 打破平手，否則 mc 隨求解器挑的頂點而變。
  - **已知未修**：HiGHS 在少數 LP 上卡死。D00 圓盤的 10k 庫裡有 1724、7019、7433 這三關。60 s 上限後的內點備援也不會停，各種單純形變體則到 40 萬次迭代或數值失敗。
  - 另有兩關單獨重算也失敗：它們舊的標註來自與時間相關的備援，所以舊標註本身不可信。第 7430 關則默默標成 NaN，沒有任何警告。
  - 圓盤區域的傾斜約束是多邊形近似的圓，很可能是退化的來源。重用前先重寫這個約束，再讓 `_lp` 確定性地終止：迭代上限，或不做 crossover 的內點，且結果與時間無關。NaN 必須明確報出、排除，不能當成不可行。
- **基準衛生**（`rl/regret.py`、`rl/frontier.py`）：
  - 成對遺憾只取可行關（mc ≥ 0），infeasible 自成一類。
  - 成對 bootstrap、IQM、P(較好)。
  - 評估集巢狀且與訓練池不相交；要分出 ±1 mm 需 (1.96·sd)² 關（sd ≈ 16 mm → 約 1000 關）。
- **區域的座標**（`rl/region.py`、`rl/coords.py`）：樞點座標 pose = home + u + (I − R)·c；SHRINK 是區域旁的資料（`<stem>.shrink.json`，綁雜湊）。
- **Catch／Return 要注意**：RL env 的 MuJoCo 步長 6.25e-4 s，球接觸（CONTACT_W 2000 rad/s）每次只有約 2.5 個子步，撞擊回彈可能與 1e-4 的 plant 不同。用 RL env 做撞擊類任務前要先對照。

## 設計規則（仍有效）

- 預設 RL 堆疊只依賴物理、驅動模型、感測與主機 I/O、安全盾。LQR 只當尺（`rl/baselines.py`）。全權限的 LQR 殘差（`rl/residual.py`）是唯一例外的具名臂。
- 安全是盾，不是動作的改形：證明過的區域，訓練時用裁切懲罰，部署時每 tick 再做 project()。
- 每個保留的包裝都要有消融證明。
- 課程（`rl/teacher.py`）：anchor 25 %、frontier 45 %（mc ∈ m* ± 10 mm）、replay 25 %（PLR）、infeasible 5 %；ADR 每軸寬度。
- oracle 的方法 A/B：內點不比單純形快（14 vs 15 s／關），所以 `METHOD` 維持 HiGHS 單純形。

## 不要再做

- 在 Balance 上讓 RL 跟 LQR 比精度（安靜區無空間；有空間的是飽和、撞擊、大擾動）。
- 用乘積盒近似並聯機構的工作空間。
- 在還沒校準的模型上追 2–5 mm（J0 是假設、伺服只驗到 5 Hz、E 未含實機歸零殘差）。
- 探索期就跑完整的蓋章鏈（擬合 → SHRINK → 重標 10k 關，3–4 h）：先用便宜檢查篩方向。

## G1：Catch 環境（`claude/catch-rl-g1`，2026-10-24）

`rl/catchenv.py`（Gymnasium 向量環境）：全 6-D 姿態、800 Hz 主機 tick、真實驅動模型（`catchdrive.py`，含 plant 的極限計：飽和 ≥ 20 ms、追隨誤差 > 23° 持續 100 ms、速度上限）、plant 的撞擊映射（`balance/impact.py strike`，`catchphys.py`）、相機畫面歷史（`catchhost.py`）、拋球 draw 與 vh 課程（`catchthrow.py`）、DR 含 e、μ、e_x、level、latency、雜訊。動作預設 `rate`（持有的設定點以 a·RATE 移動）。**任務**：球靜止於板上（間距 < 2 mm、速 < 50 mm/s、持續 0.1 s，同 `catching/trial.py`）即**結束**（之後歸 LQR 的 Balance），踩任一驅動極限也結束；獎勵 = 終點 +1（最小獎勵；平滑／箝制項 `SMOOTH = CLIP = 2e-5` 為選用 `penalty`，預設 0）。

- **盾**（`shield.py`，每 tick）：extents 盒、yaw、**每條腿每個關節的掃描範圍**（`space/limits.py`，含 R1 桿端關節止檔，這是 plant 驅動停轉的來源；越界沿朝 WAIT 的二分收回）、傾斜上限 = `home.tilt`（motion_space v2）：相鄰節點與扇區取**最小**（不內插）、8° 是界、錐（11.27°）只在 home 正中（z=30, x=y=0）。`flag=True`（保真閘用）只回報不投影。
- **G1 保真**（`rl/catchfid.py`；planner 當 policy 跑完整 plant 對 env，新 main 的 planner，800 Hz，448 組配對，vh 500/1000 ψ180 兩種球；`capture=False`）：
  | | n | 一致率（plant 自換種子） | plant 接住 | env 接住 | env−plant（95 % CI） |
  |---|---|---|---|---|---|
  | 全部 | 448 | 82.1 %（84.4 %） | 25.2 % | 26.1 % | +0.9 [−2.9, +4.7] |
  | plant 未踩極限 | 427 | 82.7 %（85.0 %） | 26.5 % | 26.0 % | −0.5 [−4.4, +3.5] |
  | plant 踩極限 | 21 | 71.4 %（71.4 %） | 0 % | 28.6 % | +28.6 [+9.5, +47.6] |

  各列（golf／pingpong × vh 500／1000）差 +2.7／+3.6／−3.6／+0.9，CI 皆含 0。接住率差在 plant 自身雜訊內；一致率 82 % 低於 90 % 目標，但 **plant 自比（換種子）也只有 84 %**：同一 policy 在 plant 上的結果本身就對種子敏感（球接觸的混沌），90 % 在此任務上不可達。早先的 +10 點差距（104/448 組 plant 踩極限，env 從不）已消除：根因是 plant 的 R1 桿端關節止檔停轉驅動，env 的盾沒有這項（逐 tick 並排追蹤 plant 個案而得）；補上後踩極限組降到 21/448。**餘項**：這 21 組中 env 仍接住 6 組（planner 路徑差異；env 的極限計需 ≥ 20 ms 駐留），n 太小，不再追。planner 的 e_x = 0 假設是 planner 的問題，不在 env。
- **吞吐**（`rl/catchbench.py`，`SP2_LOCAL=1 sh tools/rtf.sh`，機器非安靜：負載 6–7.7／4 P 核，與 `rl.bench` 同條件）：1 執行緒 123.7 µs／env-step（256 環境）、110.3 µs（1024），4 執行緒 55.4／48.0 µs（18.1k／20.8k 步/s）；Balance `rl.bench` 89.8／79.5 µs、4 執行緒 41.7／30.9 µs。Catch ≈ 1.4× Balance（物理段 80–86 vs 58–61 µs）。
- **盾安全測試**（`tests/test_shield.py`，7 項）：隨機與對抗動作、節點之間、z > 30 的姿態，投影後皆在盒、每個腿關節範圍、`home.tilt` 之內（對照獨立的 `_ref_cap`）；idempotent；flag 模式回報不改動。`tests/test_catch_env.py`（10 項）：契約、決定性、撞擊對 Routh、驅動計、capture 結束、rate 動作。
- **PPO 煙霧**（`rl/catchsmoke.py`，stage 1：零動作接住 24–31 %，均勻隨機 0 %）：5 分鐘 SB3 PPO（頭歸零、log_std −3.5、lr 1e-4），三個種子（deterministic／sampled）28.8/25.4、9.8/12.9、0/0（同種子的零動作 27.2／30.5／24.2 %；未訓練的 sampled 策略 3.5／7.0／5.9 %）。**勝過隨機（0 %）；勝過自己的初始 2/3 種子；未穩定勝過零動作**（seed 0 持平、seed 1 低於、seed 2 崩潰：ep 長 22 步＝踩極限）。堆疊會學（合成目標玩具任務收斂）；要勝過零動作需要長訓練或 planner 行為複製／殘差初始化（G2）。消融（結果都在 `catchsmoke.py` 的 docstring）：`alive` 獎勵與 `leak` 洩回 WAIT 皆使成功率歸 0，已移除（保留為選用參數，預設 0）；逐步成本 2e-3 + 終點 +1 會讓「結束 episode」有利（終止偏誤，回報 −0.5、成功 0 %），降為 2e-5 仍使 seed 0 歸 0 %（ep 長 31 步：踩極限），故預設 0（只剩終點獎勵）；stage 0 是刀口式平衡（任何 0.1° 傾斜 4 s 內球滾出），不適合當 smoke。

## G2：Catch 學習臂對 planner（`claude/catch-rl-g2`，2026-10-24）

三臂：**R** 殘差（planner 之上、零初始化、盾套在和上）、**B** 行為複製 planner 再 PPO、**S** 從零 PPO；皆非對稱 critic。評估：G2 列（vh500ψ180、vh1000ψ180、vh500ψ90，兩種球）、level × 0.0577（frontier 的「bring-up 校準後」）、trial.py REST 判準，配對同 draw。

- **G1 審查修正**：盾的傾斜上限改為保守且連續的 `cap_under`（節點取 3×3×3 鄰域最小再做 Lipschitz 鬆弛，L = 驅動最慢傾斜率／最快平移率 0.359°/mm；2M 點 0 違反、輸入步 0.0086 時傾斜跳動 0.003°，原 1.99°）；上限與關節交替 ≤ 8 輪（400k 抽樣 0 越界，原 62 個、最大 5.35°）；yaw 鎖 0；capture = trial.py REST。capture 版保真：env 24.8 % vs plant 24.6 %，+0.2 [−3.6, +4.0]，一致率 83 %（plant 自比 84 %）。
- **planner 自己記帳**：planner 若讀回盾裁過的設定點，裁切會被當成 level 誤差，掉 6 點（18.8 vs 25.0 %）；env 與主機（影子 Host）都讓 planner 保有自己的帳，零殘差重現 gate 結果（25.0 vs 25.0）。
- **DR**：訓練 DR 下 planner 從 48 % 掉到 24 %。逐軸關閉（vh500 stage，128 局，SE 4.3）：只有 level 顯著（38.3 → 65.6 %），latency 10–40 ms、μ、e、Cd、相機、驅動都不綁。level 改為校準後的不確定度 1.5 × 0.0577 = 0.087°（σ 0.05°；來源 frontier 的投擲列、`docs/bringup.md` §2／§7）。
- **殘差的動作族**：`rate`（積分器）下 PPO 必崩（A／B／D 三組最佳化設定都從 ~52 % 掉到 17–30 %，極限占比升到 26–46 %）：策略均值的雜訊偏差被積分到踩極限。`ema`（τ 50 ms 低通，無積分）同最佳化穩定在 45–55 %、KL ~0.005，但平。差別只在動作族，故 R 用 `ema`。
- **動態可行性是盾的一部分**（`catching/slew.py`，每 800 Hz tick，env 與主機同一個核心；R 的和、S、B、planner 都經過它）：曲柄空間二階限幅（經 IK Jacobian 同步六軸），W = 0.75 × F5 速度上限，A = 0.9 × 75 % 速度時驅動可達的曲柄加速度。可行集非凸：限幅後再投影會沿拉回線跳最多 73 mm／tick（速度上限 43 倍），改為「投影後的滑牆步按 W 縮放，不被接受就二分退回最後的可行點」，之後 σ 0.3 時超速 tick 12/19200 → 0。頭寸網格（planner，256 局）：A 0.5 讓 planner 從 60 掉到 54 %，A ≥ 0.7 無損，W 從不綁 planner。探索的極限占比（stage-3，128–256 局）：無濾波 σ 0.03 15.6 %、σ ≥ 0.1 100 %；有濾波 σ 0.1 3–6 %、σ 0.3 18 %、σ 1.0 31 %，剩下的是追隨誤差（滑牆／退回在一個 tick 內改速度，要消除得做煞車距離前瞻）。沒有濾波時 R-C 第 2 種子訓練 1.5M 步從 48 掉到 38 %（極限占比 12 → 22 %）。
- **B 是負結果**：BC 上限（planner 在 imitate 模式）62 %，擬合 R² 0.85，閉環學生 0 %；DAgger 3 輪仍 0 %（R² 降到 0.64）；輸入加特權狀態 R² 0.835 → 0.839、閉環仍 0 %。缺的不是資訊，是 planner 的內部計畫時序（它按計畫時刻出動作）：無記憶的 MLP 學生複製不了。**解法是有記憶或相位感知的學生**（RNN／Transformer，或把 planner 的計畫相位當觀測），本輪不做。
- **偏離**：純臂（S、B）的成功改為「靜止於板上任意 r < 120 mm」（`capture_r`），不是 5 mm REST：置中是 hand-off 後 Balance 的工作（BC 學生 stage 0 留住 93 % 但置中只有 7 %）。R 保留 5 mm REST（它的 planner 在 env 內就負責 hand-off）。
- **E**：planner 自己在 env 中 15 % 的 tick 超過 E（1.5 mm；p50 0.33、p99 12 mm），所以 E 是穩態追蹤的量，不是接球動作的量；不為它加限幅，只在評估記錄 |plate − setpoint|。
- **探索雜訊**（R-C 設定、有濾波、1.5M 步、seed 0，訓練成功率每 300k）：白雜訊 54 → 58 →（900k 峰）→ 53 %；粉紅（β 1，Eberhard 2023）54 → 50 → 47 %，持續下滑。粉紅不贏，不採用（`--noise-beta` 留作選項）。
- **配對 env 評估**（G2 列各 112、決定性均值、對零殘差＝planner＋濾波；planner 本身 68.8／17.9／32.1 %）：最佳 R（白、1.0M 檢查點）vh500ψ180 **−7.1 [−13.6, −0.7]**（+3 −11）、vh1000ψ180 **−8.9 [−15.3, −2.6]**（+2 −12）、vh500ψ90 −2.7 [−10.3, +5.0]。濾波對 planner 的代價（同列，對無濾波）：−1.8／+0.0／+2.7，CI 皆含 0，且 planner 自己踩極限的 8 次歸 0。主機路徑每 tick（兩次盾投影＋濾波＋每 8 tick 一次 MLP，序列）p50 60 µs、p99 164 µs，1.25 ms 預算內。
- **S**（純 rate、seated 判準）：8–9M 步兩個種子 20–25 %，仍低於零動作的 27 %。

**結論（G2 停在這裡，2026-10-24 master 決定）**：沒有一臂勝過 planner；停止條件（vh1000ψ180 的 CI 排除 0）未達成，最佳 R 反而顯著較差。綁住的是**機構**，不是 env 保真（capture 版 +0.2 [−3.6, +4.0]）：
1. **驅動權限**（N = 16 的轉矩與轉速）：探索振幅被驅動極限封頂（無濾波 σ 0.03 就 15.6 % 踩極限；有濾波後剩下的是追隨誤差／飽和），能用的探索只有 σ ≈ 0.03–0.1，殘差能改的軌跡很窄。
2. **傾斜包絡**（`home.tilt`，被 clamp_a 與 R1 桿端關節止檔綁住）：planner 在 vh1000ψ180 的失敗 65／112 是球離板（why 1），與 frontier 的「綁住拋接的是表本身」一致；RL 在同一個盾裡，拿不到更多傾斜。
3. **時序**：B 的失敗是 planner 的計畫相位（無記憶學生學不到），不是資訊；R 的 ema 動作族把決策延遲 τ 50 ms，對 vh1000（~0.2 s 的窗）不是小數。
探索本身沒有被證明是主綁定（粉紅不贏白；決定性策略不如帶雜訊的訓練成功率，表示策略在包絡內只找到雜訊等級的小改善）。區分「探索 vs 包絡」的決定性實驗（每個 planner 失敗的 draw 做 K 次相關雜訊殘差 shooting，看是否有任何序列接得到；對照同 K 次零殘差只換相機雜訊）未跑，留到 phase 3。**RL 在 phase 3 於鑑別過的實機上重啟**（sim 尚未對硬體校準）。

**可重用、已測**：盾（保守連續的 `cap_under`、上限／關節交替、yaw 鎖，`tests/test_shield.py`）、動態可行性濾波（`catching/slew.py` `guarded`，W 0.75／A 0.9，env 與主機同核心，`test_feasibility_filter_keeps_the_drives_speed_and_the_shield`）、capture 與 trial.py 對齊、`CATCH_DR`（校準後 level）、評估工具（`rl/catchenveval.py` 篩選、`rl/catcheval.py` plant 配對、`rl/catchfid.py` 保真）。plant 最終評估的樣本數：~30 % 不一致配對下，配對 SE ≈ √(0.3/n)，解析 +5 點要 n ≈ 460／列、±3 點要 ~1300；112／列只用於篩選。

**基準位移（claude/catch-fix，2026-10-25）**：`rl/catchplan.py`（G1 的 planner 臂）、`rl/catchres.py`（殘差臂）與 `catching/trial.run`／`build` 都吃 `CatchSpec()` 的預設，現在是 `pull_max 40`（共規劃，`catching/coslide.py`，042f8248）、`pull_shield`（盾的 cap 讀進拉入）與 `depth`（熱身深度共規劃，`catching/coheave.py`，25c70e91）皆預設開；G1／G2 的 planner 數字（上文，2026-10-24）是 `pull_max 0` 的舊基準，與現在的 planner 比較要用 `CatchSpec(pull_max=0.0)` 重跑，不能直接相減。
