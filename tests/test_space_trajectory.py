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


def test_a_sample_is_placed_as_the_ik_places_a_closed_pose(walker, motion_space_json):
    """At a pose the IK closes, the model's own lower joints give Placement.pose_state's state."""
    P = walker.P
    for pose in (motion_space_json["home"]["pose"], [10, -20, 25, 5, -4, 12]):
        P.reset()
        r = P.solve(pose)
        a, b = walker.state(pose, r.q[:, :3], P.home_q), walker.placement.pose_state(r)
        assert np.abs(a.R - b.R).max() < 1e-12 and np.abs(a.t - b.t).max() < 1e-9 and np.abs(a.leg_q - b.leg_q).max() < 1e-9


HIT = {"cross": {"a": "x", "b": "y", "kind": "cross-leg", "count": 1},  # two parts through each other
       "near": {"a": "x", "b": "z", "kind": "cross-leg", "d": 0.2},
       "R1": {"kind": "joint", "leg": 0, "joint": "R1", "qDeg": 30.0, "limitDeg": 29.9, "a": "x", "b": "y"},
       "Rr": {"kind": "joint", "leg": 0, "joint": "Rr", "qDeg": 30.0, "limitDeg": 29.9, "a": "x", "b": "y"}}


@pytest.mark.parametrize("hit, enforced, handled, n", [
    ("cross", (), (), 2),  # the model let them pass: cut after that sample
    ("cross", (), [["y", "x"]], 4),  # a handled pair: the model stops it itself (either order)
    ("near", (), (), 4),  # close, not through: on
    ("Rr", ("R1",), (), 2),  # a joint past its table the model does not limit
    ("R1", ("R1",), (), 4),  # one it limits itself
])
def test_a_run_stops_where_the_model_let_parts_pass(walker, motion_space_json, hit, enforced, handled, n):
    at = place([motion_space_json["home"]["pose"]])[0]
    run = [{"pose": motion_space_json["home"]["pose"], "q": at["q"]}] * 4
    check, seen = walker.C.check, []

    def injected(state, margin, limits):  # the second sample hits
        seen.append(state)
        rep = check(state, margin=margin, limits=limits)
        if len(seen) == 2:
            (rep["near"] if "d" in HIT[hit] else rep["collisions"]).append(HIT[hit])
        return rep

    assert len(walker.run(run, 0.5)) == 4  # home as it is: nothing stops it
    walker.C.check = injected
    try:
        out = walker.run(run, 0.5, enforced, handled)
    finally:
        walker.C.check = check
    assert len(out) == n
    want = HIT[hit] if HIT[hit]["kind"] == "joint" else {**{k: HIT[hit][k] for k in "ab"}, "kind": "cross-leg",
                                                         "d": HIT[hit].get("d", 0.0)}
    assert want in out[1]["hits"]


def test_a_run_wants_a_margin(walker, motion_space_json):
    at = place([motion_space_json["home"]["pose"]])[0]
    with pytest.raises(ValueError, match="margin"):
        walker.run([{"pose": motion_space_json["home"]["pose"], "q": at["q"]}], 0.0)


def test_a_contact_reports_how_deep_it_is():
    """Space.report's d is signed (Collider.depth): pressed down past the R1 stops (contact at
    z ≈ −20.4), each crank_yoke × rod end_plate pair goes deeper with z, from about 0."""
    from twin.space import Space
    sp, seen = Space(), []
    try:
        for z in (-20.6, -21.5, -23.0):
            sp.reset()
            seen.append({(p["a"], p["b"]): p["d"] for p in sp.report([0, 0, z, 0, 0, 0])["pairs"] if p["d"] <= 0})
    finally:
        sp.close()
    assert seen[0].keys() == seen[1].keys() == seen[2].keys() and len(seen[0]) == 12
    for k in seen[0]:
        assert -0.2 < seen[0][k] < 0 and seen[0][k] > seen[1][k] + 0.1 > seen[2][k] + 0.2, (k, [s[k] for s in seen])
