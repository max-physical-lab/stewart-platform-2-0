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
- **待修的安全缺口**：主機 Balance 的傾斜上限 11.318°（`home.balance`，72 方位取樣的走法）比 cover 證明的 11.27° 高約 0.05°。主機應改讀 `balance/cone.py` `certify_cone` 的 `cap_certified`。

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

`rl/catchenv.py`（Gymnasium 向量環境）：全 6-D 姿態、800 Hz 主機 tick、真實驅動模型（`catchdrive.py`，Vcap 2500 RPM）、plant 的撞擊映射（`balance/impact.py strike`，`catchphys.py`）、每 tick 的盾（`shield.py`，錐上限 `CONE_CAP` 11.27°，`Envelope` 一行換成 `home.tilt`）、相機畫面歷史（`catchhost.py`）、拋球 draw 與 vh 課程（`catchthrow.py`）、DR 含 e、μ、e_x、level、latency、雜訊。動作預設 `rate`（持有的設定點以 a·RATE 移動，LEAK 3/s 洩回 WAIT）。獎勵 = 終點球在板上（同 `catching/trial.py`）− 小平滑項；`alive` 為選用的逐步存活獎勵（預設 0）。

- **G1 保真**（`rl/catchfid.py`；planner 當 policy vs 完整 plant，448 組配對，vh 500/1000 ψ180 兩種球）：一致率 82.8 %（plant 自己換種子 85.5 %）；接住率 plant 44.4 % vs env 54.5 %，差 +10.0 [+6.5, +13.8]。plant 沒踩驅動極限的 344 組：一致 88.7 %（自比 88.1 %），接住 57.8 vs 59.9（+2.0 [−1.5, +5.5]），即在 plant 自身雜訊內。差距全在 plant 踩極限（飽和／追隨）的 104 組：env 從不因極限終止（0/448 vs plant 23 %）。降低 kp ×2.5、ceiling ×0.5 都不產生極限命中：縮減驅動在 planner 指令下不飽和。**未解**；首要假設是 plant 的 F5 匯流排量化／階梯式目標（env 以 FOH 平滑設定點每 tick 餵每顆驅動）。在補上之前，env 的極限計是樂觀的（vh 500 高估 +17 點）。
- **吞吐**（`rl/catchbench.py`，`SP2_LOCAL=1 sh tools/rtf.sh`，機器非安靜：負載 6.8／4 P 核，與 `rl.bench` 同條件）：1 執行緒 123.7 µs／env-step（256 環境）、110.3 µs（1024），4 執行緒 55.4／48.0 µs（18.1k／20.8k 步/s）；Balance `rl.bench` 89.8／79.5 µs、4 執行緒 41.7／30.9 µs。Catch ≈ 1.4× Balance（物理段 80–86 vs 58–61 µs）。
- **盾安全測試**（`tests/test_shield.py`）：隨機與對抗動作皆出在證明區內；`tests/test_catch_env.py`：契約、決定性、撞擊對 Routh、驅動計。
- **PPO 煙霧**（`rl/catchsmoke.py`，stage 0）：零動作 100 %、均勻隨機 0 %、PPO 初始（零頭）87 %、訓練數分鐘後 ≈ 0 %。堆疊本身在合成目標上會學；stage 0 是刀口式平衡（持續 0.1° 傾斜 4 s 內球滾出），Adam 步雜訊就毀掉零均值策略。不是管線 bug；需長訓練或以 planner 行為複製初始化（G2 設計項）。
