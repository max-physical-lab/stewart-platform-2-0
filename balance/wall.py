"""A flat vertical wall the ball can hit (wall rally, docs/rally.md): an event map, all of it, no MuJoCo geom.

The wall is static and rigid (a room's wall: its mass ≫ the ball's), so the whole contact is the event: the normal
impulse with the wall's restitution e_w and the tangential one by Routh–Coulomb with its tangential restitution e_x,
capped at μ_w·J_n — balance/impact.py's map with the plate's motion zero and the normal's restitution the wall's own:
    J_n = (1 + e_w)·|v_n|,  P = −(1 + e_x)·k/(1 + k)·s capped at μ_w·J_n   (per unit mass; k: I = k·m·r²)
v the contact point's velocity (the ball's center + ω × (−r·n)), v_n = v·n, s = v − v_n·n; the ball's velocity
+= J_n·n + P, its spin += (−r·n) × P / (k·r²). n: the wall's unit normal, horizontal, out of the wall into the room;
the wall's face is {p: n·p = d} (world, m).

When: before an mj_step of h, the ball's center within r + nothing of the face (gap > 0), closing faster than
V_EVENT along n, and through the gap within this step (gap + v_n·h < 0): the step then starts moving away (the ball
never penetrates; it bounces up to |v_n|·h early, ≤ 1 mm at 5 m/s and a 0.2 ms step). The contact's duration
(~5 ms for a tennis ball) is not modeled: the wall gives no torque or force to anything else.

Called by balance/impact.py strike (both plant steps: the kernel's balance/multirate.py physics and the Python
balance/plant.py step_py; one code, the same bits). B's wall slots (after impact.py's): on (0: no wall), n_x, n_y,
d (m), e_w, μ_w, e_x.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numba
import numpy as np

from source.jitcache import fresh

from .hit import DOF, QADR, RIN, RP

fresh(__file__)

ON, NX, NY, D, EW, MUW, EXW = 21, 22, 23, 24, 25, 26, 27  # B slots (balance/impact.py NB after them)
V_EVENT = 0.05  # m/s (balance/impact.py's)


@dataclass(frozen=True)
class Wall:
    """The wall: setup (where) and material (ASSUMED until measured: docs/bringup.md §5). distance: from the plate's
    center at home to the face (m, horizontal), azimuth: the direction it is in (deg, world). A tennis ball on
    concrete: e 0.75 (the ITF drop test is on concrete: 0.73–0.76, balance/ball.py), μ 0.6 (felt on a rough face;
    court surfaces 0.5–0.8, ITF ITN 1.1), e_x 0 (it grips: Cross, Am. J. Phys. 70, 482 (2002))."""
    distance: float = 0.6
    azimuth: float = 0.0
    e: float = 0.75
    mu: float = 0.6
    ex: float = 0.0

    def out(self) -> np.ndarray:
        """(3,) the unit normal out of the face into the room (toward the machine)."""
        a = math.radians(self.azimuth)
        return np.array([-math.cos(a), -math.sin(a), 0.0])

    def face(self, center_mm) -> tuple[float, float, float]:
        """(n_x, n_y, d m): the face {p: n·p = d} for the plate's center at `center_mm` (world mm)."""
        n = self.out()
        c = np.asarray(center_mm, float)[:2] * 1e-3
        return float(n[0]), float(n[1]), float(n[0] * c[0] + n[1] * c[1] - self.distance)

    def slots(self, center_mm) -> np.ndarray:
        """B[ON:EXW + 1] (balance/impact.py's B) for it."""
        return np.array([1.0, *self.face(center_mm), self.e, self.mu, self.ex])


@numba.njit(cache=True)
def bounce(qpos, qvel, B, HB, h, k):
    """The wall's event before an mj_step of h (module head), in place. k: I = k·m·r². -> True when it fired."""
    if B[ON] == 0.0:
        return False
    o, a = HB[DOF], HB[QADR]
    r = 0.5 * (B[RP] - B[RIN])
    n0, n1 = B[NX], B[NY]
    gap = n0 * qpos[a] + n1 * qpos[a + 1] - B[D] - r
    vn = n0 * qvel[o] + n1 * qvel[o + 1]  # the contact point's along n: ω × (−r·n) is across it
    if not (vn < -V_EVENT and gap > 0.0 and gap + vn * h < 0.0):
        return False
    qw, qx, qy, qz = qpos[a + 3], qpos[a + 4], qpos[a + 5], qpos[a + 6]
    nq = qw * qw + qx * qx + qy * qy + qz * qz
    lx, ly, lz = qvel[o + 3], qvel[o + 4], qvel[o + 5]  # ω local -> world (balance/impact.py's rotation)
    tx, ty, tz = 2 * (qy * lz - qz * ly), 2 * (qz * lx - qx * lz), 2 * (qx * ly - qy * lx)
    w0 = lx + (qw * tx + qy * tz - qz * ty) / nq
    w1 = ly + (qw * ty + qz * tx - qx * tz) / nq
    w2 = lz + (qw * tz + qx * ty - qy * tx) / nq
    v0 = qvel[o] + r * (w2 * n1)  # v + ω × (−r n), n = (n0, n1, 0)
    v1 = qvel[o + 1] + r * (-w2 * n0)
    v2 = qvel[o + 2] + r * (w1 * n0 - w0 * n1)
    s0, s1, s2 = v0 - vn * n0, v1 - vn * n1, v2
    f = -(1.0 + B[EXW]) * k / (1.0 + k)
    P0, P1, P2 = f * s0, f * s1, f * s2
    jn = (1.0 + B[EW]) * -vn
    mag, cap = math.sqrt(P0 * P0 + P1 * P1 + P2 * P2), B[MUW] * jn
    if mag > cap:
        P0, P1, P2 = P0 * cap / mag, P1 * cap / mag, P2 * cap / mag
    qvel[o], qvel[o + 1], qvel[o + 2] = qvel[o] + jn * n0 + P0, qvel[o + 1] + jn * n1 + P1, qvel[o + 2] + P2
    kr = k * r  # Δω = (−r n) × P / (k r²), world -> local (the conjugate rotation)
    e0, e1, e2 = (-n1 * P2) / kr, (n0 * P2) / kr, (n1 * P0 - n0 * P1) / kr
    tx, ty, tz = 2 * (qz * e1 - qy * e2), 2 * (qx * e2 - qz * e0), 2 * (qy * e0 - qx * e1)  # u → −u
    qvel[o + 3] += e0 + (qw * tx - qy * tz + qz * ty) / nq
    qvel[o + 4] += e1 + (qw * ty - qz * tx + qx * tz) / nq
    qvel[o + 5] += e2 + (qw * tz - qx * ty + qy * tx) / nq
    return True
