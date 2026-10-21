# 物理對齊 RL（第 3 階段）：Balance

模擬訓練、能搬到實機的策略。全虛擬機（host + 韌體 + 時鐘化 CAN + plant + 相機）仍是保真度的參考；RL 用一個可批次的模型，對它擬合、對它驗證。

## 一條線（sysid → refit → RL）

```bash
uv run python -m rl.fit [--servo refit.json]  # ~30 s：在全虛擬機上擬合驅動響應 → design/out/rl/law.json（蓋輸入雜湊）
uv run python -m rl.fidelity                  # RL 模型 vs 全機（板、球、相機讀數），同一串設定點 → design/out/rl/fidelity.json
sh tools/lane.sh 16 uv run --group rl python -m rl.train --steps 3e7 --envs 1024 --threads 24 --overlap   # PPO → design/out/rl/run/
sh tools/lane.sh 16 uv run python -m rl.evaluate --actor design/out/rl/run/actor.json -n 200 -j 16        # 全機成對 MC
SP2_LOCAL=1 sh tools/lane.sh 6 uv run python -m rl.robust --actor design/out/rl/run/actor.json --vm      # DR 邊界
SP2_LOCAL=1 sh tools/rtf.sh uv run python -m rl.bench   # µs/step、env-steps/s、各階段
```

`rl` 依賴組（torch、SB3）是選用的：只有訓練要 `--group rl`；測試與 lane 箱不裝。

**蓋章**（`rl/law.py`）：`law.json` 的 `inputs` = `rig.json`、`servo.json`、`motion_space.json`、`stewart.xml` + 機器覆寫 `machine`（sysid refit 的 `{"servo": Plant(servo=…), "j0": …}`，`ident/sim.py` World 的形狀，存在 law 裡）+ 球 + `rl/fit.py` 整個 import 閉包的程式指紋（`source/closure.py` code_fingerprint：plant 的常數、主機的速率與 lag、fit_lag、激勵）。env、evaluate 依 law 自己的 `machine` 重算，不符就拒絕；actor 帶它的 law 的章（`actor.json` 的 `law`），`RLBalancer(law=…)`、evaluate 拒絕別的 law 訓練出來的 actor。refit 的驅動一路傳下去：fit 的 plant、filter 的 lag（`balance/loop.py` fit_lag、`balance/scenarios.py` lag）、evaluate 的全機（`scenarios.run(servo, j0)`）。實機上的順序：`ident.validate --real` → refit → `rl.fit --servo <refit>` → train → 全機評估 → 硬體；`tests/test_rl_chain.py` 跑整條（refit → fit → 接受；舊 actor、改過的輸入 → 拒絕）。

## 設計（`rl/`）

| 層 | 內容 |
|---|---|
| 動作（`tilt.py`） | 板法向的傾斜速率 a ∈ [−1, 1]²（× ControlSpec.slew），100 Hz（`POLICY_HZ`，主機 800 Hz 的 1/8）；主機每 tick 用 Balancer 自己的限制（ControlSpec 的 slew、lift、s_min：煞車、θ̈ ≤ lift·g/s、cap）積分，姿態 = home + [c − R·c, roll, pitch, 0]（繞球的樞軸）。與 `Balancer._call_py` 的運算逐 tick 相同（換單位的捨入 < 1e-6，`tests/test_rl_parts.py`）。cap = min(ControlSpec.tilt_max, `Plant.tilt_cap`)，訓練與評估同一個。這就是 phase 1 Balance 串流的那一族：**不用逐步碰撞檢查**。cap 目前是 72 條射線認證、之間取樣；整片錐的認證（`space/cone.py` certify_cone）由碰撞 session 做，落地後接上 |
| 觀測 | actor（14）：主機自己的濾波器估計（`kf.py` = `BallKF` 批次化，≤ 1e-9）pos、vel、bias、σ、ok，加傾斜、傾斜速率、上一個動作：實機主機都有。critic 另加（12）：球的真實位置與速度、板傾角對設定點的誤差、水平誤差、相機延遲、雜訊、ω 倍率、慣量倍率（非對稱 actor-critic） |
| 獎勵、回合 | exp(−\|e\|²/2·10²) − 0.05\|Δa\|² − 0.02(\|n\|/sin cap)²；球離板 −20 終止；5 s 截斷。起始照 `balance/montecarlo.py`（offset、flick、push、drop） |
| 物理（`model.py`） | 頂板在六個姿態關節上（armature = home 的姿態空間慣量，`host/dynamics.py`），每個 DOF 一個位置致動器 kp = M·ω²、kv = 2ζω·M，設定點晚 T（`kernels.py` 依 DOF），曲柄摩擦經 IK Jacobian 成每 DOF 的 frictionloss；球就是 `balance/ball.py` 的（接觸、摩擦），空氣用 MuJoCo 的 ellipsoid fluid（blunt = Cd）。Euler、每 tick 2 步。只有球–板接觸：認證的指令路徑沒有代理接觸 |
| 驅動擬合（`fit.py`） | 全虛擬機（`host/live.py` 的接線）串流隨機傾斜速率動作，θ̈ 上限的 s 在 [S_MIN, 60 mm] 抽（策略自己的範圍）；每 DOF 擬合 ẍ = ω²(u(t−T) − x) − 2ζωẋ（最小平方） |
| 相機 | 120 fps、隨機相位；讀數 = 球心經主機的信念（setpoint 早 `LAG`）讀到板上 + 雜訊（px × mm/px）+ 校準偏差；延遲後才到主機，可能掉幀 |
| Env（`env.py`） | `gymnasium.vector.VectorEnv`：每步一次 `mujoco.rollout`（全部 env、各自的物理變體），主機 tick／相機／控制在 numba `prange`（nogil）；沒有逐 env 的 Python。自動重置 SAME_STEP |
| 學習（`sb3.py`、`overlap.py`、`train.py`） | Stable-Baselines3 PPO；`--overlap`：下一段 rollout 在執行緒裡以「這次更新開始時」凍結的策略收集，同時訓練這一段（落後一次更新，logprob 是行為策略的）。部署：`policy.py` 的 numpy actor 當 host/modes.py 的 Balance policy（`RLBalancer`） |

