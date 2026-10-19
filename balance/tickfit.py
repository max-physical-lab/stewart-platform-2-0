"""Each drive's tick as the G474 fits it (host/fwplay.py Tick: the docs there),
on arrays the firmware's Python and the plant's kernel (balance/fwread.py)
both work on: one compiled implementation, so the two cannot differ.

Rows of TF (float: PHASE, PERIOD, NOMINAL, LAST) and TI (int: GOOD, LOCKED,
LEN, V) per drive; its samples (tick counts from the anchor, their times
less it) the first TI[LEN] of its rows of TN and TX, oldest first: a deque
of WINDOW (the oldest dropped). V counts the fit's changes (host/fwkernel.py
_elig copies a drive's fit when it moved).

The fit is numpy's arithmetic, operation for operation: its means and sums
are add.reduce's pairwise summation (`_sum`: under 8 a running sum, up to
128 eight interleaved ones, onto the identity +0.0), so the bits are those
the numpy version gave (tests/test_tickfit.py).
"""

from __future__ import annotations

import math

import numba
import numpy as np

from source.jitcache import fresh

fresh(__file__)

WINDOW = 128  # samples in the least-squares fit (~1.3 s at 100 Hz)
SPAN = 20  # ticks the samples must span before the period is fitted (the nominal till then)
LOCK_N = 6  # samples in a row within LOCK_ERR to lock
LOCK_ERR = 20e-6  # s
LOST = 0.2  # of a period: a sample this far off the prediction starts the fit again (unlocked)
STALE = 0.5  # s without a sample: unlocked (its reads stopped)

PHASE, PERIOD, NOMINAL, LAST = range(4)  # TF columns
GOOD, LOCKED, LEN, V = range(4)  # TI columns


@numba.njit(inline="always")
def _sum(a, n):
    """numpy add.reduce of a[:n] (n ≤ 128: its pairwise_sum without the halving)."""
    if n > 128:
        raise ValueError("_sum: n > 128 (numpy halves it: not written here)")
    if n < 8:
        res = 0.0
        for i in range(n):
            res += a[i]
        return 0.0 + res
    r0, r1, r2, r3, r4, r5, r6, r7 = a[0], a[1], a[2], a[3], a[4], a[5], a[6], a[7]
    i = 8
    while i < n - n % 8:
        r0 += a[i]
        r1 += a[i + 1]
        r2 += a[i + 2]
        r3 += a[i + 3]
        r4 += a[i + 4]
        r5 += a[i + 5]
        r6 += a[i + 6]
        r7 += a[i + 7]
        i += 8
    res = ((r0 + r1) + (r2 + r3)) + ((r4 + r5) + (r6 + r7))
    while i < n:
        res += a[i]
        i += 1
    return 0.0 + res


@numba.njit(inline="always")
def _append(TI, TN, TX, i, m, x):
    k = TI[i, LEN]
    if k == TN.shape[1]:  # full: the oldest goes
        for j in range(k - 1):
            TN[i, j], TX[i, j] = TN[i, j + 1], TX[i, j + 1]
        k -= 1
    TN[i, k], TX[i, k] = m, x
    TI[i, LEN] = k + 1


@numba.njit(cache=True)
def reset(TF, TI, i):
    TF[i, PHASE], TF[i, PERIOD], TF[i, LAST] = np.nan, TF[i, NOMINAL], -np.inf
    TI[i, GOOD], TI[i, LOCKED], TI[i, LEN] = 0, 0, 0
    TI[i, V] += 1


@numba.njit(inline="always")
def _anchor(TF, TI, TN, TX, i, tick):
    TF[i, PHASE] = tick
    _append(TI, TN, TX, i, 0.0, 0.0)


@numba.njit(cache=True)
def sample(TF, TI, TN, TX, i, tick, buf):
    """A tick seen (local s): the reply's first bit less REPLY_C. buf: 2 × WINDOW scratch."""
    TF[i, LAST] = tick
    TI[i, V] += 1
    if math.isnan(TF[i, PHASE]):
        _anchor(TF, TI, TN, TX, i, tick)
        return
    P = TF[i, PERIOD]
    m = round((tick - TF[i, PHASE]) / P)
    e = tick - (TF[i, PHASE] + m * P)
    if abs(e) > LOST * P:  # a slip, or a wrong count: start again from here
        reset(TF, TI, i)
        TF[i, LAST] = tick
        _anchor(TF, TI, TN, TX, i, tick)
        return
    L = TI[i, LEN]
    if m <= TN[i, L - 1]:
        return  # the same tick again (or an older one)
    _append(TI, TN, TX, i, float(m), tick - TF[i, PHASE])
    L = TI[i, LEN]
    n, x = TN[i], TX[i]
    if n[L - 1] - n[0] >= SPAN:  # least squares over the window: x = a + P·n
        nm, xm = _sum(n, L) / L, _sum(x, L) / L
        sxy, sxx = buf[0], buf[1]
        for j in range(L):
            dn = n[j] - nm
            sxy[j] = dn * (x[j] - xm)
            sxx[j] = dn * dn
        P = _sum(sxy, L) / _sum(sxx, L)
        TF[i, PERIOD] = P
        a = xm - P * nm
        TF[i, PHASE] += a
        for j in range(L):
            x[j] = x[j] - a
    TI[i, GOOD] = TI[i, GOOD] + 1 if abs(e) < LOCK_ERR else 0
    if TI[i, GOOD] >= LOCK_N:
        TI[i, LOCKED] = 1


