"""Known flights through the external cameras and the flight filter, no plant (balance/extcam.py, host/flight.py).

A `Path` is a flight of the nominal ball (catching/flight.py, drag, no spin) from a release, the plate at rest at
`plate` (rotation R, origin x, mm, world: the cameras on it move with it: balance/extcam.py). `Source` serves the
tracker (balance/exttrack.py) the ball along it; `run` feeds what reaches the host, in order of arrival, to the
real filter (host/flight.py: rays, or the under-plate camera's frames) and reports, per flight:
- gate: seconds after the release when the planners' gate first holds (n ≥ n_min views/frames and σ_vz ≤ 80 mm/s at
  the host's `now`), lead = impact − gate; 0 when it never holds before the ball reaches the plate;
- touch: the filter's σ of the touch point (x, y mm; time ms) from what had reached the host `commit` s before the ball
  reaches the plate top (ball bottom on it), propagated to the impact;
- seen: the share of exposures (all cameras) at which ≥ 2 cameras see the ball, over the flight and over its last
  100 mm above the plate; `blind`: the longest stretch (ms) before the impact with fewer than 2 seen.
The measurement noise is drawn (seeded); `noise=False` runs the same covariance without it.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, replace

import numpy as np

from balance.camera import Camera
from balance.extcam import ExtRig
from balance.exttrack import ExtTracker
from balance.plant import ASSETS
from catching.flight import fly
from catching.observe import Onboard
from host.flight import Flight, FlightSpec

G = 9810.0


def jsonable(o):
    """json.dumps `default`: numpy arrays and scalars."""
    return o.tolist() if hasattr(o, "tolist") else float(o)


@dataclass
class Path:
    t: np.ndarray
    p: np.ndarray  # mm
    v: np.ndarray  # mm/s
    t_hit: float  # the ball's bottom reaches the plate top
    label: str = ""

    @staticmethod
    def of(p0, v0, top_z: float, ball, label: str = "", t_max: float = 3.0) -> "Path":
        """From a release at p0 (world mm), v0 (mm/s): the nominal flight until it is 100 mm under the plate top."""
        t, p, v = fly(np.asarray(p0, float) * 1e-3, np.asarray(v0, float) * 1e-3, ball, dt=1e-3, t_max=t_max,
                      z_stop=(top_z - 100) * 1e-3)
        p, v = p[:, 0] * 1e3, v[:, 0] * 1e3
        k = int(np.argmax((p[:, 2] - ball.radius * 1e3 <= top_z) & (v[:, 2] < 0)))
        k = k if k > 0 else len(t) - 1
        w = (p[k - 1, 2] - ball.radius * 1e3 - top_z) / max(p[k - 1, 2] - p[k, 2], 1e-9)
        return Path(t[:k + 1], p[:k + 1], v[:k + 1], float(t[k - 1] + w * (t[k] - t[k - 1])), label)

    def at(self, t: float) -> tuple[np.ndarray, np.ndarray]:
        i = np.arange(3)
        return (np.array([np.interp(t, self.t, self.p[:, j]) for j in i]), np.array([np.interp(t, self.t, self.v[:, j]) for j in i]))


class Source:
    """The tracker's source: the ball along a Path (placed from the release), the plate at rest at (R, x)."""

    def __init__(self, path: Path, ball, R, x):
        self.path, self.radius, self.R, self.x, self.t = path, ball.radius * 1e3, np.asarray(R, float), np.asarray(x, float), 0.0

    @property
    def placed(self) -> bool:
        return self.t <= self.path.t[-1]

    def ball(self):
        return self.path.at(min(self.t, self.path.t[-1]))

    def plate(self):
        return self.R, self.x

    def plate_vel(self):
        return np.zeros(3), np.zeros(3)


