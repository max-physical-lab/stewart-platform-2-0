"""The G474's tick fit (firmware/g474/core/fw_tick.c: running sums, O(1) a sample) against a direct least squares
over the window (the reference below, numpy, centred), sample by sample on random streams of replies —
slips, waits for the bus (confirm), ticks known otherwise, resets. The sample lists and the lock are
exact; the line to 1e-9 relative (the sums are another order of the same arithmetic)."""

from __future__ import annotations

import math
from collections import deque

import numpy as np
import pytest

from host.emu.lib import TickC as Tick
from host.link.fwcfg import const


class T:  # the fit's constants (fw_cfg.h)
    WINDOW, SPAN, LOCK_N, LOST_N = (int(const(k)) for k in ("WINDOW", "SPAN", "LOCK_N", "LOST_N"))
    LOCK_ERR, LOST = const("LOCK_ERR"), const("LOST")


class Ref:
    def __init__(self, period: float):
        self.nominal = period
        self.reset()

    def reset(self) -> None:
        self.phase, self.period, self.low = math.nan, self.nominal, 0.0
        self.n, self.x = deque(maxlen=T.WINDOW), deque(maxlen=T.WINDOW)
        self.good, self.locked, self.last, self.wild = 0, False, -math.inf, 0

    def sample(self, tick: float) -> None:
        self.last = tick
        if math.isnan(self.phase):
            self.phase = tick
            self.n.append(0)
            self.x.append(tick)
            return
        m = round((tick - self.phase) / self.period)
        e = tick - self.time(m)
        if abs(e) > T.LOST * self.period:  # a late reply left out; LOST_N in a row: a slip, start again
            self.wild += 1
            if self.wild < T.LOST_N:
                return
            self.reset()
            self.sample(tick)
            return
        self.wild = 0
        if m <= self.n[-1]:
            return
        self.n.append(m)
        self.x.append(tick)
        n, x = np.array(self.n, float), np.array(self.x)
        if n[-1] - n[0] >= T.SPAN:
            nm, xm = n.mean(), x.mean()
            self.period = float(((n - nm) * (x - xm)).sum() / ((n - nm) ** 2).sum())
            self.phase = float(xm - self.period * nm)
            self.low = min(0.0, float((x - (self.phase + self.period * n)).min()))  # the lower envelope: ticks are told there
        self.good = self.good + 1 if abs(e) < T.LOCK_ERR else 0
        self.locked = self.locked or self.good >= T.LOCK_N

    def confirm(self, lo: float, hi: float) -> None:
        if self.locked and lo - T.LOCK_ERR <= self.time(self.index(lo - T.LOCK_ERR)) <= hi + T.LOCK_ERR:
            self.last = hi

    def known(self, tick: float, period: float, local: float) -> None:
        self.reset()
        self.phase, self.period, self.locked, self.last = tick, period, True, local
        self.n.append(0)
        self.x.append(tick)

    def index(self, local: float) -> int:
        return math.ceil((local - (self.phase + self.low)) / self.period - 1e-9)

    def time(self, k: int) -> float:
        return self.phase + self.low + k * self.period


def _same_line(ref, tk) -> None:
    assert ref.last == tk.last
    for a, b, tol in ((ref.period, tk.period, 1e-9 * ref.nominal), (ref.phase, tk.phase, 1e-9)):
        assert (math.isnan(a) and math.isnan(b)) or abs(a - b) <= tol, (a, b)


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
            _same_line(ref, tk)
            assert list(ref.x) == tk.x


def test_a_long_stream_rebases_its_sums_and_keeps_the_line():
    # 20 000 ticks a drive: n - NREF passes REBASE many times, the window slides the whole way
    P0, P = 1e-3, 1e-3 * (1 + 2e-4)
    rng = np.random.default_rng(7)
    ref, tk = Ref(P0), Tick(P0)
    t = 50.0
    for _ in range(3000):
        t += P * int(rng.integers(5, 12))
        tick = t + rng.normal(0, 2e-6)
        ref.sample(tick)
        tk.sample(tick)
    _same_line(ref, tk)
    assert abs(tk.period - P) < 2e-9  # and it is the drive's own


def test_one_late_reply_keeps_the_lock_and_lost_n_in_a_row_start_again():
    """A reply 0.2-1 ms past its tick (1.5 % of replies, the bench's share: host/emu/board.py JITTER) is no slip: it is left
    out and the lock holds; LOST_N off the prediction in a row is one (the fit starts again from the last)."""
    P, t = 1e-3, Tick(1e-3)
    for k in range(40):
        t.sample(k * P)
    assert t.locked
    phase, period = t.phase, t.period
    t.sample(40 * P + 0.6e-3)  # late
    assert t.locked and (t.phase, t.period) == (phase, period)
    t.sample(41 * P)
    for k in range(T.LOST_N):
        t.sample(42 * P + k * P + 0.5 * P)  # half a tick off, LOST_N times: a slip
    assert not t.locked and t.phase == 42 * P + (T.LOST_N - 1) * P + 0.5 * P