@numba.njit(inline="always")
def index(TF, i, local):
    """The first tick at or after `local`, counted from the anchor."""
    return math.ceil((local - TF[i, PHASE]) / TF[i, PERIOD] - 1e-9)


@numba.njit(inline="always")
def time(TF, i, k):
    return TF[i, PHASE] + k * TF[i, PERIOD]


@numba.njit(cache=True)
def confirm(TF, TI, i, lo, hi):
    """A reply that waited for the bus: its drive's tick lies in [lo, hi] (local s). The fit's tick
    there keeps it fresh; none: nothing learned."""
    if TI[i, LOCKED] and lo - LOCK_ERR <= time(TF, i, index(TF, i, lo - LOCK_ERR)) <= hi + LOCK_ERR:
        TF[i, LAST] = hi
        TI[i, V] += 1


@numba.njit(cache=True)
def known(TF, TI, TN, TX, i, tick, period, local):
    """Locked on a tick known otherwise (a machine booted before: its boot learned it)."""
    reset(TF, TI, i)
    TF[i, PHASE], TF[i, PERIOD], TF[i, LAST] = tick, period, local
    TI[i, LOCKED] = 1
    _append(TI, TN, TX, i, 0.0, 0.0)


class TickBank:
    """n drives' fits (a firmware's): `views` the Tick of each."""

    def __init__(self, n: int, nominal: float):
        self.TF, self.TI = np.zeros((n, 4)), np.zeros((n, 4), np.int64)
        self.TN, self.TX = np.zeros((n, WINDOW)), np.zeros((n, WINDOW))
        self.buf = np.zeros((2, WINDOW))
        self.TF[:, NOMINAL] = nominal
        for i in range(n):
            reset(self.TF, self.TI, i)
        self.views = [Tick(nominal, self, i) for i in range(n)]

    @property
    def arrays(self) -> tuple:
        return self.TF, self.TI, self.TN, self.TX, self.buf


class Tick:
    """One drive's tick (host/fwplay.py: the docs), a row of a TickBank (its own, alone)."""

    def __init__(self, period: float, bank: TickBank | None = None, i: int = 0):
        self.b, self.i = (TickBank(1, period), 0) if bank is None else (bank, i)

    phase = property(lambda s: float(s.b.TF[s.i, PHASE]))
    period = property(lambda s: float(s.b.TF[s.i, PERIOD]))
    nominal = property(lambda s: float(s.b.TF[s.i, NOMINAL]))
    last = property(lambda s: float(s.b.TF[s.i, LAST]))
    good = property(lambda s: int(s.b.TI[s.i, GOOD]))
    locked = property(lambda s: bool(s.b.TI[s.i, LOCKED]))
    v = property(lambda s: int(s.b.TI[s.i, V]))
    n = property(lambda s: s.b.TN[s.i, :s.b.TI[s.i, LEN]].tolist())
    x = property(lambda s: s.b.TX[s.i, :s.b.TI[s.i, LEN]].tolist())

    def reset(self) -> None:
        reset(self.b.TF, self.b.TI, self.i)

    def sample(self, tick: float) -> None:
        b = self.b
        sample(b.TF, b.TI, b.TN, b.TX, self.i, float(tick), b.buf)

    def confirm(self, lo: float, hi: float) -> None:
        confirm(self.b.TF, self.b.TI, self.i, float(lo), float(hi))

    def known(self, tick: float, period: float, local: float) -> None:
        b = self.b
        known(b.TF, b.TI, b.TN, b.TX, self.i, float(tick), float(period), float(local))

    def fresh(self, local: float) -> bool:
        return self.locked and local - self.last < STALE

    def index(self, local: float) -> int:
        """The first tick at or after `local`, counted from the anchor."""
        return math.ceil((local - self.phase) / self.period - 1e-9)

    def time(self, k: int) -> float:
        return self.phase + k * self.period
