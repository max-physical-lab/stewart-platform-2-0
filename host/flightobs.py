"""Observations other than a frame for host/flight.py's filter: a 3-D point, a camera's ray, late arrivals.

`point(t, z, R)`: the ball's center z (world mm) with covariance R (3×3), exposed at t. `ray(t, origin, d, σ)`:
the ball is on the half-line from `origin` (mm) along the unit d, σ rad per axis (an external camera's
pixel: balance/exttrack.py View): two lateral measurements, linear in the position, noise (|p̂ − origin|·σ)²
(the range the filter predicts). No synchrony among cameras is assumed: each view updates the filter at its own
exposure instant. The first fix needs two rays from different places within PAIR s (a least-squares point,
its covariance from the rays, grown by (v0·Δt)² for the exposures' difference); a ball that is seen again
after `lost` starts over as a frame does.

Latency: a measurement is given when it reaches the host, exposed `latency` earlier, and the filter has only
what has reached it; it lives at the last exposure and `at(t)` predicts from there. Measurements of different
cameras (and the camera under the plate, 20 ms late) can arrive out of exposure order: with `keep(s)` the filter
remembers its state before each of the last `s` s of observations, a late one is put back in order and the later
ones are re-applied (all of them already at the host: nothing from the future); older than `s` it is dropped.
Without `keep` (the default) nothing is kept and nothing changes: `frame` is the same arithmetic as ever.

`seed`: the state told, not seen (a release: host/extfeed.py `expect`).
"""

from __future__ import annotations

from collections import deque

import numpy as np

PAIR_S = 0.05  # s: two rays this close in exposure time make a first fix
MIN_ANGLE = 0.1  # rad: rays closer to parallel than this make none
HOP_SIGMA = 3.0
UNSEAT = 1.5  # mm: a landed ball seen this far (and 3σ) above the surface is hopping again
HOP_V = 300.0  # mm/s: its vertical speed's σ then


def _perp(d: np.ndarray) -> np.ndarray:
    """(2, 3): an orthonormal pair across the unit d."""
    e1 = np.cross(d, [1.0, 0, 0] if abs(d[0]) < 0.9 else [0.0, 1, 0])
    e1 /= np.linalg.norm(e1)
    return np.array([e1, np.cross(d, e1)])


def fix(rays, iters: int = 3) -> tuple[np.ndarray, np.ndarray]:
    """Least-squares point and covariance of rays [(t, origin, d, σ)]: weights 1/(range·σ)², ranges iterated."""
    D = [1000.0] * len(rays)
    for _ in range(iters):
        A, b = np.zeros((3, 3)), np.zeros(3)
        for (_, c, d, s), r in zip(rays, D):
            Pp = (np.eye(3) - np.outer(d, d)) / (r * s) ** 2
            A, b = A + Pp, b + Pp @ c
        X = np.linalg.solve(A, b)
        D = [max(float(np.linalg.norm(X - c)), 1.0) for _, c, _, _ in rays]
    return X, np.linalg.inv(A)


