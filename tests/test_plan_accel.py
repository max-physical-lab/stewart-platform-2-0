"""host/rules/planning.py plan_move holds the crank acceleration cap itself (11-30), less the trim's share (A_PLAN, 12-01): a move planned at full speed is timed to the cap, so the
certification at the tick (host/safety/accel.py, the same check the way home and the runtime guard use) passes it, and the cap binds."""

import numpy as np
import pytest

from host.base.rigdata import PARK_POSE
from host.safety.accel import A_PLAN
from host.safety.accel import crank_path, peak_accel, ticks
from host.session.homeplan import home_plan
from host.served.realtwin import twin_of
from host.cal.calibrate import HOME
from core.rig import rig_of

RATE = 800.0
MOVES = ([0, 0, 4, 0, 0, 0], [0, 0, 30, 0, 0, 0], [15, -10, 10, 0, 0, 0], [0, 0, 10, 8, 0, 0], [0, 0, 10, 0, -6, 5])


@pytest.fixture(scope="module")
def twin():
    from kin.crank import CrankIK

    _, safety = twin_of("golf")
    rig = rig_of()
    yield safety, rig, CrankIK(rig)
    safety.close()


@pytest.mark.parametrize("d", MOVES)
def test_a_full_speed_move_is_timed_to_the_cap_and_certified(twin, d):
    safety, rig, ik = twin
    start = np.asarray(HOME, float)
    plan = home_plan(safety, rig, RATE, start, start + d, 1.0)  # refused (ValueError) past the cap at the tick
    a = peak_accel(crank_path(ik, ticks(plan, RATE), RATE), 1 / RATE)[0]
    assert a <= A_PLAN * (1 + 1e-9)
    assert a > 0.97 * A_PLAN, (
        a
    )  # the cap binds: the move is not timed slower than it (the tick's mean of q̈ reads just under the peak)


def _plate_s(start, end) -> float:
    """The shortest T the plate's fixed-way limits allow for one leg (mm, deg): the largest of
    1.875·d/v and sqrt(5.7735·d/a) over translation (norm of x,y,z) and tilt (norm of roll,pitch,yaw)."""
    d = np.asarray(end, float) - np.asarray(start, float)
    dt, dr = float(np.linalg.norm(d[:3])), float(np.linalg.norm(d[3:]))
    return max(
        1.875 * dt / 40.0, float(np.sqrt(5.7735 * dt / 40.0)), 1.875 * dr / 8.0, float(np.sqrt(5.7735 * dr / 16.0))
    )


@pytest.mark.parametrize("d", MOVES)
def test_a_fixed_way_takes_at_least_the_plates_time(twin, d):
    """No speed asked (the fixed way): timed by the plate (host/base/rigdata.py), never under
    _plate_s, and its crank acceleration at the tick within the cap the full-speed move binds."""
    safety, rig, ik = twin
    home = np.asarray(HOME, float)
    start = home + d
    plan = home_plan(safety, rig, RATE, start, home)
    assert plan.T >= _plate_s(start, home) * (1 - 1e-9)
    assert peak_accel(crank_path(ik, ticks(plan, RATE), RATE), 1 / RATE)[0] <= A_PLAN * (1 + 1e-9)


def test_the_park_way_home_takes_the_plates_time(twin):
    safety, rig, ik = twin
    home = np.asarray(HOME, float)
    plan = home_plan(safety, rig, RATE, np.asarray(PARK_POSE, float), home)
    assert plan.T >= _plate_s(PARK_POSE, home) * (1 - 1e-9)
    assert peak_accel(crank_path(ik, ticks(plan, RATE), RATE), 1 / RATE)[0] <= A_PLAN * (1 + 1e-9)


@pytest.mark.parametrize(
    "d", ([0.025, 0.037, 0.176, -0.013, -0.011, -0.011], [0.03, -0.02, 0.01, 0, 0, 0.01], [0.0005, 0, 0, 0, 0, 0])
)
def test_a_move_shorter_than_a_few_ticks_is_certified(twin, d):
    """The bench (11-30): a Go home from 0.2 mm away was refused at 5,278 deg/s², its last tick cut while the plan still moved."""
    safety, rig, ik = twin
    start = np.asarray(HOME, float) + d
    plan = home_plan(safety, rig, RATE, start, np.asarray(HOME, float), 1.0)
    assert peak_accel(crank_path(ik, ticks(plan, RATE), RATE), 1 / RATE)[0] <= A_PLAN * (1 + 1e-9)
