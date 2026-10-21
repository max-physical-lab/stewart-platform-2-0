"""rl/disturb.py: levels replay bit for bit, the OU part has its stated σ, held-out families never appear."""

import numpy as np

from rl.disturb import Levels, accel, draw, kicks, ou_noise, ou_step


def test_levels_round_trip_and_replay(tmp_path):
    lv = draw(np.random.default_rng(0), 50, 0.8)
    lv.save(tmp_path / "b.npz")
    back = Levels.load(tmp_path / "b.npz")
    t = np.full(50, 3.3)
    np.testing.assert_array_equal(accel(lv, t, np.zeros((50, 2))), accel(back, t, np.zeros((50, 2))))
    np.testing.assert_array_equal(ou_noise(lv, 10), ou_noise(back, 10))
    assert len(lv.take(slice(5, 9))) == 4


def test_ou_is_stationary_at_sigma():
    lv = draw(np.random.default_rng(1), 400, 1.0, families=("noise",))
    ou, z = np.zeros((400, 2)), ou_noise(lv, 4000)
    for i in range(4000):
        ou = ou_step(lv, ou, 1 / 400, z[:, i])
    assert abs(np.std(ou / lv.ou_sigma[:, None]) - 1) < 0.05


def test_hold_out_and_kicks():
    lv = draw(np.random.default_rng(2), 300, 0.5, hold_out=("sine",))
    assert not (lv.family & 8).any() and not lv.sin_a.any()
    lv = draw(np.random.default_rng(3), 300, 1.0, families=("impulse",))
    total = kicks(lv, np.zeros(300), np.full(300, np.inf))
    ref = np.where(np.isfinite(lv.imp_t)[..., None], lv.imp_dv, 0).sum(1)
    np.testing.assert_allclose(total, ref)
