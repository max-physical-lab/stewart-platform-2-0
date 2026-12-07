"""Camera optics: where the real camera looks from, and how wide.

The CAD body is a stand-in (ELP-USBFHD01M-L21 vendor model, 38x38 board);
the camera bought is a DECXIN-2633V2 (same board size) with the 102 deg
distortion-free lens. The stand-in fixes the placement, SPEC the optics.
Distortion-free = rectilinear, so a pinhole is the camera model; its center
is put at the front of the stand-in lens (the real entrance pupil is not
known, a few mm at most).

The camera looks through two acrylic slabs (frame/cover, then the moving
plate). Flat slabs keep a ray's angle in air but shift it sideways, more the
more oblique: the field reached on the plate's top surface is smaller than
the straight pinhole projection (what the viewer renders; WebGL does not
refract), and a tilted plate shifts the image with the pose.
"""

from __future__ import annotations

import numpy as np

from .features import cylinder_axes
from .step_parts import Part

SPEC = {  # purchase listing (Taobao, DECXIN)
    "model": "DECXIN-2633V2",
    "shutter": "global",
    "resolution": [1280, 960],
    "fps": 120,
    "lens": "102 deg distortion-free",
    "fov_deg": 102.0,
    "fov_axis": "diagonal",  # unverified: the listing says only "102度"
}
ACRYLIC_N = 1.49  # PMMA at 589 nm
IMAGE_RIGHT = np.array([1.0, 0.0, 0.0])  # sensor long side; unverified on the real board


def fov(spec: dict = SPEC) -> tuple[float, float]:
    """(horizontal, vertical) full fov in degrees from the diagonal one."""
    if spec["fov_axis"] != "diagonal":
        raise ValueError(f"unsupported fov axis {spec['fov_axis']}")
    w, h = spec["resolution"]
    t = np.tan(np.radians(spec["fov_deg"]) / 2) / np.hypot(w, h)
    return float(np.degrees(2 * np.arctan(t * w))), float(np.degrees(2 * np.arctan(t * h)))


def reach(theta: float, eye_z: float, slabs: list, z: float) -> float:
    """Horizontal distance from a vertical camera's axis at which a ray
    leaving at `theta` (rad from vertical) reaches height z, refracting
    through horizontal acrylic slabs [(z_bottom, z_top), ...]."""
    glass = sum(max(0.0, min(z1, z) - max(z0, eye_z)) for z0, z1 in slabs)
    inside = np.arcsin(np.sin(theta) / ACRYLIC_N)
    return (z - eye_z - glass) * np.tan(theta) + glass * np.tan(inside)


def slab_shift(theta: float, t: float) -> float:
    """Sideways offset (mm) of a ray crossing a flat slab of thickness t at
    incidence theta: what a plate tilted by theta does to the central ray."""
    inside = np.arcsin(np.sin(theta) / ACRYLIC_N)
    return t * np.sin(theta - inside) / np.cos(inside)


def _zspan(p: Part, dz: float = 0.0) -> tuple[float, float]:
    b = p.solid.bounding_box()
    return (b.min.Z + dz, b.max.Z + dz)


def camera_rig(board: Part, cover: Part, plate: Part, lift: float) -> dict:
    """Pinhole pose (world, home) + optics + the field it covers on the
    moving plate's top surface at home (`lift` = plate home offset)."""
    lens = cylinder_axes(board.solid)[0]  # lens barrel: largest coaxial group
    c = board.solid.center()
    d = lens["dir"] if (lens["foot"] - [c.X, c.Y, c.Z]) @ lens["dir"] < 0 else -lens["dir"]
    front = max(np.array([v.X, v.Y, v.Z]) @ d for v in board.solid.vertices())
    eye = lens["foot"] + front * d  # foot is the axis point nearest the origin
    if d[2] < 1 - 1e-9:  # reach() assumes a vertical camera under level slabs
        raise ValueError(f"camera axis {d} is not vertical")
    right = IMAGE_RIGHT - (IMAGE_RIGHT @ d) * d
    right /= np.linalg.norm(right)
    fov_h, fov_v = fov()
    slabs = [_zspan(cover), _zspan(plate, lift)]
    top = slabs[1][1]
    half = {"h": fov_h / 2, "v": fov_v / 2, "diag": SPEC["fov_deg"] / 2}
    seen = {k: reach(np.radians(a), eye[2], slabs, top) for k, a in half.items()}
    straight = {k: reach(np.radians(a), eye[2], [], top) for k, a in half.items()}
    return {
        **SPEC,
        "position": eye,
        "dir": d,
        "up": np.cross(right, d),
        "right": right,
        "fov_h_deg": fov_h,
        "fov_v_deg": fov_v,
        "acrylic": {"n": ACRYLIC_N, "slabs_home_z": slabs},
        "home_plate_top": {  # field half-extents on the plate's top surface, mm
            "z": top,
            "refracted": seen,
            "pinhole": straight,
            "shift_tilt10_mm": slab_shift(np.radians(10), slabs[1][1] - slabs[1][0]),
        },
    }
