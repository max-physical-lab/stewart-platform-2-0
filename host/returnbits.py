"""Return's small parts (host/returner.py imports them): the glide home, the spec, the aim point, a pose in scalars."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from balance.camera import Camera
from catching.stroke import LAG


class _Glide:
    """Minimum-jerk pose-space move a -> b (mm, deg), drive-slow: the way home without a planner (automodes gives one)."""

    def __init__(self, a, b):
        self.a, self.d = np.asarray(a, float), np.asarray(b, float) - np.asarray(a, float)
        self.T = max(0.5, 1.875 * np.linalg.norm(self.d[:3]) / 150.0, 1.875 * np.abs(self.d[3:]).max() / 40.0)

    def __call__(self, t: float) -> np.ndarray:
        x = min(max(t / self.T, 0.0), 1.0)
        return self.a + self.d * (x ** 3 * (10 - 15 * x + 6 * x * x))


@dataclass(frozen=True)
class ReturnSpec:
    n_min: int = 4  # frames of a flight before it is planned
    sigma_vz: float = 150.0  # mm/s (docs/return.md §6.2: +3 % hits at 120/150 vs 80, no landing-error cost)
    commit: float = 0.03  # s: no replan once the contact is closer (its window's half and a frame)
    every: float = 0.03  # s between replans of a flight (a plan ~10 ms: the live RTF), and the last frame before the commit
    plan_delay: float = 0.015  # s from a frame's arrival to its plan in force (the planner: ~9 ms on oscar)
    early_delay: float = 0.03  # s from a told launch to its plan in force (`expect`: up to 1 + PER_TOLD plans, ≤ 20 ms on oscar)
    lag: float = LAG  # s: setpoint ahead of the plan (catching/stroke.py)
    rise: float = 0.5  # s from where it starts to the wait pose
    learn: bool = True  # κ from the contacts seen (returning/restitution.py)
    level: bool = True  # the plate's level error from the contacts seen (host/level.py), the host's trim ramped while waiting
    zone: float = 300.0  # mm: when the target does not plan, an aim within this of it (host/retzone.py; 0: the target only)
    early: bool = True  # plan on a known launch (`expect`) when the camera would see it too late (returning/early.py)


SPEC = ReturnSpec()


class ReturnOff:
    """What catching/offtick.py needs to plan Return off the tick thread (`offtick(Return)`): the tick thread's own
    state, not sent (the filter, the learners, the way home: a lambda); a pending plan takes over paths and strike;
    the planner's target is set by every replan (host/retzone.py `_aimed`), so the worker's is not taken back (its
    law and σ are the learner's, which the tick thread updates meanwhile)."""

    OFF_KEEP = frozenset({"flight", "stats", "past", "seen", "_off", "frames", "contacts", "level", "kappa", "approach",
                          "glide", "held", "came", "early", "learn_out"})
    OFF_TAKES = (("pending", ("paths", "strike")),)
    OFF_LOCAL = ("planner",)

    @staticmethod
    def off_promoted(state: dict) -> dict:
        """catching/offwire.py promoted: the pending plan in force now."""
        if state.get("pending") is None:
            return {}
        _, paths, strike = state["pending"]
        return {"paths": paths, "strike": strike, "pending": None}

    def off_started(self) -> None:
        """The contact fits' worker (host/retlearn.py), its modules loaded before the first contact."""
        from catching.offwire import warm_calls  # noqa: PLC0415

        warm_calls()

    def _told(self, t: float, p, v) -> bool | None:
        """A told launch off the tick (host/returner.py `_early` in the planner worker, catching/offtick.py): known at
        once only in "proc"; dropped busy, late or stale, it is counted (stats["lost"]["_early"])."""
        before = self.__dict__.get("pending")
        self._call("_early", t, t + self.spec.early_delay, (t, p, v))  # pyright: ignore[reportAttributeAccessIssue]
        return self.__dict__.get("pending") is not before if self._off["mode"] == "proc" else None  # pyright: ignore[reportAttributeAccessIssue]

    @staticmethod
    def off_warm() -> None:
        from returning.plan import warm  # noqa: PLC0415

        warm()


def target_of(cam: Camera, z_b: float, distance: float, azimuth: float, height: float = 0.0) -> np.ndarray:
    """World mm: `distance` mm from the machine's axis toward `azimuth` deg, `height` mm above the plate top
    at home (the sheets' z_b)."""
    a = np.radians(azimuth)
    return cam.center + np.array([distance * np.cos(a), distance * np.sin(a), z_b + cam.plate_top + height])


def _pose(z_b: float, a: float, b: float, s: float) -> np.ndarray:
    """returning/limits.py sheet_pose_ab for one pose, in scalars (every tick: the numpy one is ~30 µs)."""
    th = math.radians(math.hypot(a, b))
    sc = math.sin(th) / th if th > 1e-12 else 1.0
    nx, ny, nz = sc * math.radians(a), sc * math.radians(b), math.cos(th)
    pitch = math.asin(nx)
    roll = math.asin(max(-1.0, min(1.0, -ny / math.cos(pitch))))
    return np.array([s * nx, s * ny, z_b + s * nz, math.degrees(roll), math.degrees(pitch), 0.0])
