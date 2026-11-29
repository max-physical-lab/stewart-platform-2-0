"""host/planning.py plan_move holds the X68 crank acceleration cap itself (11-30): a move planned at full speed is timed to the cap, so the
certification at the tick (host/accel_check.py, the same check the way home and the runtime guard use) passes it, and the cap binds."""

import numpy as np
import pytest

from host.accel_bound import A_LIM
from host.accel_check import crank_path, peak_accel
from host.realtwin import home_plan, rig_of, twin_of
from ident.calibrate import HOME

RATE = 800.0
MOVES = ([0, 0, 4, 0, 0, 0], [0, 0, 30, 0, 0, 0], [15, -10, 10, 0, 0, 0], [0, 0, 10, 8, 0, 0], [0, 0, 10, 0, -6, 5])


@pytest.fixture(scope="module")
def twin():
    from balance.kin import CrankIK

    _, safety = twin_of("golf")
    rig = rig_of()
    yield safety, rig, CrankIK(rig)
    safety.close()


@pytest.mark.parametrize("d", MOVES)
def test_a_full_speed_move_is_timed_to_the_cap_and_certified(twin, d):
    safety, rig, ik = twin
    start = np.asarray(HOME, float)
    plan = home_plan(safety, rig, RATE, start, start + d, 1.0)  # refused (ValueError) past the cap at the tick
    a = peak_accel(crank_path(ik, [plan(i / RATE) for i in range(int(plan.T * RATE) + 1)], RATE), 1 / RATE)[0]
    assert a <= A_LIM * (1 + 1e-9)
    assert a > 0.97 * A_LIM, a  # the cap binds: the move is not timed slower than it (the tick's mean of q̈ reads just under the peak)
