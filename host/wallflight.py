"""host/flight.py's filter with the rally's wall (balance/wall.py): its prediction and its frames go through the bounce.

A propagation that takes the ball's center across the wall's face (within r of it, closing) is split there: the
kernel's propagation to the crossing (found by bisection on the gap, to BISECT s; the plate's contacts are the
kernel's as ever: the wall is far above them), the wall's map on the state, the kernel's on after. The map is
balance/wall.py's with the ball's spin the host's hint (`spin`, world rad/s: the spin its own strike sent out) and
e_w the host's belief (`e`: learned by host/rallier.py); its Jacobian (normal × −e_w, tangential × (1 − c) while it
grips, c = (1 + e_x)·k/(1 + k); × 1 sliding) carries the covariance, plus (σ_e·v_n)² along the normal and
bounce_v² across it. A wall bounce is not a plate contact: `bounces` (host/retlearn.py reads it as one) stays,
`walls` counts it, and the frames since restart at 1 (as after a bounce: `n`).

`wall_at`: the last crossing's time, the velocity before it (the filter's), for host/rallier.py's e_w learning.
"""

from __future__ import annotations

import numpy as np

from balance.wall import Wall

from .flight import Flight, FlightSpec

BISECT = 1e-4  # s


class WallFlight(Flight):
    def __init__(self, cam, ball, surface, spec: FlightSpec = FlightSpec(), wall: Wall | None = None,
                 center=None, e_sigma: float = 0.03):
        self.walls, self._crossed = 0, None
        self.wall_at: tuple[float, np.ndarray] | None = None
        super().__init__(cam, ball, surface, spec)
        self.wall, self.e_sigma = wall, e_sigma
        self.spin = np.zeros(3)
        if wall is not None:
            n0, n1, d = wall.face(center)
            self.nw, self.d, self.e = np.array([n0, n1, 0.0]), d * 1e3, wall.e

    def _gap(self, x) -> float:
        return float(self.nw @ x[:3] - self.d - self.r)

    def _propagate(self, x, P, t0, t1, bounces, landed):
        self._crossed = None
        x1, P1, b1, l1 = super()._propagate(x, P, t0, t1, bounces, landed)
        if self.wall is None or not (self._gap(x) >= 0.0 > self._gap(x1)):
            return x1, P1, b1, l1
        lo, hi = t0, t1  # the crossing: gap ≥ 0 at lo, < 0 at hi
        while hi - lo > BISECT:
            mid = 0.5 * (lo + hi)
            xm = super()._propagate(x, P, t0, mid, bounces, landed)[0]
            lo, hi = (mid, hi) if self._gap(xm) >= 0.0 else (lo, mid)
        xw, Pw, bw, lw = super()._propagate(x, P, t0, hi, bounces, landed)
        if self.nw @ xw[3:] >= 0.0:  # (already leaving: nothing to bounce)
            return x1, P1, b1, l1
        v_pre = xw[3:].copy()
        xw, Pw, w = self._bounce(xw, Pw)
        self._crossed = (hi, v_pre, w)
        return super()._propagate(xw, Pw, hi, t1, bw, lw)

    def _bounce(self, x, P):
        """balance/wall.py's map on x (mm, mm/s) with the spin hint -> (x, P through its Jacobian, the spin after)."""
        n, k, w, wall = self.nw, self.ball.k, self.spin, self.wall
        assert wall is not None  # (only a crossing calls it)
        x = x.copy()
        x[:3] -= self._gap(x) * n  # on the face
        v = x[3:].copy()
        vn = float(n @ v)
        c = (1.0 + wall.ex) * k / (1.0 + k)
        slip = v - vn * n + self.r * np.cross(w, -n)  # the contact point's slip (mm/s)
        slip = slip - (slip @ n) * n
        jn = (1.0 + self.e) * -vn
        Pt = -c * slip
        grip = np.linalg.norm(Pt) <= wall.mu * jn
        if not grip:
            Pt = Pt * wall.mu * jn / max(float(np.linalg.norm(Pt)), 1e-12)
        x[3:] = v + jn * n + Pt
        T = np.eye(3) - np.outer(n, n)
        F = np.eye(6)
        F[3:, 3:] = -self.e * np.outer(n, n) + (1.0 - c if grip else 1.0) * T
        F[:3, :3] = T  # the position put on the face: its normal part fixed
        P = F @ P @ F.T
        P[3:, 3:] += (self.e_sigma * vn) ** 2 * np.outer(n, n) + self.spec.bounce_v ** 2 * T
        return x, P, w + np.cross(-self.r * n, Pt) / (k * self.r * self.r)

    def _apply_point(self, t: float, z: np.ndarray, Rm: np.ndarray) -> None:
        self._crossed = None
        super()._apply_point(t, z, Rm)
        if self._crossed is not None:
            self.walls += 1
            self.wall_at = self._crossed[:2]
            self.spin = self._crossed[2]
            self.n = 1  # frames since (Flight's count, as after a plate bounce)

    def at(self, t: float) -> dict:
        """Flight's, and `spin`: the hint at t (past a wall the prediction crosses: its spin after)."""
        self._crossed = None
        out = super().at(t)
        if out["ok"]:
            out["spin"] = self.spin if self._crossed is None else self._crossed[2]
        return out

    def reset(self) -> None:
        super().reset()
        self.walls, self.wall_at = 0, None
        self.spin = np.zeros(3)  # (a ball forgotten: the next one's spin unknown, as the serve's)

    def reseed(self, t: float, p, v, sp: float, sv: float, n: int) -> None:
        """The ball told (its own strike's outcome: p mm at t, v mm/s, σ sp, sv): the filter restarted there as a new
        flight (`resets` + 1) without Flight.reset's forgetting (host/retlearn.py's contacts and frames stay)."""
        self.x = np.concatenate([np.asarray(p, float), np.asarray(v, float)])
        self.P = np.diag([sp ** 2] * 3 + [sv ** 2] * 3)
        self.t, self.seen, self.n = t, t, n
        self.landed, self.walls, self.wall_at = False, 0, None
        self.resets += 1
