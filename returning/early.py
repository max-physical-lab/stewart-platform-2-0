"""Early commitment on a known launch (mm, s; world): when the host is told the throw, plan before the camera sees it.

The under-plate camera sees a low throw too late to plan from (docs/return.md §5); the pitcher's command
(host/pitch.py: the page's throws are the host's own) says where the ball goes before it is seen. `ready`
predicts when the host's flight estimate would pass its gates on a flight (host/flight.py's filter on the
camera's frames: geometric field of view, FPS, the gates of host/returner.py ReturnSpec, the camera's
LATENCY and the plan's delay); `commit` decides, at the throw: plan on the command's own flight now when
the camera's estimate would come later than POLICY s before the ball reaches the plate (returning/prior.py:
what committing buys and where it costs; the camera then refines from the committed plan's state).
`perturb` draws a release from a launch prior (PRIORS: the Monte Carlo's truth around the command).
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from balance.ball import Ball
from balance.camera import Camera

PRIORS = {  # σ of the release: speed (relative), direction (deg, each of two axes), position (mm per axis)
    "exact": (0.0, 0.0, 0.0),
    "launcher": (0.01, 0.5, 5.0),
    "hand": (0.03, 2.0, 20.0)}
POLICY = 0.1  # s: commit when the camera's estimate is predicted later than this before the arrival
FPS, LATENCY = 120.0, 0.02  # the camera's (balance/sensor.py CameraSpec's nominal)


def ready(cam: Camera, ball: Ball, t, p, spec, top_z: float, rng=None, fps: float = FPS,
          latency: float = LATENCY) -> float | None:
    """t (s) at which the host's estimate of the flight (t, p mm) would pass its gates and its plan be in
    force (+ LATENCY + spec.plan_delay); None if the ball reaches top_z (the plate's top) first. rng: the
    camera's pixel noise on the frames (None: none, the gates' covariance alone)."""
    from host.flight import Flight  # noqa: PLC0415 (host/flight.py imports nothing of this)
    f = Flight(cam, ball, lambda _t: (-np.inf, 0.0))
    R = np.eye(3)
    r = ball.radius * 1e3
    for te in np.arange(t[0], t[-1], 1 / fps):
        q = np.array([np.interp(te, t, p[:, i]) for i in range(3)])
        if q[2] - r < top_z:
            return None
        px = cam.project(q, R)
        if not cam.in_image(px):
            continue
        d = cam.diameter(q, R, r, px)
        if rng is not None:
            px, d = px + rng.normal(0, 0.6, 2), d + rng.normal(0, 1.0)
        f.frame(SimpleNamespace(t=te, px=px, d_px=d), R)
        est = f.at(te)
        if est["ok"] and est["n"] >= spec.n_min and est["sigma_vz"] <= spec.sigma_vz:
            return te + latency + spec.plan_delay
    return None


def arrival(t, p, v, r: float, top_z: float) -> int | None:
    """Index of the flight's first sample with the ball's bottom at or below top_z, coming down."""
    k = np.flatnonzero((p[:, 2] - r <= top_z) & (v[:, 2] < 0))
    return int(k[0]) if k.size else None


def perturb(p, v, prior: str, rng) -> tuple[np.ndarray, np.ndarray]:
    """A release (p mm, v mm/s) drawn around the command's by the prior: speed, direction, position."""
    sv, sa, sp = PRIORS[prior]
    p = np.asarray(p, float) + rng.normal(0, sp, 3)
    v = np.asarray(v, float)
    s = np.linalg.norm(v)
    if s < 1e-9:  # a drop: the hand's release speed is its only error
        return p, rng.normal(0, sv * 1e3, 3)
    u = v / s
    e1 = np.cross(u, [0.0, 0.0, 1.0])
    e1 = e1 / np.linalg.norm(e1) if np.linalg.norm(e1) > 1e-9 else np.array([1.0, 0.0, 0.0])
    d = u + np.radians(sa) * (rng.normal() * e1 + rng.normal() * np.cross(u, e1))
    return p, d / np.linalg.norm(d) * s * (1 + sv * rng.normal())
