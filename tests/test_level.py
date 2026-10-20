"""host/level.py: the plate's level error from contacts (synthetic: the law's rebound off the true normal)."""

import numpy as np
import pytest

from balance.ball import BALLS
from balance.kin import CrankIK
from host.level import FLOOR, LIMIT, PRIOR, RAMP, SENT, STREAK, Level, ramp
from returning.strike import law as law_of
from returning.strike import strike

BALL = BALLS["golf"]
LAW = law_of(BALL)
POSES = [[0, 0, 30, 0, 0, 0], [5, -3, 25, 12, -8, 0], [-4, 6, 35, -15, 10, 0]]


def contact(lv: Level, pose, d, v_in, u=0.0, sd=20.0, rng=None, trim=None):
    """A contact on `pose` with zero error d (the host trimmed by trim): v_out the law's off the true normal, plus
    noise of sd mm/s."""
    n = lv.normal(pose, d, trim)
    v_out = strike(np.asarray(v_in) * 1e-3, np.zeros(3), n, u * 1e-3, LAW, BALL)["v"] * 1e3
    C = np.eye(3) * sd ** 2
    if rng is not None:
        v_out = v_out + rng.normal(0, sd, 3)
    return {"t": 0.0, "v_in": np.asarray(v_in, float), "v_out": v_out, "C_in": C, "C_out": C}


def test_the_zero_error_of_a_tilt_tilts_pose_zero(rig_json):
    lv = Level(CrankIK(rig_json))
    n = lv.normal([0, 0, 0, 0, 0, 0], [1.0, -0.5], None)
    assert np.degrees(np.arcsin(n[1])) == pytest.approx(-1.0, abs=0.05)
    assert lv.normal([0, 0, 0, 0, 0, 0], [1.0, -0.5], lv.zero([1.0, -0.5])) == pytest.approx([0, 0, 1], abs=1e-9)


@pytest.mark.parametrize("pose", POSES)
def test_contacts_find_the_tilt(rig_json, pose):
    lv = Level(CrankIK(rig_json))
    rng = np.random.default_rng(3)
    d = np.array([1.2, -0.7])
    for v_in in ([300.0, 200.0, -3000.0], [-500.0, 100.0, -2500.0], [100.0, -600.0, -3500.0]):
        assert lv.observe(contact(lv, pose, d, v_in, rng=rng), pose, 0.0, LAW, BALL, None)
    assert np.all(np.abs(lv.mean - d) < 3 * lv.sd) and np.all(lv.sd < 0.3 * PRIOR)


def test_a_trimmed_host_sees_the_rest(rig_json):
    """With the trim at the truth the contact reads no error, the estimate stays (the observation is the total)."""
    lv = Level(CrankIK(rig_json))
    d = np.array([0.8, 0.4])
    lv.mean = d.copy()
    trim = lv.zero(d)
    assert lv.observe(contact(lv, POSES[1], d, [200.0, 0.0, -3000.0], sd=5.0, trim=trim), POSES[1], 0.0, LAW, BALL, trim)
    assert lv.mean == pytest.approx(d, abs=0.05)


def test_a_rebound_off_another_plate_is_refused(rig_json):
    lv = Level(CrankIK(rig_json))
    m = contact(lv, POSES[0], [0.0, 0.0], [200.0, 0.0, -3000.0], sd=5.0)
    m["v_out"] = m["v_out"] + np.array([400.0, 0.0, 0.0])  # a rim hit: 8° off
    assert not lv.observe(m, POSES[0], 0.0, LAW, BALL, None) and lv.rejected == {"gate": 1}


def test_the_ramp_is_rate_limited_and_ends_in_none():
    assert ramp(None, np.full(6, 0.01), 1 / 800) == pytest.approx(np.full(6, RAMP / 800))
    cur = np.full(6, RAMP / 1600)
    assert ramp(cur, None, 1 / 800) is None and ramp(None, None, 1 / 800) is None


def test_the_trim_is_solved_once_per_mean(rig_json, monkeypatch):
    lv = Level(CrankIK(rig_json))
    lv.mean = np.array([0.5, -0.2])
    t0 = lv.trim()
    monkeypatch.setattr(lv, "zero", lambda d: pytest.fail("solved again"))
    assert lv.trim() is t0


def test_the_mean_stays_in_the_support_and_a_streak_forgets_it(rig_json):
    lv = Level(CrankIK(rig_json))
    d = np.array([1.5, 0.0])  # at the edge: contacts that pull past it are held there
    for v_in in ([300.0, 200.0, -3000.0], [-500.0, 100.0, -2500.0], [100.0, -600.0, -3500.0]):
        lv.observe(contact(lv, POSES[0], d + [0.4, 0], v_in, sd=5.0), POSES[0], 0.0, LAW, BALL, None)
    assert np.all(np.abs(lv.mean) <= LIMIT) and lv.n >= 1
    m = contact(lv, POSES[0], [0.0, 0.0], [200.0, 0.0, -3000.0], sd=5.0)
    m["v_out"] = m["v_out"] + np.array([400.0, 0.0, 0.0])
    for _ in range(STREAK):
        lv.observe(m, POSES[0], 0.0, LAW, BALL, None)
    assert lv.diverged == 1 and np.all(lv.mean == 0) and lv.sd == pytest.approx([PRIOR, PRIOR])


def test_the_covariance_has_a_floor_and_grows_per_throw(rig_json):
    lv = Level(CrankIK(rig_json))
    rng = np.random.default_rng(5)
    for k in range(30):
        lv.observe(contact(lv, POSES[k % 3], [0.3, 0.3], [300.0, 200.0 - 20 * k, -3000.0], sd=2.0, rng=rng), POSES[k % 3],
                   0.0, LAW, BALL, None)
    assert np.all(lv.sd >= FLOOR - 1e-12)
    sd = lv.sd.copy()
    lv.new_throw()
    assert np.all(lv.sd > sd)


def test_a_zero_error_moves_the_workspace_less_than_the_sent_bound(rig_json):
    """SENT's numbers: FK(IK(P) − Z(δ)) − P over random poses of the task box, |δ| ≤ LIMIT per axis."""
    lv = Level(CrankIK(rig_json))
    rng = np.random.default_rng(0)
    worst = np.zeros(2)
    for _ in range(150):
        P = np.r_[rng.uniform(-25, 25, 2), 30 + rng.uniform(-25, 25), rng.uniform(-20, 20, 2), rng.uniform(-20, 20)]
        try:
            q = lv.ik.solve(P, lv.q0)
        except ValueError:
            continue
        for d in ([LIMIT, LIMIT], [LIMIT, -LIMIT]):
            dev = np.abs(lv.ik.forward(q - lv.zero(d), P) - P)
            worst = np.maximum(worst, [dev[:3].max(), dev[3:].max()])
    assert np.all(worst < SENT)
