# 物理對齊 RL（第 3 階段）：Balance

模擬訓練、能搬到實機的策略。全虛擬機（host + 韌體 + 時鐘化 CAN + plant + 相機）仍是保真度的參考；RL 用一個可批次的模型，對它擬合、對它驗證。

## 一條線（sysid → refit → RL）

```bash
uv run python -m rl.fit                       # ~30 s：在全虛擬機上擬合驅動響應 → design/out/rl/law.json（蓋輸入雜湊）
uv run python -m rl.fidelity                  # RL 模型 vs 全機，同一串設定點 → design/out/rl/fidelity.json
sh tools/lane.sh 16 uv run python -m rl.train --steps 3e7 --envs 1024 --threads 24   # PPO → design/out/rl/run/{actor.json,summary.json}
sh tools/lane.sh 16 uv run python -m rl.evaluate --actor design/out/rl/run/actor.json -n 200 -j 16   # 全機成對 MC
SP2_LOCAL=1 sh tools/rtf.sh uv run python -m rl.bench   # µs/step、env-steps/s、各階段
```

`law.json` 蓋 `rig.json`、`servo.json`、`motion_space.json`、`stewart.xml`、servo 覆寫（`ident/validate.py` refit_world 給 `Plant(servo=…)` 的）與球的雜湊；任何一個變了，env、evaluate 就拒絕（`rl/law.py`），要重跑 `rl.fit`。實機上的順序：`ident.validate --real` → refit → `rl.fit --servo <refit>` → train → 全機評估 → 硬體。

## 設計（`rl/`）

| 層 | 內容 |
|---|---|
| 動作（`tilt.py`） | 板法向的傾斜速率 a ∈ [−1, 1]²（× slew 100°/s），100 Hz；主機每 tick（800 Hz）用 Balancer 自己的限制（煞車、θ̈ ≤ lift·g/s、cap）積分，姿態 = home + [c − R·c, roll, pitch, 0]（繞球的樞軸）。這就是 phase 1 Balance 串流的那一族、cap 用 `Plant.tilt_cap`：**不用逐步碰撞檢查**。cap 目前是 72 條射線認證、之間取樣；整片錐的認證（`space/cone.py`）已請碰撞 session 做 |
| 觀測（actor） | 主機自己的濾波器估計（`kf.py` = `BallKF` 批次化，≤ 1e-9）pos、vel、bias、σ、ok，加傾斜、傾斜速率、上一個動作：實機主機都有。critic 另看真值、板的追蹤誤差、DR 參數（非對稱 actor-critic） |
| 獎勵、回合 | exp(−\|e\|²/2·10²) − 0.05\|Δa\|² − 0.02(\|n\|/sin cap)²；球離板 −20 終止；5 s 截斷。起始照 `balance/montecarlo.py`（offset、flick、push、drop） |
| 物理（`model.py`） | 頂板在六個姿態關節上（armature = home 的姿態空間慣量，`host/dynamics.py`），每個 DOF 一個位置致動器 kp = M·ω²、kv = 2ζω·M，設定點晚 T（`replay.py`/`kernels.py` 依 DOF）；球就是 `balance/ball.py` 的（接觸、摩擦），空氣用 MuJoCo 的 ellipsoid fluid（blunt = Cd）。只有球–板接觸：認證的指令路徑沒有代理接觸 |
| 驅動擬合（`fit.py`） | 全虛擬機（`host/live.py` 的接線）串流隨機傾斜速率動作；每 DOF 擬合 ẍ = ω²(u(t−T) − x) − 2ζωẋ（最小平方） |
| 相機 | 120 fps、隨機相位；讀數 = 球心經主機的信念（setpoint 早 `LAG`）讀到板上 + 雜訊（px × mm/px）；延遲後才到主機 |
| DR（`dr.py`） | `docs/bringup.md` §7 的校準後 1σ（截在 2σ；擬合的一組當一組抽）＋ montecarlo 的範圍：延遲 10–40 ms、雜訊 0.2–1 px、水平誤差 ±1.5°、時戳 ±1 ms、ω ±5 %、ζ ±4 %、延遲 ±0.15 ms（各 DOF 再 ±0.1）、慣量 ±10 %、球質量 ±5 %、k ±10 %、μ ×0.5–1.5、滾阻 ×0.5–2、Cd ×0.7–1.3 |
| Env（`env.py`） | `gymnasium.vector.VectorEnv`：每步一次 `mujoco.rollout`（全部 env、各自的物理變體），主機 tick／相機／控制在 numba `prange`；沒有逐 env 的 Python。自動重置 SAME_STEP |
| 學習（`sb3.py`、`train.py`） | Stable-Baselines3 PPO；actor 只讀前 14 維。部署：`policy.py` 的 numpy actor 當 host/modes.py 的 Balance policy（`RLBalancer`） |

## 數字（2026-10-21）

**驅動擬合**（3 台機器樣本 × 6 s）：roll/pitch ω 328／323 rad/s、ζ 0.41、延遲 1.96／1.93 ms，殘差 0.008° / 訊號 6.4°；x/y ω 264／270、ζ 0.33；z ω 502、延遲 2.9 ms。

**保真度**（LQR 在全機上平衡的軌跡，同一串設定點開迴路重播）：板傾斜誤差 0.033–0.035° rms（訊號 2.1–3.1°）；球位置誤差 offset 0.02–0.37 mm／2 s、flick（踢之後起算）1.1 mm／1 s。Euler + 每 tick 2 步與 implicitfast + 3 步在同一份軌跡上一樣（0.03–0.4 mm），所以用前者（2.2 倍快）。

**Env 中的基準**（DR 開、256 回合）：hold-level 全部掉落（平均 1.2 s）；LQR 律 0 掉落、回報 431、最終誤差中位 1.47 mm。

**PPO**（3000 萬步、1024 env、雲端 c8g.8xlarge 半台、27 min；舊 3 步物理）：400 萬步就超過 LQR；最佳 actor 1024 回合 0 掉落、回報 440、最終誤差中位 0.75 mm。

**全虛擬機成對評估**（montecarlo 200 抽中的 100 個高爾夫情境，Balancer vs actor 同抽同種子）：

| | 成功 | 掉落 | 沉降中位／p90 s | 最終 rms 中位 mm |
|---|---|---|---|---|
| LQR（Balancer） | 100 | 0 | 0.769／1.195 | 1.63 |
| RL | 99 | 0 | 0.784／1.227 | 1.14 |

成對：沉降差中位 −0.005 s；push 快 0.07 s，flick 慢 0.25 s（1 次沒在時限內沉降）。sim-to-sim：env 的最終誤差 0.75 mm → 全機 1.14 mm。

**吞吐**（oscar，1024 env）：env 1 執行緒 16.4k、8 執行緒 71k env-steps/s（物理 11.8 µs、主機 0.93 µs/env-step）；PPO 端到端 32k（tanh、critic 256²，env 佔 62 %）／40k（ReLU、critic 128²，79 %）。瓶頸：物理（每 env-step 16 個 `mj_step`，~3.5 µs 一個，球–板一個接觸），其次 SB3 的同步學習（收集與更新不重疊）。雲端 R2 只有 18k/s：舊物理、主機 tick 序列化。

## 待辦

- 整片 Balance 錐的認證（`space/cone.py`，碰撞 session）→ cap 換成認證值。
- 乒乓球：另一份 law（`rl.fit --ball pingpong`）與訓練。
- 若全機差距變大：RMA 式的歷史編碼器；驅動飽和（快速動作）超出擬合區時加轉矩上限。
