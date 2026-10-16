# Bus Control General Commands

> 🗺️ [[servo-can-hub|CAN 文檔總覽]] · 🔀 42ES 對應 [[servo42es/06-bus-control|Bus Control General Commands]]

Only valid in SR_OPEN/SR_CLOSE/SR_vFOC modes.

## 0xF1 — Read Motor Operating Status

Send DLC=2: `[F1, CRC]`
Response DLC=3: `[F1, status, CRC]`

| status | Meaning |
|--------|---------|
| 0 | Query failed |
| 1 | Stopped |
| 2 | Speeding up |
| 3 | Slowing down |
| 4 | Full speed |
| 5 | Homing |
| 6 | Calibrating |

> 🔀 **vs 42ES：** 42D 狀態表多出 `6 = Calibrating` 且 status 5 為 `Homing`；[[servo42es/06-bus-control|42ES]] 手冊 V1.0.1 僅列到 status 5（名稱 "Reset to zero"），無 6（校準）。

Notes:
- In CR modes, can only query calibration (status=6).
- If motor has no magnet or magnet is far, may return incorrect values. Use 0x95 to disable encoder judgment first, then use open-loop mode to check.

> 🧪 **實測：** F1 反映的是參考產生器的狀態，不是轉子：F6 以 5000 RPM 追趕時仍報 1（停止）；F5 要報「停止」還得 |誤差| < 0x95 門檻 → 不能當安全判據 → [model §4](../servo42d-model.md)。

## 0xF3 — Set Motor Enable

Send DLC=3: `[F3, enable, CRC]`

- enable=0x00: disabled (loose shaft, free rotation)
- enable=0x01: enabled (shaft lock, holding torque)

Response DLC=3: `[F3, status, CRC]`

In bus control mode, enable is controlled by this command, not the EN pin.
Note: 0x85 Set EN pin level 僅作用於 pulse mode，見 [[servo42d/04-config-commands|04-config-commands]]。

> 🧪 **實測：** 運轉中送 F3 0 會被拒。靜止時 F3 0→1 會清掉落後，但也會平移座標（[model §5](../servo42d-model.md)）。0x9D 觸發期間 F3 無效。失能 = 軸放鬆：負載下別拿它來停車。

## 0xF7 — Emergency Stop

Send DLC=2: `[F7, CRC]`
Response DLC=3: `[F7, status, CRC]`

- 0=failed, 1=success

**Warning: Not recommended when motor speed exceeds 1000 RPM!**

Can also use 0xF6/0xFD/0xFE stop commands (with acc≠0) for controlled deceleration.

> 🧪 **實測：** F7 約 0.1 s 煞停並保持致能；同步模式（0x4A）下也立即生效（F6 停止則會被扣住）→ 是最可靠的最終停止手段 → [model §2](../servo42d-model.md)。
