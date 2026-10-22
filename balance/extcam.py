"""External cameras around the plate: pinhole models, layouts, presets, visibility, triangulation.

N global-shutter cameras (the DECXIN-2633V2 module: 1280×960, the rig's 102° diagonal lens = 89.3° × 73.1°,
f = 648 px; balance/sensor.py CameraSpec is the same module under the plate) watch the ball above the plate.
They are MOUNTED ON THE PLATE'S RIM (`ExtRig.mounted`, the default: a mount is a pose in the plate frame: origin at
the platform center, z along the normal, the top face 43 mm up) and move with it; the world pose of a camera is the
plate's pose at the exposure × its mount. (`mounted=False`: fixed in the world, a ring around the machine, the
comparison.) Each camera is free-running: its own exposure phase and clock rate, a latency from exposure to the host, a
centroid noise in px, an exposure time (motion blur: balance/exttrack.py). No lens distortion (ASSUMED: the listing
does not say; fisheyes: balance/extfish.py), no motion blur in the optics beyond that, calibration of the mount perfect unless the tracker is given a
perturbed truth. Mounts that are not on the plate would need no plate pose; these do: the host knows the plate only as
well as it knows its pose (FK or command, plus the hidden level error), the cameras see it as it is.

Sensor and lenses (ASSUMED: the listing gives only 1280×960, 120 fps, 102° / 77° lenses): 1/3″, 4.8 × 3.6 mm at
3.75 µm: f = 2.43 mm gives exactly the rig's 89.3° × 73.1° and f_px = 648. `LENSES` are the M12 focal lengths
that can be bought (2.8 / 3.6 / 6 / 8 mm; 3.6 mm is 79.6° diagonal, near the listing's 77° variant). `MODES` (resolution, fps) beyond
1280×960@120 are ASSUMED (a UVC module bins to them); angular noise is taken 1.4× at 640×480 (binning).

A ball is seen by a camera when its center projects into the image, it is ≥ `min_px` across, and no
occluder is in the way (balance/extvis.py).

`triangulate` (balance/exttri.py): ≥ 2 simultaneous pixels -> the ball's center, linear DLT then one Gauss–Newton step on the
reprojection error, with the 3×3 covariance σ²(JᵀJ)⁻¹ from the pixel noise. A free-running rig is not
simultaneous: the host filter takes each view as a ray (host/flight.py `ray`; its first fix is host/flightobs.py
`fix`, a least-squares point of two rays); this is the ≤ 1 ms, simultaneous case (tests, validation).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

import numpy as np

from . import extfish
from .extfish import FISHEYES
from .extvis import CAM_R, MACHINE, PLATE_TOP, Machine, blocked_by_machine, blocked_by_sphere, blocked_on_plate

SENSOR_MM = (4.8, 3.6)  # ASSUMED 1/3″ (3.75 µm × 1280 × 960); diagonal 6.0 mm
LENSES = {"2.4mm/102°": 2.43, "2.8mm": 2.8, "3.6mm": 3.6, "6mm": 6.0, "8mm": 8.0}  # M12 focal lengths, mm
MODES = {"1280x960@120": (1280, 960, 120.0, 1.0, 0.015), "640x480@240": (640, 480, 240.0, 1.4, 0.008),
         "320x240@480": (320, 240, 480.0, 1.8, 0.005)}  # (w, h, fps, angular-noise factor, latency s): first LISTED, rest ASSUMED
MJPEG_BPP = 0.15  # bytes/px of a UVC MJPEG frame (0.1-0.25 over scenes and qualities: ASSUMED)
USB2_ISO = 24.576e6  # bytes/s: the most isochronous traffic a USB 2.0 high-speed bus carries (3 x 1024 B per 125 us microframe)
DIAG_MM = math.hypot(*SENSOR_MM)
RIM = 150.0  # mm: the cameras' distance from the axis on the rim (the disc is 140; the mounts clamp it at 163)


def fov_diag(f_mm: float) -> float:
    """deg: the diagonal field of view of lens f_mm on the 1/3″ sensor (any binned mode)."""
    return math.degrees(2 * math.atan(DIAG_MM / 2 / f_mm))


def rodrigues(k: np.ndarray, a: float) -> np.ndarray:
    """The rotation by a rad about the unit axis k."""
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + math.sin(a) * K + (1 - math.cos(a)) * K @ K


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
    exposure: float = 0.002  # s the shutter is open (ASSUMED: the module's limit is not in the listing; auto-exposure of
    # a 120 fps UVC module is ≤ 1/120 s; 2 ms with the room lit)
    sync: float = 0.0005  # s, σ of the plate-pose timestamp's error against the exposure (host clock vs the camera's)
    blur_k: float = 0.1  # centroid σ added per px of blur, px/px (ASSUMED); blur > 2 ball diameters: not detected
    fisheye: float | None = None  # full field of view (deg) along the long side of an equidistant lens (balance/extfish.py); None: pinhole

    @property
    def f(self) -> float:
        """px: focal length (a fisheye: px/rad)."""
        if self.fisheye is not None:
            return extfish.focal(self.w, self.fisheye)
        return 0.5 * math.hypot(self.w, self.h) / math.tan(math.radians(self.fov_diag) / 2)

    @property
    def sigma(self) -> float:
        """rad: the host's angular noise per axis."""
        return (max(1.5 * self.noise_px, 0.25) if self.assume_px is None else self.assume_px) / self.f

    def mode(self, name: str) -> "ExtSpec":
        w, h, fps, k, lat = MODES[name]
        return replace(self, w=w, h=h, fps=fps, latency=lat, noise_px=self.noise_px * k * w / 1280)

    @property
    def usb_bytes(self) -> float:
        """bytes/s one camera in this mode puts on its USB bus (MJPEG at MJPEG_BPP)."""
        return MJPEG_BPP * self.w * self.h * self.fps

    def lens(self, name: str) -> "ExtSpec":
        if name in FISHEYES:
            return replace(self, fisheye=FISHEYES[name])
        return replace(self, fov_diag=fov_diag(LENSES[name]))


