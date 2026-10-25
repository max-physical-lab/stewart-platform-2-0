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
from .wallearn import Noise

BISECT = 1e-4  # s: the crossing's precision
NEWTON = 12  # steps at most (two or three on a ball crossing; each one a propagation from t0)
SNAP_MM, SNAP_SIG = 40.0, 3.0  # mm off the face, σ of the frame back from it: a turn the estimate missed (`_snap`)
NIS_GATE, NIS_MAX, ADAPT_N = 16.3, 10.0, 6  # χ²₃'s 99.9 %; P grown at most this much by one frame; frames since a
# bounce or a restart first (its first frames' spread is the restart's own)


class WallFlight(Flight):
    OFF_SKIP = ("on_turn", "noise", "_serve")  # (catching/offwire.py Est: a plan's prediction reads none of them; the
    # callback is the mode's bound method, which would pickle the whole mode with every plan call)

    def __init__(self, cam, ball, surface, spec: FlightSpec = FlightSpec(), wall: Wall | None = None,
                 center=None, e_sigma: float = 0.03):
        self.walls, self._crossed = 0, None
        self.wall_at: tuple[float, np.ndarray, np.ndarray] | None = None
        super().__init__(cam, ball, surface, spec)
        self.wall, self.e_sigma, self.d_sigma = wall, e_sigma, 0.0
        self.spin = np.zeros(3)
        self.lift, self.cl = False, lift_c(ball)  # the Magnus lift of the hint `spin` in the model (host/wallkernel.py)
        self.adapt, self.inflated, self.snapped = False, 0, 0  # (`_prior`, `_snap`)
        self.tilt, self.tilt_learn, self.tilt_prior = np.zeros(3), False, np.radians(0.5)  # the mount's turn (rad)
        self.tilt_cov: np.ndarray | None = None
        self._serve: list = []  # the serve's frames, uncorrected (host/camtilt.py)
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

    def frame(self, f, R: np.ndarray) -> None:
        """Flight's; the frame's pixel and diameter to the noise's learner (`noise`), its stretch the filter's."""
        super().frame(f, R)
        if self.noise is not None and f.px is not None and f.d_px is not None and f.d_px > 0:
            self.noise.frame(f.t, f.px, f.d_px, (self.resets, self.walls, self.bounces, self.landed))
        if f.px is not None and f.d_px is not None and f.d_px > 0:
            self._learn_tilt(f.t, f.px, f.d_px, R)

    def _measure(self, px, d_px, R) -> tuple[np.ndarray, np.ndarray]:
        """Flight's, its noise the learned one (`noise`), turned back by the mount's tilt (`tilt`) about the eye."""
        if self.noise is None:
            point, Rm = super()._measure(px, d_px, R)
        else:
            cam = self.cam
            point = cam.point(px, d_px, self.r, R)
            d, D = cam.ray_of(px), cam.distance(px, d_px, self.r)
            lat, along = D * self.noise.px / cam.f, D * self.noise.d_px / d_px
            Rm = lat ** 2 * (np.eye(3) - np.outer(d, d)) + along ** 2 * np.outer(d, d)
        if not self.tilt.any():
            return point, Rm
        Rt = camtilt.rot(-self.tilt)
        return self.cam.eye + Rt @ (point - self.cam.eye), Rt @ Rm @ Rt.T

    def _learn_tilt(self, t: float, px, d_px: float, R) -> None:
        """The serve's frames (the first flight, before any bounce or reseed: a still ball let go), refit every EVERY
        frames, each frame's point and covariance made again with the frame noise learned by then (an honest weight:
        the prior's 0.6 px at a 2 px camera put the fit's σ at half its spread)."""
        if not self.tilt_learn or self.resets != 0 or self.bounces or self.landed or self.spin_known:
            return
        self._serve.append((t, px, d_px, R))
        k = len(self._serve)
        if k >= camtilt.N_MIN and k % camtilt.EVERY == 0:
            tilt, self.tilt = self.tilt, np.zeros(3)
            try:
                tt, zz, RR = zip(*((t, *self._measure(p, d, Rb)) for t, p, d, Rb in self._serve))
            finally:
                self.tilt = tilt
            new, self.tilt_cov = camtilt.fit(tt, np.array(zz), np.array(RR), self.c, self.tilt_prior)
            self.set_tilt(new if camtilt.significant(new, self.tilt_cov) else np.zeros(3))

    def set_tilt(self, new) -> None:
        """The mount's tilt now `new` (rad): the state and its covariance turned with what it was measured in."""
        Rd = camtilt.rot(-(np.asarray(new, float) - self.tilt))
        self.tilt = np.asarray(new, float)
        if self.x is not None:
            e = self.cam.eye
            self.x = np.concatenate([e + Rd @ (self.x[:3] - e), Rd @ self.x[3:]])
            R6 = np.kron(np.eye(2), Rd)
            self.P = R6 @ self.P @ R6.T
        if self.on_turn is not None:
            self.on_turn(Rd)

    def _prior(self, z: np.ndarray, Rm: np.ndarray) -> np.ndarray:
        """With `adapt`: the frame weighed at the predicted distance (`_weigh`); a wall bounce missed snapped
        (`_snap`); a frame whose normalized innovation ν·S⁻¹·ν (3 dof) is past NIS_GATE grows the prior's P by
        its excess (P × NIS/3, ≤ NIS_MAX: Bar-Shalom, Li & Kirubarajan 2001 §11.6, fading memory on a detected
        maneuver). A filter with little process noise (its model knows the drag and the lift) trusts its track over
        ~0.4 s; when that track is wrong (a reseed on a strike that met the ball a few ms off its plan, a wall bounce the
        estimate did not cross) the frames' evidence must take it over within a few frames, not ~0.3 s."""
        if not self.adapt or self.x is None:
            return Rm
        Rm = self._weigh(z, Rm)
        self._snap(z, Rm)
        if self.n < ADAPT_N or not (self.noise is None or self.noise.ready):
            return Rm  # (a frame noise still the prior's guess reads every frame far off: P would blow up)
        nu = z - self.x[:3]
        q = float(nu @ np.linalg.solve(self.P[:3, :3] + Rm, nu))
        if q > NIS_GATE:
            self.P = self.P * min(q / 3.0, NIS_MAX)
            self.inflated += 1
        return Rm

    def _weigh(self, z: np.ndarray, Rm: np.ndarray) -> np.ndarray:
        """The frame's covariance at the predicted distance, not the measured one: along the ray σ ∝ D² and across it
        ∝ D, and D is read off the same noisy diameter — a frame whose diameter came out large looks nearer and was
        weighted up (σ ∝ 1/d²), so the many frames a low-noise filter averages pulled its estimate toward the camera
        (25 mm low mid-flight at 2 px, seed 2004; Cov(weight, error) ≈ 4D(σ_d/d)²). Scaled by (D̂/D) across, (D̂/D)²
        along, once the flight is past its first frames."""
        if self.n < ADAPT_N:
            return Rm
        assert self.x is not None
        e = self.cam.eye
        D, Dp = float(np.linalg.norm(z - e)), float(np.linalg.norm(self.x[:3] - e))
        d = (z - e) / max(D, 1e-9)
        along = float(d @ Rm @ d)
        lat = Rm - along * np.outer(d, d)
        k = (Dp / max(D, 1e-9)) ** 2
        return k * lat + k * k * along * np.outer(d, d)

    def _snap(self, z: np.ndarray, Rm: np.ndarray) -> None:
        """A bounce the estimate did not cross: its ball still closing on the face within SNAP_MM of it, and the frame
        SNAP_SIG σ back on the room's side of it along the normal — the ball turned short of the face believed (a face
        a few mm off, the mount's tilt read off, a track a frame short). Without it no crossing is ever registered, so
        neither the face nor e_w is learned (wallearn) and the face stays off: a deadlock (seed 2005, every arm, 3–4
        hits). Bounced where it stands; the crossing kept with that place (wallearn takes it)."""
        x, P, n = self.x, self.P, self.nw
        assert x is not None
        if self.wall is None or float(n @ x[3:]) >= 0.0 or self._gap(x) > SNAP_MM:
            return
        if float(n @ (z - x[:3])) <= SNAP_SIG * float(np.sqrt(n @ (P[:3, :3] + Rm) @ n)):
            return
        v_pre, x_pre = x[3:].copy(), x[:3].copy()
        self.x, self.P, w = self._bounce(x, P, move=False)
        self._crossed = (self.t, v_pre, w, x_pre)
        self.snapped += 1

    def _apply_point(self, t: float, z: np.ndarray, Rm: np.ndarray) -> None:
        self._crossed = None
        super()._apply_point(t, z, Rm)
        if self._crossed is not None:
            self.walls += 1
            self.wall_at = (self._crossed[0], self._crossed[1], self._crossed[3])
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
        self.spin = np.zeros(3)  # (a ball forgotten: the next one's spin unknown; the hint 0, as the serve's)
        self.spin_known = False  # (the hint a guess until a strike's outcome seeds it: host/rallier.py)

    def offset(self, t: float, z) -> float:
        """mm from a frame's point z at t to the estimate predicted there."""
        if self.x is None or t <= self.t:
            return 0.0
        x = self._propagate(self.x, self.P, self.t, t, self.bounces, self.landed)[0]
        return float(np.linalg.norm(np.asarray(z, float) - x[:3]))

    def reseed(self, t: float, p, v, sp: float, sv: float, n: int) -> None:
        """The ball told (its own strike's outcome: p mm at t, v mm/s, σ sp, sv): the filter restarted there as a new
        flight (`resets` + 1) without Flight.reset's forgetting (host/retlearn.py's contacts and frames stay)."""
        self.x = np.concatenate([np.asarray(p, float), np.asarray(v, float)])
        self.P = np.diag([sp ** 2] * 3 + [sv ** 2] * 3)
        self.t, self.seen, self.n = t, t, n
        self.landed, self.walls, self.wall_at = False, 0, None
        self.resets += 1
        self.spin_known = True
