"""host/cal/homing.py, level.py, host/cal/calibrate.py on the kinematics alone (no plant): a hidden zero error z, 'the plate
stood level at this setpoint' rows with the hold's own noise, the zero error back and what it leaves."""

import numpy as np
import pytest

from kin.crank import CrankIK
from host.cal import calibrate as C
from host.cal import levelhold as level
from host.cal.homing import Homing

SD = np.radians(level.FLOOR)  # one hold's tilt error


@pytest.fixture(scope="module")
def ik(rig_json):
    return CrankIK(rig_json)


def holds(h: Homing, z, bases, rng):
    for b in bases:
        h.add_tilt(h.level_setpoint(b, z), rng.normal(0, SD, 2), SD)


def left(h: Homing, z, zh, tests=C.TESTS):
    """Max |stands − setpoint| over the tests with the trim zh: (mm, deg)."""
    e = np.array([h.stands(sp, z - zh) - sp for sp in tests])
    return np.abs(e[:, :3]).max(), np.abs(e[:, 3:]).max()


def test_a_zero_error_moves_the_plate_and_its_own_trim_undoes_it(ik):
    h = Homing(ik)
    z = np.random.default_rng(0).normal(0, 0.02, 6)
    sp = C.HOME
    assert np.abs(h.stands(sp, z) - sp)[3:].max() > 0.3  # a 1.1° crank error is a visible tilt
    assert h.stands(sp, z, trim=z) == pytest.approx(sp, abs=1e-6)
    n = h.normal(h.level_setpoint(sp, z), z)
    assert np.abs(n).max() < 1e-9  # the setpoint at which the plate stands level


@pytest.mark.parametrize("seed", range(4))
def test_level_rows_at_several_bases_fix_all_six_offsets(ik, seed):
    rng = np.random.default_rng(seed)
    z = rng.normal(0, 0.02, 6)
    h = Homing(ik)
    holds(h, z, C.BASES, rng)
    zh, cov = h.solve()
    pos, ang = left(h, z, zh)
    assert pos < 1.0 and ang < 0.15, (pos, ang)
    assert np.abs(h.normal(C.HOME, z - zh)).max() < np.radians(0.04)  # home's tilt, the one that matters most
    # the covariance says as much as the error shows
    sd_pose = np.array([h.residual_pose(sp, zh, cov) for sp in C.TESTS])
    assert sd_pose[:, :3].max() < 1.0 and sd_pose[:, 3:].max() < 0.2


def test_one_base_is_not_enough_for_the_workspace(ik):
    """Level at home alone fixes home's tilt but leaves mm and tenths of a degree elsewhere: the bases are needed."""
    errs = []
    for seed in range(4):
        rng = np.random.default_rng(seed)
        z = rng.normal(0, 0.02, 6)
        for bases in ((C.HOME,), C.BASES):
            h = Homing(ik)
            holds(h, z, bases, rng)
            zh, _ = h.solve()
            errs.append(left(h, z, zh)[0])
    one, seven = np.array(errs[0::2]), np.array(errs[1::2])
    assert np.median(one) > 2 * np.median(seven) and one.max() > 2.0


def test_the_prior_bounds_what_tilt_cannot_see(ik):
    h = Homing(ik)
    h.add_tilt(C.HOME, np.zeros(2), SD)
    zh, cov = h.solve()
    assert np.abs(zh).max() < 0.05 and np.linalg.eigvalsh(cov).min() > 0  # bounded, a proper covariance
    assert np.linalg.eigvalsh(cov).max() > 100 * np.linalg.eigvalsh(cov).min()  # and some directions unseen


def test_equilibrium_needs_a_held_ball():
    t = np.arange(0, 3, 0.005)
    cmd = np.tile([0, 0, 30, 1.0, -0.5, 0], (len(t), 1)) + np.random.default_rng(1).normal(0, 0.01, (len(t), 6))
    pos, vel = np.zeros((len(t), 2)), np.zeros((len(t), 2))
    eq = level.equilibrium(t, cmd, pos, vel)
    assert eq is not None and eq["sp"][3:5] == pytest.approx([1.0, -0.5], abs=0.01)
    assert eq["sd"].max() < 0.05
    vel[:, 0] = 200.0  # a ball still rolling
    assert level.equilibrium(t, cmd, pos, vel) is None
    assert level.equilibrium(t[:100], cmd[:100], pos[:100], vel[:100]) is None  # not up to the window yet
    pos[:, 0] = np.nan  # no estimate
    assert level.equilibrium(t, cmd, pos, np.zeros((len(t), 2))) is None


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


def plan_error(ik, bases, bias_sd: float, draws: int = 39) -> float:
    """Per-crank rms (deg) of the zero error left over `draws` hidden draws: a fresh tilt reading per hold, and a placement
    bias per distinct base (bias_sd deg, the same on a repeat: the rolling dead band does not average over a repeat)."""
    err = []
    for seed in range(draws):
        rng = np.random.default_rng(seed)
        z = rng.normal(0, 0.02, 6)
        h, bias = Homing(ik), {}
        try:
            for b in bases:
                key = tuple(np.round(b, 6))
                bias.setdefault(key, rng.normal(0, np.radians(bias_sd), 2))
                h.add_tilt(h.level_setpoint(b, z), rng.normal(0, SD, 2) + bias[key], SD)
            err.append(np.degrees(z - h.solve()[0]))
        except ValueError:  # a draw whose pose has no forward solution (1 of 40)
            continue
    return float(np.sqrt(np.mean(np.square(err))))


def test_the_default_plan_leaves_a_crank_zero_error_under_the_catch_half_tolerance(ik):
    """The plan's 14 distinct certified bases against its first 7: Catch's pingpong tolerance is 0.25°, half of it 0.12°
    (docs/bringup.md §2): 0.099° with the hold's tilt noise alone, 0.14° with a 0.03° placement bias per base."""
    assert len(C.PLAN) == 14 and len({tuple(b) for b in C.PLAN}) == 14 and C.BASES == C.PLAN[:7]
    plan, seven = plan_error(ik, C.PLAN, 0.0), plan_error(ik, C.BASES, 0.0)
    assert plan < 0.12 and plan < 0.75 * seven, (plan, seven)
    assert plan_error(ik, C.PLAN, 0.03) < 0.16
