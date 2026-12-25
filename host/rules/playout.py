"""The stream's targets played back a little late, as a polyline (#390): what the stream filter's spring pulls toward
(host/rules/setpoint.py StreamFilter.set and _aim).

The page sends a staircase: a drag once a frame (~17 ms), the slider and the gesture ~33 ms apart (web/control/drag.js,
web/control/target.js, web/control/disturb/gpacer.js), jittered, handed to the filter after the wall's walk (1-20 ms,
host/served/realwall.py). Taken as steps, each jumps the spring's acceleration by ωn²·Δr: the commanded crank's ripple grows as ωn².
Played back the way a networked game renders its snapshots (a playout clock a delay D behind the host's, the targets linearly
interpolated on it in the time they arrived), the spring sees a line through them. Offline (design/motion/2026-12-05-stream/kinks.jsonl,
interp_arr: the arrivals interpolated one nominal spacing late) the ripple at ωn 50 fell 254 → 94 deg/s² on a drag and 419 → 57 on
the slider, for 9-16 ms more lag.

D is the median of the last GAPS spacings and one tick (at most `hold`, HOLD_MAX): the host knows no sender's cadence and finds it;
a target is stamped at the last tick before it came (the filter's clock, StreamFilter.last), so at D the median alone the clock reaches
the newest a tick before the next is taken and holds there, a kink every spacing. A larger margin is less ripple for more lag, a
trade ωn already makes, so the margin is that one tick. With it the filter matches the arrivals interpolated on the sender's own
nominal spacing, which the host does not know (kinks.jsonl interp_arr: drag at ωn 50 rippled 94 there, 79 here; 1-2 ms more lag). The playout clock
chases t − D at a rate within 1 ± WARP (a change of D never jumps the target, it bends its speed a little), so it plays the line late by D.
A target that comes after the clock has run past the newest one (a pause, a late arrival) starts its segment where the clock holds, so
the line stays continuous. Several in one tick: the latest stands for them. A target that comes less than BUNCH spacings after the one
before was held up behind it (the wall's walk, the socket: a sender's targets reach the host in order, so a late one bunches the next
up against it): it is stamped BUNCH spacings after that one, not at its arrival, so its segment is not the near-vertical step a tick
apart arrivals would make.
"""

from __future__ import annotations

from collections import deque

import numpy as np

from host.base.rate import HOST_HZ

# s: the longest delay. The slowest sender's cadence is 33 ms; a longer gap is a pause, not the cadence (1.5 times it), and a target
# after a pause is played late by at most this
HOLD_MAX = 0.05
GAPS = 8  # spacings the delay is the median of (~0.13 s of a drag, ~0.27 s of the slider): one odd spacing does not move it
WARP = 0.25  # the playout clock's rate is within 1 ± this: catching up a changed delay bends the line's speed by at most a quarter
SLEW = 0.1  # s: the playout clock closes its distance to t − D at (distance / SLEW) of extra rate (within WARP)
# spacings: the least a target's stamp follows the last one's. Stamped at their arrival, a target handed over a tick after the one
# before stepped the line at 13 times the hand's speed (20 ms of in-order jitter on a 60 Hz drag); at half a spacing its segment is at
# most twice the hand's. Half, not the whole: at most half the spacings are shorter than their median, so the stamps never drift ahead of
# the arrivals (at the whole, spacings a tick under the median pushed every stamp a tick later than the last)
BUNCH = 0.5


class Playout:
    """The targets taken (take), the polyline's point at host time t (at)."""

    def __init__(self, hold: float = HOLD_MAX):
        self.hold = hold
        self.pts: list[tuple[float, np.ndarray]] = []  # (playout time, pose): the line from the clock's segment on
        self.gaps: deque[float] = deque(maxlen=GAPS)
        self.seen = -np.inf  # host time the last target arrived
        self.t = -np.inf  # the playout clock

    def spacing(self) -> float:
        """s: the senders' spacing found (the median of the last GAPS; 0 before one is seen)."""
        return float(np.median(self.gaps)) if self.gaps else 0.0

    def delay(self) -> float:
        return min(self.hold, self.spacing() + 1 / HOST_HZ) if self.gaps else self.hold

    def take(self, now: float, pose: np.ndarray, aim: np.ndarray) -> None:
        """A new target at host time `now`; `aim`: the spring's target now (where the line starts when nothing is playing)."""
        if self.pts and now <= self.seen:  # in the tick of the last one: it stands for both
            self.pts[-1] = (self.pts[-1][0], pose)
            return
        gap, self.seen = now - self.seen, now
        if not self.pts:
            self.t = now - self.delay()
            self.pts = [(self.t, aim.copy()), (now, pose)]
            return
        if gap <= self.hold:
            self.gaps.append(gap)
        if (
            self.t > self.pts[-1][0]
        ):  # the clock has run past the newest (a pause, a late arrival): the segment starts where it holds
            self.pts.append((self.t, self.pts[-1][1]))
        self.pts.append((max(now, self.pts[-1][0] + BUNCH * self.spacing()), pose))

    def at(self, t: float, h: float) -> np.ndarray | None:
        """The line's point once the clock has moved one step of h s at host time t; None: nothing taken."""
        if not self.pts:
            return None
        err = (t - self.delay()) - (
            self.t + h
        )  # (where a step at rate 1 would leave it: at rate 1 it then sits at t − D)
        self.t += h * (1.0 + min(WARP, max(-WARP, err / SLEW)))
        while len(self.pts) > 1 and self.pts[1][0] <= self.t:
            self.pts.pop(0)
        if len(self.pts) == 1:
            return self.pts[0][1]
        (t0, p0), (t1, p1) = self.pts[0], self.pts[1]
        return p0 + (p1 - p0) * max(0.0, (self.t - t0) / (t1 - t0))

    def clear(self) -> None:
        """Nothing playing: the next target's line starts at the spring's target then (the spacings are kept)."""
        self.pts.clear()
