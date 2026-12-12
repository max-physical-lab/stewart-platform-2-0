"""host/calrun/imuturn.py's probes (#340): three doubted legs whose whole turns gravity alone cannot tell apart (yaw) are told apart by the
change of gravity a small relative move of each makes. Every gravity-ambiguous mislabel of three legs at two poses (home; REAL's of
12-05) is resolved from the changes its truth makes; with noise the truth still fits; with a wrong model it is right or refused, never wrong."""

import itertools
from collections import Counter

import numpy as np
import pytest

from host.base.refused import Refused
from host.calrun import imuturn as T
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
    probes = T.plan(ik, off, legs, cands, axes)
    df = [df_of(q, leg, d) for leg, d in probes]
    return T.choose_probed(ik, off, legs, cands, probes, axes, df)[0]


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
