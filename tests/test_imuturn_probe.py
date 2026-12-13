"""host/calrun/imuturn.py's probes (#340): three doubted legs whose whole turns gravity alone cannot tell apart (yaw) are told apart by the
change of gravity a small relative move of each makes. Every gravity-ambiguous mislabel of three legs at two poses (home; REAL's of
12-05) is resolved from the changes its truth makes; with noise the truth still fits; with a wrong model it is right or refused, never wrong."""

import itertools
from collections import Counter

import numpy as np
import pytest

from host.base.refused import Refused
from host.calrun import imuturn as T
from host.cal import imucal
from host.sense import imumount as IM
from kin.crank import CrankIK
from tests.built import fresh_rig

POSES = {"home": np.zeros(6), "real-1205": np.array([-0.21, -0.29, 31.98, 3.46, 0.10, 0.0])}


@pytest.fixture(scope="module")
def rig():
    r = fresh_rig()
    return r, CrankIK(r), IM.sensor_axes(r)


def _ambiguous(ik, axes, pose):
    """(q true, f, legs, ks) of every three-leg mislabel by ±1 turns that gravity alone leaves ambiguous."""
    q = ik.solve(pose)
    f = T.vertical(ik, q, axes)
    out = []
    for legs in itertools.combinations(range(6), 3):
        for ks in itertools.product((-1, 1), repeat=3):
            off = T.turned(q, list(legs), ks)
            if not np.isfinite(T.tilt(ik, off, axes, f)):
                continue
            tab = T.fits(ik, off, list(legs), axes, f)
            if tab[0][0] <= T.OK_DEG and len(T.candidates(tab)) >= 2:
                out.append((q, f, list(legs), ks))
    return out


def _resolve(ik, axes, q, f, legs, ks, df_of):
    off = T.turned(q, legs, ks)
    cands = T.candidates(T.fits(ik, off, legs, axes, f))
    sift = T.Sift(ik, off, legs, cands, axes)
    while (ask := sift.next()) is not None:
        sift.add(ask, df_of(q, *ask))
    return T.turned(off, legs, sift.choose()[0][1])


@pytest.mark.parametrize("where", list(POSES))
def test_every_gravity_ambiguous_three_leg_mislabel_is_resolved_by_the_probes(rig, where):
    _, ik, axes = rig
    cases = _ambiguous(ik, axes, POSES[where])
    assert len(cases) >= 40  # (64 of the 160 at both poses: gravity alone refuses these)
    for q, f, legs, ks in cases:
        out = _resolve(ik, axes, q, f, legs, ks, lambda q_, leg, d: T.change(ik, q_, leg, d, axes))
        assert np.allclose(out, q), (legs, ks)


def test_the_c1204a_case_gravity_refuses_and_the_probes_resolve(rig):
    """c1204a's boot: k = +1/+1/−1 on three legs (here 0, 1, 2 at REAL's 12-05 pose): refused by gravity, resolved by the probes."""
    _, ik, axes = rig
    q = ik.solve(POSES["real-1205"])
    f = T.vertical(ik, q, axes)
    legs, ks = [0, 1, 2], (1, 1, -1)
    with pytest.raises(Refused, match="no whole turns fit alone"):
        T.choose(ik, T.turned(q, legs, ks), legs, axes, f)
    out = _resolve(ik, axes, q, f, legs, ks, lambda q_, leg, d: T.change(ik, q_, leg, d, axes))
    assert np.allclose(out, q)


def _short(ik, axes, k: float):
    """The gravity changes of a machine whose step is `k` of what was asked (the drive's own error, backlash left in): what the probe reads."""

    def df(q, leg, d):
        a = np.asarray(q, float).copy()
        a[leg] += d * np.radians(T.TAKEUP_DEG)
        b = a.copy()
        b[leg] += d * np.radians(T.PROBE_DEG) * k
        return T.vertical(ik, b, axes) - T.vertical(ik, a, axes)

    return df


@pytest.mark.parametrize("where", list(POSES))
def test_noise_and_a_model_off_from_the_machine_never_choose_a_wrong_turn(rig, where):
    """The IMU's noise (0.02° a reading: 100 samples' mean), the model's legs off from the machine's (rods or cranks 1% long), the step the
    drive made 10% short of the one asked (the fitted scale, GAIN). The search is ±MAX_DOUBT, so some candidates sit 0.2° apart in the
    probes' prediction (at home, (1,1,1) against (2,0,0)): a noisy or short probe may then refuse, never take the wrong one. Measured, 160 cases
    a pose: home noise 156 resolved (4 refused), home short step 432 of 480 (48 refused; three models), REAL 12-05's pose all resolved.
    Zero wrong in every trial."""
    r, ik, axes = rig
    rng = np.random.default_rng(7)
    noisy = lambda q_, leg, d: T.change(ik, q_, leg, d, axes) + rng.normal(0, np.radians(0.02), 3)
    off = {k: CrankIK({**r, "legs": [dict(leg, **{k: float(leg[k]) * 1.01}) for leg in r["legs"]]}) for k in ("rod_len", "crank_len")}
    trials = Counter()
    for q, f, legs, ks in _ambiguous(ik, axes, POSES[where]):
        for model, df_of in [(ik, noisy), *((m, _short(ik, axes, 0.9)) for m in (ik, *off.values()))]:
            try:
                out = _resolve(model, axes, q, f, legs, ks, df_of)
                trials["ok" if np.allclose(out, q) else "wrong"] += 1
            except Refused:
                trials["refused"] += 1
    assert trials["wrong"] == 0, dict(trials)
    assert trials["ok"] >= 0.85 * sum(trials.values()), dict(trials)


