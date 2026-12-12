"""host/calrun/slipsolve.py: which legs slipped, and by how much, from gravity at rest poses (pure: noise-free poses off the nominal rig)."""

import numpy as np
import pytest

from host.cal import imucal
from host.calrun import slipsolve as S
from kin.crank import CrankIK
from tests.built import fresh_rig

HOME = np.zeros(6)  # crank rad: the rest the slip is found at


@pytest.fixture(scope="module")
def setup():
    ik = CrankIK(fresh_rig())
    return ik, imucal.ideal(fresh_rig())


def slipped(ik, cal, legs, deg, q):
    """The encoders' reads (truth − delta on `legs`) and the gravity at the truth `q`."""
    d = np.zeros(6)
    d[list(legs)] = np.radians(deg)
    return S.Obs(q - d, imucal.plate_vertical(ik, cal.up, q))


def find(ik, cal, legs, deg, rounds=S.ROUNDS):
    """The pipeline's loop, noise-free: solve, and while it is ambiguous, move by the planned probe (a relative move: the same physical one
    whichever survivor is true) and add the pose."""
    q, obs = HOME, [slipped(ik, cal, legs, deg, HOME)]
    v = S.solve(ik, cal, obs)
    for r in range(rounds):
        if v.status != "ambiguous":
            break
        move, sep = S.plan_probe(ik, cal, obs[-1].q, v.survivors, home=obs[0].q, seed=r)
        assert sep > 0
        q = q + move
        obs.append(slipped(ik, cal, legs, deg, q))
        v = S.solve(ik, cal, obs)
    return v, obs


def test_reads_that_fit_gravity_are_clean(setup):
    ik, cal = setup
    v = S.solve(ik, cal, [slipped(ik, cal, (), [], HOME)])
    assert v.status == "clean" and v.baseline < 0.01


@pytest.mark.parametrize("legs,deg", [((1,), [25.0]), ((4,), [-12.0]), ((0, 3), [30.0, -18.0]), ((2,), [-38.0])])
def test_probing_ranks_the_slip_first(setup, legs, deg):
    """The poses' tolerance grows with their tilt (model error), so a rival can stay within it: the truth is the best, whatever the status."""
    ik, cal = setup
    v, obs = find(ik, cal, legs, deg)
    assert v.best is not None and v.best.legs == legs and v.best.misfit < 0.1
    assert np.allclose(np.degrees(v.best.delta), deg, atol=0.5)


def test_a_well_apart_slip_is_named(setup):
    ik, cal = setup
    v, _ = find(ik, cal, (1,), [25.0])
    assert v.status == "slip"


def test_one_pose_never_names_a_slip(setup):
    ik, cal = setup
    v = S.solve(ik, cal, [slipped(ik, cal, (2,), [20.0], HOME)])
    assert v.best is not None and v.status == "ambiguous" and v.best.legs == (2,)


def test_a_tilt_the_pool_cannot_make_is_unexplained(setup):
    ik, cal = setup
    obs = [slipped(ik, cal, (3,), [25.0], HOME)]
    assert S.solve(ik, cal, obs, max_legs=1, pool=(0,)).status == "unexplained"


def test_a_probe_tells_the_survivors_apart(setup):
    ik, cal = setup
    obs = [slipped(ik, cal, (1, 3), [30.0, 20.0], HOME)]
    v = S.solve(ik, cal, obs)
    assert v.status == "ambiguous" and len(v.survivors) > 1
    move, sep = S.plan_probe(ik, cal, obs[0].q, v.survivors)
    assert sep > 0 and np.abs(move).max() <= np.radians(S.PROBE_DEG) + 1e-9
    assert S.separation(ik, cal, obs[0].q + move, v.survivors, q_from=obs[0].q) == sep


def test_a_solve_without_poses_or_with_no_such_leg_count_is_refused(setup):
    ik, cal = setup
    with pytest.raises(ValueError, match="no rest pose"):
        S.solve(ik, cal, [])
    with pytest.raises(ValueError, match="max_legs 4"):
        S.solve(ik, cal, [slipped(ik, cal, (1,), [20.0], HOME)], max_legs=4)


