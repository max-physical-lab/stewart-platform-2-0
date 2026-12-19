"""The real link's time budgets, one derivation each (moved from host/link/linkio.py with the Python link, #1303).

`REAL_WRITE_TIMEOUT` and `FW_SILENCE_S` are the USB budget: the G474 holds safe after FW_SILENCE_S of host silence (fw_cfg.h). The emulator's
pty bounds (`EMU_WRITE_TIMEOUT`, `EMU_LOCK_WAIT`) follow the emulator's own silence bound (host/base/clock.py EMU_HANG).
"""

from __future__ import annotations

import math

from host.base.clock import EMU_HANG
from host.base.fdwrite import WRITE_TIMEOUT
from host.base.fwcfg import const

# The real port's write budget, derived (X43, 2026-11-29). The G474 holds safe after FW_SILENCE_S of host silence (R38). A write may take at most
# half of what the worst loop gap leaves of that budget: a stall the host can ride out is latency, not a dead link.
FW_SILENCE_S = const(
    "USB_QUIET"
)  # s: past this much host silence the firmware reports host_quiet and holds (fw_cfg.h FW_USB_QUIET; #945, #953)
WORST_LOOP_GAP_S = 0.0748  # the worst loop gap of the Master's window (11:26-11:30): the faulted run, 74.8 ms; re-derive when a worse gap is seen
REAL_WRITE_TIMEOUT = (
    math.floor((FW_SILENCE_S - WORST_LOOP_GAP_S) / 2 * 100) / 100
)  # 0.08 s: half the rest of the budget, down to 10 ms
WRITE_STALL_S = WRITE_TIMEOUT  # a write slower than this is counted (write_stall_n, write_stall_max_ms), not a fault
GATHER_S = 0.0005  # s a read that ends mid-frame waits for the rest of the frame (#634)
FULL_READ = 2000  # B: a read this big came off a full buffer (macOS hands over at most 2040 B at a read; #1115)
REAL_LOCK_WAIT = REAL_WRITE_TIMEOUT  # s a command waits for another thread's write to the real port: the same bound as the holder's write

EMU_WRITE_TIMEOUT = EMU_HANG  # s a write to the emulator's pty may wait; past EMU_HANG of its silence the link is lost
EMU_LOCK_WAIT = EMU_WRITE_TIMEOUT  # s a command waits for another thread's write to the emulator: the holder's bound
