"""The drives' feasibility limits derived from a fitted law (the env's; the live host's are frozen: catching/slew.py `frozen`)."""

from __future__ import annotations

import math

import numpy as np

from catching.slew import HEAD_A, HEAD_W


def limits(law: dict, RPM_MAX: float) -> tuple[float, float]:
    """(W_LIM rad/s, A_LIM rad/s²) at the crank from the drive model's constants (rl/cascade.py constants) and the F5 cap (host/machine.py
    RPM_MAX: passed in, as host/ reaches balance/plant.py, whose import-time reads must stay out of a kernel's closure)."""
    from .cascade import ceiling, constants

    c = constants(law)
    N = c["n_gear"]
    w_cap = RPM_MAX * 2 * math.pi / 60 / N
    a = ceiling(1.0, 0.75 * RPM_MAX * 2 * math.pi / 60, c["amax"], c["dw"], c["acc_t"], c["brk_t"])
    mi = np.asarray(c["minv"])
    a_crank = float(np.diag(mi).min() * N * c["j0"] * a)
    return HEAD_W * w_cap, HEAD_A * a_crank
