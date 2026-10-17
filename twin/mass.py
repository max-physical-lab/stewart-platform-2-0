"""Mass properties: OCCT volume integrals per solid × a density by material.

Materials are inferred from the catalog (finish + leaf name); nothing in the
CAD says what a body is made of. PLACEHOLDERS until parts are weighed:
- PRINT_FILL: printed parts are walls + sparse infill; their effective
  density is PLA × this factor. Weigh a printed part and set it.
- the 6 mm shafts and the rods (finish "rod", light blue in the CAD) are
  assumed steel; a carbon or aluminium rod would be 1.6 / 2.7 g/cm³.
Not in the CAD at all: 608 bearings, bolts through the mounts, wiring.

Units in: mm (CAD). Units out: kg, m, kg·m² (MJCF).
"""

from __future__ import annotations

import numpy as np
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps

PRINT_FILL = 0.6  # placeholder, see module doc
DENSITY = {  # g/cm³
    "acrylic": 1.19,  # PMMA (see-through bodies)
    "steel": 7.85,
    "printed": 1.24 * PRINT_FILL,  # PLA
}
STEEL_LEAVES = {"shaft", "rod"}  # finish "rod"; see module doc
G_CM3_TO_KG_MM3 = 1e-6
MM = 1e-3


def material(name: str, finish: str) -> str:
    if finish == "clear":
        return "acrylic"
    if finish == "metal" or name.rsplit("/", 1)[-1] in STEEL_LEAVES:
        return "steel"
    return "printed"


def solid_props(shape) -> tuple[float, np.ndarray, np.ndarray]:
    """(volume mm³, centroid mm, inertia about the centroid mm⁵ — i.e. per
    unit density) of a solid in its own (located) coordinates."""
    g = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, g)
    c, m = g.CentreOfMass(), g.MatrixOfInertia()
    inertia = np.array([[m.Value(i, j) for j in (1, 2, 3)] for i in (1, 2, 3)])
    return g.Mass(), np.array([c.X(), c.Y(), c.Z()]), inertia


def combine(items) -> dict:
    """Rigid-body inertial of [(volume, centroid, inertia, density, (R, t))]:
    each solid's props are moved into the body frame by (R, t) (mm) and
    weighted by density (g/cm³). Returns MJCF-ready kg / m / kg·m²."""
    masses, coms, inertias = [], [], []
    for vol, c, inertia, rho, (r, t) in items:
        k = rho * G_CM3_TO_KG_MM3
        masses.append(vol * k)
        coms.append(r @ c + t)
        inertias.append(k * r @ inertia @ r.T)
    m = float(sum(masses))
    if m <= 0:
        raise ValueError("body without mass")
    com = sum(mi * ci for mi, ci in zip(masses, coms)) / m
    total = np.zeros((3, 3))
    for mi, ci, ii in zip(masses, coms, inertias):
        d = ci - com  # parallel-axis shift to the body's center of mass
        total += ii + mi * ((d @ d) * np.eye(3) - np.outer(d, d))
    return {"mass": m, "pos": com * MM, "inertia": total * MM ** 2}
