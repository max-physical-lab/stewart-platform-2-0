"""The simulated plate sways on its legs (plant/sway.py) as the real one was measured to, and a rigid one does not."""

from __future__ import annotations

import math

import mujoco
import numpy as np
import pytest

from kin.crank import CrankIK
from plant import sway
from plant.plant import Plant
from space.scene import home_pose

HZ, MM = 13.5, 0.2


def sways(give: sway.Sway | None) -> float:
    """How far the plate goes to the side for 1 mm asked at HZ."""
    p = Plant(None, give=give)
    ik, home = CrankIK(p.rig), np.asarray(home_pose(), float)
    t, x = [], []

    def go(pose: np.ndarray) -> None:
        p.f5(p.ratio * ik.solve(pose), 3000, 0)
        p.advance(p.t + 0.00125)

    while p.t < 1.0:
        go(home * min(1.0, p.t / 0.8))
    since = p.t
    while (at := p.t - since) < 1.0:
        go(home + [MM * math.sin(2 * math.pi * HZ * at), 0, 0, 0, 0, 0])
        t.append(p.t - since)
        x.append(p.pose()[0])
    late = np.array(t) > 1.0 - 6 / HZ  # (whole turns, once the start has rung out)
    wave = np.exp(-2j * math.pi * HZ * np.array(t)[late])
    return 2 * abs(((np.array(x)[late] - np.mean(np.array(x)[late])) * wave).mean()) / MM


def test_the_plate_rings_to_the_side_as_the_real_one_and_a_rigid_one_follows():
    assert sways(sway.MEASURED) == pytest.approx(4.5, rel=0.25)  # (REAL, 12-25: 3.6 to 4.5)
    assert sways(None) == pytest.approx(1.1, rel=0.15)


def test_a_plate_that_gives_comes_no_nearer_to_its_legs():
    """2 deg on its springs, more than the clearance under it: the legs hold the foot, and the foot has not moved."""
    p = Plant(None)
    m, d = p.m, p.d
    at, turned = m.joint("plate").qposadr[0], np.empty(4)
    a = math.radians(2.0)
    mujoco.mju_mulQuat(turned, np.array([math.cos(a / 2), math.sin(a / 2), 0, 0]), d.qpos[at + 3 : at + 7].copy())
    d.qpos[at + 3 : at + 7] = turned
    d.qpos[m.joint("foot_hinge_x").qposadr[0]] -= a
    mujoco.mj_forward(m, d)
    assert [(m.geom(c.geom1).name, m.geom(c.geom2).name) for c in d.contact] == []
