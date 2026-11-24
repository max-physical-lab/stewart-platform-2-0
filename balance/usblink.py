"""The PC ↔ G474 USB link's work between the host's ticks, as the plant's kernel does it
(host/usb.py Link, the reference: its docs): the G474's reports going up each F5 timer tick and the
host's frames arriving down, on the link's arrays, in the plant's kernel (balance/stepper.py) where
host/runner.py pumped them from Python. The same functions serve Python's own pumping (host/usb.py),
so the two cannot differ: Pipe.put's arithmetic and draws in their order, Link.pump's order (the
host's frames in, then the report), G474.usb for a frame (the machine on, its playout going: else
Python, which knows what a first frame changes), Playout.put for its playout.

Arrays: LK (the link's scalars, below), U (its uniform draws, a block: Python refills it), DR/UR
(down/up pipes, rings of rows: arrival then the item), RI (head, length per pipe).
DR row: arrival, tag, q (n). UR row: arrival, now, off, version (the status's Python fields:
host/usb.py), t (n), q (n).
"""

from __future__ import annotations

import math

import numba
import numpy as np

from source.jitcache import fresh

from .f5slots import C, CNT, G, OFF, Q, RATIO, RISE, SEEN, T0, T_READ, TARGET, USB_T

fresh(__file__)

(REPORT_T, PERIOD, K, DN_LAST, UP_LAST, DN_SENT, DN_LOST, DN_LATE, UP_SENT, UP_LOST, UP_LATE, LAT0, LAT1, LATE_P,
 LATE_LO, LATE_HI, DROP, VER, ON) = range(19)  # LK (K: draws used of the block; ON: the kernel's to pump)
NLK = 19
REBASE = 1.0  # s: an arrival - tag this far above the playout's offset is a new host clock (a session begun later: tags from 0), not latency (firmware/g474/core/fw_cfg.h FW_PLAY_REBASE)
DN, UP = 0, 1  # RI rows
HEAD, LEN = 0, 1
CAP = 64  # frames in flight per pipe (a few: LATENCY + LATE at 800 Hz)
UR_T = 4  # UR: t (n) from here, then q (n)


@numba.njit(inline="always")
def _u(LK, U):
    k = int(LK[K])
    LK[K] = k + 1
    return U[k]


@numba.njit(inline="always")
def _slot(R, RI, p):
    """The next row of pipe p's ring (it grows by one)."""
    h, m = RI[p, HEAD], RI[p, LEN]
    if m == R.shape[0]:
        raise RuntimeError("a USB pipe's frames in flight overflow CAP")
    RI[p, LEN] = m + 1
    return (h + m) % R.shape[0]


@numba.njit(inline="always")
def _arrival(LK, U, p, t):
    """Pipe.put's arrival of a frame sent at t on pipe p (NaN: lost), its counters and draws."""
    s = DN_SENT if p == DN else UP_SENT
    LK[s] += 1
    if _u(LK, U) < LK[DROP]:
        LK[s + 1] += 1
        return np.nan
    a = t + LK[LAT0] + LK[LAT1] * _u(LK, U)
    if _u(LK, U) < LK[LATE_P]:
        LK[s + 2] += 1
        a += LK[LATE_LO] + (LK[LATE_HI] - LK[LATE_LO]) * _u(LK, U)
    last = DN_LAST if p == DN else UP_LAST
    if a > LK[last]:  # Python's max(last, a)
        LK[last] = a
    return LK[last]


@numba.njit(cache=True)
def put_down(LK, U, DR, RI, t, tag, q):
    """The host's frame (q for host time tag) onto the down pipe at t."""
    a = _arrival(LK, U, DN, t)
    if a == a:
        j = _slot(DR, RI, DN)
        DR[j, 0], DR[j, 1] = a, tag
        for i in range(q.shape[0]):
            DR[j, 2 + i] = q[i]


@numba.njit(cache=True)
def report(LK, U, UR, RI, t, DF, KF, PL):
    """The G474's report onto the up pipe at t (plant s): its reads (G474 time) and clock, as
    SimMachine.status gives them (the Python fields: version LK[VER])."""
    LK[REPORT_T] += LK[PERIOD]
    a = _arrival(LK, U, UP, t)
    if a == a:
        j, n, g = _slot(UR, RI, UP), DF.shape[0], KF[G]
        UR[j, 0], UR[j, 1], UR[j, 2], UR[j, 3] = a, t * g, PL[OFF], LK[VER]
        for i in range(n):
            UR[j, UR_T + i], UR[j, UR_T + n + i] = DF[i, T_READ] * g, DF[i, Q]


@numba.njit(inline="always")
def play_put(PL, n, local, tag, q, j0, rise):
    """Playout.put of the frame q (q[j0:j0 + n]) for host time tag, in at G474 time local."""
    d = local - tag
    if math.isnan(PL[OFF]) or d > PL[OFF] + REBASE:  # (a new host clock: its tags from 0, not latency)
        PL[OFF] = d
    else:
        x = PL[OFF] + rise * (local - PL[SEEN])
        PL[OFF] = d if d < x else x  # Python's min(x, d)
    PL[SEEN] = local
    m = int(PL[CNT])
    if m and tag <= PL[T0 + m - 1]:
        return  # out of order (none on one pipe) or repeated
    r = T0 + 3
    if m == 3:  # a deque of 3: the oldest goes
        for k in range(2):
            PL[T0 + k] = PL[T0 + k + 1]
            for i in range(n):
                PL[r + k * n + i] = PL[r + (k + 1) * n + i]
        m = 2
    PL[T0 + m] = tag
    for i in range(n):
        PL[r + m * n + i] = q[j0 + i]
    PL[CNT] = m + 1


@numba.njit(cache=True)
def put_play(PL, local, tag, q, rise):
    play_put(PL, q.shape[0], local, tag, q, 0, rise)


@numba.njit(inline="always")
def wake(LK, DR, RI):
    """When the link has something due: the next report, the first frame down."""
    w = LK[REPORT_T]
    if RI[DN, LEN] and DR[RI[DN, HEAD], 0] < w:
        w = DR[RI[DN, HEAD], 0]
    return w


@numba.njit(inline="always")
def pump(t, LK, U, DR, UR, RI, DF, KF, PL, L, L_USB_T):
    """Link.pump at t in the kernel: the host's frames in (G474.usb: the machine on and its playout
    going), then the report if due. False (Python's) if any of it is not the kernel's: a frame
    that may start the playout, draws U may not hold, a full ring (Python's to refill, to grow)."""
    if not LK[ON] or wake(LK, DR, RI) > t:
        return True
    n = DF.shape[0]
    h = RI[DN, HEAD]
    if RI[DN, LEN] and DR[h, 0] <= t and PL[CNT] == 0:
        return False
    if t >= LK[REPORT_T] and (LK[K] > U.shape[0] - 4 or RI[UP, LEN] == UR.shape[0]):
        return False
    while RI[DN, LEN] and DR[RI[DN, HEAD], 0] <= t:  # G474.usb(q, tag), the machine on
        h = RI[DN, HEAD]
        RI[DN, HEAD], RI[DN, LEN] = (h + 1) % DR.shape[0], RI[DN, LEN] - 1
        KF[USB_T] = L[L_USB_T] = t
        for i in range(n):
            DF[i, TARGET] = KF[RATIO] * (DR[h, 2 + i] - DF[i, C])
        play_put(PL, n, t * KF[G], DR[h, 1], DR[h], 2, KF[RISE])
    if t >= LK[REPORT_T]:
        report(LK, U, UR, RI, t, DF, KF, PL)
    return True