def test_no_choice_fits_the_probes_alone_is_refused(rig):
    """Changes no choice predicts (the plate did not follow: a step 0 long) are refused, not fitted."""
    _, ik, axes = rig
    q, f, legs, ks = _ambiguous(ik, axes, POSES["real-1205"])[0]
    with pytest.raises(Refused, match="the probes fit no whole turns alone"):
        _resolve(ik, axes, q, f, legs, ks, lambda q_, leg, d: np.zeros(3))


# REAL 12-13 (felix link log 20261213-075309): the rest pose, legs 0/1/2/5 re-zeroed, the calibration board off. The run's read q, its 48
# gravity candidates, its one probe (leg 5) and measured change, and the stored IMU calibration (rev 2005): that probe alone left the truth
# at 0.110° and the next at 0.163° (< D_APART_DEG), refused.
CAL_1213 = imucal.Cal(
    np.array([[-0.032529, -0.492719, 0.869580], [0.011468, -0.870167, -0.492623], [0.999405, -0.006052, 0.033956]]),
    np.array([1.002057, 0.988575, 1.019445]),
    np.array([0.022700, 0.014938, 0.144006]),
    np.array([0.019625, -0.012152]),
    2005,
)
Q_1213 = np.array([-0.144141, 0.069198, -0.153583, 0.204916, -0.200115, 0.140715])
LEGS_1213, FIRST_1213 = [0, 1, 2, 5], (5, 1)
DF_1213 = np.array([-0.005874, 0.000766, 0.062950])
CANDS_1213 = [
    tuple(map(int, c.split(",")))
    for c in (
        "1,-2,3,-3 1,-1,2,-2 0,-1,1,-1 0,0,0,0 -1,2,-2,2 2,-1,3,-3 -1,-4,3,-2 1,0,1,-1 4,1,2,-3 0,-2,2,-2 -3,-1,-1,1 -1,-1,0,0 "
        "1,1,0,0 0,-3,3,-3 -2,1,-2,2 4,1,2,-4 2,0,2,-2 0,1,-1,1 1,3,-1,1 3,0,2,-3 -2,-3,2,-1 3,2,1,-2 -1,0,-1,1 -3,-2,0,1 "
        "2,3,-1,0 2,-1,3,-4 4,2,1,-3 3,0,3,-4 3,0,3,-3 3,1,2,-3 -1,-4,4,-2 -1,-2,1,-1 0,3,-2,2 0,-3,3,-2 -1,-3,3,-2 -2,-4,3,-1 "
        "0,-3,4,-3 2,2,0,-1 2,0,2,-3 -2,-2,1,0 2,1,1,-1 3,3,0,-1 1,-2,4,-3 2,1,1,-2 3,1,1,-2 -1,-3,2,-2 1,-2,3,-4 -2,-4,3,-2 0,-2,3,-2"
    ).split()
]


def test_the_probes_that_close_only_for_the_survivors_are_made_after_the_first(rig):
    """A choice the first probe ruled out no longer narrows the next: the second probe closes and tells the two left apart."""
    _, ik, _ = rig
    assert T.plan(ik, Q_1213, LEGS_1213, CANDS_1213, CAL_1213) == [FIRST_1213]  # (one leg closes for all 48)
    sift = T.Sift(ik, Q_1213, LEGS_1213, CANDS_1213, CAL_1213)
    assert sift.next() == FIRST_1213
    sift.add(FIRST_1213, DF_1213)
    with pytest.raises(Refused, match="best 0.110°, next 0.163°"):
        sift.choose()
    while (ask := sift.next()) is not None:
        sift.add(ask, T.change(ik, Q_1213, *ask, CAL_1213))  # (the truth's own change, as the model has it)
    assert len(sift.probes) > 1 and sift.choose()[0][1] == (0, 0, 0, 0)


def test_a_sagged_rest_where_no_path_closes_for_every_choice_probes_the_plausible_ones(rig):
    """REAL 12-13, later (motors off, the plate sagged): every leg's probe was blocked by some choice gravity puts 3.5° or more off."""
    _, ik, _ = rig
    q = ik.solve(np.array([-3.246, 3.272, 22.162, -3.456, 0.324, 0.776]))
    table = T.fits(ik, q, LEGS_1213, CAL_1213, T.vertical(ik, q, CAL_1213))
    cands = T.candidates(table)
    with pytest.raises(Refused, match="closes for every"):
        T.plan(ik, q, LEGS_1213, cands, CAL_1213)
    sift = T.Sift(ik, q, LEGS_1213, cands, CAL_1213, [ks for a, ks in table if a <= T.OK_DEG])
    while (ask := sift.next()) is not None:
        sift.add(ask, T.change(ik, q, *ask, CAL_1213))
    assert sift.choose()[0][1] == (0, 0, 0, 0)
