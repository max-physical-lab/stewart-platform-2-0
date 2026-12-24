"""How fast the ball can go round a path before a bound of the machine or of our own rules ends it, from first principles (nothing is run): the table of
docs/balance-limits.md 〈路線跟隨〉, by which the top levels of mode F are set (control/balltests.py).

    uv run python -m evals.pathlimits [--ball tennis] [--ctl k=v,...]

A path asks an acceleration of the ball, which is a tilt of the plate, and the cranks turn as the tilt does (the host's own IK). For each shape and
size, the ball's fastest speed on the shortest lap that keeps within each bound; none where the cone ends it before the bound does:

    machine   the tilt cone the plate is certified in; the grip of the ball (past it the ball slides and no longer rolls); the speed of the motors; the crank
              acceleration, under which no tooth skips (host/safety/accel.py A_PLAN)
    ours      how fast the law lets the tilt turn, and how fast that may change (control/feasible.py, its `share` of the crank acceleration); the crank
              speed at which the board's longest frame would read as a jump (rtcore tag_grid.rs V_G)"""

from __future__ import annotations

import argparse
import math
from dataclasses import replace

import numpy as np

from control.balancer import Balancer, ControlSpec, overrides
from control.ctlkernel import tilt_poses
from control.reference import path
from core.units import G_MM
from host.rules.dynamics import model_for
from host.safety.accel import A_PLAN
from hw.ball import BALLS, BENCH
from kin.crank import CrankIK
from plant.ballbody import pivot
from plant.plant import Plant

SIZES = {"circle": (60.0, 80.0, 100.0), "figure8": (60.0, 80.0, 100.0)}  # mm
BOARD_DEG_S = 74.3  # rtcore/crates/sp2-core/src/tag_grid.rs V_G
LAPS = 0.3, 10.0  # s: the cone is passed at the first of them, and every bound kept at the last
CONE = "tilt cone"
SAMPLES = 720  # a lap


class Bench:
    """The law bound to the machine's cranks for the ball named, and how much of each bound a lap uses."""

    def __init__(self, ball: str, spec: ControlSpec):
        plant = Plant(ball)
        assert plant.tilt_cap is not None
        self.ball, self.home, self.ik = BALLS[ball], plant.home, CrankIK(plant.rig)
        self.law = Balancer(self.ball.k, pivot(plant), plant.tilt_cap, spec)
        self.v_max = float(model_for(plant.rig).crank_speed_max)
        self.law.bound(self.ik, self.home, A_PLAN, self.v_max)

    def uses(self, shape: str, size: float, lap: float) -> tuple[float, dict[str, float]]:
        """Of a lap at full size: the ball's fastest speed (mm/s), and of each bound the part it uses (1: all of it); past the cone of that alone."""
        law, dt = self.law, lap / SAMPLES
        assert law.limits is not None
        whole = path(shape, size, lap, 1e-3, 100 * lap)
        _, v, a = whole.at(50 * lap + np.arange(-3, SAMPLES + 3) * dt)
        w = np.gradient(a, dt, axis=0)
        speed, tilt, rate, change = (np.hypot(x[:, 0], x[:, 1])[3:-3] for x in (v, a, w, np.gradient(w, dt, axis=0)))
        cone = float(tilt.max()) / law.a_cap
        if cone > 1:
            return float(speed.max()), {CONE: cone}
        poses = np.empty((len(a), 6))
        tilt_poses(np.ascontiguousarray(a), float(law.k), float(law.cone), np.ascontiguousarray(law.c), poses)
        q = np.degrees(self.ik.reach_many(self.home + poses)[0])
        turn = float(np.abs(np.gradient(q, dt, axis=0))[3:-3].max())
        return float(speed.max()), {
            CONE: cone,
            "grip": self._grip(float(tilt.max())),
            "motor speed": turn / self.v_max,
            "crank acceleration": float(np.abs(np.diff(q, 2, axis=0)).max()) / dt**2 / A_PLAN,
            "tilt rate": max(float(w) / law.limits.rate_at(a, 0.0) for w, a in zip(rate, tilt, strict=True)),
            "change of the tilt rate": float(change.max()) / law.dw,
            "board's jump guard": turn / BOARD_DEG_S,
        }

    def _grip(self, a: float) -> float:
        """The part of the ball's static friction that rolling at `a` mm/s² takes: the plate turns the ball by it, k/(1 + k) of the weight's pull."""
        sin = min(1.0, a * (1 + self.ball.k) / G_MM)
        return self.ball.k / (1 + self.ball.k) * sin / math.sqrt(1 - min(sin, 0.999) ** 2) / self.ball.mu_s

    def fastest(self, shape: str, size: float) -> dict[str, tuple[float, float] | None]:
        """By bound (s, mm/s): the shortest lap that keeps within it, and the ball's fastest speed on it. None: the cone ends it first."""
        cone = self._shortest(shape, size, CONE, LAPS[0])
        out: dict[str, tuple[float, float] | None] = {}
        for bound, part in self.uses(shape, size, cone)[1].items():
            lap = cone if part <= 1 else self._shortest(shape, size, bound, cone)
            out[bound] = (lap, self.uses(shape, size, lap)[0]) if part > 1 or bound == CONE else None
        return out

    def _shortest(self, shape: str, size: float, bound: str, passed: float) -> float:
        """The shortest lap (s) that keeps within `bound`, longer than one at which it is `passed`."""
        lo, hi = passed, LAPS[1]
        while hi - lo > 1e-3:
            mid = (lo + hi) / 2
            lo, hi = (lo, mid) if self.uses(shape, size, mid)[1].get(bound, math.inf) <= 1 else (mid, hi)
        return hi


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ball", default=BENCH, choices=sorted(BALLS))
    ap.add_argument("--ctl", default="", help="ControlSpec overrides, k=v,k=v")
    a = ap.parse_args(argv)
    bench = Bench(a.ball, replace(ControlSpec(), **overrides(a.ctl)))
    never: set[str] | None = None
    for shape, sizes in SIZES.items():
        for size in sizes:
            ends = bench.fastest(shape, size)
            first = sorted((x[1], x[0], bound) for bound, x in ends.items() if x is not None)
            print(f"{shape} {size:g} mm: " + ", ".join(f"{b} {v:.0f} mm/s ({lap:.2f} s a lap)" for v, lap, b in first))
            past = {bound for bound, x in ends.items() if x is None}
            never = past if never is None else never & past
    print("never before the cone: " + ", ".join(sorted(never or ())))


if __name__ == "__main__":
    main()
