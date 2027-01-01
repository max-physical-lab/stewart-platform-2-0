# Configuration Commands

All config commands respond DLC=3: `[code, status, CRC]`. status: 0=fail, 1=success.

## 0x80 — Calibrate Encoder

DLC=3: `[80, 00, CRC]`
Response status: 0=calibrating, 1=success, 2=fail.
Motor must be unloaded. Calibrate before installing into machine.

## 0x82 — Set Working Mode

DLC=3: `[82, mode, CRC]`

| mode | Name |
|------|------|
| 0x00 | CR_OPEN (Pulse open-loop) |
| 0x01 | CR_CLOSE (Pulse closed-loop) |
| 0x02 | CR_vFOC (Pulse FOC, **default**) |
| 0x03 | SR_OPEN (Bus open-loop) |
| 0x04 | SR_CLOSE (Bus closed-loop) |
| 0x05 | SR_vFOC (Bus FOC) |

> 🧪 **實測：** 低速時 SR_CLOSE 比 SR_vFOC 穩（雲台 5 RPM，速度漣波 22.8 % 對 2.6–5.4 %）→ [model §3](../servo42d-model.md)。

## 0x83 — Set Working Current

**Save to flash** (DLC=4): `[83, current_hi, current_lo, CRC]`
- current: uint16 mA. 42D/28D/35D max=3000, 57D max=5200.
- Response status: 0=fail, 1=saved.

**No save** (DLC=5): `[83, current_hi, current_lo, 00, CRC]`
- Response status: 0=fail, 1=saved, 2=success without save.

Warning: Do not set maximum current directly — fluctuations may damage driver.

> 🧪 **實測：** 運轉中寫入被拒（0x9D 觸發中可以寫）→ 不能拿來在動作中動態限扭矩 → [model §2](../servo42d-model.md)。

## 0x9B — Set Holding Current %

DLC=3: `[9B, ratio, CRC]`

| ratio | Percentage |
|-------|-----------|
| 0x00 | 10% |
| 0x01 | 20% |
| ... | ... |
| 0x08 | 90% |

Default: 50%. Only valid in OPEN/CLOSE modes (not vFOC).

## 0x84 — Set Subdivisions

DLC=3: `[84, micstep, CRC]`
- micstep: 1-256. Prefer powers of 2 (2, 4, 16, 32, 64).

## 0x85 — Set EN Pin Level

DLC=3: `[85, level, CRC]`
- 0x00=active low (default), 0x01=active high, 0x02=Hold (always enabled)

## 0x86 — Set Direction

DLC=3: `[86, dir, CRC]`
- 0x00=CW (default), 0x01=CCW
- Pulse interface only; bus interface direction is set by motion commands.

## 0x87 — Set Auto Screen-Off

DLC=3: `[87, enable, CRC]`
- 0x00=disabled (default), 0x01=enabled (15s timeout, any button wakes)

## 0x89 — Set Subdivision Interpolation

DLC=3: `[89, enable, CRC]`
- 0x00=disabled, 0x01=enabled (default)
- Internal 256-subdivision interpolation, reduces vibration at low speed.

## 0x8A — Set CAN Bit Rate

DLC=3: `[8A, bitRate, CRC]`

| bitRate | Speed |
|---------|-------|
| 0x00 | 125K |
| 0x01 | 250K |
| 0x02 | 500K (**default**) |
| 0x03 | 1M |

> 🧪 **1.0 實測：** 42D 在 1M 下閒置約 5 s 以上會全聾約 4.2 s（[lessons A9](../lessons-from-1.0.md)）。2.0 的 G474 三條匯流排在 500k 已經夠用 → [controller-g474 §3](../controller-g474.md)。

## 0x8B — Set Slave CAN ID

DLC=4: `[8B, addr_hi, addr_lo, CRC]`
- addr: uint16, 0x01-0x7FF. 0x00=broadcast.

## 0x8C — Configure Slave Response

DLC=4: `[8C, XX, YY, CRC]`

| XX | YY | Behavior |
|----|-----|---------|
| 0 | 0 or 1 | No response at all |
| 1 | 0 | Immediate start/fail response only |
| 1 | 1 | Immediate start/fail + completion status (**default**) |

When no-response mode: query status via 0xF1 command.

Note: In no-response mode (XX=0), motor still executes commands but sends nothing back.
In XX=1/YY=0 mode, motor responds immediately with start(01)/fail(00) but does NOT send completion(02)/endstop(03).
In default mode (XX=1/YY=1), motor sends both immediate response AND completion response.

> 🧪 **實測：** XX=0 只靜音 F4/F5/F6/FD/FE；F3、F7、0x92、設定與讀取照樣回覆。預設 `01 01` 的完成回覆是不請自來的幀，會讓 ping-pong 每次動作積壓 +1 ms → 一律用 `8C 00 00` → [model §1–2](../servo42d-model.md)。

## 0x8F — Set Key Lock

DLC=3: `[8F, enable, CRC]`
- 0x00=unlock, 0x01=lock

## 0x95 — Set Position Reach Threshold

DLC=5: `[95, enable, threshold_hi, threshold_lo, CRC]`
- enable: 0=disable, 1=enable (default)
- threshold: uint16, default=200, max=65535 (=360°)
- "Position completed" response only sent when actual position error < threshold.

Note: If motor has no magnet or magnet is far, 0xF1 may return incorrect values. Use 0x95 to disable encoder judgment, then use open-loop mode to check status.

> 🧪 **實測：** 門檻也決定 0xF1 的完成判定，不只完成回覆：轉子鎖住、落後 90° 時，F5 軌跡跑完了仍不報完成。F6 不受此限 → [model §4](../servo42d-model.md)。

## 0x0F — Set No-Verification Mode

DLC=3: `[0F, 01, CRC]`
- Disables CRC checking. Test only, not saved. Motor re-enters verification on power-on.

---

## Cross-references
