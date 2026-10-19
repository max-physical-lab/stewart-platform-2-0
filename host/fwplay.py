"""The G474's two estimators for smooth F5 delivery (docs/hardware/g474-delivery.md):
what host/fwsend.py sends from. Both run on the G474's own clock (`local` s)
and see only what the real firmware sees: the host's frames as they arrive
over USB (each tagged with the host time it was computed for) and the
drives' replies as they arrive over CAN (their wire time known).

Playout: the host's crank angles as a trajectory in time. The host clock
maps to the G474's by `off`, a leaky minimum of arrival − tag (the least USB
latency; it rises RISE s per s so it follows the crystals' drift either
way). `at(local)` is the quadratic through the last three frames at host
time local − off: interpolated inside them, extrapolated past the newest up
to QUAD, then on at the newest's velocity up to HOLD, then held (a host
that went silent: USB_FAULT faults later, host/firmware.py).

Tick: one drive's tick, from the replies to its reads. A reply leaves its
drive REPLY_C after the tick that served the request (the drive model's:
balance/drive.py replies on its tick; the real one's is calibrated at boot,
g474-delivery.md §4.6) and takes its wire time; one that waited for the bus
(it began where another frame ended) gives an interval only, which keeps a
lock fresh if the fit's tick lies in it (`confirm`). A
least-squares fit over the last WINDOW samples holds the tick's phase and
period (the nominal till they span SPAN ticks); `locked` once LOCK_N
samples in a row fit within LOCK_ERR; one off by LOST of a period starts it
again; fresh while a sample came within STALE.

Standard methods, written out because they are the firmware's arithmetic
(C on the G474, no scipy there): the playout is a receiver's jitter buffer
with a fixed playout delay (fwsend.py LAG) and 3-point Newton/Lagrange
interpolation; the offset, a minimum-delay filter (as NTP's clock filter);
the tick, an ordinary least-squares line (clock skew and phase).
"""

from __future__ import annotations

import math
from collections import deque

import numpy as np

from balance.drive import REPLY_PROC
from balance.f5slots import CNT, OFF, T0

RISE = 200e-6  # s per s the clock offset may rise (≥ 2 × the host's and the G474's crystals' drift)
QUAD = 2.5e-3  # s past the newest frame extrapolated on the quadratic (two host ticks)
HOLD = 25e-3  # s past the newest frame extrapolated at its velocity; held after
REPLY_C = REPLY_PROC  # s from a drive's tick to its reply's first bit (the drive model's, 0.167; g474-delivery.md §4.6)
WINDOW = 128  # samples in the least-squares fit (~1.3 s at 100 Hz)
SPAN = 20  # ticks the samples must span before the period is fitted (the nominal till then)
LOCK_N = 6  # samples in a row within LOCK_ERR to lock
LOCK_ERR = 20e-6  # s
LOST = 0.2  # of a period: a sample this far off the prediction starts the fit again (unlocked)
STALE = 0.5  # s without a sample: unlocked (its reads stopped)


class Playout:
    def __init__(self, pl: np.ndarray | None = None):
        """`pl`: the frames written through (balance/f5slots.py PL: count, off, tags, crank rows)."""
        self.f: deque = deque(maxlen=3)  # (tag host s, q crank rad)
        self.off = math.nan  # s: G474 local − host time, least latency included
        self.seen = -math.inf  # local s of the last frame
        self.pl = pl

    def reset(self) -> None:
        """Forget the frames (a target set by the firmware itself: hold, enable)."""
        self.f.clear()
        if self.pl is not None:
            self.pl[CNT] = 0

    def put(self, local: float, tag: float, q) -> None:
        d = local - tag
        self.off = d if math.isnan(self.off) else min(self.off + RISE * (local - self.seen), d)
        self.seen = local
        if self.f and tag <= self.f[-1][0]:
            if self.pl is not None:
                self.pl[OFF] = self.off
            return  # out of order (none on one pipe) or repeated
        self.f.append((tag, np.array(q, float)))  # a copy: the host's array may change in place (the kernel reads PL)
        if (pl := self.pl) is not None:
            m, n, r = len(self.f), len(q), T0 + 3
            pl[CNT], pl[OFF] = m, self.off
            for k, (tg, qk) in enumerate(self.f):
                pl[T0 + k] = tg
                pl[r + k * n:r + (k + 1) * n] = qk

    def __bool__(self) -> bool:
        return bool(self.f)

    def at(self, local: float) -> tuple[np.ndarray, np.ndarray]:
        """(q, q̇) at G474 time `local` (crank rad, rad/s)."""
        h, t2 = local - self.off, self.f[-1][0]
        over = h - t2
        if over <= QUAD:
            return self._curve(h)
        q, qd = self._curve(t2 + QUAD)
        if over > HOLD:
            return q + qd * (HOLD - QUAD), np.zeros_like(q)
        return q + qd * (over - QUAD), qd

    def _curve(self, h: float) -> tuple[np.ndarray, np.ndarray]:
        """The curve through the frames (up to three) at host time h."""
        f = self.f
        t2, q2 = f[-1]
        if len(f) == 1:
            return q2, np.zeros_like(q2)
        if len(f) == 2:
            t1, q1 = f[0]
            qd = (q2 - q1) / (t2 - t1)
            return q2 + qd * (h - t2), qd
        (t0, q0), (t1, q1) = f[0], f[1]
        # Newton form through (t0, q0), (t1, q1), (t2, q2)
        d01, d12 = (q1 - q0) / (t1 - t0), (q2 - q1) / (t2 - t1)
        c = (d12 - d01) / (t2 - t0)
        return q2 + d12 * (h - t2) + c * (h - t2) * (h - t1), d12 + c * (2 * h - t1 - t2)


