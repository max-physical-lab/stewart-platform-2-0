"""A released platform: the plant with drives let go, recorded until it rests.

The plant is placed at rest at a pose (space/trajectory.place: the IK,
walked from pose zero on each leg's crank branch), its drives
released there, or some of them: the others enabled where they stand, so
they hold (F3, as a drive does). `fall` steps the plant and keeps
a sample whenever the plate or a crank tip has moved PATH since the last
one, and stops once every speed has stayed under REST for REST_S (or at
t_max). The released shafts are free (balance/params.py: DETENT and FRICTION
are placeholders at 0, the worst case), so the platform comes to rest only
on its stops: the R1 ranges and the declared contact proxies.
Units: mm, deg, s (the plant's API).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import mujoco
import numpy as np

from .plant import MM, Plant

PATH = (0.5, 0.25)  # mm of plate or crank-tip travel, deg of plate turn: a new sample
REST = (1.0, 0.5)  # mm/s (plate, crank tips), deg/s (plate): at rest below these
REST_S = 0.1  # s at rest to stop
CHUNK = 20  # plant steps between looks (2 ms)


def put(plant: Plant, at: dict) -> None:
    """A plant whose drives are all disabled, at rest at a placement (space/trajectory.place)."""
    if not at["ok"]:
        raise ValueError(f"no placement: legs {at['legs']} out of reach")
    if any(dv.enabled for dv in plant.drives):
        raise ValueError("place only an unpowered plant: an enabled drive holds its own target")
    m, qpos = plant.m, plant.d.qpos.copy()
    for i, q in enumerate(at["q"]):  # every leg joint (the gimbal's too: the welds closed)
        for k, j in enumerate(plant.rig["legs"][i]["joints"]):
            qpos[m.joint(f"{j['name']}{i}").qposadr[0]] = q[k]
    R, t = np.reshape(at["Tp"]["R"], (3, 3)), np.asarray(at["Tp"]["t"], float)
    quat = np.zeros(4)
    mujoco.mju_mat2Quat(quat, R.ravel())
    a = m.joint("plate").qposadr[0]
    qpos[a:a + 7] = [*((R @ plant.center + t) * MM), *quat]
    shafts = [(plant.ratio * (qpos[adr] - q0), 0.0) for adr, q0 in zip(plant.a_adr, plant.q0)]
    plant.restore(plant.s, qpos, np.zeros(plant.m.nv), shafts)


@dataclass
class Fall:
    t: list = field(default_factory=list)  # s
    poses: list = field(default_factory=list)  # platform pose [mm, deg] at each sample
    cranks: list = field(default_factory=list)  # crank angles (deg, web/kin q[0])
    lows: list = field(default_factory=list)  # each leg's [A, Rc, R1] (rad, MJCF qpos = web/kin q)
    gaps: list = field(default_factory=list)  # mm: the widest any leg's loop (its weld) is open
    qpos: list = field(default_factory=list)  # the model's state (MJCF qpos)
    rest: bool = False  # came to rest before t_max

    def add(self, plant: Plant) -> None:
        q, _ = plant.cranks()
        self.t.append(plant.t)
        self.poses.append(plant.pose().tolist())
        self.cranks.append(np.degrees(q - plant.q0).tolist())
        d = plant.d
        self.lows.append([[float(d.joint(f"{j}{i}").qpos[0]) for j in ("A", "Rc", "R1")] for i in range(plant.n)])
        self.qpos.append(d.qpos.tolist())
        self.gaps.append(max(np.linalg.norm(d.site(f"tip{i}").xpos - d.site(f"up{i}").xpos)
                             for i in range(plant.n)) / MM)


def _speeds(plant: Plant) -> tuple[float, float, float]:
    """(plate mm/s, plate deg/s, fastest crank tip mm/s)."""
    j = plant.m.joint("plate")
    v = plant.d.qvel[j.dofadr[0]:j.dofadr[0] + 6]
    _, qd = plant.cranks()
    tip = float(np.max(np.abs(qd))) * plant.rig["legs"][0]["crank_len"]
    return float(np.linalg.norm(v[:3])) / MM, float(np.degrees(np.linalg.norm(v[3:]))), tip


def fall(plant: Plant, t_max: float = 2.0, out: Fall | None = None, until: float | None = None) -> Fall:
    """Step until at rest (or t_max s from now), sampling the way down (onto `out`'s samples, if
    given); `until`: step to that time whatever moves (a push acting), sampling the same way."""
    out = out if out is not None else Fall()
    out.add(plant)
    crank_len, end, still = plant.rig["legs"][0]["crank_len"], plant.t + t_max, 0.0
    while True:
        for _ in range(CHUNK):
            plant.step()
        pose, (q, _) = plant.pose(), plant.cranks()
        cranks = np.degrees(q - plant.q0)
        dp, dc = np.abs(pose - out.poses[-1]), np.abs(cranks - out.cranks[-1])
        if (np.linalg.norm(dp[:3]) > PATH[0] or dp[3:].max() > PATH[1]
                or np.radians(dc.max()) * crank_len > PATH[0]):
            out.add(plant)
        if until is not None:
            if plant.t >= until:
                out.add(plant)
                return out
            continue
        lin, ang, tip = _speeds(plant)
        still = still + CHUNK * plant.m.opt.timestep if lin < REST[0] and tip < REST[0] and ang < REST[1] else 0.0
        if still >= REST_S or plant.t >= end:
            out.rest = still >= REST_S
            if out.t[-1] != plant.t:
                out.add(plant)
            return out


def drag(xml: Path, point_mm, force_n, secs: float, t_max: float = 2.0) -> tuple[Plant, Fall]:
    """A plant (no ball) booted unpowered at zero, at rest on its stops, then pushed (force_n, N in the
    world, at point_mm on the plate: the page's hand, host/kinds.py) for secs, let go, at rest again."""
    plant = Plant(ball=None, xml=xml, powered=False, surveyed=False)
    out = fall(plant, t_max)
    h = plant.ext.start(plant.s, np.r_[force_n, np.zeros(6)][None], 1, point_m=np.r_[point_mm, 0.0] * MM, hold=True)
    fall(plant, out=out, until=plant.t + secs)
    plant.ext.stop(h)
    out.rest = False
    return plant, fall(plant, t_max, out)


def release(xml: Path, at: dict, legs: Sequence[int] = range(6), t_max: float = 2.0) -> tuple[Plant, Fall]:
    """A plant (no ball) at rest at a placement (space/trajectory.place), `legs` released
    there: the other drives enabled where they stand (they hold)."""
    plant = Plant(ball=None, xml=xml, powered=False, surveyed=False)  # the check itself: not yet for this space
    put(plant, at)
    for i in sorted(set(range(plant.n)) - set(legs)):
        plant.drives[i].f3(plant.t, True)
    return plant, fall(plant, t_max)
