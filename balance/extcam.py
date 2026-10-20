"""External cameras around the plate: pinhole models, layouts, presets, visibility, triangulation.

N global-shutter cameras (the DECXIN-2633V2 module: 1280×960, the rig's 102° diagonal lens = 89.3° × 73.1°,
f = 648 px; balance/sensor.py CameraSpec is the same module under the plate) watch the ball above the plate.
World frame = the rig's (mm, z up). Each camera is free-running: its own exposure phase and clock skew
(balance/exttrack.py), a latency from exposure to the host, a centroid noise in px. No lens distortion (the
module is distortion-free), no refraction (nothing between the camera and the ball), no motion blur (global
shutter, short exposure): ASSUMED, and calibration is perfect unless the tracker is given a perturbed truth.

Sensor and lenses (ASSUMED: the listing gives only 1280×960, 120 fps, 102° / 77° lenses): 1/3″, 4.8 × 3.6 mm at
3.75 µm: f = 2.43 mm gives exactly the rig's 89.3° × 73.1° and f_px = 648. `LENSES` are the M12 focal lengths
that can be bought (2.8 / 3.6 / 6 / 8 mm; 3.6 mm ≈ the 77° variant). `MODES` (resolution, fps) beyond
1280×960@120 are ASSUMED (a UVC module bins to them); angular noise is taken 1.4× at 640×480 (binning).

A ball is seen by a camera when its center projects into the image, it is ≥ `min_px` across, and no
occluder is in the way (balance/extvis.py: the machine's region at the plate's real pose; the other cameras).

`triangulate`: ≥ 2 simultaneous pixels -> the ball's center, linear DLT then one Gauss–Newton step on the
reprojection error, with the 3×3 covariance σ²(JᵀJ)⁻¹ from the pixel noise. A free-running rig is not
simultaneous: the host filter takes each view as a ray (host/flight.py `ray`), this is the ≤ 1 ms case and the
filter's first fix.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

import numpy as np

from .extvis import CAM_R, Machine, blocked_by_machine, blocked_by_sphere

SENSOR_MM = (4.8, 3.6)  # ASSUMED 1/3″ (3.75 µm × 1280 × 960); diagonal 6.0 mm
LENSES = {"2.4mm/102°": 2.43, "2.8mm": 2.8, "3.6mm": 3.6, "6mm": 6.0, "8mm": 8.0}  # M12 focal lengths, mm
MODES = {"1280x960@120": (1280, 960, 120.0, 1.0), "640x480@240": (640, 480, 240.0, 1.4),
         "320x240@480": (320, 240, 480.0, 1.8)}  # (w, h, fps, angular-noise factor): first LISTED, rest ASSUMED
DIAG_MM = math.hypot(*SENSOR_MM)


def fov_diag(f_mm: float) -> float:
    """deg: the diagonal field of view of lens f_mm on the 1/3″ sensor (any binned mode)."""
    return math.degrees(2 * math.atan(DIAG_MM / 2 / f_mm))


@dataclass(frozen=True)
class ExtSpec:
    fps: float = 120.0
    latency: float = 0.015  # s, exposure -> host (ASSUMED, as balance/sensor.py's)
    noise_px: float = 0.4  # ball-center noise, px rms per axis
    w: int = 1280
    h: int = 960
    fov_diag: float = 102.0  # deg
    skew_ppm: float = 50.0  # σ of each camera's clock-rate error, ppm
    min_px: float = 4.0  # the smallest apparent diameter a detector finds
    assume_px: float | None = None  # the noise the host's filter assumes (None: max(1.5 · noise_px, 0.25))

    @property
    def f(self) -> float:
        """px: focal length."""
        return 0.5 * math.hypot(self.w, self.h) / math.tan(math.radians(self.fov_diag) / 2)

    @property
    def sigma(self) -> float:
        """rad: the host's angular noise per axis."""
        return (max(1.5 * self.noise_px, 0.25) if self.assume_px is None else self.assume_px) / self.f

    def mode(self, name: str) -> "ExtSpec":
        w, h, fps, k = MODES[name]
        return replace(self, w=w, h=h, fps=fps, noise_px=self.noise_px * k * w / 1280)

    def lens(self, name: str) -> "ExtSpec":
        return replace(self, fov_diag=fov_diag(LENSES[name]))


