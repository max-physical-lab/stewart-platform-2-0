"""The drive fit's excitation: full-pose setpoint streams of the kind a 6-D policy sends (rl/fit.py).

At the policy rate (POLICY_HZ) the target is held; at each decision it is redrawn with a probability that is
itself drawn per segment (from every step: jitter, to rarely: steps and holds), as an offset from home inside
rl/region.py excite() (where the plate goes under the region: the box plus the drives' overshoot, so one set of
recordings serves any SHRINK; corners the host cannot reach it holds short of, and the fit sees what it sent)
scaled by a log-uniform amplitude (small corrections to full-box jumps), per
DOF independently (some segments move one DOF alone, so cross-talk shows), in the region's coordinates (rl/region.py
to_pose: the pose frame's are poses). The host streams it as it is (no
rate limit: the drives' own limits are what the fit measures).
Units: mm, deg; (ticks, 6) setpoints in pose order.
"""

from __future__ import annotations

import numpy as np

from .region import excite, to_pose

POLICY_HZ = 100
SEGMENT = (0.2, 1.5)  # s: how long one way of moving lasts


def stream(seed: int, duration: float, home, rate: float, box: np.ndarray | None = None) -> np.ndarray:
    box = excite() if box is None else box
    rng = np.random.default_rng(seed)
    per = int(round(rate / POLICY_HZ))
    steps = int(duration * POLICY_HZ)
    out = np.empty((steps, 6))
    tgt = np.zeros(6)
    i = 0
    while i < steps:
        n = int(rng.uniform(*SEGMENT) * POLICY_HZ)
        p_new = np.exp(rng.uniform(np.log(0.03), 0.0))  # chance of a new target per decision
        amp = np.exp(rng.uniform(np.log(0.05), 0.0))
        mask = np.ones(6) if rng.uniform() < 0.6 else (np.arange(6) == rng.integers(6)).astype(float)
        for _ in range(min(n, steps - i)):
            if rng.uniform() < p_new:
                tgt = np.where(mask > 0, rng.uniform(-1, 1, 6) * box * amp, tgt)
            out[i] = tgt
            i += 1
    return np.asarray(home, float) + np.repeat(to_pose(out), per, axis=0)  # the region's coordinates → poses
