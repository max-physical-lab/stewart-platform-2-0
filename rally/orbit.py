"""The wall rally's setup and its nominal period-1 orbit (mm, deg, s at the edges; SI inside).

Setup: the wall (balance/wall.py Wall: distance from the plate's center at home, azimuth, material) and the aim
height H: the ball's center at the wall this far above the plate's top at home. The contact (`contact`): the ball's
center RISE mm above touching the level plate at its center (the plate meets it a little up its stroke).

Period-1 (`orbit`): the ball leaves the contact, crosses the wall's face at H, comes back down through the contact
point; in the plane through the plate's center along the wall's normal (no lateral motion). For a flight time tf
rally/nbwall.py launch gives v' (contact -> contact off the wall); tf is solved (secant) for the height H at the
face. The strike that closes the orbit is returning/strike.py aim on the incoming ball (its spin the orbit's own:
the strike's spin out, carried through the flight and the wall, fixed-point iterated). Drag and Magnus in.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from balance.ball import Ball
from balance.wall import Wall
from returning.strike import Law, aim

from . import nbwall

RISE = 15.0  # mm: the contact's center above touching the level plate


@dataclass(frozen=True)
class Setup:
    wall: Wall = field(default_factory=Wall)
    height: float = 1.0  # m: the aim — the ball's center at the face, above the plate's top at home

    def contact(self, center, top0: float, ball: Ball) -> np.ndarray:
        """World mm: the nominal contact (the ball's center over the plate's center). center: the platform's (mm),
        top0: the plate top's z above it at home (z_b + plate_top, mm)."""
        c = np.asarray(center, float)
        return c + np.array([0.0, 0.0, top0 + ball.radius * 1e3 + RISE])


def _height(C, tf, ball, W, w):
    """m: the ball's center's height above C when it reaches the face, and v' (3,), for a flight of tf."""
    v1, miss = nbwall.launch(C[None], C, np.array([tf]), ball, W, w[None])
    cd, cl = nbwall.coeffs(ball)
    x = nbwall.track(C, v1[0], w, cd, cl, 1e-3, int(tf / 1e-3) + 2, W)
    k = int(np.argmax(x[:, 3] * W[0] + x[:, 4] * W[1] > 0))  # the first sample after the bounce (v_n turned)
    return float(x[k, 2] - C[2]), v1[0], float(miss[0])


def orbit(setup: Setup, ball: Ball, law: Law, center, top0: float, iters: int = 6) -> dict:
    """The nominal period-1 orbit: tf, v' and the incoming v (m/s), spins, the strike (θ, φ deg, u m/s), the wall's
    crossing (t1 s, its height m, v there), H's miss. center, top0 as Setup.contact (mm)."""
    C = setup.contact(center, top0, ball) * 1e-3
    W = nbwall.wall_params(setup.wall, center, ball)
    cd, cl = nbwall.coeffs(ball)
    H0 = setup.height - (C[2] - top0 * 1e-3 - np.asarray(center, float)[2] * 1e-3)  # the face's height above C
    w = np.zeros(3)
    tf = 2 * np.sqrt(2 * max(H0, 0.05) / 9.81)  # the apex's time, twice
    st = None
    for _ in range(iters):
        a, (ha, _, _) = tf * 0.97, _height(C, tf * 0.97, ball, W, w)
        b, (hb, v1, _) = tf, _height(C, tf, ball, W, w)
        for _ in range(30):
            if abs(hb - H0) < 1e-5 or hb == ha:
                break
            c = b + (H0 - hb) * (b - a) / (hb - ha)
            a, ha = b, hb
            b, (hb, v1, _) = c, _height(C, c, ball, W, w)
        tf = b
        x = nbwall.at(C[None], v1[None], w[None], cd, cl, 1e-3, np.array([tf]), W)[0]
        v_in, w_in = x[3:6], x[6:9]
        st = aim(v_in, w_in, v1, law, ball)
        w = st["w"]
    assert st is not None
    tr = nbwall.track(C, v1, w, cd, cl, 1e-3, int(tf / 1e-3) + 2, W)
    vn = tr[:, 3] * W[0] + tr[:, 4] * W[1]
    k = int(np.argmax(vn > 0))
    return {"tf": tf, "v_out": v1, "v_in": v_in, "w_out": w, "w_in": w_in, "theta": float(np.degrees(st["theta"])),
            "phi": float(np.degrees(st["phi"])), "u": float(st["u"]), "miss": float(st["miss"]),
            "t1": k * 1e-3, "wall_v_in": tr[k - 1, 3:6], "wall_v_out": tr[k, 3:6], "H": float(tr[k, 2] - C[2]) + C[2]
            - top0 * 1e-3 - np.asarray(center, float)[2] * 1e-3, "C": C, "track": tr}