FIT = frozenset(("phase", "period", "last", "locked"))  # Tick's fields host/fwkernel.py hands the kernel


class Tick:
    v = 0  # bumped by every write of the fit (phase, period, last, locked): host/fwkernel.py _elig's copy is current

    def __init__(self, period: float):
        self.nominal = period
        self.reset()

    def __setattr__(self, k: str, x) -> None:
        object.__setattr__(self, k, x)
        if k in FIT:
            object.__setattr__(self, "v", self.v + 1)

    def reset(self) -> None:
        self.phase, self.period = math.nan, self.nominal  # a tick's time (the anchor), the period
        self.n: deque = deque(maxlen=WINDOW)  # samples: tick counts from the anchor
        self.x: deque = deque(maxlen=WINDOW)  # their times less the anchor
        self.good, self.locked, self.last = 0, False, -math.inf

    def sample(self, tick: float) -> None:
        """A tick seen (local s): the reply's first bit less REPLY_C."""
        self.last = tick
        if math.isnan(self.phase):
            self.phase = tick
            self.n.append(0)
            self.x.append(0.0)
            return
        m = round((tick - self.phase) / self.period)
        e = tick - self.time(m)
        if abs(e) > LOST * self.period:  # a slip, or a wrong count: start again from here
            self.reset()
            self.sample(tick)
            return
        if m <= self.n[-1]:
            return  # the same tick again (or an older one)
        self.n.append(m)
        self.x.append(tick - self.phase)
        n, x = np.array(self.n, float), np.array(self.x)
        if n[-1] - n[0] >= SPAN:  # least squares over the window: x = a + P·n
            # closed form: the slope np.polyfit(n, x, 1) and scipy.stats.linregress give (to 1e-19 s),
            # 8 µs vs 29.5 and 279 µs a call on 128 samples (oscar), once per read reply
            nm, xm = n.mean(), x.mean()
            self.period = float(((n - nm) * (x - xm)).sum() / ((n - nm) ** 2).sum())
            a = xm - self.period * nm
            self.phase += a
            self.x = deque(x - a, maxlen=WINDOW)
        self.good = self.good + 1 if abs(e) < LOCK_ERR else 0
        self.locked = self.locked or self.good >= LOCK_N

    def confirm(self, lo: float, hi: float) -> None:
        """A reply that waited for the bus: its drive's tick lies in [lo, hi] (local s: the frame it
        waited behind began at lo). The fit's tick there keeps it fresh; none: nothing learned."""
        if self.locked and lo - LOCK_ERR <= self.time(self.index(lo - LOCK_ERR)) <= hi + LOCK_ERR:
            self.last = hi

    def known(self, tick: float, period: float, local: float) -> None:
        """Locked on a tick known otherwise (a machine booted before: its boot learned it)."""
        self.reset()
        self.phase, self.period, self.locked, self.last = tick, period, True, local
        self.n.append(0)
        self.x.append(0.0)

    def fresh(self, local: float) -> bool:
        return self.locked and local - self.last < STALE

    def index(self, local: float) -> int:
        """The first tick at or after `local`, counted from the anchor."""
        return math.ceil((local - self.phase) / self.period - 1e-9)

    def time(self, k: int) -> float:
        return self.phase + k * self.period
