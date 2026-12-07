"""The plate IMU's place on the plate, measured from the CAD (cad/imu.step): the one owner of that number.

The build writes it into the rig JSON as the `imu` section (twin/build.py); the emulated sensor reads it there (host/emu/espwire.py
through host/sense/imumount.py `lever`), so a runtime never loads the STEP (OCP: seconds at every start). host/sense/imumount.py
`plate_frame` wraps the same measurement for the analysis, so there is one implementation and one set of numbers.

cad/imu.step holds three solids: the plate ("主體 193", Ø280 × 6 mm, centred on the STEP's z axis), the printed support,
and the "IMU module" (a 21.2 × 16.4 × 1.6 mm board standing on edge below the plate's rim, its face normal radial). The STEP's own
frame is the plate's turned about z: the user mounted it on the side of legs 4 and 5 (CAN ids 5 and 6, 12-04), so the STEP's azimuth
of the module is taken to the azimuth of those legs' plate joints (the rig), and its height to the plate frame through the plate's top
face (the camera model's acrylic slab, the rig's camera.acrylic: the plate frame's origin is 43 mm below it). The lever arm `r` is the
module's centroid: the chip's place on the board is not in the CAD (±10 mm), which is what the dynamic fit refines
(host/cal/imudyn.py: the centripetal and tangential accelerations see the lever arm).
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

import numpy as np

STEP = Path(__file__).resolve().parents[1] / "cad" / "imu.step"
MODULE, PLATE = "IMU module", "主體"  # the STEP's body names (Shapr3D's)
LEGS = (4, 5)  # the legs the IMU sits beside (the user, 12-04)


def azimuth(rig: dict) -> float:
    """rad: the azimuth of legs LEGS's plate joints (their mean direction)."""
    u = np.array([rig["legs"][i]["upper"][:2] for i in LEGS], float)
    u /= np.linalg.norm(u, axis=1, keepdims=True)
    m = u.sum(axis=0)
    return float(np.arctan2(m[1], m[0]))


def plate_top(rig: dict) -> float:
    """mm: the plate's top face above the plate frame's origin (hw/camera.py Camera.plate_top)."""
    return float(rig["camera"]["acrylic"]["slabs_home_z"][1][1] - rig["platform"]["center"][2])


def measure(rig: dict, step: Path = STEP) -> tuple[np.ndarray, np.ndarray, str]:
    """(r, radial, note): the module's centroid r (3,) mm and its outward normal radial (3,) in the plate's frame (home: level, origin
    the rig's platform.center), and a note for the record. Loads the STEP (OCP) once per (step, rig geometry)."""
    return _measure(str(step), azimuth(rig), plate_top(rig))


def section(rig: dict, step: Path = STEP) -> dict:
    """The rig JSON's `imu` section, written by the build (twin/build.py) from the rig it has just built."""
    r, radial, note = measure(rig, step)
    return {"r_mm": r.tolist(), "radial": radial.tolist(), "note": note, "source": step.name}


@cache
def _measure(step: str, az: float, top: float) -> tuple[np.ndarray, np.ndarray, str]:
    from .step_parts import load_parts  # lazy: OCP

    parts = load_parts(Path(step))
    mod = [p for p in parts if p.body == MODULE]
    plate = [p for p in parts if p.body.startswith(PLATE)]
    if len(mod) != 1 or len(plate) != 1:
        raise ValueError(f"{step}: want one {MODULE!r} and one {PLATE!r}…, found {[p.body for p in parts]}")
    c = np.array(tuple(mod[0].solid.center()), float)
    pb = plate[0].solid.bounding_box()
    centre = np.array([(pb.min.X + pb.max.X) / 2, (pb.min.Y + pb.max.Y) / 2, pb.max.Z])
    d = c - centre  # the module from the plate's top centre, the STEP's axes
    turn = az - float(np.arctan2(d[1], d[0]))
    cz, sz = np.cos(turn), np.sin(turn)
    Rz = np.array([[cz, -sz, 0.0], [sz, cz, 0.0], [0.0, 0.0, 1.0]])
    r = Rz @ d + np.array([0.0, 0.0, top])
    radial = np.array([np.cos(az), np.sin(az), 0.0])
    note = (
        f"{Path(step).name}: module {np.hypot(d[0], d[1]):.1f} mm out, {d[2]:+.1f} mm from the plate's top, "
        f"STEP azimuth {np.degrees(np.arctan2(d[1], d[0])):.1f}° taken to legs {LEGS}' {np.degrees(az):.1f}°"
    )
    return r, radial, note