def sigma_vz_now(f: Flight, now: float) -> float:
    """σ of vz the planners' gate reads at host time `now` (host/flight.py `at`): the filter's, grown by its white
    acceleration noise over the time since its last exposure (the drag Jacobian's part is < 1 %)."""
    return math.sqrt(max(f.P[5, 5], 0.0) + f.spec.accel ** 2 * max(now - f.t, 0.0))


def touch_sigma(f: Flight, t_hit: float) -> tuple[float, float]:
    """(σ_xy mm rms, σ_t ms) of the filter's prediction of the touch from its state now."""
    if f.x is None:
        return math.inf, math.inf
    x, P, _, _ = f._propagate(f.x, f.P, f.t, max(t_hit, f.t), f.bounces, f.landed)
    vz = abs(x[5]) if abs(x[5]) > 1 else 1.0
    return math.sqrt(max(P[0, 0] + P[1, 1], 0.0) / 2), 1e3 * math.sqrt(max(P[2, 2], 0.0)) / vz


def _acc(f: Flight, v: np.ndarray) -> np.ndarray:
    """The filter's acceleration, mm/s² (gravity and quadratic drag; Flight's own is inside host/flightkernel.py's kernels)."""
    return np.array([0.0, 0, -G]) - f.c * math.sqrt(v.dot(v)) * v


def predict_touch(f: Flight, z_touch: float) -> tuple[float, np.ndarray, np.ndarray] | None:
    """(t, p mm, v mm/s) where the filter's flight (its drag, no contact) next brings the ball's center down to z_touch."""
    if f.x is None:
        return None
    p, v, t = f.x[:3].copy(), f.x[3:].copy(), f.t
    for _ in range(3000):
        k1 = _acc(f, v)
        k2 = _acc(f, v + 5e-4 * k1)
        k3 = _acc(f, v + 5e-4 * k2)
        k4 = _acc(f, v + 1e-3 * k3)
        p2 = p + 1e-3 * v + 1e-3 ** 2 / 6 * (k1 + k2 + k3)
        v2 = v + 1e-3 / 6 * (k1 + 2 * k2 + 2 * k3 + k4)
        if p2[2] <= z_touch < p[2] or p2[2] <= z_touch and v2[2] < 0 and t > f.t:
            w = (p[2] - z_touch) / max(p[2] - p2[2], 1e-12)
            return t + w * 1e-3, p + w * (p2 - p), v + w * (v2 - v)
        p, v, t = p2, v2, t + 1e-3
    return None


def under_frames(path: Path, cam: Camera, onboard: Onboard, ball, R, rng, fps=120.0, latency=0.02, noise=True):
    """The camera under the plate on the same flight (as balance/sensor.py exposes: pixel, diameter, noise
    0.3 / 0.5 px, 20 ms late; visibility catching/observe.py Onboard: the aperture, ≥ 6 px) with the plate level."""
    out, r = [], ball.radius * 1e3
    t = rng.uniform(0, 1 / fps)
    while t <= path.t[-1]:
        p, _ = path.at(t)
        if onboard.sees(p / 1e3, ball.radius):
            px = cam.project(p, R) + (rng.normal(0, 0.3, 2) if noise else 0.0)
            d = cam.diameter(p, R, r, px) + (rng.normal(0, 0.5) if noise else 0.0)
            out.append((t + latency, type("F", (), {"t": t, "px": px, "d_px": d, "ready": t + latency})()))
        t += 1 / fps
    return out


def quiet(rig: ExtRig) -> ExtRig:
    """The same rig without pixel noise or blur noise (the host still assumes what it assumed)."""
    s0 = rig.cams[0].spec
    sp = replace(s0, assume_px=max(1.5 * s0.noise_px, 0.25) if s0.assume_px is None else s0.assume_px, noise_px=0.0, blur_k=0.0)
    return replace(rig, cams=tuple(replace(c, spec=sp) for c in rig.cams))


