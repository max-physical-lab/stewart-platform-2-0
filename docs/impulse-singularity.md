# 衝擊推擾與近奇異姿態

模擬機器（MuJoCo plant、SERVO42D 擬合模型、G474 韌體、主機）在 Stream-hold 下被衝擊的響應，以及 R-U-S 平台的 Type-2（力傳遞）奇異。本頁只留現行程式採用的判準與決定；數值細節在程式與測試裡。

## 0. 結論

1. **驅動器模態**：plate 的 6 個模態＝每支曲柄上的伺服彈簧（k = N²η·J0·KP·KV = 518 N·m/rad，`host/rules/dynamics.py` 的 `stiffness`）對曲柄座標慣量；阻尼比 ζ = ω/2KP。home 約 41–55 Hz（模型），低於 40 Hz 只出現在近奇異姿態。
2. **先壞的是驅動器的 stall 保護（0x9D）或離開動作空間**，不是翻倒或折腿。stall trip 的機制見 §2；離開空間由 `space/` 的認證擋下。
3. **近奇異是 Type-2**：連桿只能沿自己的線出力，六條連桿線線性相依時無法傳遞缺的那個方向的力。在這些姿態，平台在連桿線退化的方向上變軟，衝擊的位移放大，驅動器的曲柄需求不變；近奇異區內平台可能雙穩（同一設定點停在不同下垂）。
4. **動作空間加條件邊際（已採用、預設啟用）**：`space/condition.py` 要求誤差球上 σ_min(Ã) ≥ `COND` 0.25，姿態本身的 σ 至少 `COND + FALL`（FALL 0.08，隨誤差 e 縮放）。`COND` 0.25 約等於線性重力下垂 ≤ 0.5 mm。代價是認證體積變小；`SEARCH` 13（`space/space.py`）是它的版本號。
5. **串流在重力吃掉驅動器餘裕時停下，不崩潰**：`host/rules/streambudget.py` 的 `room` 為驅動器加速上限的一半減去重力轉矩，≤ 0 時丟 `GravityLimit`（`host/rules/streamparts.py`）；`host/rules/setpoint.py` 把目標退回最後一個預算撐得住的姿態煞停，frame 的 `limit` 告訴頁面原因。之後目標要 `StreamBudget.holds` 通過才接受。Move（`host/rules/plan.py`）沿直線被牆擋時正常拒絕。
6. **衝擊上限**（`host/world/primitive.py` `HIT`）：扭擊 0.5 N·m·s（原 0.8；roll 的 stall trip 在約 0.8 N·m·s，0.8 已貼在門檻上）。

## 1. 奇異的判準

- σ_min(Ã)：`space/condition.py` `sigma()`；Ã 為連桿線的 Plücker 座標（各連桿單位向量 uᵢ 與 (pᵢ − c) × uᵢ，依連桿長縮放）。σ 小時 Jq 的 Type-2 方向變弱。
- 重力下垂：線性模型 g·（柔度）；重力下垂 ≤ 0.5 mm（`host/rules/dynamics.py` `sag`）≈ σ ≥ 0.25。實機誤差球假設 E = 1.5 mm，所以近奇異姿態的自重下垂會超出 E，這是 `COND` 的理由。
- 認證只看 IK、關節表、網格間隙與誤差球的幾何，沒有力或剛性條件，所以條件邊際是必要的補充。

## 2. Stall 保護（0x9D）

- 飽和時位置誤差累積。馬達端誤差超過 `stall_err`（`hw/servo.py`：`STALL_MARGIN` 3 × 上限轉速 2500 RPM 穩態落後）持續 `STALL_TIME` 後驅動器 trip，該腿失去轉矩、以現位保持，G474 進 fault（`firmware/g474/core/fw_power.c`）。
- trip 取決於飽和的持續時間，撞上硬止擋反而縮短飽和。所以失效對衝量大小不單調。
- 最脆弱的標準姿態是離牆近的，失效多為離開空間，不是驅動器。

## 3. 約束柔度

- 閉鏈靠 6 個頂座 weld 鎖在頂板上；MuJoCo 預設 solimp 讓 weld 成了與驅動器串聯的柔性彈簧，靜載位移被放大。現行 `twin/mjcf.py` 的 `WELD_SOLREF` = `0.001 1`、`WELD_SOLIMP` = `0.99 0.999 0.001`。
- 殘餘的真實柔度來源（皮帶彈性、背隙）未建模。

## 4. 方法與程式

| 模組 | 內容 |
|---|---|
| `space/condition.py` | σ 與條件邊際（認證用） |
| `space/kinematic.py` | 誤差球上的運動學判定 |
| `host/rules/streambudget.py`、`host/rules/streamparts.py` | 串流的重力餘裕、`GravityLimit` |
| `host/rules/setpoint.py` | 串流濾波器停在最後一個可行姿態 |
| `host/world/response.py` | 失效判定（fault、離開名目動作空間、6 s 內未回到 0.1 mm／0.05° 帶） |
| `host/world/primitive.py` | 手勢衝擊上限 `HIT`、串流上限 `STREAM` |

衝擊響應在 Stream-hold 下與時脈抽樣（seed）無關：目標不變，驅動器時脈與 F5 送達不進迴路，響應只由驅動器內迴路決定。
