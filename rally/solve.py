"""The wall rally's outgoing flight: from the contact, off the wall, back down onto the plate's center (SI inside).

returning/solve.py's pieces with the wall on the way (rally/nbwall.py):
- `screen`: v' from every candidate contact to the target (the next contact, on the plate's center) after each tf:
  the unfolded drag-free launch (rally/nbwall.py unfolded) plus the drag's, the wall friction's and the spin's
  correction measured once per tf at the candidates' middle contact (returning/solve.py screen's pattern);
- `exact`: the chosen ones, rounds of launch (with the spin the strike gives) -> aim;
- `sigma`: the next contact's error (mm, rms, in the plane of the target's height) from the strike's errors
  (returning/solve.py strike_errors: the incoming velocity, tilt, u, e, λ), the contact's position, and the wall's
  restitution σ_ew (relative): linearized on the unfolded drag-free flight. Along the wall's normal a v' error
  comes back × e_w, across it × 1; the slope of the arrival moves the crossing with v_z (steep: little).
"""

from __future__ import annotations

import numpy as np

from balance.ball import Ball
from returning.solve import SIGMAS, Sigmas, contact_shift, strike_errors
from returning.strike import Law, aim

from . import nbwall
from .nbwall import EW, NX, NY

G = 9.81
SIGMA_EW = 0.03  # relative: the wall's restitution, the host's σ (ASSUMED: a wall measured once at setup)


def screen(C, T, tfs, ball: Ball, W) -> np.ndarray:
    """(K, F, 3) v' from contacts C (K, 3) m to T (3,) after tfs (F,) s off the wall."""
    mid = C[len(C) // 2][None].repeat(len(tfs), 0)
    v, _ = nbwall.launch(mid, T, tfs, ball, W)
    corr = v - nbwall.unfolded(mid, T, tfs, W)
    return nbwall.unfolded(C[:, None, :], T, np.broadcast_to(tfs, (len(C), len(tfs))), W) + corr[None]


def exact(C, T, tf, v_in, w_in, ball: Ball, law: Law, W, rounds: int = 3) -> tuple[dict, np.ndarray, np.ndarray]:
    """returning/solve.py exact through the wall: (the strike, v' (N, 3), miss (N,) m)."""
    w = None
    for _ in range(rounds):
        v1, miss = nbwall.launch(C, T, tf, ball, W, w)
        s = aim(v_in, w_in, v1, law, ball)
        w = s["w"]
    return s, v1, miss


def sigma(C, v_in, w_in, a, b, u, v1, tf, law: Law, ball: Ball, W, sig: Sigmas = SIGMAS,
          ew: float = SIGMA_EW) -> np.ndarray:
    """mm: the next contact's error rms (arrays …: C (…, 3) m the contact, v_in, w_in, v1 (…, 3) m/s; a, b deg;
    u m/s; tf s)."""
    dv, n = strike_errors(v_in, w_in, a, b, u, law, ball, sig)  # (…, 3, 8)
    nw = np.array([W[NX], W[NY], 0.0])  # the wall's normal (into the room)
    lw = np.array([-W[NY], W[NX], 0.0])  # across it
    e = W[EW]
    tf = np.asarray(tf, float)
    vz_a = np.minimum(v1[..., 2] - G * tf, -1e-3)  # the drag-free arrival's v_z (< 0)
    dt = tf / -vz_a  # dt/dv_z of the crossing
    vn, vl = (v1 * nw).sum(-1), (v1 * lw).sum(-1)
    z = np.array([0.0, 0.0, 1.0])
    Js = -e * tf[..., None] * nw - (e * vn * dt)[..., None] * z  # d(landing along nw)/dv'
    Jl = tf[..., None] * lw + (vl * dt)[..., None] * z  # d(landing across)/dv'
    J = np.stack([Js, Jl], -2)  # (…, 2, 3)
    dL = J @ dv  # (…, 2, 8)
    dC = contact_shift(v_in, n, u, sig.pos)  # (…, 3, 3)
    Pc = np.stack([-e * nw - (e * vn / -vz_a)[..., None] * z, lw + (vl / -vz_a)[..., None] * z], -2)  # d landing/dC
    dLc = Pc @ dC
    s0 = W[2] + W[nbwall.R] - (C * nw).sum(-1)  # the face's plane minus the contact's (< 0)
    dLe = ew * e * np.abs(s0 - vn * tf)  # d(landing)/d e_w · σ: the way back (its time × |v_n|) scales with e_w
    return 1e3 * np.sqrt((dL ** 2).sum((-1, -2)) + (dLc ** 2).sum((-1, -2)) + dLe ** 2)
