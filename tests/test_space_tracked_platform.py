"""The host's IK (space/tracked_platform.py; the pages draw from its joints) on the built rig: closure, branch continuity and failure handling.
Ported from f4a4b872^:tests/kin.test.mjs, deleted with the JS IK it tested (its its leg module and its platform module; see git history)."""

import numpy as np

from space.legkin import apply, mv
from core.angle import wrap
from core.rig import zero_placement_of
from space.tracked_platform import Platform


def _poses(n: int, seed: int = 7) -> np.ndarray:
    """Poses inside a modest workspace."""
    return np.random.default_rng(seed).uniform(-1, 1, (n, 6)) * np.array([10, 10, 10, 6, 6, 8])


def test_pose_zero_is_the_level_plate_with_every_crank_at_its_cad_angle(rig_json):
    r = Platform(rig_json).solve(np.zeros(6))
    assert r.ok and np.abs(r.crank_deg).max() < 1e-6
    assert np.abs(r.plate[1] - zero_placement_of(rig_json)["t"]).max() < 1e-12


def test_joint_centers_coincide_and_the_mounts_stay_bolted_to_the_plate(rig_json):
    P = Platform(rig_json)
    for pose in _poses(40):
        r = P.solve(pose)
        assert r.ok, pose
        (R, t), (Rm, tm) = r.bodies, r.mounts
        for i, g in enumerate(rig_json["legs"]):
            body = [(R[i, k], t[i, k]) for k in range(6)]
            mount = Rm[i], tm[i]
            low, up = np.array(g["lower"], float), np.array(g["upper"], float)
            for T in body[:2]:  # crank, crank yoke meet the rod at the lower center
                assert np.linalg.norm(apply(T, low) - apply(body[2], low)) < 1e-6
            for T in body[2:]:  # rod … mount meet at the bolted mount's upper center
                assert np.linalg.norm(apply(T, up) - apply(mount, up)) < 1e-6
            probe = up + [50, 0, 0]  # the mount body is the bolted pose, orientation included
            assert np.linalg.norm(apply(body[5], probe) - apply(mount, probe)) < 1e-3
            n = mv(mount[0], np.array(g["joints"][5]["dir"], float))  # its bearing axis R3: the plate normal
            assert np.linalg.norm(n - r.plate[0][:, 2]) < 1e-9


def test_a_wide_sweep_is_continuous(rig_json):
    """Ends far outside the task workspace, inside the built plate's reach:
    no joint jumps (rates rise near the reach, ~1.2°/step; a flip is tens)."""
    P, prev = Platform(rig_json), None
    for s in np.linspace(-1, 1, 1001):
        r = P.solve(s * np.array([22, -18, 18, 9, -7, 13]))
        assert r.ok, s
        if prev is not None:
            assert np.abs(wrap(r.q - prev)).max() < np.radians(5), s
        prev = r.q


def test_pure_heave_turns_mirror_pair_legs_equal_and_opposite(rig_json):
    c = Platform(rig_json).solve([0, 0, 15, 0, 0, 0]).crank_deg
    assert np.abs(np.abs(c) - abs(c[0])).max() < 0.01 and abs(c[0]) > 1
    assert (c[0::2] * c[1::2] < 0).all()  # pairs (0,1) (2,3) (4,5)


def _first_unreachable_x(rig_json):
    """The first whole-mm x along +x that the solve refuses (the reach edge of the first leg to run out), and that solve."""
    for x in range(1, 400):
        r = Platform(rig_json).solve([x, 0, 0, 0, 0, 0])
        if not r.ok:
            return x, r
    raise AssertionError("no unreachable x along +x below 400 mm")


def test_a_failure_keeps_every_leg_on_the_previous_state(rig_json):
    P = Platform(rig_json)
    before = P.solve([0, 0, 5, 0, 0, 0]).crank_deg
    # measured regression value: leg 2 is the one out of reach at 140 mm on the 108.6 mm crank (120 mm reaches; 180 adds leg 3)
    r140 = P.solve([140, 0, 0, 0, 0, 0])
    assert not r140.ok and r140.legs_ok.tolist() == [True, True, False, True, True, True]
    x, r = _first_unreachable_x(rig_json)  # derived: the first whole-mm x the solve refuses
    assert not r.ok and int(np.count_nonzero(~r.legs_ok)) == 1
    r2 = P.solve([x, 0, 0, 0, 0, 0])
    assert not r2.ok
    assert np.array_equal(r2.crank_deg, before) and np.array_equal(P.solve([0, 0, 5, 0, 0, 0]).crank_deg, before)


def test_a_failure_partway_rolls_back_and_names_the_failed_legs(rig_json):
    """A target that closes from pose 0 but not on the way from `start`."""
    rng = np.random.default_rng(3)
    span = (
        np.array([40, 40, 45, 15, 15, 45]) * 1.5
    )  # pinned sampling box: a mid-path failure occurs within the 400 seeded trials (else the loop raises)
    for _ in range(400):
        start, target = rng.uniform(-1, 1, 6) * span, rng.uniform(-1, 1, 6) * span * 1.2
        P, Q = Platform(rig_json), Platform(rig_json)
        before = P.solve(start)
        if not before.ok or not Q.solve(target).ok:
            continue
        r = P.solve(target)
        if r.ok:
            continue
        assert not r.legs_ok.all()
        assert np.array_equal(r.crank_deg, before.crank_deg) and np.array_equal(P.last(), start)
        return
    raise AssertionError("no mid-path failure in 400 seeded trials")


def test_a_leg_keeps_its_crank_branch_by_name_the_other_nearer_is_a_flip(rig_json):
    P, pose = Platform(rig_json), np.array([10, -5, 12, 3, -2, 6], float)
    r, b = P.solve(pose), P.branches
    assert r.ok and set(b.tolist()) <= {-1, 1}  # each leg's home branch, for good
    mine, other = P._attempt(pose, r.q, b)[1], P._attempt(pose, r.q, -b)[1]
    assert mine["ok"][2] and other["ok"][2] and not mine["flip"][2] and other["flip"][2]
    assert abs(wrap(mine["q"][2, 0] - other["q"][2, 0])) > 1e-3
    back = P._attempt(pose, other["q"], b)[1]  # from the other branch's angle, the named one still answers, as a flip
    assert back["flip"][2] and abs(wrap(back["q"][2, 0] - mine["q"][2, 0])) < 1e-12
