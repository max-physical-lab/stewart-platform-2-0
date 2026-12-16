"""host/cal/homing.py and host/cal/calibrate.py on the kinematics alone (no plant): a hidden zero error z moves the plate, and the zero's
covariance (the vision zero's: two stills, host/cal/camnoise.py) leaves a residual the gate (ident/step_zero.py) judges."""

import numpy as np
import pytest

from kin.crank import CrankIK
from host.cal import calibrate as C
from host.cal.camnoise import SIGMA_STILL_RAD
from host.cal.homing import Homing
from ident import step_zero as Z


@pytest.fixture(scope="module")
def ik(rig_json):
    return CrankIK(rig_json)


def test_a_zero_error_moves_the_plate_and_its_own_trim_undoes_it(ik):
    h = Homing(ik)
    z = np.random.default_rng(0).normal(0, 0.02, 6)
    sp = C.HOME
    assert np.abs(h.stands(sp, z) - sp)[3:].max() > 0.3  # a 1.1° crank error is a visible tilt
    assert h.stands(sp, z, trim=z) == pytest.approx(sp, abs=1e-6)


def test_the_vision_zeros_covariance_leaves_the_plate_inside_the_steps_gate_and_matches_what_a_draw_shows(ik):
    h, cov = Homing(ik), np.eye(6) * SIGMA_STILL_RAD**2 / Z.N_STILLS
    c = C.check(ik, C.Cal(np.zeros(6), cov, Z.N_STILLS))
    assert c["pos_mm"] < Z.GATE_MM and c["rpy_deg"] < Z.GATE_DEG and c["tilt_deg"] < Z.TILT_DEG, c
    draws = np.random.default_rng(3).multivariate_normal(
        np.zeros(6), cov, 200
    )  # the error the covariance says is left, drawn
    seen = np.array([h.stands(C.HOME, np.zeros(6), trim=-d) - C.HOME for d in draws])
    said = h.residual_pose(C.HOME, np.zeros(6), cov)
    assert np.std(seen[:, 2]) == pytest.approx(said[2], rel=0.3) and np.std(seen[:, 3]) == pytest.approx(
        said[3], rel=0.3
    )


def test_cal_round_trips(ik, tmp_path):
    cal = C.Cal(np.arange(6) * 1e-3, np.eye(6), 5)
    cal.save(tmp_path / "c.json")
    back = C.Cal.load(tmp_path / "c.json")
    assert back.zero == pytest.approx(cal.zero) and back.n == 5


def test_a_run_round_trips_through_a_file(tmp_path):
    from host.tapes.runlog import Health, RunLog

    n = 5
    run = RunLog(
        np.arange(n) * 1e-3,
        np.zeros((n, 6)),
        np.zeros((n, 6)),
        np.ones((n, 6)),
        np.zeros(n),
        np.ones((n, 6)),
        np.arange(3) * 8e-3,
        [np.ones((5, 2)), None, np.ones((5, 2)) * 2],
        Health.absent(),
        frame_truth_t=np.arange(3) * 8e-3 - 0.02,
        meta={"latency": 0.02},
    )
    run.save(tmp_path / "r.npz")
    back = RunLog.load(tmp_path / "r.npz")
    assert back.frame_px[1] is None and back.frame_px[2] == pytest.approx(run.frame_px[2])
    assert back.meta == {"latency": 0.02} and back.reads(0)[0] == pytest.approx(run.reads(0)[0])


def test_a_single_crank_step_names_its_leg_and_direction(ik):
    from ident import legmap

    rng = np.random.default_rng(2)
    J = np.linalg.inv(ik.jacobian(C.HOME))
    assert legmap.confusable(ik, C.HOME) > 20.0  # degrees between any two legs' columns: no pair is nearly alike
    for leg in range(6):
        for sign in (1, -1):
            step = sign * np.radians(3.0)
            delta = J[:, leg] * step + rng.normal(0, [0.05] * 3 + [0.01] * 3)  # marker-camera noise on a 3° step
            m = legmap.match(ik, C.HOME, delta)
            assert (m["leg"], m["sign"]) == (leg, sign) and m["cos"] > 0.99 > m["runner_up"] + 0.2
