"""The truth off what the host believes: the quantities the real machine will be identified for, one at a time.

Each field moves the TRUTH (or the host's calibration) off the nominal the host plans with, so a sweep of one field is the
balancer's sensitivity to knowing it wrong (evals/scenarios.py `run(perturb=…)`, the calibration list in docs/balance-limits.md):

  kp kv td j0    × the servo's gains, delay and rotor inertia (the plant; the host's lag and model keep the nominal)
  side tilt ring × the springs the plate stands on past the encoders (plant/sway.py): sideways, tilt, and the damping of both
  ball_k         × the ball's inertia ratio k (the host's balancer keeps the nominal), ball_mass × its mass, roll × its rolling resistance
  cam_mm cam_deg the host's camera calibration: its eye shifted along the plate's x (mm), its axis tilted about its right axis (deg)
  stamp_ms       the camera's exposure stamps off by this much (the host's clock against the camera's)
  lash_known     1: the host knows the true beta (an oracle, not an identified value): its trim target carries the offset (host/session/host.py use_ik)
  lash           every drive's backlash beta (deg; kin/lash.py): the plant has it (each encoder reads its crank less beta/2 on its load's side),
                 the host plans through CAD's legs and does not know it: the machine as it is today (12-01: 0.69-1.24 deg a leg by the controlled sweep, 0.77-2.14 by the main fit: docs/geometric-identification.md)
  magnets        1: the drives' magnets are drawn (as a real machine's are) whatever the backlash; `lash=…` sets it, 0 deg included, so a lash sweep's
                 baseline is the same machine as its rows and only the lash varies (#458); a run that names no lash keeps the plant's magnets (all 0)
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, fields, replace

import numpy as np

from hw.ball import Ball
from hw.camera import Camera


@dataclass(frozen=True)
class Perturb:
    kp: float = 1.0
    kv: float = 1.0
    td: float = 1.0
    j0: float = 1.0
    side: float = 1.0
    tilt: float = 1.0
    ring: float = 1.0
    ball_k: float = 1.0
    ball_mass: float = 1.0
    roll: float = 1.0
    cam_mm: float = 0.0
    cam_deg: float = 0.0
    stamp_ms: float = 0.0
    lash: float = 0.0
    lash_known: float = 0.0  # 1: the host knows the backlash (its trim target carries the offset, host/session/host.py use_ik): the compensated machine
    magnets: float = 0.0  # 1: magnets drawn with no backlash too (`parse` sets it for any `lash=`: the sweep's 0 row has the lash rows' magnets)


def parse(text: str) -> Perturb:
    """'kp=1.2,td=1.5' -> Perturb (an unknown field is refused)."""
    out = {}
    for kv in (x for x in text.split(",") if x):
        k, v = kv.split("=")
        if k not in {f.name for f in fields(Perturb)}:
            raise ValueError(f"{k!r}: not a Perturb field ({', '.join(f.name for f in fields(Perturb))})")
        out[k] = float(v)
    lash, known = out.get("lash", 0.0), out.get("lash_known", 0.0)
    if not (math.isfinite(lash) and lash >= 0):
        raise ValueError(f"lash={lash}: a backlash is finite and >= 0 deg (kin/lash.py)")
    if known not in (0.0, 1.0):
        raise ValueError(f"lash_known={known}: 0 or 1")
    if known and not lash:
        raise ValueError("lash_known=1 needs lash > 0: there is no backlash for the host to know")
    if "lash" in out:
        out.setdefault(
            "magnets", 1.0
        )  # a sweep of lash is one machine whose backlash varies: the 0 row has the same magnets as the others
    return Perturb(**out)


def truth_ball(ball: Ball, pt: Perturb) -> Ball:
    """The ball the plant has (the nominal itself when nothing moved: the plant certifies caps for a ball of BALLS)."""
    if (pt.ball_k, pt.ball_mass, pt.roll) == (1.0, 1.0, 1.0):
        return ball
    return replace(
        ball,
        k=ball.k * pt.ball_k,
        mass=ball.mass * pt.ball_mass,
        roll=ball.roll * pt.roll,
        roll_s=ball.roll_s * pt.roll,
    )


def plant_kwargs(pt: Perturb) -> dict:
    """Plant(**) for the truth's backlash: CAD's legs with beta on every drive; nothing when none."""
    if not pt.lash:
        return {}
    return {"lash": np.full(6, math.radians(pt.lash))}


def apply_plant(plant, pt: Perturb) -> None:
    """The drives the plant has (at rest at pose 0)."""
    from plant.whatif import set_servo, set_sway  # lazy: defers mujoco/numba

    if (pt.kp, pt.kv, pt.td) != (1.0, 1.0, 1.0):
        set_servo(plant, pt.kp, pt.kv, pt.td)
    if pt.j0 != 1.0:
        plant.set_j0(plant.j0 * pt.j0)
    if (pt.side, pt.tilt, pt.ring) != (1.0, 1.0, 1.0):
        set_sway(plant, pt.side, pt.tilt, pt.ring)


def host_camera(cam: Camera, pt: Perturb) -> Camera:
    """The camera the host believes it has: `cam` (the truth's) off by the calibration error."""
    if not (pt.cam_mm or pt.cam_deg):
        return cam
    c = copy.copy(cam)
    c.eye = cam.eye + np.array([pt.cam_mm, 0.0, 0.0])
    a = math.radians(pt.cam_deg)
    c.dir = math.cos(a) * cam.dir + math.sin(a) * cam.up
    c.up = math.cos(a) * cam.up - math.sin(a) * cam.dir
    return c


def tilt_cap(plant, nominal: Ball) -> float | None:
    """The plant's certified tilt cap (deg) for the nominal ball: a perturbed ball is not one of BALLS, so the cap
    the host plans with is the nominal's (certified about its pivot, control/envelope.py)."""
    truth = plant.ball
    plant.ball = nominal
    try:
        return plant.tilt_cap
    finally:
        plant.ball = truth


def draw_magnets(plant, pt: Perturb, seed: int) -> None:
    """With a backlash, or `magnets` (any `lash=` of --perturb, 0 included), the drives' magnets are drawn as a real machine's are: a plant's are all 0,
    which parks pose 0's encoders on the single-turn wrap, where a backlash's offset (or any tiny negative landing) flips a homing turn and the plate
    flies off (issue 306). A lash sweep's 0 row has them too, so it differs from the lash rows by the lash alone (#458). A run that names no lash: as
    it is (the documented baselines keep their numbers)."""
    if pt.lash or pt.magnets:
        for dv, a in zip(plant.drives, np.random.default_rng(seed).uniform(0, 2 * math.pi, 6), strict=True):
            dv.abs0 = float(a)
