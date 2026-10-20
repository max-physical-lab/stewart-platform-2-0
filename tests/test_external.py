"""balance/external.py: the world's loads on the plant — the impulse a profile
gives is its rows' (ZOH), a force at a point is that force plus its moment
about the plate's origin, a plate-frame load turns with the plate, a base
profile is gravity g − a and gives g back, the weight is a body whose weight
and moment are a point force's; the kernel and the Python step bit for bit."""

import copy

import mujoco
import numpy as np
import pytest

from balance.external import NSLOT
from balance.plant import Plant

pytestmark = pytest.mark.usefixtures("single_rate")  # the Python plant's bits (tests/conftest.py)


def _bits(a, b) -> bool:
    return np.array_equal(np.asarray(a).view(np.int64), np.asarray(b).view(np.int64))


@pytest.fixture(scope="module")
def plant():
    return Plant(None)


def _rows(F=(0, 0, 0), M=(0, 0, 0), a=(0, 0, 0), n=1):
    return np.tile([*F, *M, *a], (n, 1)).astype(float)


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


def test_plate_frame_turns_and_base_is_gravity(plant):
    p, x = plant, plant.ext
    g0 = p.m.opt.gravity.copy()
    j = x.start(p.s, _rows(a=(1.0, -2.0, 3.0), n=5), 1, base=True)
    p.run(p.s + 1)
    assert np.allclose(p.m.opt.gravity, g0 - [1.0, -2.0, 3.0])
    p.run(p.s + 10)
    assert not x.active(j) and _bits(p.m.opt.gravity, g0)  # g back, exactly
    R = np.array([[0, -1, 0], [1, 0, 0], [0, 0, 1.0]])  # a quarter turn about z: x -> y
    E = np.zeros(29)
    from balance.external import FRAME, W, total
    X = np.zeros((NSLOT, 11))
    X[0, :4], X[0, FRAME] = (1, 0, 1, 1), 1
    T = _rows(F=(1.0, 0, 0), M=(0, 0, 0.5))
    assert total(0, X, T, R.ravel(), np.zeros(6), g0.copy(), E, 1e-4)
    assert np.allclose(E[W:W + 6], [0, 1, 0, 0, 0, 0.5])


def test_the_weight_is_a_body_with_its_weight_and_moment():
    p = Plant(None)
    mujoco.mj_forward(p.m, p.d)
    bias0 = p.d.qfrc_bias.copy()
    xy = np.array([0.07, -0.04])
    p.ext.weight(p.m, 0.2, xy)
    assert p.m.body_subtreemass[0] == pytest.approx(p.m.body_mass.sum())
    mujoco.mj_forward(p.m, p.d)
    got = p.d.qfrc_bias - bias0  # at rest: gravity only
    c = p.m.body_ipos[p.ext.body]
    R, o = p.plate_frame()
    want = np.zeros(p.m.nv)
    mujoco.mj_applyFT(p.m, p.d, -0.2 * p.m.opt.gravity, np.zeros(3), o + R @ c, p._plate, want)
    assert np.allclose(got, want, atol=1e-9)  # bias = −(gravity's generalized force) = an upward 0.2 g at its center
    assert p.ext.puck is not None
    assert c[2] > p.plate_top * 1e-3 and p.ext.puck["height"] == pytest.approx(2 * p.ext.puck["radius"])
    p.ext.weight(p.m, 0.0)
    mujoco.mj_forward(p.m, p.d)
    assert np.allclose(p.d.qfrc_bias, bias0, atol=1e-12)


def test_the_kernel_is_the_python_step_with_every_load():
    ref, fast = Plant("golf", fast=False), Plant("golf")
    for p in (ref, fast):
        p.place_ball((10.0, 5.0))
        p.ext.weight(p.m, 0.15, (0.05, 0.02))
    rng = np.random.default_rng(3)
    plan = [(0, rng.normal(0, 2, (40, 9)), 3, (0.04, 0, 0.043), "world", False, False),
            (50, rng.normal(0, 1, (30, 9)), 1, (0, 0.05, 0.043), "plate", True, False),
            (90, rng.normal(0, 0.5, (60, 9)), 5, (0, 0, 0), "world", False, True)]
    while ref.s < 1200:
        for s0, rows, k, r, frame, hold, base in plan:
            if ref.s == s0:
                for p in (ref, fast):
                    p.ext.start(p.s + 2, rows, k, r, frame, hold, base)
        if ref.s == 700:
            for p in (ref, fast):
                p.ext.stop((1, p.ext.gen[1]))
                p.wrench[:] = [0, 1.0, 0, 0, 0, 0.01]
        n = int(rng.integers(1, 9))
        for _ in range(n):
            ref.step()
        fast.run(fast.s + n)
        for name in ("qpos", "qvel", "qfrc_applied", "xfrc_applied"):
            assert _bits(getattr(ref.d, name), getattr(fast.d, name)), (ref.s, name)
        assert _bits(ref.ext.E, fast.ext.E) and _bits(ref.m.opt.gravity, fast.m.opt.gravity), ref.s