## DR 稽核：佔位值清單（`docs/simulation.md`）與其他 ASSUMED

| 項目（來源） | RL 怎麼處理 | 範圍 |
|---|---|---|
| 質量（OCCT × 密度，列印件佔位） | 隨機：姿態空間慣量 | ×(1 ± 0.10) |
| 不在 CAD 裡的東西（螺栓、線材） | 併入慣量的 ±10 % | — |
| 致動器擬合（kp、kv、td） | 隨機：每 DOF 的 ω、ζ、延遲（一組抽） | ω ±5 %、ζ ±4 %（1σ，截 2σ）；延遲 ±0.15 ms 共同 + ±0.1 ms 各 DOF |
| 驅動器的積分 Ki | **不隨機**：Ki 只消掉重力下垂（0.033 mm、0.009°），τ ≈ 1 s，平衡頻寬（~1.3 Hz）內不起作用；水平誤差 ±1.5° 涵蓋它的量級 | — |
| 馬達轉矩上限（電壓） | **不隨機、不建模**：閉迴路 Balance 在全機上（4 個情境 × 3 s，LQR 與 RL 各一）驅動負載峰值 0.46、24 000 個取樣沒有一個碰上限（p99 0.21–0.33）；只有 `rl.fit` 的隨機激勵（比任何策略都兇）短暫到 1.0 | — |
| 1500 RPM 以上的極限環 | 不相關：閉迴路馬達峰值 449–460 RPM（激勵 776） | — |
| 反射慣量 J0 | 經 ω、慣量 | 同上 |
| 阻尼／關節摩擦（未建模） | 隨機：每曲柄庫倫摩擦 → 每 DOF frictionloss | 0–0.15 N·m／曲柄（§7 的反驅先驗） |
| 失能驅動的反驅、定位力矩 | 不相關：Balance 只在通電時 | — |
| 頂座鎖合軟度（weld） | 在擬合的閉迴路響應裡 | — |
| 碰撞 μ（代理） | 不相關：沒有代理接觸 | — |
| 球（`balance/ball.py`：除尺寸、質量外都是佔位） | 隨機 | 質量 ±5 %、k ±10 %、μ ×0.5–1.5、滾阻 ×0.5–2、扭轉 ×0.5–2、Cd ×0.7–1.3、e ×0.875–1.125 |
| 相機延遲、雜訊（ASSUMED） | 隨機 | 10–40 ms、0.2–1 px |
| 相機時戳 | 隨機 | ±1 ms |
| 相機外參（位置、角度） | 隨機：讀數的固定偏差 | 位置 ±0.5 mm／軸 + 角度 ±0.2°（D·tan δ，任意方向） |
| 掉幀（USB 遺失 1e-4、偵測漏失） | 隨機：每回合機率 | 0–2 % |
| 平板水平／曲柄零點 | 隨機：水平誤差 | ±1.5°／軸 |
| USB／CAN 時序抖動 | 併入延遲的 ±；每幀抖動只在全機評估裡 | — |

