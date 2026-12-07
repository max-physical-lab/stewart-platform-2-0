"""plant/loads.py: the world's loads on the plant — the impulse a profile
gives is its rows' (ZOH), a force at a point is that force plus its moment
about the plate's origin, a plate-frame load turns with the plate; the kernel
and the Python step bit for bit."""

import copy

import mujoco
import numpy as np
import pytest

from plant.loads import EN, FRAME, NSLOT, W, XN, total
from plant.plant import Plant
from tests.helpers import bits

pytestmark = pytest.mark.usefixtures("single_rate")  # the Python plant's bits (tests/conftest.py)


@pytest.fixture(scope="module")
def plant():
    return Plant(None)


def _rows(F=(0, 0, 0), M=(0, 0, 0), n=1):
    return np.tile([*F, *M], (n, 1)).astype(float)


def test_a_profile_gives_its_rows_impulse_and_moment(plant):
    p, x = plant, plant.ext
    x.read()
    rows = _rows(F=(3.0, -1.0, -20.0), n=7) * np.sin(np.pi * (np.arange(7) + 0.5) / 7)[:, None]
    r = np.array([0.05, -0.02, p.plate_top * 1e-3])
    j = x.start(p.s + 3, rows, 2, r)
    p.run(p.s + 3 + 14 + 5)
    m = x.read()
    assert not x.active(j) and m["steps"] == 14  # ended after its 7 rows × 2 steps
    want = rows[:, :3].sum(0) * 2 * p._dt
    assert np.allclose(m["impulse"], want, rtol=0, atol=1e-15)
    R, _ = p.plate_frame()  # the moment arm turned by the plate's attitude (it moves 1e-4 rad meanwhile)
    assert np.allclose(m["angular"], np.cross(R @ r, want), rtol=1e-3, atol=0)
    assert m["fPeak"] == pytest.approx(np.linalg.norm(rows[3, :3]))
    assert x.read()["steps"] == 0  # metered once


def test_a_point_force_is_the_force_applied_there(plant):
    """The xfrc_applied the step sets on the plate (force, torque about its center of mass: what
    mj_xfrcAccumulate turns into a generalized force, as mj_applyFT at xipos) is mj_applyFT of F at
    the world point: the same generalized force, by the standard hook."""
    p, x = plant, plant.ext
    F, r = np.array([1.5, 2.0, -4.0]), np.array([0.06, 0.03, 0.043])
    j = x.start(p.s, _rows(F=F, n=1), 1, r, hold=True)
    p.run(p.s + 1)
    d = copy.copy(p.d)  # the kinematics the next step applies it on (the last mj_step's: as the wrench's)
    p.run(p.s + 1)
    xf = p.d.xfrc_applied[p._plate].copy()  # what the step applied, on the kinematics it applied it on
    got = np.zeros(p.m.nv)
    mujoco.mj_applyFT(p.m, d, xf[:3], xf[3:], d.xipos[p._plate], p._plate, got)
    R, o = d.xmat[p._plate].reshape(3, 3), d.xpos[p._plate]
    want = np.zeros(p.m.nv)
    mujoco.mj_applyFT(p.m, d, F, np.zeros(3), o + R @ r, p._plate, want)
    x.stop(j)
    assert np.allclose(got, want, rtol=1e-12, atol=1e-12)


def test_a_plate_frame_load_turns_with_the_plate():
    R = np.array([[0, -1, 0], [1, 0, 0], [0, 0, 1.0]])  # a quarter turn about z: x -> y
    E = np.zeros(EN)
    X = np.zeros((NSLOT, XN))
    X[0, :4], X[0, FRAME] = (1, 0, 1, 1), 1
    T = _rows(F=(1.0, 0, 0), M=(0, 0, 0.5))
    assert total(0, X, T, R.ravel(), np.zeros(6), E, 1e-4)
    assert np.allclose(E[W : W + 6], [0, 1, 0, 0, 0, 0.5])


def test_the_kernel_is_the_python_step_with_every_load():
    ref, fast = Plant("golf", fast=False), Plant("golf")
    for p in (ref, fast):
        p.place_ball((10.0, 5.0))
    rng = np.random.default_rng(3)
    plan = [
        (0, rng.normal(0, 2, (40, 6)), 3, (0.04, 0, 0.043), "world", False),
        (50, rng.normal(0, 1, (30, 6)), 1, (0, 0.05, 0.043), "plate", True),
        (90, rng.normal(0, 0.5, (60, 6)), 5, (0, 0, 0), "world", False),
    ]
    while ref.s < 1200:
        for s0, rows, k, r, frame, hold in plan:
            if ref.s == s0:
                for p in (ref, fast):
                    p.ext.start(p.s + 2, rows, k, r, frame, hold)
        if ref.s == 700:
            for p in (ref, fast):
                p.ext.stop((1, p.ext.gen[1]))
                p.wrench[:] = [0, 1.0, 0, 0, 0, 0.01]
        n = int(rng.integers(1, 9))
        for _ in range(n):
            ref.step()
        fast.run(fast.s + n)
        for name in ("qpos", "qvel", "qfrc_applied", "xfrc_applied"):
            assert bits(getattr(ref.d, name), getattr(fast.d, name)), (ref.s, name)
        assert bits(ref.ext.E, fast.ext.E), ref.s


def test_bad_profiles_are_refused_and_a_stale_handle_stops_nothing(plant):
    p, x = plant, plant.ext
    for bad in (
        dict(rows=_rows(n=0), k=1),
        dict(rows=_rows(n=2), k=1.5),
        dict(rows=_rows(n=2) * np.nan, k=1),
        dict(rows=_rows(n=2), k=1, point_m=(np.nan, 0, 0)),
        dict(rows=_rows(n=2), k=1, frame="moon"),
    ):
        with pytest.raises(ValueError):
            x.start(p.s, **bad)
    h = x.start(p.s, _rows(F=(1, 0, 0), n=2), 1)
    p.run(p.s + 5)
    h2 = x.start(p.s, _rows(F=(1, 0, 0), n=1), 1, hold=True)  # the same slot again
    assert h2[0] == h[0] and h2 != h
    x.stop(h)  # the old one's: ended already
    assert x.active(h2)
    x.stop(h2)
