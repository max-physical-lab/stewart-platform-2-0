"""The machine's response to one disturbance (host/disturb.py), from samples
of it: live, every SAMPLE (2 ms) of simulated time; in the battery
(the battery tool, removed in 92f2ebd1), every millisecond, its deviation taken from an undisturbed
run of the same seed.

A sample: t (s), the deviation (6: mm, deg; live the true pose less the
host's setpoint, the battery's the pose less the reference run's), the
drives' peak torque share since the last sample (|α|/ceiling, 1 =
saturated: balance/plant.py take_load), the firmware's fault (0x9D stall
trips, 0x3E tripped legs: fw_power.c), the ball (plate frame mm, or
None off the plate), and the true pose with `check(pose) -> in the motion
space`: the pose of the largest deviation so far is checked, at most every
CHECK_S and before the response is done (so the peak itself is). `check`
answers a bool, or a Future (the live session's: asked of its certify worker
(host/safety/certify.py), answered meanwhile): the response is done once settled and
every question is answered; one not answered in CHECK_WAIT_S of wall time (or failed) leaves `inSpace`
as far as it was told and `survived` None: unknown is not survived.

Metrics: peak deviation (mm: the translation's norm, deg: the largest
axis), the settle time (s from the disturbance's end to its last exit from
the band: max(BAND, 1.5 × the baseline before it); in Balance, `ball` =
(target, mm): the ball's band around its target instead, as
balance/scenarios.py settles; a load left on (a weight: t1 None) about the
deviation it comes to rest at, `offset`, its static sag; None until settled;
lifted (end_at), settled again from the lift), the
peak torque share and whether a drive saturated, the first fault, the
ball's fate (none: no ball at the start, kept, fell) and its farthest
distance from the plate center, and whether the pose stayed in the space.
`done`: settled for HOLD_S past the end, or TIMEOUT_S past it (settle None).
"""

from __future__ import annotations

import math
import time

import numpy as np

BAND = (0.1, 0.05)  # mm, deg
HOLD_S, TIMEOUT_S, CHECK_S = 0.5, 6.0, 1.0  # CHECK_S: a check costs ~25 ms (the live session's: on its certify worker)
CHECK_WAIT_S = 60.0  # WALL s a response waits for a check's answer (the worker building, or busy with a way out) before it is done, its space unknown


def size(dev) -> tuple[float, float]:
    """(mm, deg) of a deviation [x, y, z mm, roll, pitch, yaw deg]."""
    return math.sqrt(dev[0] ** 2 + dev[1] ** 2 + dev[2] ** 2), max(abs(dev[3]), abs(dev[4]), abs(dev[5]))