**邊界上的表現**（R2 的 actor，`rl.robust`）：env 裡每個參數單獨放在邊界（其餘標稱）、256 回合：17 個邊界全部 0 掉落；最終誤差中位 0.45–0.62 mm（LQR 律 0.23–0.43；水平 1.5° 時 RL 0.52、LQR 1.41；雜訊 1 px：RL 0.86、LQR 0.73）。全機（12 個高爾夫抽樣 × 13 個邊界：kp ×0.9／1.1、kv ×0.92、td ×1.37、J0 ×1.1、球 k ×1.1、滾阻 ×2、相機 +0.5 mm／0.2°、時戳 +1 ms、延遲 40 ms、雜訊 1 px）：RL 每個邊界 0 掉落、11–12/12 沉降（同一個慢沉降的抽樣）、最終 rms 1.23–1.57 mm；LQR 12/12、1.26–1.83 mm。

## 數字（2026-10-21）

**驅動擬合**（3 台機器樣本 × 6 s）：roll/pitch ω 326／327 rad/s、ζ 0.41、延遲 1.94／1.96 ms，殘差 0.008° / 訊號 6.9°；x/y ω 266／267、ζ 0.33；z ω 515、延遲 2.8 ms。

**保真度**（LQR 在全機上平衡的軌跡，同一串設定點開迴路重播）：板傾斜誤差 0.028–0.030° rms（訊號 2.1–3.1°）；球位置誤差 offset 0.22–0.32 mm／2 s、flick（踢之後起算）1.1 mm／1 s。拿掉擬合的延遲（ω、ζ 保留）板傾斜一樣好（0.028°）：這個頻帶內延遲貢獻很小。**相機讀數**：env 的讀數模型對全機的幀（兩層壓克力、主機反投影）殘差 0.092 mm rms = 0.3 px 雜訊本身（0.093 mm），偏差 ≤ 0.006 mm。Euler + 每 tick 2 步與 implicitfast + 3 步一樣（0.03–0.4 mm），所以用前者（2.2 倍快）。

**Env 中的基準**（DR 開、256 回合）：hold-level 全部掉落（平均 1.2 s）；LQR 律 0 掉落、回報 425、最終誤差中位 1.40 mm。

**PPO**（R2：3000 萬步、1024 env、雲端 c8g.8xlarge 半台、27 min；舊 3 步物理、舊 DR，actor 沒有章）：400 萬步就超過 LQR；最佳 actor 1024 回合 0 掉落、回報 440、最終誤差中位 0.75 mm。**run2**（本機 oscar，`--overlap`，800 萬步、4.4 min，現行 law `f1c55a17` 與 DR，actor 有章）：回報 439、最終誤差 1.23 mm。

**全虛擬機成對評估**（R2 的 actor；montecarlo 200 抽中的 100 個高爾夫情境，Balancer vs actor 同抽同種子；一個 seed）：

| | 沉降（Wilson 95 %） | 掉落 | 沉降中位／p90 s | 最終 rms 中位 mm |
|---|---|---|---|---|
| LQR（Balancer） | 100／100（96.3–100 %） | 0 | 0.769／1.195 | 1.63 |
| RL | 99／100（94.6–99.8 %） | 0 | 0.784／1.227 | 1.14 |

run2（同 100 抽）：沉降 99／100、掉落 0、最終 rms 中位 1.46 mm（LQR 1.63）、RL 較低 54／100：訓練短（800 萬步 vs 3000 萬步），差距縮小；長訓練要雲端。R2 成對：沉降 McNemar（1 個不一致）p = 1，分不出；最終 rms RL 較低 75／100（符號檢定 p = 6e-7），成對差中位 −0.32 mm（bootstrap 95 % −0.44…−0.25）。沉降差中位 −0.005 s；push 快 0.07 s，flick 慢 0.25 s。

**sim-to-sim（同一個統計量）**：最後 0.5 s 的誤差 rms 中位，env 用 montecarlo 的抽樣範圍（延遲、雜訊、水平；其餘標稱）512 回合 → 全機 100 個：RL 0.88 → 1.14 mm（+0.25）、LQR 1.50 → 1.63 mm（+0.13）。

**吞吐**（oscar，1024 env）：env 1 執行緒 16.4k、8 執行緒 71k env-steps/s（hold-level 動作；像策略的動作 ~54k：球在滾、接觸求解變貴）。PPO 端到端（同一時段交錯）：同步 25.5k、`--overlap` 33.3k（+30 %）、overlap + ReLU critic 128² 38.7k；400 萬步的回報 437／425／412（一個 seed）。剩下的界：oscar 的 10 核同時給 env（8 執行緒）與 learner（4 執行緒）；再來是物理（每 env-step 16 個 `mj_step`，球–板一個接觸 ~3.5 µs）。PufferLib 3.0 釘 gymnasium 0.29、numpy 1.26，與專案衝突，不用。

## 待辦

- 整片 Balance 錐的認證（`space/cone.py`，碰撞 session）→ cap 換成認證值。
- 乒乓球：另一份 law（`rl.fit --ball pingpong`）與訓練。
- 若全機差距變大：RMA 式的歷史編碼器；驅動飽和（快速動作）超出擬合區時加轉矩上限。
