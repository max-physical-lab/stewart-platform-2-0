"""space/box.py's pivot frame: u's pure tilt turns the plate about c (and is rl/pivot.py's frame), need() bounds a
u-cell's reach in the pose's measure (the cover's soundness, sampled, and not without the |c| term), the frame at
c = 0 is the pose box, the pooled run gives the serial box, and boxrun main writes the frame it certified."""

import json

import numpy as np

from balance.kin import pose_rotation
from rl.pivot import to_pose
from space import box
from space.project import ball_measure
from tests.built import home as built_home
from twin.space import server

C = np.array([0.0, 0.0, 72.8704])  # golf's pivot (motion_space.json home.balance), mm
HOME = np.array([0.0, 0.0, 30.0, 0.0, 0.0, 0.0])


def _pose(u, axes, c: np.ndarray | None = C):
    return box.pose_of(HOME, [box.AXES.index(a) for a in axes], np.ones(len(axes)), np.asarray(u, float), c)


def test_a_pure_tilt_turns_about_the_pivot_and_is_rl_pivots_frame():
    rng = np.random.default_rng(1)
    for _ in range(200):
        u = np.concatenate([np.zeros(3), rng.uniform(-20, 20, 3)])
        x = _pose(u, box.AXES)
        pivot = x[:3] + pose_rotation(*x[3:]) @ C  # the plate point that sat at home + c
        assert np.abs(pivot - (HOME[:3] + C)).max() < 1e-9, (u, pivot)
        u[:3] = rng.uniform(-8, 8, 3)  # any u: rl/pivot.py's to_pose off home
        assert np.abs(_pose(u, box.AXES) - (HOME + to_pose(u, C)[0])).max() < 1e-12
    assert np.array_equal(_pose([1, 2, 3, 4, 5, 6], box.AXES, None), HOME + [1, 2, 3, 4, 5, 6])  # no pivot: the pose box


def test_need_bounds_a_cells_reach_in_the_pose_measure():
    """Every pose of a u-cell within need() of its nearest corner (the one whose orthant holds it); without
    the |c| term some are not (the bound is not vacuous: the frame needs it)."""
    rng, rho, arm, short = np.random.default_rng(2), 150.0, float(np.linalg.norm(C)), 0
    for axes in (box.AXES[:5], box.AXES, ("x", "pitch"), ("roll", "pitch")):
        n, ang = len(axes), np.array([box.AXES.index(a) >= 3 for a in axes])
        for own in (False, True):  # a base cell in the frame asks the largest ball, as in the pose box
            assert box.need(box.base(axes, 1.5, rho, own, arm), axes, rho, arm) * box.COVER <= 1.5 * (4 - own)
        for _ in range(300):
            mid = np.where(ang, rng.uniform(-15, 15, n), rng.uniform(-8, 8, n))
            h = rng.uniform(0, 3, n) * rng.uniform(0, 1) ** 2
            r = box.need(h, axes, rho, arm) * box.COVER
            for _ in range(8):
                y = mid + rng.uniform(-1, 1, n) * h
                k = mid + np.where(y >= mid, h, -h)  # the nearest corner
                d = ball_measure(_pose(y, axes) - _pose(k, axes), rho)
                assert d <= r, (axes, mid, h, y, d, r)
                short += d > box.need(h, axes, rho) * box.COVER
    assert short > 0


def test_the_frame_at_no_arm_is_the_pose_box_and_the_pool_gives_the_serial_box():
    """c = 0: the pose box bit for bit (lo, hi, faces, cells, base); the pivot frame: boxrun's Pool gives
    certify_box's serial box, at a wall too."""
    from space import boxrun

    sp, home = server().space, np.asarray(built_home(), float)
    assert sp.err is not None
    keys = ("lo", "hi", "faces", "cells")
    axes, limit = ("x", "z", "pitch"), (8, 8, 2.5)
    zero = box.certify_box(sp, home, axes, limit, pivot=[0.0, 0.0, 0.0])
    pose = box.certify_box(sp, home, axes, limit)
    assert {k: zero[k] for k in (*keys, "base")} == {k: pose[k] for k in (*keys, "base")}
    assert (pose["frame"], pose["pivot"], zero["frame"]) == ("pose", None, "pivot")

    class Inline:
        def map(self, f, items):
            return list(map(f, items))

    try:
        for axes, limit, own in ((("x", "z", "pitch"), (8, 8, 2.5), True), (("z", "pitch"), (200, 5), False)):
            serial = box.certify_box(sp, home, axes, limit, own, pivot=C)
            boxrun._closer = box.Closer(sp, home, axes, own, C)
            pool = boxrun.Pool(Inline(), 3, axes, home, limit, sp.err["e"], sp.err["rho"], own, log=lambda m: None, pivot=C)
            pooled = box.certify_box(sp, home, axes, limit, own, pool, C)
            assert {k: serial[k] for k in keys} == {k: pooled[k] for k in keys}, (axes, serial, pooled)
            assert serial["frame"] == "pivot" and serial["pivot"] == C.tolist()
    finally:
        boxrun._closer = None


def test_boxrun_writes_the_pivot_frame(tmp_path):
    """space/boxrun.py main with --pivot <ball>: the pivot is the ball's from home.balance, the frame is recorded."""
    from space import boxrun
    from space.scene import ASSETS

    out = tmp_path / "box.json"
    got = boxrun.main(["--axes", "pitch", "--limit", "5", "--workers", "1", "--pivot", "golf", "--out", str(out)])
    data = json.loads(out.read_text())
    golf = json.loads((ASSETS / "motion_space.json").read_text())["home"]["balance"]["balls"]["golf"]["pivot"]
    assert data["frame"] == "pivot" and data["pivot"] == [0.0, 0.0, golf] and data["lo"] == got["lo"]
    assert data["lo"][0] < 0 < data["hi"][0]