class Response:
    def __init__(self, t0: float, t1: float | None, baseline=(0.0, 0.0), ball: bool = False, settle_ball=None):
        """t0, t1: the disturbance's start and end (None: until removed, a weight: settled from t0);
        baseline: the deviation's peak (mm, deg) just before it; ball: one on the plate at t0;
        settle_ball: (target xy mm, band mm): settled is the ball's (Balance)."""
        self.t0, self.t1, self.settle_ball = t0, t1, settle_ball
        self.band = tuple(max(b, 1.5 * x) for b, x in zip(BAND, baseline, strict=True))
        self.peak, self.peak_t = [0.0, 0.0], None
        self.load, self.fault, self.space, self.pending = 0.0, None, None, None  # space None: not checked
        self.checking: list = []  # [(Future, wall time asked, pose)]: checks the certify worker has not answered
        self.unknown = False  # a check was never answered (timed out, failed): the space is not known
        self.ball, self.ball_max = ("kept" if ball else "none"), 0.0
        self.out_t = t0  # the last sample outside the band
        self.rest = None  # an open-ended load: the deviation it rests at (the band is about it)
        self.last_check, self.t, self.done = -math.inf, t0, False

    def __getstate__(self) -> dict:
        """A snapshot (host/snapshot.py) cannot hold a Future: the checks in flight are asked again once restored."""
        asked = [pose for _, _, pose in self.checking]
        pending = asked[0] if asked else self.pending
        return {**self.__dict__, "checking": [], "pending": pending, "last_check": -math.inf}

    def end_at(self, t: float) -> None:
        """The load comes off at t (an open-ended one: lifted): settled from there, open again."""
        self.t1, self.done, self.out_t = t, False, max(self.out_t, t)

    def close(self) -> None:
        """Ended where it stands (a weight replaced by another: what follows is the other's)."""
        if not self.done:
            self.done = True

    @property
    def end(self) -> float:
        return self.t0 if self.t1 is None else self.t1

    def sample(self, t: float, dev, load: float = 0.0, fault=None, ball=None, pose=None, check=None) -> None:
        if self.done:
            return
        self.t = t
        mm, deg = size(dev)
        if mm > self.peak[0] or deg > self.peak[1]:
            self.peak_t = t
            if pose is not None:
                self.pending = np.array(pose, float)
        self.peak = [max(self.peak[0], mm), max(self.peak[1], deg)]
        if self.settle_ball is not None:
            (cx, cy), band = self.settle_ball
            out = ball is None or math.hypot(ball[0] - cx, ball[1] - cy) > band
        elif self.t1 is None:  # about where it comes to rest: the band around the last deviation that held
            d = np.asarray(dev, float)
            moved = self.rest is None or size(d - self.rest)
            out = moved is True or moved[0] > self.band[0] or moved[1] > self.band[1]
            if out:
                self.rest = d
        else:
            out = mm > self.band[0] or deg > self.band[1]
        if out or t < self.end:
            self.out_t = t
        self.load = max(self.load, load)
        if fault and self.fault is None:
            self.fault = fault
        if self.ball == "kept":
            if ball is None:
                self.ball = "fell"
            else:
                self.ball_max = max(self.ball_max, math.hypot(ball[0], ball[1]))
        for item in list(self.checking):
            f, asked, _ = item
            late = time.monotonic() - asked >= CHECK_WAIT_S
            if f.done() or late:
                self.checking.remove(item)
                if f.done() and f.exception() is None:
                    self.space = self.space is not False and bool(f.result())
                else:
                    self.unknown = True
        settled = t - max(self.out_t, self.end) >= HOLD_S or t - self.end >= TIMEOUT_S
        if check is not None and self.pending is not None and (settled or t - self.last_check >= CHECK_S):
            got = check(self.pending)
            if hasattr(got, "done"):  # a Future
                self.checking.append((got, time.monotonic(), self.pending))
            else:
                self.space = self.space is not False and bool(got)
            self.pending, self.last_check = None, t
        self.done = settled and not self.checking

    @property
    def settle(self) -> float | None:
        """s from the end to the last band exit, once it has held HOLD_S; None: not (yet)."""
        if self.t - max(self.out_t, self.end) < HOLD_S:
            return None
        return max(0.0, self.out_t - self.end)

    def survived(self) -> bool | None:
        """No fault, the ball kept (if there was one), not out of the space, settled; None: that holds, but
        a check of the space was never answered (unknown)."""
        if self.fault is not None or self.ball == "fell" or self.space is False or self.settle is None:
            return False
        return None if self.unknown else True

    def metrics(self) -> dict:
        r = lambda x, n=4: None if x is None else round(float(x), n)
        return {"peakMm": r(self.peak[0]), "peakDeg": r(self.peak[1]), "peakT": r(self.peak_t and self.peak_t - self.t0),
                "settle": r(self.settle, 3), "load": r(self.load, 3), "saturated": self.load >= 0.999,
                "fault": self.fault, "ball": self.ball, "ballMaxMm": r(self.ball_max, 2), "inSpace": self.space,
                "offsetMm": None if self.rest is None else r(size(self.rest)[0]),
                "done": self.done, "survived": self.survived() if self.done else None}


def baseline(devs) -> tuple[float, float]:
    """The peak (mm, deg) of recent deviations (the window before a disturbance)."""
    if not len(devs):
        return 0.0, 0.0
    s = np.array([size(d) for d in devs])
    return float(s[:, 0].max()), float(s[:, 1].max())
