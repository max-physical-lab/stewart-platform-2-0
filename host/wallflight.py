"""host/flight.py's filter with the rally's wall (balance/wall.py): its prediction and its frames go through the bounce.

A propagation that takes the ball's center across the wall's face (within r of it, closing) is split there: the
kernel's propagation to the crossing (Newton on the gap along the wall's normal, where gravity does not act: two or
three propagations, not bisection's ~7–12 on the tick thread; to BISECT s; the plate's contacts are the kernel's as
ever: the wall is far above them), the wall's map on the state, the kernel's on after. A state already behind the face
and still closing (a noisy update near it) is put on the face and bounced where it stands. The map is
balance/wall.py's with the ball's spin the host's hint (`spin`, world rad/s: the spin its own strike sent out) and
e_w the host's belief (`e`: learned by host/rallier.py); its Jacobian (normal × −e_w, tangential × (1 − c) while it
grips, c = (1 + e_x)·k/(1 + k); × 1 sliding) carries the covariance, plus (σ_e·v_n)² along the normal and
bounce_v² across it. A wall bounce is not a plate contact: `bounces` (host/retlearn.py reads it as one) stays,
`walls` counts it, and the frames since restart at 1 (as after a bounce: `n`).

`wall_at`: the last crossing's time, the velocity before it (the filter's) and its place, for host/rallier.py's e_w
and face learning (host/wallearn.py).
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np

from balance.wall import Wall
from catching.flight import lift_c

from . import camtilt, flightkernel, wallkernel
from .flight import SUB, Flight, FlightSpec
from .tiltlearn import Faults, TiltLearn
from .walladapt import Adapt
from .wallrest import Rest
from .wallearn import Noise

BISECT = 1e-4  # s: the crossing's precision
NEWTON = 12  # steps at most (two or three on a ball crossing; each one a propagation from t0)


class WallFlight(Adapt, Rest, Flight):
    OFF_SKIP = ("on_turn", "noise", "tl", "_raw", "faults", "_cand", "_parts", "_rt", "_rz", "_rA", "_rB", "_rR", "_rI", "_rs", "_rstamp")  # (catching/offwire.py Est: a plan's prediction reads none
    # of them; the callback is the mode's bound method, which would pickle the whole mode with every plan call)

    def __init__(self, cam, ball, surface, spec: FlightSpec = FlightSpec(), wall: Wall | None = None,
                 center=None, e_sigma: float = 0.03):
        self.walls, self._crossed = 0, None
        self.wall_at: tuple[float, np.ndarray, np.ndarray] | None = None
        super().__init__(cam, ball, surface, spec)
        self.wall, self.e_sigma, self.d_sigma = wall, e_sigma, 0.0
        self.spin = np.zeros(3)
        self.serve_gate = 0.0  # mm/s: σ_vz a serve is planned at (0: Return's sigma_vz), host/rallier.py RallySpec.serve_sigma_vz
        self.lift, self.cl = False, lift_c(ball)  # the Magnus lift of the hint `spin` in the model (host/wallkernel.py)
        self.adapt, self.inflated, self.snapped, self.proposed, self.deweighted = False, 0, 0, 0, 0  # (host/walladapt.py)
        self.tilt, self.tilt_learn = np.zeros(3), False  # the mount's turn (rad), learned from the serves:
        self.tl = TiltLearn(self.c, self.cl, np.radians(0.5))  # host/tiltlearn.py
        self._raw: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None  # the last frame's uncorrected point and its covariance's parts (`_measure`)
        self._parts: tuple[np.ndarray, np.ndarray] | None = None  # the last frame's covariance's two parts as used (tilted): R = σ_px²·A + σ_d²·B
        self.faults = Faults()  # (t, error) of a learner that raised on the tick thread (traced; `total` counts every one)
        self.tl.faults = self.faults
        self.on_turn: Callable[[np.ndarray], None] | None = None  # called with the rotation a new tilt puts on what was measured before it
        self.noise: Noise | None = None  # the frames' noise learned (host/wallearn.py Noise; None: FlightSpec's px, d_px)
        if wall is not None:
            n0, n1, d = wall.face(center)
            self.nw, self.d, self.e = np.array([n0, n1, 0.0]), d * 1e3, wall.e

    def _gap(self, x) -> float:
        return float(self.nw @ x[:3] - self.d - self.r)

    def _propagate(self, x, P, t0, t1, bounces, landed):
        self._crossed = None
        if self.wall is not None and self._gap(x) < 0.0 and self.nw @ x[3:] < 0.0:
            return self._at_wall(x, P, t0, t1, bounces, landed)  # (a state behind the face, closing: a noisy one
        x1, P1, b1, l1 = self._fly(x, P, t0, t1, bounces, landed, self.spin)  # near it; bounced where it stands)
        if self.wall is None or not (self._gap(x) >= 0.0 > self._gap(x1)):
            return x1, P1, b1, l1
        tw = self._crossing(x, P, t0, t1, bounces, landed)
        xw, Pw, bw, lw = self._fly(x, P, t0, tw, bounces, landed, self.spin)
        if self.nw @ xw[3:] >= 0.0:  # (already leaving: nothing to bounce)
            return x1, P1, b1, l1
        return self._at_wall(xw, Pw, tw, t1, bw, lw)

    def _at_wall(self, x, P, tw, t1, bounces, landed):
        v_pre = x[3:].copy()
        xw, Pw, w = self._bounce(x, P)
        self._crossed = (tw, v_pre, w, xw[:3].copy())
        return self._fly(xw, Pw, tw, t1, bounces, landed, w)

    def _fly(self, x, P, t0, t1, bounces, landed, w):
        """Flight's propagation; with `lift`, the spin w's Magnus in the model (host/wallkernel.py; per substep, the
        rally's surface is Return's, not packed)."""
        if not self.lift or not np.any(w):
            return super()._propagate(x, P, t0, t1, bounces, landed)
        x, P, xb, Pb = x.copy(), P.copy(), np.empty(6), np.empty((6, 6))
        w = np.asarray(w, float)
        while t0 < t1 - 1e-12:
            h = min(SUB, t1 - t0)
            wallkernel.substep(x, P, h, self._prm, w, self.cl, xb, Pb)
            x, xb, P, Pb = xb, x, Pb, P
            t0 += h
            zs, vs = self.surface(t0)
            landed, b = flightkernel.contact(x, P, float(zs), float(vs), landed, self._prm)
            bounces += b
        return x, P, bounces, landed

    def _crossing(self, x, P, t0, t1, bounces, landed) -> float:
        """The time in (t0, t1] the center's gap to the face reaches 0 (to BISECT s): Newton on the gap along the
        normal (no gravity there: drag alone bends it, a step or two), bisection where a step leaves the bracket."""
        lo, hi = t0, t1  # gap ≥ 0 at lo, < 0 at hi
        t = t0 + self._gap(x) / max(-float(self.nw @ x[3:]), 1e-9)
        for _ in range(NEWTON):
            if not lo < t < hi:
                t = 0.5 * (lo + hi)
            xm = self._fly(x, P, t0, t, bounces, landed, self.spin)[0]
            g, vn = self._gap(xm), float(self.nw @ xm[3:])
            lo, hi = (t, hi) if g >= 0.0 else (lo, t)
            if hi - lo <= BISECT:
                break
            if vn >= 0.0:
                t = 0.5 * (lo + hi)
                continue
            t, dt = t - g / vn, -g / vn
            if abs(dt) <= BISECT / 2:
                return min(max(t, lo), hi)
        return hi

    def _bounce(self, x, P, move: bool = True):
        """balance/wall.py's map on x (mm, mm/s) with the spin hint -> (x, P through its Jacobian, the spin after);
        `move` puts the position on the face first (a crossing found), else leaves it (`_snap`)."""
        n, k, w, wall = self.nw, self.ball.k, self.spin, self.wall
        assert wall is not None  # (only a crossing calls it)
        x = x.copy()
        if move:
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
        P[:3, :3] += ((1.0 + self.e) * self.d_sigma) ** 2 * np.outer(n, n)  # (the face's place uncertain: d_sigma mm)
        return x, P, w + np.cross(-self.r * n, Pt) / (k * self.r * self.r)

    @property
    def tilt_cov(self) -> np.ndarray | None:
        return self.tl.cov

    def frame(self, f, R: np.ndarray) -> None:
        """Flight's; the frame's pixel and diameter to the noise's learner (`noise`), a serve's frame to the tilt's."""
        self._raw = None
        super().frame(f, R)
        if f.px is None or f.d_px is None or not f.d_px > 0:
            return
        if self.noise is not None:
            self.noise.frame(f.t, f.px, f.d_px, (self.resets, self.walls, self.bounces, self.landed))
        if self.tilt_learn:
            self._learn_tilt(f.t)

    def _measure(self, px, d_px, R) -> tuple[np.ndarray, np.ndarray]:
        """Flight's (its noise the learned one: `noise`), turned back by the mount's tilt (`tilt`) about the eye; the
        uncorrected point and its covariance's parts kept for the tilt's learner (`_raw`)."""
        cam = self.cam
        point = cam.point(px, d_px, self.r, R)
        d, D = cam.ray_of(px), cam.distance(px, d_px, self.r)
        dd = np.outer(d, d)
        A, B = (D / cam.f) ** 2 * (np.eye(3) - dd), (D / d_px) ** 2 * dd  # R = σ_px²·A + σ_d²·B
        self._raw = (point, A, B)
        sp, sd = (self.spec.px, self.spec.d_px) if self.noise is None else (self.noise.px, self.noise.d_px)
        Rm = sp * sp * A + sd * sd * B
        if not self.tilt.any():
            self._parts = (A, B)
            return point, Rm
        Rt = camtilt.rot(-self.tilt)
        self._parts = (Rt @ A @ Rt.T, Rt @ B @ Rt.T)  # (the rest state re-weighs its frames as the noise is learned: host/wallrest.py)
        return self.cam.eye + Rt @ (point - self.cam.eye), Rt @ Rm @ Rt.T

    def _learn_tilt(self, t: float) -> None:
        """A serve's frame (the flight's spin unknown — a hand's drop, a ball found again — before any bounce or wall)
        to host/tiltlearn.py; any other frame ends the serve. The tilt in use follows its fused reads."""
        serve = not self.spin_known and not self.bounces and not self.landed and not self.walls and self.x is not None
        if serve and self._raw is not None:
            sp, sd = (self.spec.px, self.spec.d_px) if self.noise is None else (self.noise.px, self.noise.d_px)
            moved = self.tl.frame(self.resets, t, *self._raw, sp, sd)
        else:
            moved = self.tl.end()
        if moved:
            new = self.tl.tilt()
            if not np.array_equal(new, self.tilt):
                self.set_tilt(new)

    def set_tilt(self, new) -> None:
        """The mount's tilt now `new` (rad): the state and its covariance turned with what it was measured in."""
        new = np.asarray(new, float)
        if np.array_equal(new, self.tilt):
            return
        Rd = camtilt.rot(-(new - self.tilt))
        self.tilt = new
        self._cand = None  # (a bounce on trial lives in the frame the state was in: dropped; `_snap` proposes it again)
        if self.x is not None:
            e = self.cam.eye
            self.x = np.concatenate([e + Rd @ (self.x[:3] - e), Rd @ self.x[3:]])
            R6 = np.kron(np.eye(2), Rd)
            self.P = R6 @ self.P @ R6.T
            self._rest_turn(e, Rd)
        if self.on_turn is not None:
            self.on_turn(Rd)

    def _apply_point(self, t: float, z: np.ndarray, Rm: np.ndarray) -> None:
        self._crossed = None
        restart = self.x is None or t - self.seen > self.spec.lost  # (Flight starts over on this frame)
        if self.rest and not restart:  # (host/wallrest.py: a serve's ball at rest until its frames say it falls)
            return self._rest_frame(t, z, Rm)
        if restart and self._rest_ok() and self._rest_begin(t, z, Rm):
            return
        self.n_flight = 0 if restart else self.n_flight + 1
        super()._apply_point(t, z, Rm)
        if restart:
            self.n_flight, self._cand = self.n, None
        if self._crossed is not None:
            self.walls += 1
            self.wall_at = (self._crossed[0], self._crossed[1], self._crossed[3])
            self.spin = self._crossed[2]
            self.n = 1  # frames since (Flight's count, as after a plate bounce)

    def at(self, t: float) -> dict:
        """Flight's, and `spin`: the hint at t (past a wall the prediction crosses: its spin after)."""
        if self.rest:
            return {**self._rest_at(t), "spin": self.spin, "serve": True}
        self._crossed = None
        out = super().at(t)
        if out["ok"]:
            out["spin"] = self.spin if self._crossed is None else self._crossed[2]
            out["serve"] = not self.spin_known  # (a flight no strike seeded: the serve's, a ball found again)
            if out["serve"] and self.serve_gate:
                out["sigma_gate"] = self.serve_gate  # (a serve is planned on its first frames, refined: host/returner.py `_plan`)
        return out

    def reset(self) -> None:
        super().reset()
        self.walls, self.wall_at = 0, None
        self._rest_clear()
        self.spin = np.zeros(3)  # (a ball forgotten: the next one's spin unknown; the hint 0, as the serve's)
        self.spin_known = False  # (the hint a guess until a strike's outcome seeds it: host/rallier.py)
        self.n_flight, self._cand, self._cand_t, self.over = 0, None, -np.inf, 0  # (host/walladapt.py)

    def offset(self, t: float, z) -> float:
        """mm from a frame's point z at t to the estimate predicted there."""
        if self.x is None or t <= self.t:
            return 0.0
        if self.rest:
            return float(np.linalg.norm(np.asarray(z, float) - self.x[:3]))
        x = self._propagate(self.x, self.P, self.t, t, self.bounces, self.landed)[0]
        return float(np.linalg.norm(np.asarray(z, float) - x[:3]))

    def reseed(self, t: float, p, v, sp: float, sv: float, n: int) -> None:
        """The ball told (its own strike's outcome: p mm at t, v mm/s, σ sp, sv): the filter restarted there as a new
        flight (`resets` + 1) without Flight.reset's forgetting (host/retlearn.py's contacts and frames stay)."""
        self.x = np.concatenate([np.asarray(p, float), np.asarray(v, float)])
        self.P = np.diag([sp ** 2] * 3 + [sv ** 2] * 3)
        self.t, self.seen, self.n, self.n_flight, self._cand, self.over = t, t, n, n, None, 0
        self.landed, self.walls, self.wall_at = False, 0, None
        self.resets += 1
        self.rest = False
        self.spin_known = True
