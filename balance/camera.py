"""The camera under the cover: world point <-> pixel, through the acrylic.

rig.json `camera` (twin/camera.py): a pinhole (rectilinear lens) at
`position` looking along `dir`; image u along `right`, v along −`up`
(rows go down), focal length from the vertical FOV. Between the lens and
the ball are two flat acrylic slabs: frame/cover (fixed, horizontal) and the
moving plate (tilts with the pose). A flat slab keeps a ray's direction and
only shifts it sideways, by t·(d_in/cos θ_in − d/cos θ) for a ray d meeting
the slab of thickness t at incidence θ (d_in: the refracted direction). So
a ray leaving the lens along d continues, past both slabs, as
eye + Δ(d) + λ·d, Δ = the sum of the two shifts:
- project (point -> pixel): d = unit(P − eye − Δ(d)), a fixed point (Δ is
  ~1 mm against ~150 mm: a few iterations);
- backproject (pixel -> point on a plane): closed form.
Both take the plate pose explicitly: the truth when the plant renders a
frame, the host's belief (e.g. its command) when it interprets one.

The ball's image is taken at its center's projection: a vision pipeline that
fits the ball's outline recovers it (the outline's own center is off by up
to ~1 mm at the field edge; not modeled). The outline's minor axis gives the
ball's distance (`diameter`, `distance`): a sphere of angular radius α seen
θ off the axis images to an ellipse whose minor axis is
2f·sin α / √(cos²θ − sin²α) (across the radial direction; on the axis
2f·tan α); the slabs shift the ray, not its direction, so α is taken from the
shifted eye.
"""

from __future__ import annotations

import copy

import mujoco
import numpy as np

from . import camkernel
from .visual import Visual

MM = 1e-3


def _unit(v: np.ndarray) -> np.ndarray:
    return v / np.linalg.norm(v)


def slab_shift(d: np.ndarray, normal: np.ndarray, t: float, n: float) -> np.ndarray:
    """Sideways offset (mm) of unit ray d crossing a flat slab (unit normal, thickness t, index n)."""
    c = abs(d @ normal)
    nn = normal if d @ normal > 0 else -normal  # along the ray
    tang = d - c * nn
    d_in = tang / n + np.sqrt(1 - (tang @ tang) / n ** 2) * nn  # Snell, air -> acrylic
    return t * (d_in / (d_in @ nn) - d / c)


