"""The G474's locked slots inside the plant kernel (balance/stepper.py):
host/fwslots.py `_dispatch` and `_slot` (an F5, a gap that does not read),
host/fwplay.py `Playout.at`, and, with every drive locked, the F5 timer's
tick (host/fwsend.py `_lock`: nothing to do while each fit is fresh), so a
locked machine does not leave the kernel for each drive's tick (~6 a ms).
The same operations in the same order as the Python (the same bits:
tests/test_fwsend_pin.py); the Python keeps everything else (a gap's read,
acquisition, faults) and any bus it marks not ELIG.

The arrays are the firmware's own (host/fwkernel.py binds them):
DF (n, 10) float: per drive its slot tick and send time, the window its gap
read's reply is due in, its tick's phase and period, its origin, its last
gap read's tick, its request out (NaN none), its fit's last sample (-inf:
not locked);
DI (n, 3) int: its place in the pattern, its skipped frames, its gaps since a read;
BI (nb, 6) int: per bus its two drives, ELIG (both locked and on, nothing
held: the Python's _acquire and _unhold do nothing), its row in the bus
bank, the head and length of WR, its last frames' (start, end) spans;
PL: the playout (frame count, offset, three tags, three rows of crank angles);
KF: the constants, F5T (the last F5's time), ON, NLOG (frames logged), the
timer's next tick and its count, ALL (every drive locked: the timer, whose
read slots then read nothing, the kernel's);
LG (rows, 5): the frame log, if one is kept (host/fwkernel.py log: drive, t, bytes, target, speed field);
SDF, SDI, SBS: scratch the shapes of DF, DI and the bank's bs (`ready`'s dry run).

`ready` runs a step's dispatch on copies first: a step with a gap read due
(the Python's: its request frame, its bookkeeping) or a fit gone stale at
the timer's tick is left to the Python whole. Anything handled rewakes the
firmware (L[REWOKE]: its _events ran, host/firmware.py idled).
"""

from __future__ import annotations

import math

import numba
import numpy as np

from source.jitcache import fresh

from .canbank import BITS, F5, FREE, HEAD, LEN, NEXT

fresh(__file__)

SLOT_T, SEND_AT, RW0, RW1, PHASE, PERIOD, ORIGIN, READ_AT, ASKED, LAST = range(10)  # DF columns
READ_SLOT, Q, QD, T_READ, C = range(10, 15)  # DF: the reads' (host/firmware.py, balance/fwread.py)
TARGET = 15  # DF: the motor F5 targets in force (host/fwsend.py target; the USB link's frames: balance/usblink.py)
NDF = 16
SLOT_K, SKIPS, GAPS = range(3)  # DI columns
ASKS, EPOCH, MISSES, SLIPS, FITV = range(3, 8)  # DI: the reads'; FITV the Tick.V of the fit copied (host/fwkernel.py _elig)
NDI = 8
LEG0, LEG1, ELIG, BANK, W_HEAD, W_LEN = range(6)  # BI columns
CNT, OFF, SEEN, T0 = 0, 1, 2, 3  # PL: count, offset, the last frame's G474 s, tags T0..T0+2, then the rows (3 × n)
(G, PATTERN, AIM, LATE_GUARD, REPLY_GUARD, F5_TX, ASK_TX, LAG, QUAD, HOLD, RATIO, SPEED, SLEW, F5T, ON, NLOG, FIELD,
 READ_GAPS, STAGGER, TIM_NEXT, TIM_PERIOD, STALE, ALL, TIM_K, USB_T, RISE) = range(26)  # KF (SPEED: the bank's rad/s,
# FIELD: the frame's RPM; USB_T: plant s of the host's last frame in, host/firmware.py usb_t; RISE: host/fwplay.py's)
NKF = 26
WAKE, W_EXACT, REWOKE = 4, 5, 10  # balance/stepper.py L (it checks them)


@numba.njit(inline="always")
def _curve(PL, n, i, h):
    """Playout._curve's (q, q̇) for drive i at host time h."""
    m = int(PL[CNT])
    r = T0 + 3
    t2, q2 = PL[T0 + m - 1], PL[r + (m - 1) * n + i]
    if m == 1:
        return q2, 0.0
    if m == 2:
        t1, q1 = PL[T0], PL[r + i]
        qd = (q2 - q1) / (t2 - t1)
        return q2 + qd * (h - t2), qd
    t0, q0, t1, q1 = PL[T0], PL[r + i], PL[T0 + 1], PL[r + n + i]
    d01, d12 = (q1 - q0) / (t1 - t0), (q2 - q1) / (t2 - t1)
    c = (d12 - d01) / (t2 - t0)
    return q2 + d12 * (h - t2) + c * (h - t2) * (h - t1), d12 + c * (2 * h - t1 - t2)


