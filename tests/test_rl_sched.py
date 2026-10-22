"""rl/overlap.py: the exploration and step-size schedules (the σ A/B's arms)."""

import numpy as np
import torch as th

from rl.overlap import LinearLR, anneal_std


class _P:
    log_std = th.nn.Parameter(th.zeros(6))


def test_std_anneal_log_is_linear_in_log_sigma():
    for t, want in ((0, 0.25), (15e6, np.sqrt(0.25 * 0.03)), (30e6, 0.03), (60e6, 0.03)):
        anneal_std(_P, (0.25, 0.03, 30e6, "log"), int(t))
        assert np.allclose(_P.log_std.exp().detach().numpy(), want)


def test_linear_lr_falls_to_zero_and_is_set_by_the_step():
    lr = LinearLR(3e-4, 40e6)
    for t, want in ((0, 3e-4), (10_000_000, 2.25e-4), (40_000_000, 0.0), (50_000_000, 0.0)):
        lr.at(t)
        assert np.isclose(lr(0.123), want)  # SB3's progress argument is ignored
