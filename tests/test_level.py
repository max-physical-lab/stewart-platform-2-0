"""host/level.py: the trim ramp and the SENT bound on what a zero error moves."""

import numpy as np
import pytest

from balance.kin import ZERO, CrankIK
from host.level import RAMP, SENT, ramp

LIMIT = 1.5  # deg per axis: the zero error a calibration leaves at most (U(±1.5°))


def test_the_ramp_is_rate_limited_and_ends_in_none():
    assert ramp(None, np.full(6, 0.01), 1 / 800) == pytest.approx(np.full(6, RAMP / 800))
    cur = np.full(6, RAMP / 1600)
    assert ramp(cur, None, 1 / 800) is None and ramp(None, None, 1 / 800) is None


def test_a_zero_error_moves_the_workspace_less_than_the_sent_bound(rig_json):
    """SENT's numbers: FK(IK(P) − Z(δ)) − P over random poses of the task box, |δ| ≤ LIMIT per axis."""
    ik = CrankIK(rig_json)
    q0 = ik.solve(ZERO, np.zeros(ik.n))
    zero = lambda d: ik.solve([0.0, 0.0, 0.0, d[0], d[1], 0.0], q0) - q0  # noqa: E731 (the encoders' zeros of a tilt d at pose 0)
    rng = np.random.default_rng(0)
    worst = np.zeros(2)
    for _ in range(150):
        P = np.r_[rng.uniform(-25, 25, 2), 30 + rng.uniform(-25, 25), rng.uniform(-20, 20, 2), rng.uniform(-20, 20)]
        try:
            q = ik.solve(P, q0)
        except ValueError:
            continue
        for d in ([LIMIT, LIMIT], [LIMIT, -LIMIT]):
            dev = np.abs(ik.forward(q - zero(d), P) - P)
            worst = np.maximum(worst, [dev[:3].max(), dev[3:].max()])
    assert np.all(worst < SENT)
