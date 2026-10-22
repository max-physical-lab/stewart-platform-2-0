"""rl/region.py frame: the region in pivot coordinates (box.json "frame": "pivot"): pose = home + u + (I − R)·c, a
pure tilt turns the plate about c; the pose frame is the identity; the env and the host compose alike in it."""

import json
from pathlib import Path

import numpy as np
import pytest

from rl import region
from rl.region import box, from_pose, setpoint, shift, to_pose, unit

LAW = json.loads((Path(__file__).parent / "rl_law.json").read_text())


@pytest.fixture
def pivot_box(tmp_path, monkeypatch):
    """box A's file with frame pivot about the law's ball pivot (its SHRINK kept by SP2_SHRINK)."""
    from rl.pivot import of_law

    d = json.loads(region.BOX_FILE.read_text())
    c = of_law(LAW)
    p = tmp_path / "box_pivot.json"
    p.write_text(json.dumps({**d, "frame": "pivot", "pivot": c.tolist()}))
    monkeypatch.setenv("SP2_BOX", str(p))
    monkeypatch.setenv("SP2_SHRINK", ",".join(map(str, region.SHRINK_A)))
    return c


def test_the_pose_frame_is_the_identity():
    rng = np.random.default_rng(0)
    x = rng.uniform(-1, 1, (32, 6)) * box()
    assert not region.frame().any()
    assert np.array_equal(to_pose(x), x) and np.array_equal(from_pose(x), x)


def test_pivot_coordinates_turn_about_the_pivot(pivot_box):
    """A pure tilt u is a rotation about c (R·c + t = c); to_pose and from_pose invert each other; unit and setpoint
    too inside the box."""
    from rl.pivot import rotation

    c = pivot_box
    np.testing.assert_array_equal(region.frame(), c)
    rng = np.random.default_rng(1)
    u = rng.uniform(-1, 1, (64, 6)) * box()
    np.testing.assert_allclose(from_pose(to_pose(u)), u, atol=1e-12)
    tilt = u * np.array([0, 0, 0, 1, 1, 1])
    pose = to_pose(tilt)
    np.testing.assert_allclose(np.einsum("kij,j->ki", rotation(pose[:, 3:]), c) + pose[:, :3], np.tile(c, (64, 1)), atol=1e-12)
    np.testing.assert_allclose(setpoint(unit(to_pose(u))), to_pose(u), atol=1e-12)
    np.testing.assert_allclose(shift(np.zeros(3), c), 0.0, atol=0)


def test_the_balancer_tilts_inside_the_pivot_box_and_env_and_host_agree(pivot_box):
    """The residual family in the pivot frame: the Balancer's tilt about the ball's pivot is pure rotation there
    (x′, y′ = 0: the box never cuts its translation), and the host (RLResidual) commands the env's setpoints."""
    from rl.dr import DRSpec
    from rl.drivekern import RING
    from rl.env import PoseEnv
    from rl.policy import Actor
    from rl.residual import RLResidual
    from rl.teacher import Fixed

    e = PoseEnv(num_envs=1, law=LAW, dr=DRSpec(), seed=2, teacher=Fixed(0.8), action="res", hold="foh", enc=False)
    e.reset(seed=2)
    assert e.res is not None
    act = Actor([(np.zeros((6, 70)), np.zeros(6))], law=LAW["inputs"], action="res", hold="foh", enc=False,
                hz=int(round(1 / (e.tick * e.per))))
    pol = RLResidual(act, 1 / e.tick, LAW)
    tilted = 0.0
    for out in [np.zeros(6)] * 30 + [np.array([0.1, -0.2, 0.0, 0.3, -0.3, 0.0])] * 6:
        t0 = int(e.tick0[0])
        e.step(out[None])
        act.layers = [(np.zeros((6, 70)), out)]
        for j in range(e.per):
            lg = e.res.log[0, j]
            est = {"ok": bool(lg[0]), "pos": lg[1:3].copy(), "vel": lg[3:5].copy(), "bias": lg[5:7].copy(), "sigma": 0.0}
            host = pol((t0 + j) * e.tick, est)
            np.testing.assert_allclose(e.ring[0, (t0 + j) % RING] - e.base, host, rtol=0, atol=1e-9)
        if not out.any():
            np.testing.assert_allclose(e.res.u[0, :2], 0.0, atol=1e-9)  # pure rotation about the ball's pivot
            tilted = max(tilted, float(np.abs(e.res.u[0, 3:5]).max()))
    assert tilted > 0.05  # it did tilt


