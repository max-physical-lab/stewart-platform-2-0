"""The identified machine in the plant: CAD's MJCF with every leg's bodies, joints and bolt sites laid out from the identified rig
(kin/mech.py `identified_rig`), so the plant's FK is the identified mechanism's (docs/bringup.md §4.2).

twin/mjcf.py `to_xml` lays a leg out as: body k at its home frame x[k] (twin/home.py `forward`) relative to body k-1, joint k at the
leg's joint point and axis with the home angle as its ref, the mount's bolt site at the rig's `upper`, the plate's site at R·upper + t
minus the platform centre. `overlay` writes the same numbers for the identified rig into a spec before it is compiled. The meshes and
the contact proxies are fixed in their bodies' frames, so they follow the links. The joint limits are CAD's (space/constrain.py), so
the overlay refuses a home that falls outside them: the certified range is not stretched to fit a machine it was not made for.
"""

from __future__ import annotations

import mujoco
import numpy as np

from twin.home import compose, forward, home_q, inverse
from core.units import MM  # the MJCF is in metres; the rig in mm (twin/mjcf.py)

I3 = (np.eye(3), np.zeros(3))


def _quat(r) -> np.ndarray:
    q = np.zeros(4)
    mujoco.mju_mat2Quat(q, np.asarray(r, float).ravel())
    return q


def overlay(spec, rig: dict) -> np.ndarray:
    """Lay every leg of `rig` (the identified rig) into the MjSpec `spec` (the CAD model, not yet compiled). Returns the home q per leg
    (6 x 6: the joint refs written). Raises ValueError if a home angle falls outside its joint's limits."""
    center = np.asarray(rig["platform"]["center"], float)
    homes = []
    for g in rig["legs"]:
        i, q = g["index"], home_q(g)
        x = forward(g, q)
        mount = g["mount"]
        R, t = np.asarray(mount["R"], float), np.asarray(mount["t"], float)
        x[5] = (R, t)  # exact, as the writer
        prev = I3
        for k, b in enumerate(rig["bodies"]):
            rel = compose(inverse(prev), x[k])
            body = spec.body(f"{b}{i}")
            body.pos, body.quat = rel[1] * MM, _quat(rel[0])
            j = g["joints"][k]
            jt = spec.joint(f"{j['name']}{i}")
            jt.pos, jt.axis, jt.ref = np.asarray(j["point"], float) * MM, np.asarray(j["dir"], float), float(q[k])
            lo, hi = jt.range  # (a joint with no range, [0, 0], is unlimited)
            if hi > lo and not lo <= q[k] <= hi:
                raise ValueError(
                    f"identified home: leg {i} joint {j['name']} at {np.degrees(q[k]):.2f} deg is outside its "
                    f"certified range {np.degrees(lo):.2f}..{np.degrees(hi):.2f} deg"
                )
            prev = x[k]
        spec.site(f"tip{i}").pos = np.asarray(g["upper"], float) * MM
        site = spec.site(f"up{i}")
        site.pos, site.quat = (R @ np.asarray(g["upper"], float) + t - center) * MM, _quat(R)
        homes.append(q)
    return np.array(homes)
