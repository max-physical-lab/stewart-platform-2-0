"""balance/tickfit.py: the drive's tick fit in numba against the numpy one it replaced (the reference
below: host/fwplay.py Tick before it moved), sample by sample on random streams of replies — slips,
waits for the bus (confirm), ticks known otherwise, resets. Bit for bit on the Mac (the live twin's);
elsewhere within a few ulp (another libm, another numpy build)."""

from __future__ import annotations

import math
from collections import deque

import numpy as np
import pytest

from balance import tickfit as T
from balance.tickfit import Tick
from source.platform import mirrors_accelerate

ULP = 0 if mirrors_accelerate() else 4  # (tests/floatcmp.py: exact on the Mac numpy whose sums it follows)


class Ref:
    def __init__(self, period: float):
        self.nominal = period
        self.reset()

    def reset(self) -> None:
        self.phase, self.period = math.nan, self.nominal
        self.n, self.x = deque(maxlen=T.WINDOW), deque(maxlen=T.WINDOW)
        self.good, self.locked, self.last = 0, False, -math.inf

    def sample(self, tick: float) -> None:
        self.last = tick
        if math.isnan(self.phase):
            self.phase = tick
            self.n.append(0)
            self.x.append(0.0)
            return
        m = round((tick - self.phase) / self.period)
        e = tick - self.time(m)
        if abs(e) > T.LOST * self.period:
            self.reset()
            self.sample(tick)
            return
        if m <= self.n[-1]:
            return
        self.n.append(m)
        self.x.append(tick - self.phase)
        n, x = np.array(self.n, float), np.array(self.x)
        if n[-1] - n[0] >= T.SPAN:
            nm, xm = n.mean(), x.mean()
            self.period = float(((n - nm) * (x - xm)).sum() / ((n - nm) ** 2).sum())
            a = xm - self.period * nm
            self.phase += a
            self.x = deque(x - a, maxlen=T.WINDOW)
        self.good = self.good + 1 if abs(e) < T.LOCK_ERR else 0
        self.locked = self.locked or self.good >= T.LOCK_N

    def confirm(self, lo: float, hi: float) -> None:
        if self.locked and lo - T.LOCK_ERR <= self.time(self.index(lo - T.LOCK_ERR)) <= hi + T.LOCK_ERR:
            self.last = hi

    def known(self, tick: float, period: float, local: float) -> None:
        self.reset()
        self.phase, self.period, self.locked, self.last = tick, period, True, local
        self.n.append(0)
        self.x.append(0.0)

    def index(self, local: float) -> int:
        return math.ceil((local - self.phase) / self.period - 1e-9)

    def time(self, k: int) -> float:
        return self.phase + k * self.period


def _ulps(a, b) -> int:
    a, b = np.atleast_1d(np.asarray(a, float)), np.atleast_1d(np.asarray(b, float))
    same = (a == b) | (np.isnan(a) & np.isnan(b))
    return 0 if same.all() else int(np.max(np.abs(a.view(np.int64) - b.view(np.int64))[~same]))


@pytest.mark.parametrize("seed", range(4))
def test_the_fit_is_numpys(seed):
    rng = np.random.default_rng(seed)
    for _ in range(60):
        P0 = 1e-3 * (1 + rng.uniform(-0.01, 0.01))
        P = P0 * (1 + rng.uniform(-0.005, 0.005))
        ref, tk = Ref(P0), Tick(P0)
        phase, t = rng.uniform(0, 1e-3), rng.uniform(0, 1)
        for _ in range(int(rng.integers(50, 300))):
            r = rng.random()
            t += P * int(rng.integers(1, 15))
            tick = phase + t + rng.normal(0, 3e-6) * (5 if r < 0.05 else 1) + (0.4 * P if r < 0.01 else 0)
            if r < 0.1:
                lo = tick - rng.uniform(0, 2e-4)
                ref.confirm(lo, tick)
                tk.confirm(lo, tick)
            elif r < 0.105:
                ref.known(tick, P, tick + 1e-4)
                tk.known(tick, P, tick + 1e-4)
            elif r < 0.11:
                ref.reset()
                tk.reset()
            else:
                ref.sample(tick)
                tk.sample(tick)
            assert (ref.good, ref.locked, list(map(float, ref.n))) == (tk.good, tk.locked, tk.n)
            assert _ulps([ref.phase, ref.period, ref.last], [tk.phase, tk.period, tk.last]) <= ULP
            assert _ulps(list(ref.x), tk.x) <= ULP


def test_the_sum_is_numpys_add_reduce():
    rng = np.random.default_rng(5)
    sumk = T._sum.py_func if hasattr(T._sum, "py_func") else T._sum
    for n in range(1, T.WINDOW + 1):
        for _ in range(20):
            a = rng.standard_normal(n) * 10.0 ** rng.integers(-6, 3)
            assert _ulps(sumk(a, n), a.sum()) <= ULP
    for z in (np.array([-0.0]), np.full(9, -0.0)):  # numpy's identity +0.0
        assert math.copysign(1, sumk(z, len(z))) == math.copysign(1, z.sum())


def test_the_window_is_one_pairwise_block():
    assert T.WINDOW <= 128  # _sum writes out numpy's pairwise sum below its halving only
    with pytest.raises(ValueError):
        T._sum(np.zeros(129), 129)
