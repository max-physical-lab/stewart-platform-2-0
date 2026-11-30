"""Each drive's tick as the G474 fits it (host/fwplay.py Tick: the docs there),
on arrays the firmware's Python and the plant's kernel (balance/fwread.py)
both work on: one compiled implementation, so the two cannot differ.

Rows of TF (float: PHASE, PERIOD, NOMINAL, LAST, then the fit's sums NREF,
TREF, SN, SY, SNN, SNY) and TI (int: GOOD, LOCKED, LEN, V, WILD) per drive; its
samples (tick counts from the anchor, their times) the first TI[LEN] of its
rows of TN and TX, oldest first: a deque of WINDOW (the oldest dropped). V
counts the fit's changes (host/fwkernel.py _elig copies a drive's fit when
it moved).

The least-squares line t = PHASE + PERIOD n over the window is kept from
running sums, O(1) a sample: the G474's doubles are software (a sample of a
128-window cost 130 k cycles the other way, and the chip hung at Enable,
docs/hardware/controller-g474.md section 8). The sums are of n - NREF and
t - TREF (a reference that moves to the window's first sample when n - NREF
passes REBASE, the sums then rebuilt from the samples): small numbers, the
integer ones exact. The firmware's C (core/fw_tick.c) does the same
operations in the same order: the bits are equal (tests/test_g474c_dsp.py);
tests/test_tickfit.py holds the fit to a direct least squares.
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
LOCK_ERR = 50e-6  # s (stamp day 2026-11-26: 50 us locks 8-20 % unlocked vs 19-42 % at 20 us; C: fw_cfg.h FW_LOCK_ERR)
LOST = 0.2  # of a period: a sample this far off the prediction is off-lock
LOST_N = 3  # off-lock samples in a row that start the fit again (unlocked): one late reply (a 0.2-1 ms tail) is left out (C: FW_LOST_N)
STALE = 0.5  # s without a sample: unlocked (its reads stopped)

REBASE = 4096  # ticks the sums' reference may lag the newest sample

PHASE, PERIOD, NOMINAL, LAST, NREF, TREF, SN, SY, SNN, SNY, LOW = range(11)  # TF columns (LOW: the window's lower envelope below the line, s <= 0)
NTF = 11
GOOD, LOCKED, LEN, V, WILD = range(5)  # TI columns (WILD: off-lock samples in a row)
NTI = 5


@numba.njit(inline="always")
def _rebuild(TF, TI, TN, TX, i):
    """The sums over the samples there are, from the first one as the reference."""
    L = TI[i, LEN]
    nref, tref = TN[i, 0], TX[i, 0]
    sn = sy = snn = sny = 0.0
    for j in range(L):
        dn, dy = TN[i, j] - nref, TX[i, j] - tref
        sn += dn
        sy += dy
        snn += dn * dn
        sny += dn * dy
    TF[i, NREF], TF[i, TREF], TF[i, SN], TF[i, SY], TF[i, SNN], TF[i, SNY] = nref, tref, sn, sy, snn, sny


@numba.njit(inline="always")
def _append(TF, TI, TN, TX, i, m, t):
    k = TI[i, LEN]
    if k == TN.shape[1]:  # full: the oldest goes (out of the sums too)
        dn, dy = TN[i, 0] - TF[i, NREF], TX[i, 0] - TF[i, TREF]
        TF[i, SN] -= dn
        TF[i, SY] -= dy
        TF[i, SNN] -= dn * dn
        TF[i, SNY] -= dn * dy
        for j in range(k - 1):
            TN[i, j], TX[i, j] = TN[i, j + 1], TX[i, j + 1]
        k -= 1
    TN[i, k], TX[i, k] = m, t
    TI[i, LEN] = k + 1
    if k == 0 or m - TF[i, NREF] > REBASE:
        _rebuild(TF, TI, TN, TX, i)
    else:
        dn, dy = m - TF[i, NREF], t - TF[i, TREF]
        TF[i, SN] += dn
        TF[i, SY] += dy
        TF[i, SNN] += dn * dn
        TF[i, SNY] += dn * dy


@numba.njit(cache=True)
def reset(TF, TI, i):
    TF[i, PHASE], TF[i, PERIOD], TF[i, LAST] = np.nan, TF[i, NOMINAL], -np.inf
    TI[i, GOOD], TI[i, LOCKED], TI[i, LEN], TI[i, WILD] = 0, 0, 0, 0
    TF[i, NREF] = TF[i, TREF] = TF[i, SN] = TF[i, SY] = TF[i, SNN] = TF[i, SNY] = TF[i, LOW] = 0.0
    TI[i, V] += 1


@numba.njit(inline="always")
def _anchor(TF, TI, TN, TX, i, tick):
    TF[i, PHASE] = tick
    _append(TF, TI, TN, TX, i, 0.0, tick)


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
    if abs(e) > LOST * P:  # off the prediction: one is a late reply (left out), LOST_N in a row a slip or a wrong count
        TI[i, WILD] += 1
        if TI[i, WILD] < LOST_N:
            return
        reset(TF, TI, i)
        TF[i, LAST] = tick
        _anchor(TF, TI, TN, TX, i, tick)
        return
    TI[i, WILD] = 0
    L = TI[i, LEN]
    if m <= TN[i, L - 1]:
        return  # the same tick again (or an older one)
    _append(TF, TI, TN, TX, i, float(m), tick)
    L = TI[i, LEN]
    n = TN[i]
    if n[L - 1] - n[0] >= SPAN:  # least squares over the window: t = PHASE + P n
        sn, sy = TF[i, SN], TF[i, SY]
        P = (L * TF[i, SNY] - sn * sy) / (L * TF[i, SNN] - sn * sn)
        TF[i, PERIOD] = P
        TF[i, PHASE] = (TF[i, TREF] + sy / L) - P * (TF[i, NREF] + sn / L)
        # the tick is the earliest a reply can come (every delay only adds): ticks are told at the window's lower envelope, the
        # lock judged on the line (C: fw_tick.c, its `low`)
        lo = 0.0
        for j in range(L):
            r = TX[i, j] - (TF[i, PHASE] + P * TN[i, j])
            if r < lo:
                lo = r
        TF[i, LOW] = lo
    TI[i, GOOD] = TI[i, GOOD] + 1 if abs(e) < LOCK_ERR else 0
    if TI[i, GOOD] >= LOCK_N:
        TI[i, LOCKED] = 1


@numba.njit(inline="always")
def index(TF, i, local):
    """The first tick at or after `local`, counted from the anchor."""
    return math.ceil((local - (TF[i, PHASE] + TF[i, LOW])) / TF[i, PERIOD] - 1e-9)


@numba.njit(inline="always")
def time(TF, i, k):
    return TF[i, PHASE] + TF[i, LOW] + k * TF[i, PERIOD]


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
    _append(TF, TI, TN, TX, i, 0.0, tick)


class TickBank:
    """n drives' fits (a firmware's): `views` the Tick of each."""

    def __init__(self, n: int, nominal: float):
        self.TF, self.TI = np.zeros((n, NTF)), np.zeros((n, NTI), np.int64)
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

    phase = property(lambda s: float(s.b.TF[s.i, PHASE]))  # the least-squares line's (the lock is judged on it)
    tick0 = property(lambda s: float(s.b.TF[s.i, PHASE] + s.b.TF[s.i, LOW]))  # the tick at n = 0 as told (the lower envelope)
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
        return math.ceil((local - self.tick0) / self.period - 1e-9)

    def time(self, k: int) -> float:
        return self.tick0 + k * self.period