EXT3 = ExtSpec()
EXT3_FAST = ExtSpec(fps=240.0, latency=0.005, noise_px=0.3)
EXT3_IDEAL = ExtSpec(fps=240.0, latency=0.001, noise_px=0.05, exposure=0.0005, sync=0.0001)


@dataclass(frozen=True)
class ExtCam:
    pos: np.ndarray  # mm, in the mount's frame (the plate's, or the world's)
    rot: np.ndarray  # that frame -> camera, rows (right, down, forward)
    spec: ExtSpec

    @staticmethod
    def look(pos, aim, roll_deg: float = 0.0, spec: ExtSpec = EXT3, up=(0.0, 0.0, 1.0)) -> "ExtCam":
        """A camera at pos aimed at `aim`; roll_deg about the axis (0: sensor's long side horizontal; 90: portrait)."""
        pos, aim = np.asarray(pos, float), np.asarray(aim, float)
        fwd = (aim - pos) / np.linalg.norm(aim - pos)
        right = np.cross(fwd, up)
        right = np.array([1.0, 0, 0]) if np.linalg.norm(right) < 1e-9 else right / np.linalg.norm(right)
        down = np.cross(fwd, right)
        a = math.radians(roll_deg)
        right, down = math.cos(a) * right + math.sin(a) * down, math.cos(a) * down - math.sin(a) * right
        return ExtCam(pos, np.array([right, down, fwd]), spec)

    def world(self, R, x) -> "ExtCam":
        """This mount on a plate at rotation R, origin x (mm): the camera in the world."""
        return ExtCam(np.asarray(x, float) + np.asarray(R, float) @ self.pos, self.rot @ np.asarray(R, float).T, self.spec)

    def project(self, P) -> tuple[np.ndarray, np.ndarray]:
        """((..., 2) pixels, (...,) depth mm) of points P (..., 3) in the camera's frame."""
        c = (np.asarray(P, float) - self.pos) @ self.rot.T
        s = self.spec
        if s.fisheye is not None:
            return extfish.project(c, s.f, s.w, s.h), np.linalg.norm(c, axis=-1)
        with np.errstate(divide="ignore", invalid="ignore"):
            uv = np.stack([s.w / 2 + s.f * c[..., 0] / c[..., 2], s.h / 2 + s.f * c[..., 1] / c[..., 2]], -1)
        return uv, c[..., 2]

    def diameter(self, P, radius: float) -> np.ndarray:
        """px: the apparent diameter of a ball of `radius` mm at P (2f sin α / √(cos²θ − sin²α), the minor axis)."""
        c = (np.asarray(P, float) - self.pos) @ self.rot.T
        dist = np.linalg.norm(c, axis=-1)
        if self.spec.fisheye is not None:
            return extfish.diameter(dist, radius, self.spec.f)
        sa, ct = np.minimum(radius / dist, 1.0), c[..., 2] / dist
        with np.errstate(invalid="ignore", divide="ignore"):
            return 2 * self.spec.f * sa / np.sqrt(ct * ct - sa * sa)

    def in_view(self, P, radius: float) -> np.ndarray:
        """The ball's center projects into the image and is ≥ min_px across (no occluders)."""
        uv, z = self.project(P)
        s = self.spec
        if s.fisheye is not None:
            c = (np.asarray(P, float) - self.pos) @ self.rot.T
            return extfish.in_image(c, s.f, s.w, s.h, s.fisheye) & (self.diameter(P, radius) >= s.min_px)
        with np.errstate(invalid="ignore"):
            ok = (z > 1.0) & (uv[..., 0] >= 0) & (uv[..., 0] <= s.w) & (uv[..., 1] >= 0) & (uv[..., 1] <= s.h)
            return ok & (self.diameter(P, radius) >= s.min_px)

    def ray(self, uv) -> np.ndarray:
        """The unit direction (in the mount's frame) of pixel(s) uv (..., 2)."""
        uv, s = np.asarray(uv, float), self.spec
        if s.fisheye is not None:
            return extfish.ray(uv, s.f, s.w, s.h) @ self.rot
        d = np.stack([(uv[..., 0] - s.w / 2) / s.f, (uv[..., 1] - s.h / 2) / s.f, np.ones(uv.shape[:-1])], -1)
        d = d @ self.rot
        return d / np.linalg.norm(d, axis=-1, keepdims=True)

    def matrix(self) -> np.ndarray:
        """3×4 [R | −R·pos] (normalized image coordinates; a pinhole's)."""
        assert self.spec.fisheye is None, "triangulate: pinhole cameras only"
        return np.hstack([self.rot, -(self.rot @ self.pos)[:, None]])


