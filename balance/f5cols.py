"""The arrays of the G474's locked slots in the plant kernel (balance/f5slots.py: what each holds) and
of the reads the kernel asks and answers (balance/f5ask.py, balance/fwread.py): their columns."""

SLOT_T, SEND_AT, RW0, RW1, PHASE, PERIOD, ORIGIN, READ_AT, ASKED, LAST = range(10)  # DF columns
READ_SLOT, Q, QD, T_READ, C = range(10, 15)  # DF: the reads' (host/firmware.py, balance/fwread.py)
TARGET = 15  # DF: the motor F5 targets in force (host/fwsend.py target; the USB link's frames: balance/usblink.py)
QUIET = 16  # DF: no read before this (host/firmware.py quiet: a 0x92 or 0x3D in flight)
F5RES = 17  # DF: the rounding's residual carried to the drive's next F5 (counts; KF F5SHAPE: balance/f5slots.py quant)
NDF = 18
SLOT_K, SKIPS, GAPS = range(3)  # DI columns
ASKS, EPOCH, MISSES, SLIPS, FITV = range(3, 8)  # DI: the reads'; FITV the Tick.V of the fit copied (host/fwkernel.py _elig)
ROT, WANT, KASK, K_EN = range(8, 12)  # DI: the read rotation's place, a register a check wants (-1 none), reads as
# data, the request the last 0x3A answered (host/fwreads.py _got_en)
NDI = 12  # (KASK: host/fwreads.py _ask's kernel path; WANT, KASK synced by host/fwkernel.py _elig)
F_EN, F_TRIP, F_SUSPECT = range(3)  # FB (n, 3) bool: as last read 0x3A, 0x3E; 0x3A = 0 read while on (host/firmware.py)
ROT_REGS = (0, 0, 2, 0, 0, 1)  # host/fwreads.py ROTATION as balance/fwread.py registers (POS, EN, TRIP: it checks)
MAXL = 3  # the most drives on a bus (balance/can.py BUSES)
LEG0, LEG1, LEG2, NLEG, ELIG, BANK, W_HEAD, W_LEN = range(8)  # BI columns: the bus's legs (LEG0 …, NLEG of them), …
CNT, OFF, SEEN, T0 = 0, 1, 2, 3  # PL: count, offset, the last frame's G474 s, tags T0..T0+2, then the rows (3 × n)
(G, PATTERN, AIM, LATE_GUARD, REPLY_GUARD, F5_TX, ASK_TX, LAG, QUAD, HOLD, RATIO, SPEED, SLEW, F5T, ON, NLOG, FIELD,
 READ_GAPS, STAGGER, TIM_NEXT, TIM_PERIOD, STALE, ALL, TIM_K, USB_T, RISE, REPLY_C, F5Q, F5SHAPE, F5N) = range(30)  # KF (SPEED: the bank's rad/s,
# FIELD: the frame's RPM; USB_T: plant s of the host's last frame in, host/firmware.py usb_t; RISE: host/fwplay.py's)
NKF = 30  # (F5N: F5 slots per pattern, host/fwsend.py)  # (REPLY_C: host/fwplay.py's, G474 s; F5Q: absAxis counts per motor rad, 0: not rounded; F5SHAPE: the residual carried)
ABS_AXIS = 16384  # F5's absAxis counts per motor turn (docs/hardware/g474-delivery.md §4.3; B9)
WAKE, W_EXACT, REWOKE = 4, 5, 10  # balance/stepper.py L (it checks them)