EXT3 = ExtSpec()
EXT3_FAST = ExtSpec(fps=240.0, latency=0.005, noise_px=0.3)
EXT3_IDEAL = ExtSpec(fps=240.0, latency=0.001, noise_px=0.05)


@dataclass(frozen=True)
class ExtCam:
    pos: np.ndarray  # mm, world
    rot: np.ndarray  # world -> camera rows (right, down, forward)
    spec: ExtSpec

    @staticmethod
    def look(pos, aim, roll_deg: float = 0.0, spec: ExtSpec = EXT3) -> "ExtCam":
        """A camera at pos aimed at `aim`; roll_deg about the axis (0: sensor's long side horizontal; 90: portrait)."""
        pos, aim = np.asarray(pos, float), np.asarray(aim, float)
        fwd = (aim - pos) / np.linalg.norm(aim - pos)
        right = np.cross(fwd, [0.0, 0, 1])
        right = np.array([1.0, 0, 0]) if np.linalg.norm(right) < 1e-9 else right / np.linalg.norm(right)
        down = np.cross(fwd, right)
        a = math.radians(roll_deg)
        right, down = math.cos(a) * right + math.sin(a) * down, math.cos(a) * down - math.sin(a) * right
        return ExtCam(pos, np.array([right, down, fwd]), spec)

    def project(self, P) -> tuple[np.ndarray, np.ndarray]:
        """((..., 2) pixels, (...,) depth mm) of world points P (..., 3)."""
        c = (np.asarray(P, float) - self.pos) @ self.rot.T
        s = self.spec
        with np.errstate(divide="ignore", invalid="ignore"):
            uv = np.stack([s.w / 2 + s.f * c[..., 0] / c[..., 2], s.h / 2 + s.f * c[..., 1] / c[..., 2]], -1)
        return uv, c[..., 2]

    def diameter(self, P, radius: float) -> np.ndarray:
        """px: the apparent diameter of a ball of `radius` mm at P (2f sin α / √(cos²θ − sin²α), the minor axis)."""
        c = (np.asarray(P, float) - self.pos) @ self.rot.T
        dist = np.linalg.norm(c, axis=-1)
        sa, ct = np.minimum(radius / dist, 1.0), c[..., 2] / dist
        with np.errstate(invalid="ignore", divide="ignore"):
            return 2 * self.spec.f * sa / np.sqrt(ct * ct - sa * sa)

    def in_view(self, P, radius: float) -> np.ndarray:
        """The ball's center projects into the image and is ≥ min_px across (no occluders)."""
        uv, z = self.project(P)
        s = self.spec
        with np.errstate(invalid="ignore"):
            ok = (z > 1.0) & (uv[..., 0] >= 0) & (uv[..., 0] <= s.w) & (uv[..., 1] >= 0) & (uv[..., 1] <= s.h)
            return ok & (self.diameter(P, radius) >= s.min_px)

    def ray(self, uv) -> np.ndarray:
        """The unit world direction of pixel(s) uv (..., 2)."""
        uv, s = np.asarray(uv, float), self.spec
        d = np.stack([(uv[..., 0] - s.w / 2) / s.f, (uv[..., 1] - s.h / 2) / s.f, np.ones(uv.shape[:-1])], -1)
        d = d @ self.rot
        return d / np.linalg.norm(d, axis=-1, keepdims=True)

    def matrix(self) -> np.ndarray:
        """3×4 [R | −R·pos] (normalized image coordinates)."""
        return np.hstack([self.rot, -(self.rot @ self.pos)[:, None]])


