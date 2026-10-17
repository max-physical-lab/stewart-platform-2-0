"""space/trajectory.py: a model's run through the collider (balance/contacts.py)."""

import numpy as np
import pytest

from space.kin import compose, pose_T
from space.platform import Platform
from space.trajectory import Walker, place


@pytest.fixture(scope="module")
def walker():
    return Walker()


def test_the_gimbal_of_a_closed_leg_is_its_ik(rig_json, motion_space_json):
    """Given the lower joints the IK found, the gimbal is the IK's upper joints."""
    P = Platform(rig_json)
    rng = np.random.default_rng(3)
    home = np.array(motion_space_json["home"]["pose"], float)
    for pose in home + rng.uniform(-1, 1, (20, 6)) * [30, 30, 20, 12, 12, 30]:
        P.reset()
        r = P.solve(pose)
        assert r.ok, pose
        Tp = pose_T(pose, P.center)
        q, ok = P.legs.gimbal(r.q[:, :3], compose((Tp[0][None], Tp[1][None]), P.mounts), P.home_q)
        assert ok.all() and np.abs(q - r.q).max() < 1e-9


def test_place_walks_each_pose_from_zero(rig_json, motion_space_json):
    home = motion_space_json["home"]["pose"]
    a, b, far = place([home, home, [0, 0, 400, 0, 0, 0]], rig_json)
    assert a == b and a["ok"] and np.shape(a["q"]) == (6, 6)
    assert far == {"ok": False, "legs": [0, 1, 2, 3, 4, 5]}


def test_a_run_stops_where_the_model_let_parts_pass(walker, motion_space_json):
    at = place([motion_space_json["home"]["pose"]])[0]
    run = [{"pose": motion_space_json["home"]["pose"], "q": at["q"]}] * 4
    assert len(walker.run(run, 0.5)) == 4  # home: nothing within 0.5 mm that is not a joint's
    check, seen = walker.C.check, []

    def through(state, margin, limits):  # the second sample: two parts intersect
        seen.append(state)
        rep = check(state, margin=margin, limits=limits)
        if len(seen) == 2:
            rep["collisions"].append({"a": "x", "b": "y", "kind": "cross-leg", "count": 1})
        return rep

    walker.C.check = through
    try:
        assert len(walker.run(run, 0.5)) == 2
        seen.clear()
        out = walker.run(run, 0.5, handled=[["y", "x"]])  # the model stops that pair itself
        assert len(out) == 4 and {"a": "x", "b": "y", "kind": "cross-leg", "d": 0.0} in out[1]["hits"]
    finally:
        walker.C.check = check
    with pytest.raises(ValueError, match="margin"):
        walker.run(run, 0.0)
