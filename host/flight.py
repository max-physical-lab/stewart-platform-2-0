"""The ball in flight above the plate, from late frames: a 3-D Kalman filter.

State [p mm, v mm/s] in the world (rig frame), propagated under gravity
and quadratic drag (catching/flight.py's model, the host's nominal ball;
RK4 in SUB s steps) with white acceleration noise for what that misses
(drag scale, spin). A frame (balance/sensor.py) is a 3-D point: the pixel's
ray, past both acrylic slabs at the host's belief of the plate's tilt, and
the distance from the ball's apparent diameter (balance/camera.py point);
its covariance is the pixel noise across the ray and D·σ_d/d along it.

Frames come in exposure order, each `latency` late: the filter lives at the
last exposure and `at(t)` predicts from there (nothing is replayed).

Contacts: the plate's top surface (`surface(t)` -> (z mm, vz mm/s), world:
what the host commanded, as the plate follows it) is checked every
substep; where the ball's bottom crosses it moving down relative to it, the
filter bounces it at the host's restitution (`spec.e`, else the ball's
nominal), velocity variance grown by (σ_e·v_rel)² + bounce_v², height
variance by bounce_z² (a bounce predicted from an estimate a few mm off may
be early or not happen: trusted, it planned a dock into a falling ball). A bounce slower than
`seat` mm/s leaves the ball on the plate (`landed`): it rides the surface
from then on, its height no longer free. `bounces` counts them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import math

import numpy as np

from balance.ball import Ball
from balance.camera import Camera
from catching.flight import drag_c

from .flightobs import Observations

# In-house, not filterpy/pykalman (or balance/estimator.py's BallKF): the step is hybrid — a bounce off the
# host's own moving plan inside a propagation step, with its Jacobian (−e on vz) and the e/arrival variance —
# which no KF library models; the update itself is the textbook linear KF (H = [I 0]). Measured (oscar):
# 0.9 ms per frame, 3.8 ms to predict 50 ms ahead (Python RK4, 1 ms substeps): within the 10 ms plan budget,
# the place to go to numba if the host needs it.
G_MM = 9810.0
SUB = 1e-3  # s: the propagation's step (a contact is found to within it)
UNSEAT = 1.5  # mm: a landed ball seen this far (and 3σ) above the surface is hopping again
HOP_V = 300.0  # mm/s: its vertical speed's σ then

Surface = Callable[[float], tuple[float, float]]


@dataclass(frozen=True)
class FlightSpec:
    px: float = 0.6  # pixel noise the host assumes, px rms per axis
    d_px: float = 0.6  # apparent-diameter noise, px rms
    accel: float = 200.0  # mm/s^1.5 (√PSD) of unmodeled acceleration: ping-pong drag at 1.4 m/s is 260 mm/s²
    v0: float = 3000.0  # mm/s: velocity σ at the first sighting
    e: float | None = None  # restitution the host assumes (None: the ball's nominal)
    e_sigma: float = 0.06
    bounce_v: float = 80.0  # mm/s and mm of σ a predicted bounce adds besides e's: one predicted
    bounce_z: float = 2.0  # from a height a few mm off may not have happened (or happened earlier)
    seat: float = 60.0  # mm/s: a rebound slower than this stays on the plate
    lost: float = 0.25  # s without a sighting: forgotten


_GRAVITY = np.array([0.0, 0, -G_MM])


def _transition(q: float, h: float) -> tuple:
    """A substep h's state transition F and process noise blocks (white acceleration, PSD q)."""
    F = np.eye(6)
    F[:3, 3:] = h * np.eye(3)
    return F, q * h ** 3 / 3 * np.eye(3), q * h ** 2 / 2 * np.eye(3), q * h * np.eye(3)


