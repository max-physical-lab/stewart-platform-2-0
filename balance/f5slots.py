"""The G474's locked F5 slots inside the plant kernel (balance/stepper.py):
host/fwslots.py `_dispatch` and `_slot`, and host/fwplay.py `Playout.at`,
for the steps nothing else of the firmware's is due on, so a locked machine
does not leave the kernel for each drive's tick (~6 a ms). The same
operations in the same order as the Python (the same bits:
tests/test_fwsend_pin.py); the Python keeps everything else (the timer,
the gaps' reads, acquisition, faults) and any bus it marks not ELIG.

The arrays are the firmware's own (host/fwkernel.py binds them):
DF (n, 7) float: per drive its slot tick and send time, the window its gap
read's reply is due in, its tick's phase and period, its origin;
DI (n, 2) int: its place in the pattern, its skipped frames;
BI (nb, 6) int: per bus its two drives, ELIG (both locked and on, nothing
held: the Python's _acquire and _unhold do nothing), its row in the bus
bank, the head and length of WR, its last frames' (start, end) spans;
PL: the playout (frame count, offset, three tags, three rows of crank angles);
KF: the constants, F5T (the last F5's time), ON, NLOG (frames logged);
LG (rows, 5): the frame log, if one is kept (host/fwkernel.py log: drive, t, bytes, target, speed field).

A step whose slot frames would bring a gap due on it (`ready` False: a read,
the Python's) is left to the Python whole; any slot frame handled rewakes the
firmware (L[REWOKE]: its _events ran, host/firmware.py idled).
"""

from __future__ import annotations

import math

import numba
import numpy as np

from source.jitcache import fresh

fresh(__file__)

SLOT_T, SEND_AT, RW0, RW1, PHASE, PERIOD, ORIGIN = range(7)  # DF columns
SLOT_K, SKIPS = range(2)  # DI columns
LEG0, LEG1, ELIG, BANK, W_HEAD, W_LEN = range(6)  # BI columns
CNT, OFF, T0 = 0, 1, 2  # PL: count, offset, tags T0..T0+2, then the rows (3 × n)
(G, PATTERN, AIM, LATE_GUARD, REPLY_GUARD, F5_TX, ASK_TX, LAG, QUAD, HOLD, RATIO, SPEED, SLEW, F5T,
 ON, NLOG, FIELD) = range(17)  # KF (SPEED: the bank's rad/s, FIELD: the frame's RPM)
FREE, NEXT, BITS = 0, 1, 2  # balance/canbank.py bs columns
HEAD, LEN = 0, 1  # its bi columns
F5 = 1  # its frame kind
WAKE, W_EXACT, REWOKE = 4, 5, 10  # balance/stepper.py L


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
def _advance(DF, DI, KF, L, i):
    """_slot's last lines: drive i's next slot, its place, its send time (a gap: the Python's)."""
    DF[i, SLOT_T], k, DF[i, SEND_AT] = _next(DF, DI, KF, i, DF[i, SLOT_T], DI[i, SLOT_K])
    DI[i, SLOT_K] = k
    if k == int(KF[PATTERN]) - 1:
        L[WAKE] = min(L[WAKE], DF[i, SEND_AT])
        L[W_EXACT] = min(L[W_EXACT], DF[i, SEND_AT])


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


@numba.njit(inline="always")
def _next(DF, DI, KF, i, tau, k):
    """_advance's (slot tick, place, send time) after drive i's slot at (tau, k), unwritten."""
    P, pat = DF[i, PERIOD], int(KF[PATTERN])
    tau = DF[i, PHASE] + math.ceil((tau + P / 2 - DF[i, PHASE]) / P - 1e-9) * P
    k = (k + 1) % pat
    return tau, k, (tau - KF[AIM] * P) / KF[G] - (KF[F5_TX] if k < pat - 1 else KF[ASK_TX])


@numba.njit(nogil=True, cache=True)
def ready(t, DF, DI, BI, KF):
    """False if a slot due by t, sent or skipped, would bring its drive's gap due by t too (the gap's
    read is the Python's: the step is left to it whole); a frame that waits for a reply goes later."""
    if KF[ON] == 0.0:
        return True
    pat = int(KF[PATTERN])
    for bb in range(BI.shape[0]):
        if BI[bb, ELIG] == 0:
            continue
        for i in (BI[bb, LEG0], BI[bb, LEG1]):
            tau, k, at = DF[i, SLOT_T], DI[i, SLOT_K], DF[i, SEND_AT]
            while at <= t:
                if k == pat - 1:
                    return False
                tau, k, at = _next(DF, DI, KF, i, tau, k)
    return True


@numba.njit(nogil=True, cache=True)
def dispatch(t, tstep, L, DF, DI, BI, PL, KF, WR, LG, bf, bk, bi, bs):
    """Each ELIG bus's slot frames due by t, as host/fwslots.py Slots._dispatch sends them (`ready`:
    no gap among them); any due: the firmware rewoken, as its _events' _rewake does."""
    if KF[ON] == 0.0:
        return
    for bb in range(BI.shape[0]):
        if BI[bb, ELIG] and (DF[BI[bb, LEG0], SEND_AT] <= t or DF[BI[bb, LEG1], SEND_AT] <= t):
            L[WAKE], L[REWOKE] = L[W_EXACT], 1.0
    for bb in range(BI.shape[0]):
        if BI[bb, ELIG] == 0:
            continue
        l0, l1, waiting = BI[bb, LEG0], BI[bb, LEG1], 0
        while True:
            j = -1
            for jj in (l0, l1):
                if DF[jj, SEND_AT] <= t and (j < 0 or DF[jj, SLOT_T] < DF[j, SLOT_T]):
                    j = jj
            if j < 0:
                break
            wire = KF[F5_TX] if DI[j, SLOT_K] < int(KF[PATTERN]) - 1 else KF[ASK_TX]
            dead = DF[j, SLOT_T] / KF[G] - KF[LATE_GUARD]
            go = max(t, bs[BI[bb, BANK], FREE])
            if go + wire > dead:
                DI[j, SKIPS] += 1
                _advance(DF, DI, KF, L, j)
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
            _f5(DF, DI, BI, PL, KF, WR, LG, bf, bk, bi, bs, t, bb, j)
            _advance(DF, DI, KF, L, j)