@dataclass(frozen=True)
class ExtRig:
    cams: tuple
    machine: Machine = Machine()

    @property
    def n(self) -> int:
        return len(self.cams)

    def seen(self, P, radius: float, R=None, x=None) -> np.ndarray:
        """(n, ...) which cameras see the ball at P (..., 3): in view and not occluded. Plate pose R, x (mm):
        default level at the machine's home (x = its center, at z = 0 of the rig: use the plate when it matters)."""
        P = np.asarray(P, float)
        R = np.eye(3) if R is None else R
        x = np.zeros(3) if x is None else x
        out = []
        for i, cam in enumerate(self.cams):
            ok = cam.in_view(P, radius) & ~blocked_by_machine(cam.pos, P, R, x, self.machine)
            for j, o in enumerate(self.cams):
                if j != i:
                    ok &= ~blocked_by_sphere(cam.pos, P, o.pos, CAM_R)
            out.append(ok)
        return np.array(out)

    def perturbed(self, rng, pos_mm: float, ang_deg: float) -> "ExtRig":
        """The same rig with each camera's position off by N(0, pos_mm) per axis and its aim by N(0, ang_deg):
        a truth the host's calibration does not know."""
        cams = []
        for c in self.cams:
            fwd = c.rot[2] + rng.normal(0, math.radians(ang_deg), 3)
            aim = c.pos + 1000 * fwd / np.linalg.norm(fwd)
            cams.append(ExtCam.look(c.pos + rng.normal(0, pos_mm, 3), aim, 0.0, c.spec))
        return ExtRig(tuple(cams), self.machine)


def ring(anchor, spec: ExtSpec = EXT3, n: int = 3, radius: float = 700.0, height: float = 500.0,
         aim_height: float = 500.0, az0: float = 90.0, roll: float = 0.0, aim_radius: float = 0.0) -> ExtRig:
    """n cameras at equal azimuth spacing from az0 (deg, from +x), `radius` mm from the axis through `anchor` (the
    plate top's center at home), `height` mm above it, aimed at the point `aim_height` above the center (shifted
    `aim_radius` toward the camera: it tilts the view down to the throw's start or up from it)."""
    anchor = np.asarray(anchor, float)
    cams = []
    for k in range(n):
        a = math.radians(az0 + 360.0 * k / n)
        u = np.array([math.cos(a), math.sin(a), 0.0])
        cams.append(ExtCam.look(anchor + radius * u + [0, 0, height], anchor + aim_radius * u + [0, 0, aim_height],
                                roll, spec))
    return ExtRig(tuple(cams))


PRESETS = {"ext3": EXT3, "ext3_fast": EXT3_FAST, "ext3_ideal": EXT3_IDEAL}


def preset(name: str, anchor) -> ExtRig:
    """The default layout (3 cameras, 120° apart, 700 mm out, 500 mm up, aimed 500 mm above the center) with a
    preset's camera spec."""
    return ring(anchor, PRESETS[name])


def triangulate(cams, uv, sigma_px) -> tuple[np.ndarray, np.ndarray]:
    """The ball's center (mm) and its 3×3 covariance from ≥ 2 simultaneous pixels uv (m, 2) in cameras `cams`
    (m ExtCam): DLT, one Gauss–Newton step on the pixels; sigma_px: scalar or (m,)."""
    uv = np.asarray(uv, float)
    sig = np.broadcast_to(np.asarray(sigma_px, float), (len(cams),))
    rows = []
    for cam, p in zip(cams, uv):
        s, M = cam.spec, cam.matrix()
        xn, yn = (p[0] - s.w / 2) / s.f, (p[1] - s.h / 2) / s.f
        rows += [xn * M[2] - M[0], yn * M[2] - M[1]]
    X = np.linalg.svd(np.array(rows))[2][-1]
    X = X[:3] / X[3]
    W = np.repeat(1 / sig ** 2, 2)

    def lin(X):
        J, r = [], []
        for cam, p in zip(cams, uv):
            c = cam.rot @ (X - cam.pos)
            Jp = cam.spec.f * np.array([[1 / c[2], 0, -c[0] / c[2] ** 2], [0, 1 / c[2], -c[1] / c[2] ** 2]]) @ cam.rot
            J.append(Jp)
            r.append(p - cam.project(X)[0])
        return np.vstack(J), np.concatenate(r)

    J, r = lin(X)
    X = X + np.linalg.solve(J.T @ (W[:, None] * J), J.T @ (W * r))  # one step: the DLT is within a pixel or two
    J, _ = lin(X)
    return X, np.linalg.inv(J.T @ (W[:, None] * J))
