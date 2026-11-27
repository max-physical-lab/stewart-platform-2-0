"""Return's aim inside the success zone (mm, world): when the target itself does not plan, an aim within spec.zone.

Return succeeds when the ball lands within the zone (docs/return.md §0: 300 mm); where the target's own
strike is out of the envelope a point inside the zone often is not (§6.4: the nominal plannable cells 0.44 →
0.57). A plan costs ~5 ms failing, ~8 ms succeeding (§6.4 end), so the search is spread over the flight's
frames: at most BUDGET plans a replan (the target, the aim held, then the queue's), at most MAX a flight, from a
queue built when the flight starts: rings of RING mm out to the zone (nearest first; the aim nearer the
target is the likelier landing inside it), ANGLES each, ordered from the direction toward the flight's natural landing (`natural`:
the bounce off the waiting plate; the aims of returning/zone.py's cells that plan point that way) by the angle
from it. An aim that plans is held for the flight, but every replan tries the target first (`_aimed`).
A mixin of host/returner.py Return.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from .units import G_MM

RINGS = (150.0, 200.0, 100.0, 250.0, 50.0, 300.0)  # mm off the target (for a 300 mm zone; scaled to others)
ANGLES = 8
FIRST = 3  # directions tried on every middle ring first
BUDGET = 2  # plans a replan may try, the target and the aim held included (~5–8 ms each; plan_delay 15 ms: off the
# tick, oscar, 3–4 a frame came back late 176 times in 90 throws, 2 without the zone)
PER_TOLD = 8  # at a told launch (once a flight, off the frames: Return.expect)
MAX = 48  # a flight's


def natural(p, v, top_z: float, r: float, e: float) -> np.ndarray:
    """Where the ball (p mm, v mm/s; no drag) lands back at the plate top's height after bouncing off the plate
    waiting level at it (restitution e, no friction): the landing that needs no strike (xy, world mm)."""
    g = G_MM
    z0, vz = float(p[2]) - top_z - r, float(v[2])
    t_c = (vz + np.sqrt(max(vz * vz + 2 * g * max(z0, 0.0), 0.0))) / g
    vzc = abs(vz - g * t_c)
    return np.asarray(p, float)[:2] + np.asarray(v, float)[:2] * (t_c + 2 * e * vzc / g)


def queue(target, toward, zone: float) -> list[np.ndarray]:
    """The candidate offsets (mm, world xy; z 0) of a target's zone, in the order they are tried: the rings by
    RINGS' preference (a landing spread σ ~70 mm keeps P(in a 300 mm zone) ≥ 0.9 aiming up to ~200 mm off, and a
    wider ring has more room: the middle rings first), the FIRST directions nearest `toward` (xy: the natural
    landing, the strike that deflects least: returning/zone.py's cells convert that way) across those rings,
    then every other direction, then the rest of the rings."""
    r = np.asarray(toward, float)[:2] - np.asarray(target, float)[:2]
    a0 = float(np.arctan2(r[1], r[0])) if np.hypot(*r) > 1e-9 else 0.0
    steps = sorted(range(-(ANGLES // 2) + 1, ANGLES // 2 + 1), key=lambda k: (abs(k), k))  # 0, −1, 1, −2, 2 …
    rings = [x * zone / 300.0 for x in RINGS]
    order = [(k, rho) for k in steps[:FIRST] for rho in rings[:4]] + [(k, rho) for k in steps[FIRST:] for rho in rings[:4]] \
        + [(k, rho) for k in steps for rho in rings[4:]]
    return [np.array([rho * np.cos(a0 + 2 * np.pi * k / ANGLES), rho * np.sin(a0 + 2 * np.pi * k / ANGLES), 0.0])
            for k, rho in order][:MAX]


class ZoneAim:
    target: np.ndarray
    planner: Any
    cam: Any
    ball: Any
    z_b: float

    def _zone_reset(self, flight=None) -> None:
        """A new flight (or none): the target itself, the queue rebuilt on the first failure."""
        self.aim, self.zone_q, self.zone_flight = np.zeros(3), None, flight
        self._at(self.aim)

    def _at(self, aim) -> None:
        self.planner.T = self.target + aim

    def _aimed(self, zone: float, plan, p, v, budget: int = BUDGET) -> tuple:
        """A replan: at the target itself whenever it plans (an aim off it costs landings: a better estimate often
        brings the target back, bench Z3 at 13f8454 lost 0.032 holding the aim), else at the aim held, else the
        zone's next aims."""
        if self.aim.any():  # (the planner's target set here each time: off the tick, the tick thread's is not the worker's)
            self._at(np.zeros(3))
            new, info = plan()
            if new is not None:
                self.aim = np.zeros(3)
                return new, info
            budget -= 1
        self._at(self.aim)
        new, info = plan()
        return (new, info) if new is not None else self._zone(zone, plan, p, v, budget - 1)

    def _zone(self, zone: float, plan, p, v, per: int) -> tuple:
        """After the plan at the current aim failed: up to `per` aims of the zone's queue, `plan()` each ->
        (strike, info) of the first that plans (the aim kept for the flight), else (None, the last info)."""
        if self.zone_q is None:  # toward the natural landing of the flight as estimated now
            top = self.cam.center[2] + self.z_b + self.cam.plate_top
            e = float(self.planner.law.e(abs(float(v[2])) * 1e-3))
            self.zone_q = queue(self.target, natural(p, v, top, self.ball.radius * 1e3, e), zone)
        new, info = None, {}
        for _ in range(per):
            if not self.zone_q:
                break
            off = self.zone_q.pop(0)
            self._at(off)
            self.zone_tried += 1
            new, info = plan()
            if new is not None:
                self.aim = off
                return new, info
        self._at(self.aim)
        return None, info