def test_the_excitation_is_in_the_region_s_coordinates(pivot_box):
    """rl/excite.py: the fit's setpoints are drawn in u (excite() half-widths) and mapped by to_pose: in the pivot
    frame a tilt turns about the pivot, inside excite() in u."""
    from rl.excite import stream
    from rl.region import excite

    home = np.zeros(6)
    seq = stream(3, 4.0, home, 800.0)
    u = from_pose(seq - home)
    assert (np.abs(u) <= excite() + 1e-9).all()
    assert np.abs(seq[:, :2]).max() > excite()[:2].max()  # the pose's x/y carry the pivot's shift beyond u's


def test_shrink_is_data_beside_the_box(pivot_box, monkeypatch):
    """The box's sidecar (<stem>.shrink.json) sets SHRINK when SP2_SHRINK does not; one of another box is refused."""
    import hashlib

    side = region.shrink_path()
    monkeypatch.delenv("SP2_SHRINK")
    want = [0.9, 0.9, 0.8, 0.95, 0.95, 1.0]
    side.write_text(json.dumps({"shrink": want, "of": hashlib.sha256(region.certified_path().read_bytes()).hexdigest()[:16]}))
    np.testing.assert_array_equal(region.shrink(), want)
    side.write_text(json.dumps({"shrink": want, "of": "0" * 16}))
    region._shrink.cache_clear()
    with pytest.raises(RuntimeError):
        region.shrink()


def test_the_critic_reads_the_plate_in_the_region_s_coordinates(pivot_box):
    """rl/obs.py critic's pose channels are unit(·) like the actor's: a pure tilt about the pivot reads 0 on x, y."""
    from rl import obs as O
    from rl.dr import DRSpec
    from rl.env import PoseEnv
    from rl.model import POSE_OF_JOINT, SI
    from rl.teacher import Fixed

    e = PoseEnv(num_envs=1, law=LAW, dr=DRSpec(), seed=0, teacher=Fixed(0.0), action="delta", hold="foh", enc=False)
    e.reset(seed=0)
    tilt = to_pose(np.array([0.0, 0.0, 0.0, 0.6, -0.4, 0.0]) * box())
    e.S[0, 1:7] = ((e.base + tilt)[POSE_OF_JOINT]) * SI[POSE_OF_JOINT]
    o = e._obs(np.arange(1))
    np.testing.assert_allclose(o[0, O.ACTOR + 4:O.ACTOR + 6], 0.0, atol=1e-9)
    np.testing.assert_allclose(o[0, O.ACTOR + 7:O.ACTOR + 9], [0.6, -0.4], atol=1e-9)


def test_a_box_about_another_pivot_or_none_is_refused(tmp_path, monkeypatch):
    """region.box_of: a pivot-frame box about another point than the law's ball's pivot is refused (env, host);
    a pivot-frame box without a 3-vector "pivot" is refused by name."""
    from rl.dr import DRSpec
    from rl.env import PoseEnv
    from rl.pivot import of_law

    d = json.loads(region.BOX_FILE.read_text())
    monkeypatch.setenv("SP2_SHRINK", ",".join(map(str, region.SHRINK_A)))
    for name, extra, match in (("other", {"pivot": (of_law(LAW) + [0, 0, 3.2]).tolist()}, "pivots about"),
                               ("none", {}, "needs")):
        p = tmp_path / f"box_{name}.json"
        p.write_text(json.dumps({**d, "frame": "pivot", **extra}))
        monkeypatch.setenv("SP2_BOX", str(p))
        with pytest.raises(RuntimeError, match=match):
            PoseEnv(num_envs=1, law=LAW, dr=DRSpec(), seed=0, action="res", hold="foh", enc=False)
