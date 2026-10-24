"""The strikes that send a ball to the target: per candidate contact (a point of the incoming flight) and
flight time tf, the plate (tilt, speed along its normal, stroke) and how far it lands off (SI inside, the
planner's mm / deg at the edges).

- outgoing: v' from the contact C to the target T in tf (returning/nbfly.py launch, drag and lift):
  screened for every candidate as the drag-free launch plus the drag's correction measured once per tf
  at the candidates' middle contact (`screen`), exact for the chosen few (`exact`, with the strike's
  own spin out: Magnus);
- the plate: returning/strike.py aim (the measured law, returning/law.json);
- the stroke s_c putting the plate's top through the ball's contact point (−r·n from its center) on
  the sheet of that tilt (returning/limits.py);
- σ_L (`sigma`): the landing error's rms (mm, horizontal, at the target's height) from the errors the
  machine and the estimate make, linearized: the incoming velocity and position, the tilt and normal
  speed as tracked, e and λ of the contact (Spec sigmas). Timing within the cruise window moves the
  contact along the plate, not v' (the plate moves at u through it): the position term covers it.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from balance.ball import Ball

from . import nbfly
from .limits import tilt_n
from .strike import Law, aim, strike

G = 9.81


@dataclass(frozen=True)
class Sigmas:
    v_in: float = 0.05  # m/s per axis: the flight estimate's velocity (host/flight.py at a plan: σ_vz ≤ 80 mm/s)
    pos: float = 0.002  # m per axis: its position at the contact (its timing within the window)
    tilt: float = 0.15  # deg per axis: the drives' tilt tracking at the contact
    u: float = 0.02  # m/s: their normal speed's
    e: float = 0.025  # relative: the contact's restitution (law fit spread, ball to ball)
    lam: float = 0.05  # the tangential fraction's


SIGMAS = Sigmas()


def drag_free(C, T, tf) -> np.ndarray:
    return (T - C) / tf[..., None] + np.array([0.0, 0.0, G]) * tf[..., None] / 2


def screen(C, T, tfs, ball: Ball) -> np.ndarray:
    """(K, F, 3) v' from contacts C (K, 3) m to T (3,) after tfs (F,) s: drag-free plus the drag's
    correction at C's middle row, per tf."""
    mid = C[len(C) // 2][None].repeat(len(tfs), 0)
    v, _ = nbfly.launch(mid, T, tfs, ball)
    corr = v - drag_free(mid, T, tfs)
    return drag_free(C[:, None, :], T, np.broadcast_to(tfs, (len(C), len(tfs)))) + corr[None]


def exact(C, T, tf, v_in, w_in, ball: Ball, law: Law, rounds: int = 3) -> tuple[dict, np.ndarray, np.ndarray]:
    """For contacts C (N, 3) m, tf (N,): (the strike, v', miss m) with the launch flown with the spin the
    strike gives (rounds of launch -> aim)."""
    w = None
    for _ in range(rounds):
        v1, miss = nbfly.launch(C, T, tf, ball, w)
        s = aim(v_in, w_in, v1, law, ball)
        w = s["w"]
    return s, v1, miss


def stroke(C, n, ball: Ball, center, z_b: float, top: float) -> np.ndarray:
    """mm: the sheet stroke whose plate top passes through the contact point of a ball centered at C (mm)."""
    r = ball.radius * 1e3
    return (n * (C - np.asarray(center, float))).sum(-1) - r - top - z_b * n[..., 2]


def arrival(C, v1, w1, tf, ball: Ball) -> np.ndarray:
    """(…, 3) the ball's velocity at tf (m/s)."""
    shp = C.shape
    C, v1, w1 = (np.ascontiguousarray(x.reshape(-1, 3), float) for x in (C, v1, w1))
    cd, cl = nbfly.coeffs(ball)
    return nbfly.at(C, v1, w1, cd, cl, 2e-3, np.ascontiguousarray(np.broadcast_to(tf, shp[:-1]).reshape(-1)))[:, 3:].reshape(shp)


def strike_errors(v_in, w_in, a, b, u, law: Law, ball: Ball, sig: Sigmas = SIGMAS) -> tuple[np.ndarray, np.ndarray]:
    """(dv (…, 3, 8) m/s: each error's shift of v' (the incoming velocity's three axes, the tilt's two, u, e, λ),
    n (…, 3) the plate's normal) of strikes (arrays …: v_in, w_in (…, 3) m/s; a, b deg; u m/s)."""
    n = tilt_n(a, b)
    base = strike(v_in, w_in, n, u, law, ball)["v"]
    cols = []
    for i in range(3):
        d = np.zeros(3)
        d[i] = sig.v_in
        cols.append(strike(v_in + d, w_in, n, u, law, ball)["v"] - base)
    for da, db in ((sig.tilt, 0.0), (0.0, sig.tilt)):
        cols.append(strike(v_in, w_in, tilt_n(a + da, b + db), u, law, ball)["v"] - base)
    cols.append(strike(v_in, w_in, n, u + sig.u, law, ball)["v"] - base)
    cols.append(strike(v_in, w_in, n, u, replace(law, e_val=tuple(np.array(law.e_val) * (1 + sig.e))), ball)["v"] - base)
    cols.append(strike(v_in, w_in, n, u, replace(law, lam=law.lam + sig.lam), ball)["v"] - base)
    return np.stack(cols, -1), n


def contact_shift(v_in, n, u, pos: float) -> np.ndarray:
    """(…, 3, 3): the contact's shift (m) per axis of position error `pos` (m): along the incoming path to the plate."""
    vn = (v_in * n).sum(-1) - u  # the ball's approach along n (< 0)
    shift = np.eye(3) + v_in[..., :, None] * n[..., None, :] / np.where(np.abs(vn) > 1e-6, -vn, 1e-6)[..., None, None]
    return pos * shift


def sigma(v_in, w_in, a, b, u, v_arr, tf, law: Law, ball: Ball, sig: Sigmas = SIGMAS) -> np.ndarray:
    """mm: the landing error's rms per strike (arrays …: v_in, w_in, v_arr (…, 3) m/s; a, b deg; u m/s)."""
    dv, n = strike_errors(v_in, w_in, a, b, u, law, ball, sig)  # (…, 3, 8): each error's shift of v'
    slope = v_arr[..., :2] / np.minimum(v_arr[..., 2:3], -1e-3)  # crossing the target's height going down
    t = np.asarray(tf, float)[..., None, None]
    dL = t * (dv[..., :2, :] - slope[..., :, None] * dv[..., 2:3, :])  # (…, 2, 8)
    dC = contact_shift(v_in, n, u, sig.pos)  # (…, 3, 3): the contact's shift per unit position error, per axis
    dLc = dC[..., :2, :] - slope[..., :, None] * dC[..., 2:3, :]
    return 1e3 * np.sqrt((dL ** 2).sum((-1, -2)) + (dLc ** 2).sum((-1, -2)))