class Camera:
    def __init__(self, rig: dict):
        cam = rig["camera"]
        self.eye = np.asarray(cam["position"], float)
        self.dir, self.up, self.right = (np.asarray(cam[k], float) for k in ("dir", "up", "right"))
        self.w, self.h = cam["resolution"]
        self.f = self.h / 2 / np.tan(np.radians(cam["fov_v_deg"]) / 2)  # px
        self.cx, self.cy = self.w / 2, self.h / 2  # px: the principal point (the sensor's centre until a fit moves it: `shifted`)
        self.n = cam["acrylic"]["n"]
        (c0, c1), (p0, p1) = cam["acrylic"]["slabs_home_z"]
        self.cover_t, self.plate_t = c1 - c0, p1 - p0
        self.cover_n = np.array([0.0, 0, 1])  # frame/cover is fixed and level
        self.center = np.asarray(rig["platform"]["center"], float)
        self.plate_top = p1 - self.center[2]  # mm above the plate frame origin (level at home)
        self.fov = cam["home_plate_top"]

    def _shift(self, d: np.ndarray, R: np.ndarray) -> np.ndarray:
        return (slab_shift(d, self.cover_n, self.cover_t, self.n)
                + slab_shift(d, R[:, 2], self.plate_t, self.n))

    def pixel_of(self, d: np.ndarray) -> np.ndarray:
        z = d @ self.dir
        return np.array([self.cx + self.f * (d @ self.right) / z, self.cy - self.f * (d @ self.up) / z])

    def ray_of(self, px: np.ndarray) -> np.ndarray:
        return _unit(self.dir + ((px[0] - self.cx) * self.right - (px[1] - self.cy) * self.up) / self.f)

    def project(self, p: np.ndarray, R: np.ndarray, iters: int = 20) -> np.ndarray:
        """Pixel (u, v) of world point p (mm, above the plate), plate rotation R (balance/camkernel.py: the numpy of tests/test_camkernel.py, in numba)."""
        nz = R[:, 2]
        return camkernel.project(np.asarray(p, float), self.eye, self.cover_n, self.cover_t, nz, self.plate_t, self.n,
                                 self.n ** 2, iters, self.dir, self.right, self.up, self.cx, self.cy, self.f,
                                 np.empty(2), not nz.flags.c_contiguous)

    def backproject(self, px: np.ndarray, R: np.ndarray, x: np.ndarray, height: float) -> np.ndarray:
        """Where the ray of pixel px meets the plane `height` mm above the plate
        top, in the plate frame (mm; z = plate_top + height). Plate pose R, x (origin, mm). In numba
        (balance/camkernel.py backproject: the numpy of tests/test_camkernel.py) for a C- or F-ordered R."""
        if not (c := R.flags.c_contiguous) and not R.flags.f_contiguous:
            R, c = np.ascontiguousarray(R), True  # (a view strided both ways: copied once)
        return camkernel.backproject(R, np.asarray(x, float), float(height), self.eye, self.cover_n, self.cover_t,
                                     self.plate_t, self.n, self.n ** 2, self.dir, self.right, self.up, self.cx,
                                     self.cy, self.f, float(px[0]), float(px[1]), self.plate_top, c, np.empty(3))

    def diameter(self, p: np.ndarray, R: np.ndarray, radius: float, px: np.ndarray | None = None) -> float:
        """Apparent diameter (px, the outline's minor axis) of a ball of `radius` mm centered at p.
        `px`: the pixel `project(p, R)` already gave, if the caller has it (else projected here). In numba
        (balance/camkernel.py diameter: the numpy of tests/test_camkernel.py)."""
        px = self.project(p, R) if px is None else px
        nz = R[:, 2]
        return camkernel.diameter(np.asarray(p, float), self.eye, self.cover_n, self.cover_t, nz, self.plate_t, self.n,
                                  self.n ** 2, self.dir, self.right, self.up, self.cx, self.cy, self.f,
                                  float(px[0]), float(px[1]), float(radius), not nz.flags.c_contiguous)

    def distance(self, px: np.ndarray, diam: float, radius: float) -> float:
        """The ball's distance (mm) past the shifted eye from its pixel and apparent diameter (inverse of `diameter`)."""
        k, c = diam / (2 * self.f), self.ray_of(px) @ self.dir
        return float(radius * np.sqrt(1 + k * k) / (k * c))  # sin α = k·cos θ / √(1 + k²)

    def point(self, px: np.ndarray, diam: float, radius: float, R: np.ndarray) -> np.ndarray:
        """The ball's center (world mm) from its pixel and apparent diameter, plate rotation R (balance/camkernel.py
        point: the numpy of tests/test_camkernel.py)."""
        nz = R[:, 2]
        return camkernel.point(self.eye, self.cover_n, self.cover_t, nz, self.plate_t, self.n, self.n ** 2, self.dir,
                               self.right, self.up, self.cx, self.cy, self.f, float(px[0]), float(px[1]),
                               float(diam), float(radius), not nz.flags.c_contiguous, np.empty(3))

    @property
    def K(self) -> np.ndarray:
        """The pinhole's intrinsic matrix (OpenCV's convention): f on the diagonal, the principal point in the last column."""
        return np.array([[self.f, 0, self.cx], [0, self.f, self.cy], [0, 0, 1.0]])

    def shifted(self, pp) -> Camera:
        """A copy whose principal point is `pp` px further (a fit's offset: every pixel it reads or gives moves with it)."""
        c = copy.copy(self)
        c.cx, c.cy = self.cx + float(pp[0]), self.cy + float(pp[1])
        return c

    def in_image(self, px: np.ndarray) -> bool:
        return 0 <= px[0] <= self.w and 0 <= px[1] <= self.h


class Sightline:
    """Is the ball's center seen, or hidden by the machine (mounts, legs)?

    A ray from just past the lens to the ball's center, against every
    geom of the MuJoCo model; see-through geoms (alpha < 1: the cover, the
    plate) are passed through. Refraction moves the ray < 1 mm: ignored.
    """

    START_MM = 2.0  # past the stand-in's lens barrel rim

    def __init__(self, m: mujoco.MjModel, cam: Camera, visual: Visual | None = None):
        """visual: the visual meshes' own model (balance/visual.py Visual), when m was built without them."""
        self.m, self.cam, self.visual = m, cam, visual
        self.ball = m.geom("ball").id
        self.clear = m.geom_rgba[:, 3] < 1
        self.gid, self.vgid = np.zeros(1, np.int32), np.zeros(1, np.int32)
        self.groups = np.array([1, 1, 1, 0, 1, 1], np.uint8)  # not group 3: contact geoms (the plate's
        # collider, twin/proxies.py's proxies) stand in for parts the visual meshes already are

    def visible(self, d: mujoco.MjData, center_mm: np.ndarray) -> bool:
        """d's kinematics current (balance/plant.py `view`). The nearest geom of both models, as one."""
        u = _unit(center_mm - self.cam.eye)
        p = (self.cam.eye + self.START_MM * u) * MM
        vis = self.visual
        vv = (vis.at(d), vis.clear) if vis is not None else None  # (model, data), see-through
        while True:
            dist = mujoco.mj_ray(self.m, d, p, u, self.groups, True, -1, self.gid)
            g = int(self.gid[0])
            if vv is not None:
                (vm, vd), vclear = vv
                vdist = mujoco.mj_ray(vm, vd, p, u, self.groups, True, -1, self.vgid)
                if (v := int(self.vgid[0])) >= 0 and (g < 0 or vdist < dist):
                    if not vclear[v]:
                        return False
                    p = p + (vdist + 1e-6) * u
                    continue
            if g < 0 or g == self.ball:
                return True  # nothing in the way (or the ball itself)
            if not self.clear[g]:
                return False
            p = p + (dist + 1e-6) * u  # through the see-through slab face
