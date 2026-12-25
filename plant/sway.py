"""The plate sways on its legs: past the encoders the machine is not rigid. Asked to move 1 mm sideways at 13.5 Hz the real plate moves 3.6 mm while
the encoders read 0.8, and it rings in tilt near 20 Hz.

The legs' upper bolts hold a foot, and the plate stands on the foot by four springs: sideways x and y, and tilt about x and y, all through one point `centre`
above the plate's origin. The plate keeps its free joint, so its pose and the ball's contact read as before; the foot is its child, the welds hold the foot.
The disk that the legs could run into (`plate.legs`) goes with the foot: what gives is between the foot and the plate, not a leg that comes nearer.
Heave and yaw stay as stiff as the legs: not measured.

The numbers (REAL, 2026-12-25): 32 small sines at once (3 to 26 Hz, sideways and tilt, 0.02 to 0.2 mm and deg each), twice 24 s. Encoders in, the plate's
accelerometer and gyro out, one set of springs for both directions, up to 22 Hz: it explains 76 % and 84 % of their power; along x alone 94 % and 96 %, where a rigid
plate explains 34 % and 32 %."""

from __future__ import annotations

from typing import NamedTuple

import mujoco
import numpy as np


class Sway(NamedTuple):
    side: float = 4.0e3  # N/m, each of x and y
    side_c: float = 8.0  # N s/m
    tilt: float = 33.6  # N m/rad, about each of x and y
    tilt_c: float = 0.029  # N m s/rad
    centre: float = 0.026  # m above the plate's origin


MEASURED = Sway()
FOOT_KG, FOOT_I = (
    0.03,
    1e-4,
)  # the foot's own mass, a fifth of the mounts it is welded to: at a gram it is too light for the welds and the machine falls apart


def add(spec: mujoco.MjSpec, s: Sway) -> None:
    """Put the springs into a spec whose bolt sites up<i> are laid out (plant/identified.py), before it is compiled."""
    plate = spec.body("plate")
    foot = plate.add_body(name="foot", pos=[0, 0, s.centre], mass=FOOT_KG, inertia=[FOOT_I] * 3, explicitinertial=True)
    for kind, k, c in (("slide", s.side, s.side_c), ("hinge", s.tilt, s.tilt_c)):
        for a, axis in enumerate(np.eye(3)[:2]):
            foot.add_joint(
                name=f"foot_{kind}_{'xy'[a]}",
                type=getattr(mujoco.mjtJoint, f"mjJNT_{kind.upper()}"),
                axis=axis,
                stiffness=k,
                damping=c,
            )
    for up in [x for x in plate.sites if x.name.startswith("up")]:
        name, pos, quat = up.name, np.array(up.pos), np.array(up.quat)
        spec.delete(up)
        foot.add_site(name=name, pos=pos - [0, 0, s.centre], quat=quat)
    disk = spec.geom("plate.legs")
    kept = {k: np.array(getattr(disk, k)) for k in ("size", "rgba", "solref", "solimp", "friction")}
    kept |= {k: getattr(disk, k) for k in ("type", "contype", "conaffinity", "group", "condim", "margin", "gap", "mass")}
    pos = np.array(disk.pos)
    spec.delete(disk)
    foot.add_geom(name="plate.legs", pos=pos - [0, 0, s.centre], **kept)
    for body in [b.name for b in spec.bodies if b.name.startswith("mount")]:
        spec.add_exclude(bodyname1=body, bodyname2="foot")  # (bolted to it, as the CAD's to the plate: twin/proxies.py)
