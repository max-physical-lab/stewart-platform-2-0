"""Anchoring the shadow to the real machine by a servo pull (docs/unify-plan/05 §8.2, P2.4b). There is no API that places a
Plant at given crank angles (balance/plant.py is in the signed closure; Plant.restore needs the drives off), so the shadow is
driven there the way the real one would be: its tape host sends, instead of the real TARGETs, a min-jerk path from its own
encoder reading to the real one's (PULL_S) and holds it (HOLD_S), through the public SimMachine.send only. Encoder frame
throughout: what goes down the wire. The plant's clock runs PULL_S + HOLD_S while the link's stands still (the engine adds
that to its shift). When: every `every` s (`window`), or only at the start, after `lost` and power changes (`free`); the real
machine on and still (all legs' |q̇| < STILL), deferred at most DEFER s, then forced (marked `moving`)."""

from __future__ import annotations

import numpy as np

PULL_S, HOLD_S = 0.15, 0.05  # s: the min-jerk path, the hold at its end
SETTLE_S = 0.1  # link s after an anchor its readings are masked (`settle`)
STILL = 0.5  # rad/s: the real legs' rates under which an anchor may start
DEFER = 2.0  # s an anchor waits for a still machine before it is forced


def min_jerk(q0, q1, s: float) -> np.ndarray:
    """The min-jerk path from q0 to q1 at s ∈ [0, 1] (clipped)."""
    s = min(1.0, max(0.0, s))
    return np.asarray(q0, float) + (np.asarray(q1, float) - np.asarray(q0, float)) * (10 * s**3 - 15 * s**4 + 6 * s**5)


class Pull:
    """The tape host's path while anchoring: plant time t → encoder angles, from `q_from` at t0 to `q_to`, then held."""

    def __init__(self, t0: float, q_from, q_to):
        self.t0, self.q_from, self.q_to = t0, np.asarray(q_from, float), np.asarray(q_to, float)
        self.end = t0 + PULL_S + HOLD_S

    def __call__(self, t: float) -> np.ndarray:
        return min_jerk(self.q_from, self.q_to, (t - self.t0) / PULL_S)


class Anchors:
    """When the next anchor is due (link time). `want(t, why)`: one now; `due(t, still)`: whether to start one."""

    def __init__(self, mode: str = "window", every: float = 2.0):
        if mode not in ("window", "free"):
            raise ValueError(f"anchor mode {mode!r}: window or free")
        self.mode, self.every = mode, every
        self.asked: float | None = None  # link s an anchor was asked at (None: none asked)
        self.last: float | None = None  # link s of the last anchor
        self.moving = False  # the last one was forced on a moving machine
        self.why: str | None = None

    def want(self, t: float, why: str) -> None:
        if self.asked is None:
            self.asked, self.why = t, why

    def due(self, t: float, still: bool) -> bool:
        """Whether an anchor starts at link time t (`still`: the real machine on, its qok whole and its legs slow)."""
        if self.mode == "window" and self.asked is None and (self.last is None or t - self.last >= self.every):
            self.want(t, "window")
        if self.asked is None:
            return False
        if still or t - self.asked >= DEFER:
            self.moving, self.asked, self.last = not still, None, t
            return True
        return False

    def settling(self, t: float) -> bool:
        return self.last is not None and t - self.last < SETTLE_S

    def block(self, t: float) -> dict | None:
        return None if self.last is None else {"t": self.last, "age_s": t - self.last, "mode": self.mode, "moving": self.moving}
