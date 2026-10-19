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

import numpy as np

from balance.drive import REPLY_PROC
from balance import usblink
from balance.f5slots import CNT, OFF, SEEN, T0
from balance.tickfit import LOCK_ERR, LOCK_N, LOST, SPAN, STALE, WINDOW, Tick, TickBank  # noqa: F401 (the Tick's: re-exported)

RISE = 200e-6  # s per s the clock offset may rise (≥ 2 × the host's and the G474's crystals' drift)
QUAD = 2.5e-3  # s past the newest frame extrapolated on the quadratic (two host ticks)
HOLD = 25e-3  # s past the newest frame extrapolated at its velocity; held after
REPLY_C = REPLY_PROC  # s from a drive's tick to its reply's first bit (the drive model's, 0.167; g474-delivery.md §4.6)


class Playout:
    def __init__(self, pl: np.ndarray | None = None):
        """`pl`: its frames, as the plant's kernel reads and writes them (balance/f5slots.py PL: count,
        off, seen, tags, crank rows; the USB link's frames put there: balance/usblink.py); alone: its own."""
        self.pl = pl
        if pl is not None:
            pl[CNT], pl[OFF], pl[SEEN] = 0, math.nan, -math.inf

    off = property(lambda s: math.nan if s.pl is None else float(s.pl[OFF]))  # s: G474 local − host time, least latency in it
    seen = property(lambda s: -math.inf if s.pl is None else float(s.pl[SEEN]))  # local s of the last frame

    @property
    def f(self) -> list:
        """The frames (up to three, oldest first): (tag host s, q crank rad)."""
        pl = self.pl
        if pl is None:
            return []
        n, r = (len(pl) - T0 - 3) // 3, T0 + 3
        return [(float(pl[T0 + k]), pl[r + k * n:r + (k + 1) * n]) for k in range(int(pl[CNT]))]

    def reset(self) -> None:
        """Forget the frames (a target set by the firmware itself: hold, enable)."""
        if self.pl is not None:
            self.pl[CNT] = 0

    def put(self, local: float, tag: float, q) -> None:
        q = np.asarray(q, float)
        if self.pl is None:
            self.pl = np.zeros(T0 + 3 + 3 * len(q))
            self.pl[OFF], self.pl[SEEN] = math.nan, -math.inf
        usblink.put_play(self.pl, float(local), float(tag), q, RISE)

    def __bool__(self) -> bool:
        return self.pl is not None and bool(self.pl[CNT] > 0)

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
            return q2.copy(), np.zeros_like(q2)
        if len(f) == 2:
            t1, q1 = f[0]
            qd = (q2 - q1) / (t2 - t1)
            return q2 + qd * (h - t2), qd
        (t0, q0), (t1, q1) = f[0], f[1]
        # Newton form through (t0, q0), (t1, q1), (t2, q2)
        d01, d12 = (q1 - q0) / (t1 - t0), (q2 - q1) / (t2 - t1)
        c = (d12 - d01) / (t2 - t0)
        return q2 + d12 * (h - t2) + c * (h - t2) * (h - t1), d12 + c * (2 * h - t1 - t2)