@dataclass(frozen=True)
class ExtRig:
    cams: tuple  # ExtCam in the mount's frame
    mounted: bool = True  # on the plate (frame: the plate's) or fixed in the world
    machine: Machine = MACHINE

    @property
    def n(self) -> int:
        return len(self.cams)

    def at(self, R=None, x=None) -> tuple:
        """The cameras in the world with the plate at rotation R, origin x (mm)."""
        if not self.mounted:
            return self.cams
        return tuple(c.world(np.eye(3) if R is None else R, np.zeros(3) if x is None else x) for c in self.cams)

    def seen(self, P, radius: float, R=None, x=None) -> np.ndarray:
        """(n, ...) which cameras see the ball at world points P (..., 3): in view and not occluded, the plate at
        rotation R, origin x (mm; default level at the origin). On the plate everything is in the plate's frame."""
        P = np.asarray(P, float)
        R = np.eye(3) if R is None else np.asarray(R, float)
        x = np.zeros(3) if x is None else np.asarray(x, float)
        if self.mounted:
            P = (P - x) @ R  # R^T (P − x)
        out = []
        for i, cam in enumerate(self.cams):
            ok = cam.in_view(P, radius)
            ok &= ~(blocked_on_plate(cam.pos, P) if self.mounted else blocked_by_machine(cam.pos, P, R, x, self.machine))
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
            w = rng.normal(0, math.radians(ang_deg), 3)  # a small rotation vector
            th = float(np.linalg.norm(w))
            Q = rodrigues(w / th, th) if th > 0 else np.eye(3)
            cams.append(ExtCam(c.pos + rng.normal(0, pos_mm, 3), c.rot @ Q, c.spec))
        return replace(self, cams=tuple(cams))


def rim(spec: ExtSpec = EXT3, n: int = 3, az0: float = 30.0, radius: float = RIM, height: float = 10.0,
        aim_height: float = 300.0, aim_radius: float = 0.0, roll: float = 0.0, elev=None, az=None) -> ExtRig:
    """n cameras on the plate's rim at equal azimuth spacing from az0 (deg from the plate's +x; 30° is the middle of the
    sector between the leg-mount pairs, 150° and 270° the others), `radius` mm from the axis, `height` mm above the top
    face, aimed at the point `aim_height` mm above the top face, `aim_radius` mm from the axis toward them (0: the
    area above the plate center; = radius: straight up; beyond: leaning outward). `elev` (deg, a number or one per camera)
    instead of the aim point: the optical axis rises that far above the horizon toward the center (90: straight up;
    beyond 90: leaning outward). `az` (deg per camera) instead of the equal spacing: n = len(az). Plate frame."""
    cams = []
    n = n if az is None else len(az)
    for k in range(n):
        a = math.radians(az0 + 360.0 * k / n if az is None else az[k])
        u = np.array([math.cos(a), math.sin(a), 0.0])
        pos = radius * u + [0, 0, PLATE_TOP + height]
        if elev is None:
            aim, up = aim_radius * u + [0, 0, PLATE_TOP + aim_height], -u if aim_radius >= radius else (0.0, 0.0, 1.0)
        else:
            e = math.radians(np.broadcast_to(np.asarray(elev, float), n)[k])
            aim, up = pos + 1000.0 * (math.cos(e) * -u + math.sin(e) * np.array([0.0, 0, 1])), (0.0, 0.0, 1.0) if e < math.radians(85) else -u
        cams.append(ExtCam.look(pos, aim, roll, spec, up=up))
    return ExtRig(tuple(cams))


