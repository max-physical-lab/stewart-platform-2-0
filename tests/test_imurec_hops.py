"""host/analysis/imurec.py --hops: a random walk of small fast hops, home every tenth, never past the hold span, reproducible by seed."""

import numpy as np

from host.analysis import imurec as IR
from space.scene import home_pose


def test_walk_is_bounded_reproducible_and_closes_on_home():
    rows = IR.plan_hops(60, seed=4)
    assert rows == IR.plan_hops(60, seed=4) and rows != IR.plan_hops(60, seed=5)
    h = home_pose()
    pts = np.array([r["target"] for r in rows])
    assert np.all(np.abs(pts - h) <= IR.HOLD_SPAN + 1e-9)
    assert [r["k"] for r in rows if r["home"]] == [0, 10, 20, 30, 40, 50]
    assert all(np.allclose(pts[k], h) for k in (0, 10, 20))
    assert all(r["hop"] for r in rows)
    steps = np.abs(np.diff(pts, axis=0))[[k for k in range(59) if (k + 1) % 10 and k % 10 != 9]]
    assert np.all(steps <= IR.HOP_STEP + 1e-9)  # (a hop is no farther than its step, except into and out of home)


def test_pingpong_alternates_home_and_one_pose():
    rows = IR.plan_pingpong(10, seed=3)
    pts = np.array([r["target"] for r in rows])
    assert np.allclose(pts[0::2], home_pose()) and np.allclose(pts[1::2], pts[1]) and not np.allclose(pts[1], home_pose())
    assert np.all(np.abs(pts - home_pose()) <= IR.HOLD_SPAN + 1e-9)
