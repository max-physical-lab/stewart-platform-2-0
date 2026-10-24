"""The slide planned with the certified tilt (docs/catching-frontier.md §2, §4): the plate need not stand under the contact.

The intercept slides the plate to the ball's predicted landing point, wherever that is, and the tilt table (home.tilt,
catching/tiltcap.py) proves 8° at the centre line and falls to 0 toward the lateral reach's edge (z 25 mm: from d 20 mm
some directions, from 40 mm all), so a ball landing far out met a plate that could not steer it. The ball lands on the
plate wherever it is within the plate's radius, and steer already plans the contact point's offset c (the lift n·c):
the plate's centre may stand TOWARD HOME from the landing point. `pull` returns the plate goal for the contact at
`goal` (pose x, y, from home) and z the heave plan has there: the least pull-in κ (steps of STEP, up to `spec.pull_max`)
at which g (the guard's cap, the plans' too) allows `spec.pull_need` deg toward any push (the least sector), else the κ with the most. The contact
then sits κ out from the plate's centre.
"""

from __future__ import annotations

import numpy as np

from .tiltcap import envelope

STEP = 5.0  # mm between the pull-ins tried


def pull(goal, z: float, pull_max: float, need: float) -> np.ndarray:
    """The plate goal (pose x, y): `goal` pulled toward home by the least κ ≤ pull_max with g(κ) ≥ need, else the most-cap κ
    (the least on a tie); `goal` itself when pull_max is 0 or it is at home."""
    goal = np.asarray(goal, float)
    d = float(np.hypot(*goal))
    if pull_max <= 0.0 or d < 1e-9:
        return goal
    ks = np.arange(0.0, min(pull_max, d) + 1e-9, STEP)
    poses = np.zeros((len(ks), 6))
    poses[:, :2] = goal[None] * ((d - ks) / d)[:, None]
    poses[:, 2] = z
    c = envelope(poses, many=True)  # g toward any push (the plans and the guard read g: catching/tiltcap.py)
    ok = np.flatnonzero(c >= need)
    k = int(ok[0]) if ok.size else int(np.argmax(c))
    return goal * ((d - ks[k]) / d)