class Observations:
    _log: deque | None = None  # [(state before, observation)] of the last `_keep` s
    _keep = 0.0
    _rays: list = []  # rays of a ball not yet fixed
    frozen = False  # told, held: observations carry the filter forward but do not correct it (until its first bounce)

    def keep(self, s: float) -> None:
        """Remember `s` s of observations so a late one can be put back in order (0: off)."""
        self._keep = s
        self._log = deque() if s > 0 else None

    def _forget(self) -> None:  # (reset)
        self._rays = []
        if self._log is not None:
            self._log.clear()

    def point(self, t: float, z, R) -> None:
        self._take(("p", t, np.asarray(z, float), np.asarray(R, float)))

    def ray(self, t: float, origin, d, sigma: float) -> None:
        self._take(("r", t, np.asarray(origin, float), np.asarray(d, float), float(sigma)))

    def seed(self, t: float, p, v, sp: float, sv: float, n: int) -> None:
        """The ball told to be at p (world mm) moving at v (mm/s) at t, σ sp mm and sv mm/s, `n` frames' worth."""
        self.reset()  # pyright: ignore[reportAttributeAccessIssue]
        self.x = np.concatenate([np.asarray(p, float), np.asarray(v, float)])
        self.P = np.diag([sp ** 2] * 3 + [sv ** 2] * 3)
        self.t, self.seen, self.n = t, t, n

    # -- order ---------------------------------------------------------------------------------------------------
    def _snap(self) -> tuple:
        return (None if self.x is None else self.x.copy(), self.P.copy(), self.t, self.n, self.bounces, self.landed,
                self.seen, list(self._rays), self.resets, self.frozen)  # pyright: ignore[reportAttributeAccessIssue]

    def _restore(self, s: tuple) -> None:
        x, P, self.t, self.n, self.bounces, self.landed, self.seen, rays, self.resets, self.frozen = s  # pyright: ignore[reportAttributeAccessIssue]
        self.x, self.P, self._rays = None if x is None else x.copy(), P.copy(), list(rays)

    def _take(self, o: tuple) -> None:
        log = self._log
        if log is None:
            return self._apply(o)
        late = [e for e in log if e[1][1] > o[1]]
        if late:
            if o[1] < late[0][0][2] - 1e-12:  # older than the oldest state kept (-inf: nothing yet)
                return
            self._restore(late[0][0])
            for _ in late:
                log.pop()
            for ob in sorted([o] + [e[1] for e in late], key=lambda q: q[1]):
                self._apply_logged(ob)
        elif self.x is not None and o[1] < self.t - 1e-12:  # older than the state, nothing kept to put it back before: dropped
            return
        else:
            self._apply_logged(o)

    def _apply_logged(self, o: tuple) -> None:
        snap = self._snap()
        self._apply(o)
        log = self._log
        assert log is not None
        log.append((snap, o))
        now = max(self.t, log[-1][1][1])  # (self.t is -inf while no fix: trim by the observations' own time)
        while len(log) > 1 and log[0][1][1] < now - self._keep:
            log.popleft()

    def _apply(self, o: tuple) -> None:
        if o[0] == "p":
            self._apply_point(o[1], o[2], o[3])  # pyright: ignore[reportAttributeAccessIssue]
        else:
            self._apply_ray(*o[1:])

    # -- a ray ---------------------------------------------------------------------------------------------------
    def _apply_ray(self, t: float, c: np.ndarray, d: np.ndarray, sig: float) -> None:
        if self.x is not None and t - self.seen > self.spec.lost:  # pyright: ignore[reportAttributeAccessIssue]
            self.reset()  # pyright: ignore[reportAttributeAccessIssue]
        if self.x is None:
            return self._first(t, c, d, sig)
        self.seen = t
        b0 = self.bounces
        if t > self.t:
            self.x, self.P, self.bounces, self.landed = self._propagate(  # pyright: ignore[reportAttributeAccessIssue]
                self.x, self.P, self.t, t, self.bounces, self.landed)
            self.t = t
        self.n = 1 if self.bounces != b0 else self.n + 1
        if self.frozen and not self.bounces:
            return
        H = np.zeros((2, 6))
        H[:, :3] = _perp(d)
        D = max(float(np.linalg.norm(self.x[:3] - c)), 1.0)
        Rm = (D * sig) ** 2 * np.eye(2)
        K = self.P @ H.T @ np.linalg.inv(H @ self.P @ H.T + Rm)
        self.x = self.x + K @ (-H[:, :3] @ (self.x[:3] - c))
        A = np.eye(6) - K @ H
        P = A @ self.P @ A.T + K @ Rm @ K.T  # (Joseph: stays positive however exact the rays)
        self.P = 0.5 * (P + P.T)
        if self.landed:
            self._hop(c, d, D * sig)

    def _hop(self, c: np.ndarray, d: np.ndarray, lat: float) -> None:
        """A landed ball is held by the surface unless the ray puts it clearly above (a hop)."""
        zs = self.surface(self.t)[0] + self.r  # pyright: ignore[reportAttributeAccessIssue]
        dxy = float(np.hypot(d[0], d[1]))
        if dxy < 0.05:
            self.x[2] = zs  # pyright: ignore[reportOptionalSubscript]
            return
        lam = (d[0] * (self.x[0] - c[0]) + d[1] * (self.x[1] - c[1])) / dxy ** 2  # pyright: ignore[reportOptionalSubscript]
        z_ray, sz = c[2] + lam * d[2], lat / dxy
        if z_ray - zs > max(HOP_SIGMA * sz, UNSEAT):
            self.landed, self.n = False, 1
            self.P[2, 2], self.P[5, 5] = sz ** 2, HOP_V ** 2
        else:
            self.x[2] = zs  # pyright: ignore[reportOptionalSubscript]

    def _first(self, t: float, c: np.ndarray, d: np.ndarray, sig: float) -> None:
        """Keep the ray; with a partner from elsewhere, the first fix."""
        self._rays = [r for r in self._rays if t - r[0] < PAIR_S] + [(t, c, d, sig)]
        best = max(self._rays[:-1], key=lambda r: np.arccos(min(1.0, abs(float(r[2] @ d)))), default=None)
        if best is None or np.arccos(min(1.0, abs(float(best[2] @ d)))) < MIN_ANGLE:
            return
        X, Rm = fix([best, self._rays[-1]])
        Rm = Rm + (self.spec.v0 * (t - best[0])) ** 2 * np.eye(3)  # pyright: ignore[reportAttributeAccessIssue]
        self.x = np.concatenate([X, np.zeros(3)])
        self.P = np.zeros((6, 6))
        self.P[:3, :3], self.P[3:, 3:] = Rm, self.spec.v0 ** 2 * np.eye(3)  # pyright: ignore[reportAttributeAccessIssue]
        self.t, self.seen, self.n, self._rays = t, t, 1, []
