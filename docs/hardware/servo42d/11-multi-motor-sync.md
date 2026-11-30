# Multi-Motor Synchronous Motion

Three methods for controlling multiple motors simultaneously.

## Method 1: Broadcast (CAN ID 0x00)

Send any motion command to CAN ID 0x00 → all motors on bus execute the same command. **No response from slaves.**

Example: `00 FD 01 2C 64 00 0C 80 B8` → all motors run FD command.

> 🧪 **實測：** 讀取指令送到 ID 0 或群組 ID 也不會回覆，所以不會六顆同時回覆而撞幀。`0x4A`、`0x8D` 的寫入回覆要 5.4 ms（推測在寫 flash），不要高頻切換。

## Method 2: Group CAN ID

### 0x8D — Set Group CAN ID

DLC=4: `[8D, id_hi, id_lo, CRC]`
- id: 0x01-0x7FF

Send motion command to group ID → all motors in that group execute. **No response.**

Example setup for 6 motors:

| Motor | Slave CAN ID | Group CAN ID |
|-------|-------------|-------------|
| 1-3 | 1, 2, 3 | 0x50 |
| 4-6 | 4, 5, 6 | 0x51 |

Send to 0x50 → motors 1-3 execute. Send to 0x51 → motors 4-6 execute.

## Method 3: Synchronization Flag

Motors buffer commands and wait for sync trigger before executing. Allows different commands to different motors, all starting simultaneously.

### 0x4A — Enable/Disable Sync Flag

DLC=3: `[4A, enable, CRC]`
- 0x00=disable (default), 0x01=enable

Can be sent individually or via broadcast (ID=0x00).

### 0x4B — Sync Trigger (Broadcast)

Must be sent to CAN ID 0x00:
DLC=2: `[4B, CRC]`
No response.

**Important**: Consider sending sync command multiple times at ~1ms intervals for reliability, as some motors may miss it due to bus interference.

> 🧪 **實測：**
> - 觸發後 1.76 ms 起動；觸發前連送兩個指令，後送的覆寫先送的。
> - ⚠️ 同步模式下，**F6 停止也會被扣住**，只有 F7 能立即停。
> - F5 串流本身就能即時改目標，2.0 不用同步旗標 → [model §2](../servo42d-model.md)、[bus §3](../../../bench/results/2026-10-17-servo42d-bus/README.md)。

### Sync Procedure Example (2 motors)

1. Broadcast set mode: `00 [82 05 87]` (SR_vFOC)
2. Broadcast enable sync: `00 [4A 01 4B]`
3. Motor 1 speed command: `01 [F6 02 80 02 7B]` (→ buffered, responds status=5)
4. Motor 2 position command: `02 [FD 80 64 02 04 E2 00 CB]` (→ buffered, responds status=5)
5. Broadcast sync trigger: `00 [4B 4B]`
6. Both motors start simultaneously.
