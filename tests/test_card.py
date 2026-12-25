"""bench/card/trial.py: the raw record of a run, as the ball tests keep it."""

import numpy as np
import pytest

from bench.card.trial import SIGHT_HZ, from_log, thin


def test_a_dense_log_is_thinned_to_the_cameras_rate_and_from_log_reads_a_simulator_log():
    t = np.arange(0.0, 5.0, 0.001)
    assert np.diff(t[thin(t, SIGHT_HZ)]).min() >= 1 / SIGHT_HZ - 1e-9
    log = {"t": t, "pos": np.stack([40 * np.exp(-t), 0 * t], axis=1), "cmd": np.zeros((len(t), 6))}
    tr = from_log(log, meta={"variant": "a"}, cap_deg=12.0)
    assert len(tr.t) < 5 * 61 and tr.t_end == pytest.approx(4.999)