def coverage(path: Path, rig: ExtRig, ball, R, x, top_z: float) -> dict:
    """Geometric visibility along the flight, every 5 ms: ≥ 2 cameras see the ball (`seen`, over the flight; `seen_near`,
    over the last 100 mm above the plate), the share of the near samples a camera had in its field of view but the
    plate, a mount or another camera hid (`occluded_near`), and the ms before the impact with fewer than 2 (`blind_end`)."""
    k = np.arange(0, len(path.t), 5)
    P, r = path.p[k], ball.radius * 1e3
    seen = rig.seen(P, r, R, x)
    inview = np.array([c.in_view((P - x) @ R if rig.mounted else P, r) for c in rig.cams])
    two = seen.sum(0) >= 2
    near = P[:, 2] - top_z - r < 100
    blind = 0.0
    for ok in two[::-1]:
        if ok:
            break
        blind += 5.0
    return {"seen": float(two.mean()), "seen_near": float(two[near].mean()) if near.any() else math.nan,
            "occluded_near": float((inview & ~seen)[:, near].any(0).mean()) if near.any() else math.nan, "blind_end": blind}


def run(path: Path, rig: ExtRig | None, ball, plate, *, n_min: int = 4, seed: int = 0, noise: bool = True, commit: float = 0.1,
        gate: float = 80.0, under: tuple | None = None, belief: ExtRig | None = None, spec: FlightSpec = FlightSpec(),
        believed: tuple | None = None) -> dict:
    """One flight through `rig` (external cameras; None: none) and/or `under` = (Camera, Onboard): the real filter fed in
    order of arrival. plate = (R, x, top_z): the plate at rest (rotation, origin mm world, its top face's height).
    `believed` = (R, x): the pose the host takes the plate to be at (default: the true one); the filter's world is the
    believed plate's (gravity along its −z... the world's −z, whatever the plate's tilt: it is the host's frame)."""
    R, x, top_z = plate
    Rb, xb = (R, x) if believed is None else believed
    rng = np.random.default_rng([seed, 21])
    cam0 = Camera(json.loads((ASSETS / "rig.json").read_text()))
    f = Flight(cam0, ball, lambda t: (top_z, 0.0), spec)
    f.keep(0.12)
    arrivals = []  # (ready, kind, payload)
    if rig is not None:
        src = Source(path, ball, R, x)
        tr = ExtTracker(src, rig if noise else quiet(rig), belief, seed)
        while src.t < path.t[-1] + 0.05:
            src.t += 1e-3
            for v in tr.update():
                if v.px is not None:
                    o, d = (xb + Rb @ v.origin, Rb @ v.direction) if v.mounted else (v.origin, v.direction)
                    arrivals.append((v.ready, "r", (v.t, o, d, v.sigma)))
    if under is not None:
        arrivals += [(r, "f", fr) for r, fr in under_frames(path, under[0], under[1], ball, np.eye(3), rng, noise=noise)]
    arrivals.sort(key=lambda a: a[0])
    gate_t, snap, pred = None, None, None
    zt = top_z + ball.radius * 1e3
    for ready, kind, a in arrivals:
        if ready > path.t_hit:
            break
        if snap is None and ready > path.t_hit - commit:
            snap, pred = touch_sigma(f, path.t_hit), predict_touch(f, zt)
        f.ray(*a) if kind == "r" else f.frame(a, np.eye(3))
        if gate_t is None and f.x is not None and f.n >= n_min and sigma_vz_now(f, ready) <= gate:
            gate_t = ready
    if snap is None:
        snap, pred = touch_sigma(f, path.t_hit), predict_touch(f, zt)
    err = math.inf if pred is None else float(np.hypot(*(pred[1][:2] - path.at(path.t_hit)[0][:2])))
    cov = coverage(path, rig, ball, R, x, top_z) if rig is not None else {}
    return {"gate": gate_t, "lead": 0.0 if gate_t is None else max(path.t_hit - gate_t, 0.0), "t_hit": path.t_hit,
            "touch_xy": snap[0], "touch_t": snap[1], "touch_err": err, "pred": pred, **cov}
