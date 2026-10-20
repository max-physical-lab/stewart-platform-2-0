"""Can a camera see a thrown ball early and well enough? Visibility and a
Cramér–Rao bound (CRB) on the touch prediction. Units: m, s, px.

Throws: from (−D, 0, top + H) toward the plate center, at elevation α, the
speed solved with drag (flight.aim); the touch = the ball's center coming
down through the plate top + its radius (plate level at home).

Cameras (measurements of the ball center each frame, white noise):
- `Onboard`: rig.json's camera under the plate, looking up through both
  acrylic sheets (pinhole; the refraction shift is a calibratable ~mm bias,
  left out of the information). A frame sees the ball if its center
  projects into the image and the sightline crosses the plate top within
  APERTURE (balance/sensing.py: no occlusion by the mounts within 120 mm)
  and its image is at least MIN_PX across.
  Per frame: centroid (u, v) with SIGMA_PX, and the image diameter
  d = f·2r/range with SIGMA_D (depth from size: the only range cue).
- `Stereo`: an external pair (fps, baseline, range to the plate, f): the
  triangulated point with lateral σ = Z·σ_px/f and depth σ = Z²·√2·σ_px/(f·b).

Parameters θ = launch position, launch velocity, drag scale s (Cd·s, prior
σ PRIOR_CD: Cd is a placeholder, docs/simulation.md). Measurement Jacobians
by central differences through the batched integrator (one RK4 run per
throw × perturbation, no Python per frame). The CRB on θ maps to the touch:
(x, y) on the plate, time, and the incoming velocity's speed and direction.
Only frames exposed by the commit time − LATENCY count.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np

from balance.ball import Ball
from balance.sensor import CameraSpec, camera_fps

from .flight import aim, crossing, fly
from .machine import home_z

APERTURE = 0.120  # m: plate-top radius the camera sees through without occlusion
SIGMA_PX, SIGMA_D = 0.3, 0.5  # px: centroid (balance/sensor.py, ASSUMED), outline diameter (ASSUMED)
MIN_PX = 6.0  # px: the smallest image diameter a detector finds against the room (ASSUMED): ~4 m up
PRIOR_CD = 0.2  # relative σ of the drag coefficient before any frame (launch state: vague, 1 m, 10 m/s)
LATENCY = CameraSpec.latency  # s, exposure -> host (balance/sensor.py, ASSUMED)
DT = 1e-3


@dataclass(frozen=True)
class Onboard:
    eye: np.ndarray  # m
    right: np.ndarray
    up: np.ndarray
    fwd: np.ndarray
    f: float  # px
    w: int
    h: int
    top: float  # m: plate top z at the pose the catch starts from
    fps: float = field(default_factory=camera_fps)  # rig.json camera.fps (balance/sensor.py)
    sigma_px: float = SIGMA_PX
    sigma_d: float = SIGMA_D
    min_px: float = MIN_PX

    @staticmethod
    def from_rig(rig: dict, pose_z_mm: float | None = None, **kw) -> "Onboard":
        """pose_z_mm: where the plate waits (default home's)."""
        pose_z_mm = home_z() if pose_z_mm is None else pose_z_mm
        cam = rig["camera"]
        f = cam["resolution"][1] / 2 / np.tan(np.radians(cam["fov_v_deg"]) / 2)
        top = (cam["acrylic"]["slabs_home_z"][1][1] + pose_z_mm) * 1e-3
        kw.setdefault("fps", float(cam["fps"]))
        w, h = cam["resolution"]
        return Onboard(np.asarray(cam["position"]) * 1e-3, np.asarray(cam["right"], float),
                       np.asarray(cam["up"], float), np.asarray(cam["dir"], float), f, w, h, top, **kw)

    def measure(self, P: np.ndarray, r: float) -> np.ndarray:
        """(..., 3) centers -> (..., 3) [u, v, d] px."""
        d = P - self.eye
        z = d @ self.fwd
        u = self.w / 2 + self.f * (d @ self.right) / z
        v = self.h / 2 - self.f * (d @ self.up) / z
        return np.stack([u, v, self.f * 2 * r / np.linalg.norm(d, axis=-1)], -1)

    def sees(self, P: np.ndarray, r: float) -> np.ndarray:
        m = self.measure(P, r)
        d = P - self.eye
        lam = (self.top - self.eye[2]) / np.maximum(d[..., 2], 1e-9)
        cross = np.linalg.norm((self.eye + lam[..., None] * d)[..., :2], axis=-1)
        return ((d[..., 2] > 0) & (P[..., 2] >= self.top + r) & (m[..., 0] >= 0) & (m[..., 0] <= self.w)
                & (m[..., 1] >= 0) & (m[..., 1] <= self.h) & (cross <= APERTURE) & (m[..., 2] >= self.min_px))

    def sigma(self) -> np.ndarray:
        return np.array([self.sigma_px, self.sigma_px, self.sigma_d])


@dataclass(frozen=True)
class Stereo:
    """An external pair looking at the throw from the side, range Z to the plate."""

    fps: float = 120.0
    baseline: float = 0.3  # m
    Z: float = 1.5  # m
    f: float = 914.0  # px (1280 wide, 70° HFOV)
    sigma_px: float = SIGMA_PX
    start: float = 0.05  # s after release before the ball is tracked (leaving the hand)

    def measure(self, P: np.ndarray, r: float) -> np.ndarray:
        return P

    def sigma(self) -> np.ndarray:  # looking along y at the throw's plane: y is depth, x and z lateral
        lat = self.Z * self.sigma_px / self.f
        return np.array([lat, self.Z ** 2 * np.sqrt(2) * self.sigma_px / (self.f * self.baseline), lat])


def throws(D, alpha_deg, H: float, top: float, ball: Ball) -> dict:
    """Launch states toward the plate center: arrays (N,)."""
    D, al = np.broadcast_arrays(np.asarray(D, float), np.asarray(alpha_deg, float))
    D, al = D.ravel(), al.ravel()
    o = np.column_stack([-D, np.zeros_like(D), np.full_like(D, top + H)])
    tgt = np.column_stack([np.zeros_like(D), np.zeros_like(D), np.full_like(D, top + ball.radius)])
    s = aim(o, tgt, al, ball)
    v0 = np.column_stack([s * np.cos(np.radians(al)), np.zeros_like(D), s * np.sin(np.radians(al))])
    return {"D": D, "alpha": al, "p0": o, "v0": v0, "speed": s}


def _flights(p0, v0, scale, ball: Ball, t_max: float):
    """One batched flight per row, with its drag scaled (Cd·scale): t, P, V."""
    out = []
    for s in np.unique(scale):  # 3 distinct scales at most (nominal, ±δ): batches, not throws
        k = scale == s
        t, P, V = fly(p0[k], v0[k], replace(ball, cd=ball.cd * s), dt=DT, t_max=t_max)
        out.append((k, P, V))
    P = np.empty((len(t),) + p0.shape)
    V = np.empty_like(P)
    for k, Pk, Vk in out:
        P[:, k], V[:, k] = Pk, Vk
    return t, P, V


def crb(th: dict, cam, ball: Ball, top: float, lead, h: float = 1e-5, t_max: float = 3.0) -> dict:
    """Per throw: frames seen, time in view before the touch, frames usable by
    the commit (touch − lead − LATENCY), and the CRB σ of the touch."""
    n = len(th["D"])
    base = np.concatenate([th["p0"], th["v0"], np.ones((n, 1))], 1)
    steps = np.vstack([np.zeros(7), np.eye(7) * h, -np.eye(7) * h])
    X = (base[:, None, :] + steps[None]).reshape(-1, 7)
    t, P, V = _flights(X[:, :3], X[:, 3:6], X[:, 6], ball, t_max=t_max)
    hit = crossing(t, P, V, top + ball.radius)
    out = {k: hit[k].reshape(n, 15, -1) if hit[k].ndim > 1 else hit[k].reshape(n, 15) for k in hit}
    tt = out["t"][:, 0]
    meas = cam.measure(P, ball.radius).reshape(len(t), n, 15, -1)
    seen = cam.sees(P[:, ::15], ball.radius) if isinstance(cam, Onboard) else np.ones((len(t), n), bool)
    frame = np.zeros(len(t), bool)
    frame[np.round(np.arange(0, t[-1], 1 / cam.fps) / DT).astype(int)] = True
    start = getattr(cam, "start", 0.0)
    before = t[:, None] < tt[None, :]
    usable = frame[:, None] & seen & before & (t[:, None] <= tt[None, :] - lead - LATENCY) & (t[:, None] >= start)
    Jm = (meas[:, :, 1:8] - meas[:, :, 8:15]) / (2 * h)  # (T, n, 7, m)
    W = 1 / cam.sigma() ** 2
    F = np.einsum("tnpm,tnqm,m,tn->npq", Jm, Jm, W, usable.astype(float))
    F += np.diag(1 / np.array([1.0, 1, 1, 10, 10, 10, PRIOR_CD]) ** 2)  # vague priors (m, m/s) + Cd
    g = np.concatenate([out["p"][..., :2], out["t"][..., None], out["v"]], -1)  # (n, 15, 6): the touch
    G = (g[:, 1:8] - g[:, 8:15]) / (2 * h)  # (n, 7, 6)
    with np.errstate(invalid="ignore"):
        cov = np.einsum("npa,npq,nqb->nab", G, np.linalg.inv(F), G)
        sd = np.sqrt(np.maximum(np.einsum("naa->na", cov), 0))
    v = out["v"][:, 0]
    speed = np.linalg.norm(v, axis=1)
    u = v / speed[:, None]  # direction σ: the velocity's covariance across its own direction
    Pv = np.eye(3)[None] - u[:, :, None] * u[:, None, :]
    dir_sd = np.sqrt(np.einsum("nij,njk,nki->n", Pv, cov[:, 3:, 3:], Pv) / 2) / speed
    rich = usable.sum(0) >= 3
    inf = np.where(rich, 1.0, np.inf)
    return {"t_flight": tt, "v_touch": v, "in_view_s": (frame[:, None] & seen & before).sum(0) / cam.fps,
            "frames_used": usable.sum(0), "sd_xy_mm": 1e3 * np.hypot(sd[:, 0], sd[:, 1]) * inf,
            "sd_t_ms": 1e3 * sd[:, 2] * inf, "sd_speed_pct": 100 * np.sqrt(np.einsum("ni,nij,nj->n", u, cov[:, 3:, 3:], u)) / speed * inf,
            "sd_dir_deg": np.degrees(dir_sd) * inf}