@numba.njit(inline="always")
def _at(PL, KF, n, i, local):
    """Playout.at's q for drive i at G474 time local."""
    h, t2 = local - PL[OFF], PL[T0 + int(PL[CNT]) - 1]
    over = h - t2
    if over <= KF[QUAD]:
        return _curve(PL, n, i, h)[0]
    q, qd = _curve(PL, n, i, t2 + KF[QUAD])
    if over > KF[HOLD]:
        return q + qd * (KF[HOLD] - KF[QUAD])
    return q + qd * (over - KF[QUAD])


@numba.njit(inline="always")
def _advance(DF, DI, KF, i):
    """_slot's last lines: drive i's next slot tick, its place, its send time."""
    P, pat = DF[i, PERIOD], int(KF[PATTERN])
    DF[i, SLOT_T] = DF[i, PHASE] + math.ceil((DF[i, SLOT_T] + P / 2 - DF[i, PHASE]) / P - 1e-9) * P
    k = (DI[i, SLOT_K] + 1) % pat
    DI[i, SLOT_K] = k
    DF[i, SEND_AT] = (DF[i, SLOT_T] - KF[AIM] * P) / KF[G] - (KF[F5_TX] if k < pat - 1 else KF[ASK_TX])


@numba.njit(inline="always")
def _reads(DF, DI, KF, i, o, tau):
    """_slot's gap test (its gaps counted): drive i reads at its gap at tau (its partner o:
    _partner_read, _yields)."""
    if DI[i, GAPS] < KF[READ_GAPS]:
        return False
    if abs(tau - DF[o, READ_AT]) < KF[STAGGER] * DF[i, PERIOD]:
        return False
    if math.isnan(DF[o, ASKED]) and DI[o, GAPS] + 1 >= KF[READ_GAPS] and DI[o, GAPS] + 1 > DI[i, GAPS]:
        gap = DF[o, SLOT_T] + (int(KF[PATTERN]) - 1 - DI[o, SLOT_K]) * DF[o, PERIOD]
        if abs(gap - tau) < KF[STAGGER] * DF[i, PERIOD]:
            return False
    return True


@numba.njit(inline="always")
def _f5(DF, DI, BI, PL, KF, WR, LG, bf, bk, bi, bs, t, bb, i):
    """_slot's F5 (its hold to the next F5's tick), as _stream, _f5, _tx and BusView.send do it."""
    tau, P, k = DF[i, SLOT_T], DF[i, PERIOD], DI[i, SLOT_K]
    nxt = tau + P * (1 if k + 1 < int(KF[PATTERN]) - 1 else 2)
    mid = (tau + nxt) / 2
    x = KF[RATIO] * (_at(PL, KF, DF.shape[0], i, mid - KF[LAG]) - DF[i, ORIGIN])
    b = BI[bb, BANK]
    start = max(t, bs[b, FREE])
    free = start + KF[F5_TX]
    bs[b, FREE] = free
    bs[b, BITS] += KF[F5_TX]
    h, m = bi[b, HEAD], bi[b, LEN]
    if m == bf.shape[1]:
        raise RuntimeError("a CAN bus's frames in flight overflow CAP")
    j = (h + m) % bf.shape[1]
    bf[b, j, 0], bf[b, j, 1], bf[b, j, 2], bf[b, j, 3] = free, x, KF[SPEED], KF[SLEW]
    bk[b, j, 0], bk[b, j, 1], bk[b, j, 2] = F5, i, 0
    bi[b, LEN] += 1
    bs[b, NEXT] = min(bs[b, NEXT], free)
    w = WR.shape[1]  # Send.wires: (start, end), the oldest dropped
    if BI[bb, W_LEN] == w:
        BI[bb, W_HEAD] = (BI[bb, W_HEAD] + 1) % w
        BI[bb, W_LEN] -= 1
    e = (BI[bb, W_HEAD] + BI[bb, W_LEN]) % w
    WR[bb, e, 0], WR[bb, e, 1] = free - KF[F5_TX], free
    BI[bb, W_LEN] += 1
    KF[F5T] = t
    n = int(KF[NLOG])
    if n < LG.shape[0]:
        LG[n, 0], LG[n, 1], LG[n, 2], LG[n, 3], LG[n, 4] = i, t, 8.0, x, KF[FIELD]
    KF[NLOG] = n + 1