def test_offsets_under_the_trim_are_no_slip(setup):
    ik, cal = setup
    v = S.solve(ik, cal, [slipped(ik, cal, (3,), [2.5], HOME)])
    assert v.status in ("clean", "slip", "ambiguous") and (v.best is None or all(abs(np.degrees(d)) >= S.TRIM_DEG for d in v.best.delta))


def test_three_legs_stay_among_the_survivors_after_probes(setup):
    """PENALTY charges a leg 15: a sparser explanation that nearly fits may rank first (REAL-like sim: three legs 1 right of 12, so
    slipflow writes one leg at most); the true three legs are still alive and exact."""
    ik, cal = setup
    v, _ = find(ik, cal, (0, 2, 4), [20.0, -25.0, 15.0])
    three = [h for h in v.survivors if h.legs == (0, 2, 4)]
    assert three and np.allclose(np.degrees(three[0].delta), [20.0, -25.0, 15.0], atol=1.0)


def test_the_one_survivor_is_probed_for_its_second_pose(setup):
    ik, cal = setup
    obs = [slipped(ik, cal, (2,), [20.0], HOME)]
    v = S.solve(ik, cal, obs, plausible=None)
    one = v.survivors[:1]
    move, sep = S.plan_probe(ik, cal, obs[0].q, one)
    assert sep > 0 and np.abs(move).max() > 0


def spun(ik, obs_true_q, obs):
    """`obs` with the gyro's hop between consecutive poses: the rotation of the plate's TRUE poses `obs_true_q` (noise-free)."""
    out = [obs[0]]
    for i in range(1, len(obs)):
        out.append(S.Obs(obs[i].q, obs[i].g, imucal.attitude(ik, obs_true_q[i - 1]).T @ imucal.attitude(ik, obs_true_q[i])))
    return out


def test_a_gyro_hop_keeps_the_true_two_legs_alive_where_gravity_alone_has_many(setup):
    """Gravity sees two numbers a pose, so two poses leave a two-leg slip ambiguous. The hop's rotation is held to the tolerance REAL gave it
    (the tilt axes by the FK's own error at both poses, 12-12: 1.6° on a 9° hop; the yaw to 0.25°): one noise-free hop keeps the true legs among
    the survivors with the hop explained, and does not rank them first on its own (the probe planner asks for more yaw)."""
    ik, cal = setup
    legs, deg = (0, 3), [30.0, -18.0]
    q1 = np.radians([8.0, -12.0, 15.0, 6.0, -9.0, 11.0])
    truth = [HOME, q1]
    obs = [slipped(ik, cal, legs, deg, q) for q in truth]
    assert S.solve(ik, cal, obs).status == "ambiguous"
    v = S.solve(ik, cal, spun(ik, truth, obs))
    mine = [h for h in v.survivors if h.legs == legs and np.allclose(np.degrees(h.delta), deg, atol=1.0)]
    assert mine and mine[0].spin_chi < 1.0, v
    assert len(v.survivors) <= len(S.solve(ik, cal, obs).survivors)  # (the hop never adds hypotheses)


def test_a_hop_that_is_not_the_plates_moves_the_hypotheses_away_from_the_truth(setup):
    ik, cal = setup
    legs, deg = (2,), [20.0]
    q1 = np.radians([8.0, -12.0, 15.0, 6.0, -9.0, 11.0])
    obs = [slipped(ik, cal, legs, deg, q) for q in (HOME, q1)]
    wrong = S.Obs(obs[1].q, obs[1].g, imucal.attitude(ik, HOME).T @ imucal.attitude(ik, q1 + np.radians(4.0)))  # (a gyro that read 4° of crank too much)
    good = S.solve(ik, cal, spun(ik, [HOME, q1], obs)).best
    bad = S.solve(ik, cal, [obs[0], wrong]).best
    assert good is not None and good.spin_chi < 1.0
    assert bad is None or bad.spin_chi > good.spin_chi
