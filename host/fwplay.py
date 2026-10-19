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
from balance.tickfit import LOCK_ERR, LOCK_N, LOST, SPAN, STALE, WINDOW, Tick, TickBank  # noqa: F401 (the Tick's: re-exported)

RISE = 200e-6  # s per s the clock offset may rise (≥ 2 × the host's and the G474's crystals' drift)
QUAD = 2.5e-3  # s past the newest frame extrapolated on the quadratic (two host ticks)
HOLD = 25e-3  # s past the newest frame extrapolated at its velocity; held after
REPLY_C = REPLY_PROC  # s from a drive's tick to its reply's first bit (the drive model's, 0.167; g474-delivery.md §4.6)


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