@numba.njit
def _bus(t, tstep, DF, DI, BI, PL, KF, WR, LG, bf, bk, bi, bs, bb, dry):
    """Bus bb's slot frames due by t, earliest tick first (Slots._dispatch, its doc). `dry` (on
    copies of DF, DI, bs): only the bus's timing, -> False at a gap read (the Python's)."""
    l0, l1, waiting, pat = BI[bb, LEG0], BI[bb, LEG1], 0, int(KF[PATTERN])
    while True:
        j = -1
        for jj in (l0, l1):
            if DF[jj, SEND_AT] <= t and (j < 0 or DF[jj, SLOT_T] < DF[j, SLOT_T]):
                j = jj
        if j < 0:
            return True
        k = DI[j, SLOT_K]
        wire = KF[F5_TX] if k < pat - 1 else KF[ASK_TX]
        dead = DF[j, SLOT_T] / KF[G] - KF[LATE_GUARD]
        go = max(t, bs[BI[bb, BANK], FREE])
        if go + wire > dead:
            DI[j, SKIPS] += 1
            _advance(DF, DI, KF, j)
            continue
        quiet, after = False, -np.inf
        for jj in (l0, l1):
            if go + wire > DF[jj, RW0] - KF[REPLY_GUARD] and go < DF[jj, RW1] + KF[REPLY_GUARD]:
                quiet, after = True, max(after, DF[jj, RW1])
        if quiet:
            after += KF[REPLY_GUARD]
            if after + tstep[0] + (waiting + 2) * KF[F5_TX] <= dead:
                DF[j, SEND_AT] = after
                waiting += 1
                continue
        if k < pat - 1:
            if dry:
                bs[BI[bb, BANK], FREE] = max(t, bs[BI[bb, BANK], FREE]) + KF[F5_TX]
            else:
                _f5(DF, DI, BI, PL, KF, WR, LG, bf, bk, bi, bs, t, bb, j)
        else:
            DI[j, GAPS] += 1
            if _reads(DF, DI, KF, j, l1 if j == l0 else l0, DF[j, SLOT_T]):
                if not dry:
                    raise RuntimeError("a gap read in the plant kernel: its dry run let it through")
                return False
        _advance(DF, DI, KF, j)


@numba.njit(inline="always")
def _due(t, DF, BI, KF):
    """(the timer's tick due, a slot of an ELIG bus due) at t."""
    slot = False
    for bb in range(BI.shape[0]):
        if BI[bb, ELIG] and (DF[BI[bb, LEG0], SEND_AT] <= t or DF[BI[bb, LEG1], SEND_AT] <= t):
            slot = True
    return KF[ALL] != 0.0 and t >= KF[TIM_NEXT], slot


@numba.njit(nogil=True, cache=True)
def ready(t, tstep, DF, DI, BI, PL, KF, WR, LG, SDF, SDI, SBS, bf, bk, bi, bs):
    """True if what is due at t is all the kernel's (`dispatch`): no gap read among the slots due,
    no fit stale at the timer's tick (_lock's unlock)."""
    if KF[ON] == 0.0:
        return True
    timer, slot = _due(t, DF, BI, KF)
    if timer:
        local = t * KF[G]
        for i in range(DF.shape[0]):
            if not local - DF[i, LAST] < KF[STALE]:
                return False
    if not slot:
        return True
    SDF[:, :], SDI[:, :], SBS[:, :] = DF, DI, bs  # the dry run's copies (preallocated: host/fwkernel.py)
    for bb in range(BI.shape[0]):
        if BI[bb, ELIG] and not _bus(t, tstep, SDF, SDI, BI, PL, KF, WR, LG, bf, bk, bi, SBS, bb, True):
            return False
    return True


@numba.njit(nogil=True, cache=True)
def dispatch(t, tstep, L, DF, DI, BI, PL, KF, WR, LG, bf, bk, bi, bs):
    """What `ready` passed at t: the timer's tick (with every drive locked and fresh _lock does
    nothing), each ELIG bus's slot frames, as host/fwsend.py _sends sends them; any: the firmware
    rewoken, as its _events' _rewake does."""
    if KF[ON] == 0.0:
        return
    timer, slot = _due(t, DF, BI, KF)
    if timer:  # (its reads: none, every drive locked)
        KF[TIM_NEXT] += KF[TIM_PERIOD]
        KF[TIM_K] += 1
    if timer or slot:
        L[WAKE], L[REWOKE] = L[W_EXACT], 1.0
    if slot:
        for bb in range(BI.shape[0]):
            if BI[bb, ELIG]:
                _bus(t, tstep, DF, DI, BI, PL, KF, WR, LG, bf, bk, bi, bs, bb, False)


@numba.njit(nogil=True, cache=True)
def send_bus(t, tstep, DF, DI, BI, PL, KF, WR, LG, SDF, SDI, SBS, bf, bk, bi, bs, bb):
    """Bus bb's slot frames due by t as `dispatch` sends them, for the Python's own steps (host/fwslots.py
    _dispatch): -> False, nothing sent, if a gap read is among them."""
    SDF[:, :], SDI[:, :], SBS[:, :] = DF, DI, bs
    if not _bus(t, tstep, SDF, SDI, BI, PL, KF, WR, LG, bf, bk, bi, SBS, bb, True):
        return False
    _bus(t, tstep, DF, DI, BI, PL, KF, WR, LG, bf, bk, bi, bs, bb, False)
    return True
