"""The slide planned with the certified tilt (docs/catching-frontier.md §2, §4): the plate need not stand under the contact.

The intercept slides the plate to the ball's predicted landing point, wherever that is, and the tilt table (home.tilt,
catching/tiltcap.py) proves 8° at the centre line and falls to 0 toward the lateral reach's edge (z 25 mm: from d 20 mm
some directions, from 40 mm all), so a ball landing far out met a plate that could not steer it. The ball lands on the
plate wherever it is within the plate's radius, and steer already plans the contact point's offset c (the lift n·c):
the plate's centre may stand TOWARD HOME from the landing point. `pull` returns the plate goal for the contact at
`goal` (pose x, y, from home) and z the heave plan has there: the least pull-in κ (steps of STEP, up to `spec.pull_max`)
at which the cap allows `spec.pull_need` deg toward any push (the least sector), else the κ with the most. The contact then sits κ out from the
plate's centre (κ also bounded by the plate's rim when the ball lands beyond the reach clamp: `pull_room`).

The cap is g (`tiltcap.envelope`: the guard's cap, the plans' too, SLOPE 2 deg/mm away from a table cell) by default. The runtime shield's cap
(catching/shield.py `cap_under`, Lipschitz L = drive_ratio 0.36 deg/mm) is stricter where the table is steep: over 1728 sampled 8 deg poses
it was below g at 528, by up to 4.5 deg at d 20-60 mm, where the pull lands, so a tilt planned to g's cap is clipped to the shield's.
`CatchSpec.pull_shield` (default on) plans the pull with the shield's (`Shield.cap_any`; FilteredCatch only): paired n 1792, +2.7 [+1.5, +4.0] points, vh 1000 ψ 180 +9.2 [+5.6, +12.9] (docs/catching-frontier.md §4).
"""

from __future__ import annotations

import math

import numpy as np

from .machine import assets
from . import tiltcap
from .tiltcap import envelope

STEP = 5.0  # mm between the pull-ins tried
EDGE_PAD = 10.0  # mm: the contact stays this far (and the ball's radius) inside the plate's rim (the landing prediction's error: a few mm, the ball's own rolling on contact)


def plate_radius() -> float:
    """mm: the plate disc's radius (rig.json platform.radius)."""
    return float(assets()[0]["platform"]["radius"])


def pull_room(far: float, d: float, ball_r: float) -> float:
    """mm: the pull-in κ the plate rim allows, for a contact `far` from home when the plate goal was clamped to `d` (the reach, the band): the
    contact then sits (far − d) + κ from the plate's centre and must stay within the plate less the ball and EDGE_PAD. ≤ 0: no pull-in
    (a contact already past what the plate holds is not pulled farther from it)."""
    return plate_radius() - ball_r - EDGE_PAD - (far - d)


def pull(goal, z: float, pull_max: float, need: float, cap=None) -> np.ndarray:
    """The plate goal (pose x, y): `goal` pulled toward home by the least κ ≤ pull_max with cap(κ) ≥ need, else the most-cap κ
    (the least on a tie); `goal` itself when pull_max is 0 or it is at home. cap: poses (n, 6) -> deg, toward any push (default g,
    `tiltcap.envelope`; the runtime shield's own, `Shield.cap_any`, when the spec asks for it)."""
    goal = np.asarray(goal, float)
    d = float(np.hypot(*goal))
    if pull_max <= 0.0 or d < 1e-9:
        return goal
    ks = np.arange(0.0, min(pull_max, d) + 1e-9, STEP)
    poses = np.zeros((len(ks), 6))
    poses[:, :2] = goal[None] * ((d - ks) / d)[:, None]
    poses[:, 2] = z
    c = envelope(poses, many=True) if cap is None else cap(poses)  # g toward any push (the plans and the guard read g: catching/tiltcap.py)
    ok = np.flatnonzero(c >= need)
    k = int(ok[0]) if ok.size else int(np.argmax(c))
    return goal * ((d - ks[k]) / d)


def aim_deg(p_c, v_l, v_rel: float, e: float, u: float, cap: float | None = None, exact=None) -> float:
    """deg (+0.5, ≤ cap, default tiltcap.NEED 8°): the tilt steer's aim asks at a contact at p_c (pose x, y) on a flight with sideways velocity v_l, closing at
    v_rel with the plate rising at u (catching/steer.py `_steer_at`: n = (v_des − v_l)/((1+e)·v_rel), v_des landing the next contact over
    home); 0.5 when the aim is a low hop's (nothing to pull in for)."""
    from .steer import T_HOME, V_DES

    if v_rel <= 1.0:
        return 0.5
    T = 2.0 * (u + e * v_rel) / 9810.0
    v_des = -np.asarray(p_c, float) / T if T >= T_HOME else np.zeros(2)
    v_des *= min(1.0, V_DES / max(float(np.linalg.norm(v_des)), 1e-9))
    if exact is not None:  # (U, ball): the plant's touch law (catching/touch.py), U known
        from .touch import bounce_normal

        n = float(np.linalg.norm(bounce_normal(v_des, v_l, exact[0], v_rel, u, exact[1])))
    else:
        n = float(np.linalg.norm(v_des - np.asarray(v_l, float))) / ((1 + e) * v_rel)
    return min(math.degrees(math.asin(min(n, 1.0))) + 0.5, tiltcap.NEED if cap is None else cap)