def test_bad_profiles_are_refused_and_a_stale_handle_stops_nothing(plant):
    p, x = plant, plant.ext
    for bad in (dict(rows=_rows(n=0), k=1), dict(rows=_rows(n=2), k=1.5), dict(rows=_rows(n=2) * np.nan, k=1),
                dict(rows=_rows(n=2), k=1, point_m=(np.nan, 0, 0)), dict(rows=_rows(n=2), k=1, frame="moon")):
        with pytest.raises(ValueError):
            x.start(p.s, **bad)
    h = x.start(p.s, _rows(F=(1, 0, 0), n=2), 1)
    p.run(p.s + 5)
    h2 = x.start(p.s, _rows(F=(1, 0, 0), n=1), 1, hold=True)  # the same slot again
    assert h2[0] == h[0] and h2 != h
    x.stop(h)  # the old one's: ended already
    assert x.active(h2)
    x.stop(h2)
    with pytest.raises(ValueError):
        x.weight(p.m, 0.1, (0.2, 0.0))  # off the plate


def test_a_weight_is_the_compiled_body_and_comes_off_to_the_compiled_model():
    """Set at run time = compiled in (mj_setConst's constants too); taken off = never there."""
    p, ref = Plant(None), Plant(None)
    keep = {k: getattr(ref.m, k).copy() for k in dir(ref.m) if isinstance(getattr(ref.m, k, None), np.ndarray)}
    p.ext.weight(p.m, 0.2, (0.07, -0.04))
    assert p.m.stat.meaninertia != ref.m.stat.meaninertia  # recomputed with the weight
    p.ext.weight(p.m, 0.0)
    for k, v in keep.items():
        a = getattr(p.m, k)
        if k not in ("geom_pos", "geom_size", "geom_aabb", "geom_rbound", "geom_sameframe"):  # the parked geom: shaped, no contact
            assert np.allclose(a, v, rtol=1e-12, atol=1e-12), k
    assert p.m.stat.meaninertia == pytest.approx(ref.m.stat.meaninertia, rel=1e-12)


def test_a_snapshot_keeps_the_weight_and_the_shaking_base(rig_json, tmp_path):
    from host import report, snapshot  # noqa: PLC0415
    from host.live import Live  # noqa: PLC0415
    path = tmp_path / "snap.pkl"
    a = Live(rig_json, lambda m: None, powered=True, seed=3)
    a.runner.advance(0.2)
    a._apply({"type": "sim", "action": "disturb", "kind": "weight", "mass": 0.25, "at": [60, 20]})
    a._apply({"type": "sim", "action": "disturb", "kind": "shake", "size": 3.0, "T": 1.0})
    a.runner.advance(a.plant.t + 0.3)
    assert not np.array_equal(a.plant.m.opt.gravity, [0, 0, -9.81])  # the base mid-shake
    snapshot.save(a, path)
    b = Live(rig_json, lambda m: None, powered=True, seed=77)
    snapshot.restore(b, path)
    for s in (a, b):
        s.runner.advance(s.plant.t + 1.0)
    fa, fb = report.frame(a), report.frame(b)
    fa.pop("w")
    fb.pop("w")
    assert np.array_equal(a.plant.d.qpos, b.plant.d.qpos) and fa == fb
    assert np.array_equal(b.plant.m.opt.gravity, [0, 0, -9.81]) and b.plant.m.body_mass[b.plant.ext.body] == 0.25


def test_a_ball_in_flight_is_not_touching_under_a_sideways_base_push():
    """hit.touched subtracts gravity as it now is, all three axes: with a base pushed 5 m/s² along x the ball's
    free flight changes its velocity by exactly that, not by 'a contact' (the Hertz spring never re-locked, Magnus
    switched off: 100 % of a flight counted as touching, penetration 2.43 vs 1.02 mm)."""
    ref, fast = Plant("golf", fast=False), Plant("golf")
    for p in (ref, fast):
        p.place_ball((0.0, 0.0), height_mm=400.0)
        p.ext.start(p.s + 2, _rows(a=(5.0, 0.0, 0.0), n=2), 1, (0.0, 0.0, 0.043), "world", True, True)
    seen = []
    for i in range(1500):  # 0.15 s: the ball falls ~110 mm of its 400
        ref.step() if i < 150 else None
        fast.run(fast.s + 1)
        seen.append(fast.hits[1])
        if i < 150:
            assert ref.hits[1] == 0.0, i
    assert fast.m.opt.gravity[0] == -5.0 and not any(seen)
    # the predicate itself: a velocity change of exactly gravity's (all axes) is no contact; gravity's z alone calls it one
    from balance import hit
    g, dt, f = np.array([-5.0, 0.0, -9.81]), 1e-4, np.zeros(6)
    qvel = np.concatenate([[0.0] * 3, g * dt])  # the ball's dofs at o = 3, v_before = f[3:6] = 0
    assert not hit.touched(np.zeros(3), qvel[3:], 0, f, 0.0459, g, dt)
    assert hit.touched(np.zeros(3), qvel[3:], 0, f, 0.0459, np.array([0.0, 0.0, -9.81]), dt)