def ring(anchor, spec: ExtSpec = EXT3, n: int = 3, radius: float = 700.0, height: float = 500.0,
         aim_height: float = 500.0, az0: float = 90.0, roll: float = 0.0, aim_radius: float = 0.0) -> ExtRig:
    """The comparison: n cameras FIXED in the world at equal azimuth spacing from az0 (deg from +x), `radius` mm from the
    axis through `anchor` (the plate top's center at home), `height` mm above it, aimed at the point `aim_height` above
    the center (shifted `aim_radius` toward the camera)."""
    anchor = np.asarray(anchor, float)
    cams = []
    for k in range(n):
        a = math.radians(az0 + 360.0 * k / n)
        u = np.array([math.cos(a), math.sin(a), 0.0])
        cams.append(ExtCam.look(anchor + radius * u + [0, 0, height], anchor + aim_radius * u + [0, 0, aim_height],
                                roll, spec))
    return ExtRig(tuple(cams), mounted=False)


PRESETS = {"ext3": EXT3, "ext3_fast": EXT3_FAST, "ext3_ideal": EXT3_IDEAL}
# The layouts the study chose (design/extcam_layout.py, docs/hardware/extcam.md): mode, az0 (deg, camera 0 from the plate's +x), elev (deg
# above the horizon toward the center), roll (90: portrait), the 2.4 mm/102 deg lens, 150 mm out, 10 mm above the top face.
RIM_PRESETS = {
    # best score: 320x240@480 (ASSUMED mode: binned), 1 USB bus; 22.5 deg from each leg mount
    "ext3_best": {"mode": "320x240@480", "az0": 7.5, "elev": 45.0, "roll": 90.0},
    # cheap/robust: only the module's LISTED mode (1280x960@120, 3 USB buses), 30 deg from each leg mount
    "ext3_listed": {"mode": "1280x960@120", "az0": 15.0, "elev": 45.0, "roll": 90.0},
    # equidistant fisheyes (balance/extfish.py; design/extcam_fish.py, docs/hardware/extcam.md): the rim cameras look up, tilted
    # 30° in from the zenith; 1280x960@120 (the ball is too small at 320x240 beyond ~1.2 m), 3 USB buses
    "ext3_fish160": {"mode": "1280x960@120", "lens": "fish160", "az0": 30.0, "elev": 60.0, "roll": 0.0},
    "ext3_fish180": {"mode": "1280x960@120", "lens": "fish180", "az0": 30.0, "elev": 60.0, "roll": 0.0},
    "ext3_fish160_up": {"mode": "1280x960@120", "lens": "fish160", "az0": 0.0, "elev": 90.0, "roll": 90.0},  # straight up
}


def spec_of(name: str) -> ExtSpec:
    return EXT3.mode(RIM_PRESETS[name]["mode"]).lens(RIM_PRESETS[name].get("lens", "2.4mm/102°")) if name in RIM_PRESETS else PRESETS[name]


def preset(name: str, anchor=None) -> ExtRig:
    """A preset's camera spec on its layout: the default is three cameras on the plate's rim 120 deg apart at 30, 150, 270 deg
    (the sectors between the leg mounts), 150 mm out, 10 mm above the top face, aimed 300 mm above the center; `RIM_PRESETS`
    name their own layouts (mode, azimuth, elevation, roll). `anchor` given: the fixed ring instead, 3 cameras 700 mm out and
    500 mm up, 120 deg apart, aimed 500 mm above the plate top's center."""
    if anchor is not None:
        return ring(anchor, spec_of(name))
    kw = {k: v for k, v in RIM_PRESETS.get(name, {}).items() if k not in ("mode", "lens")}
    return rim(spec_of(name), **kw)