class Flight(Observations):
    def __init__(self, cam: Camera, ball: Ball, surface: Surface, spec: FlightSpec = FlightSpec()):
        self.cam, self.ball, self.surface, self.spec = cam, ball, surface, spec
        self.r = ball.radius * 1e3
        self.c = drag_c(ball) * 1e-3  # 1/mm
        self.e = ball.restitution if spec.e is None else spec.e
        self.resets = -1
        self._sub = _transition(spec.accel ** 2, SUB)  # a full substep's (built per substep: 20 % of a frame)
        self.reset()

    def reset(self) -> None:
        self.x: np.ndarray | None = None  # [p, v] at self.t
        self.P = np.zeros((6, 6))
        self.t = -np.inf
        self.n = 0  # frames since the last bounce (or the first sighting)
        self.bounces, self.landed, self.seen = 0, False, -np.inf
        self.resets += 1
        self.frozen = False
        self._forget()

    def _acc(self, v):  # (|v| as np.linalg.norm takes it: sqrt(v·v), without its per-call dispatch; v contiguous)
        return _GRAVITY - self.c * math.sqrt(v.dot(v)) * v

    def _propagate(self, x, P, t0, t1, bounces, landed, cov=True):
        """(x, P, bounces, landed) at t1 from t0: RK4 substeps, contacts with the surface."""
        q = self.spec.accel ** 2
        while t0 < t1 - 1e-12:
            h = min(SUB, t1 - t0)
            p, v = x[:3], x[3:]
            k1 = self._acc(v)
            k2 = self._acc(v + h / 2 * k1)
            k3 = self._acc(v + h / 2 * k2)
            k4 = self._acc(v + h * k3)
            p = p + h * v + h * h / 6 * (k1 + k2 + k3)
            v = v + h / 6 * (k1 + 2 * k2 + 2 * k3 + k4)
            if cov:
                F, Qpp, Qpv, Qvv = self._sub if h == SUB else _transition(q, h)
                P = F @ P @ F.T
                P[:3, :3] += Qpp
                P[:3, 3:] += Qpv
                P[3:, :3] += Qpv
                P[3:, 3:] += Qvv
            t0 += h
            zs, vs = self.surface(t0)
            if landed:  # on the plate: its height and vertical speed are the surface's
                p[2], v[2] = zs + self.r, vs
                if cov:
                    P[2, :], P[:, 2], P[5, :], P[:, 5] = 0, 0, 0, 0
                    P[2, 2], P[5, 5] = 0.25, 100.0
            elif p[2] - self.r <= zs and v[2] < vs:  # a contact, moving into the plate
                rel = vs - v[2]  # > 0: closing speed
                p[2] = zs + self.r
                if self.e * rel < self.spec.seat:
                    landed, v[2] = True, vs
                else:
                    v[2] = vs + self.e * rel
                    if cov:  # vz' = (1+e)·vs − e·vz; then e, and whether (and when) it bounced at all
                        P[5, :] *= -self.e
                        P[:, 5] *= -self.e
                        P[5, 5] += (self.spec.e_sigma * rel) ** 2 + self.spec.bounce_v ** 2
                        P[2, 2] += self.spec.bounce_z ** 2
                bounces += 1
            x = np.concatenate([p, v])
        return x, P, bounces, landed

    def frame(self, f, R: np.ndarray) -> None:
        """A frame (balance/sensor.py Frame) exposed with the plate's rotation R (the host's belief)."""
        if f.px is None or f.d_px is None or not f.d_px > 0:
            return
        z, Rm = self._measure(f.px, f.d_px, R)
        self.point(f.t, z, Rm)

    def _apply_point(self, t: float, z: np.ndarray, Rm: np.ndarray) -> None:
        if self.x is not None and t - self.seen > self.spec.lost:
            self.reset()  # forgotten: start over at this sighting
        self.seen = t
        if self.x is None:
            self.x = np.concatenate([z, np.zeros(3)])
            self.P = np.zeros((6, 6))
            self.P[:3, :3], self.P[3:, 3:] = Rm, self.spec.v0 ** 2 * np.eye(3)
            self.t, self.n = t, 1
            return
        b0 = self.bounces
        if t > self.t:
            self.x, self.P, self.bounces, self.landed = self._propagate(self.x, self.P, self.t, t, self.bounces,
                                                                        self.landed)
            self.t = t
        self.n = 1 if self.bounces != b0 else self.n + 1
        if self.frozen and not self.bounces:  # told (host/extfeed.py expect hold): carried to the frame's time, not
            return  # corrected by it, until the first contact (the nominal model's bounce is not the ball's)
        S = self.P[:3, :3] + Rm
        K = self.P[:, :3] @ np.linalg.inv(S)
        self.x = self.x + K @ (z - self.x[:3])
        self.P = (np.eye(6) - K @ np.eye(6)[:3]) @ self.P
        if self.landed:  # the surface holds it, unless the frame sees it clearly above (a hop)
            zs = self.surface(self.t)[0] + self.r
            if z[2] - zs > max(3 * np.sqrt(Rm[2, 2]), UNSEAT):
                self.landed, self.n = False, 1
                self.P[2, 2], self.P[5, 5] = Rm[2, 2], HOP_V ** 2
            else:
                self.x[2] = zs

    def measure(self, px, d_px, R) -> tuple[np.ndarray, np.ndarray]:
        """A frame's 3-D point (world mm) and its covariance, as the filter takes it (plate rotation R)."""
        return self._measure(px, d_px, R)

    def _measure(self, px, d_px, R) -> tuple[np.ndarray, np.ndarray]:
        cam, s = self.cam, self.spec
        point = cam.point(px, d_px, self.r, R)
        d = cam.ray_of(px)
        D = cam.distance(px, d_px, self.r)
        lat = D * s.px / cam.f
        along = D * s.d_px / d_px
        return point, lat ** 2 * (np.eye(3) - np.outer(d, d)) + along ** 2 * np.outer(d, d)

    def at(self, t: float) -> dict:
        """The estimate predicted to t (no frame needed): pos, vel (world mm, mm/s),
        σ of z and vz (a covariance that has gone negative — a told state after many corrections — reads 0, not NaN),
        landed, bounces (counting those predicted on the way), frames n."""
        if self.x is None:
            return {"ok": False}
        x, P, b, landed = self._propagate(self.x, self.P, self.t, max(t, self.t), self.bounces, self.landed)
        return {"ok": True, "t": t, "pos": x[:3], "vel": x[3:], "sigma_z": float(np.sqrt(max(P[2, 2], 0.0))),
                "sigma_vz": float(np.sqrt(max(P[5, 5], 0.0))), "landed": landed, "bounces": b, "n": self.n, "seen": self.seen}
