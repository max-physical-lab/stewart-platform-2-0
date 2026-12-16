"""Mass model of the mechanism (the retired JS params and massprops, in Python).

Every moving body's {m kg, c mm, I kg·mm² about c} from the twin's meshes
(model GLB, as the JS reads them: float32 vertices), each part weighed by its
catalog finish (twin/materials.json, shared with twin/mass.py), and the
drive's rotating groups reflected onto the crank. Values marked ASSUMED are
typical, not measured on this hardware (docs/mechanics.md §6 has the
experiment that replaces each). tests/test_mech_dynamics.py pins this to the JS.

The MuJoCo plant weighs the same machine from the B-rep (twin/mass.py: OCCT
volume integrals): the two differ by the tessellation, < 5e-3 a body.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

import numpy as np

from core.rig import zero_placement_of
from twin.materials import materials  # not twin.mass: that loads OCCT (OCP), 6 s in every fresh worker

KG_M3 = 1000  # per g/cm³
PRINT = {"density": materials()["print"]["density"] * KG_M3, "fill": materials()["print"]["fill"]}


def _density(fill: float) -> dict:
    return {"matte": PRINT["density"] * fill, **{k: v * KG_M3 for k, v in materials()["density"].items()}}


@dataclass(frozen=True, eq=False)
class Assumed:
    """ASSUMED physical parameters (kg/m³, kg·m², kg, mm). rotor_inertia is MEASURED on the
    printed-load bench (servo42d-model.md §9) and must match servo JSON fixed.j0: the torque
    ceiling is J0·A_MAX = 0.38 N·m."""

    density: dict = field(default_factory=lambda: _density(PRINT["fill"]))  # by catalog finish
    rotor_inertia: float = 128e-7
    stage_efficiency: float = field(
        default_factory=lambda: materials()["stage_efficiency"]
    )  # per GT2 belt stage (typ. 0.95–0.98)
    payload_m: float = 0.0
    payload_c: tuple = (0.0, 0.0, 20.0)  # mm above the plate center at home

    def with_(self, j0: float | None = None, fill: float | None = None) -> "Assumed":
        """J0 (kg·m²) and the printed parts' effective fill (0–1) replaced where given."""
        out = self if j0 is None else replace(self, rotor_inertia=j0)
        return out if fill is None else replace(out, density={**out.density, "matte": PRINT["density"] * fill})


ASSUMED = Assumed()


def mesh_props(V: np.ndarray, F: np.ndarray) -> tuple[float, np.ndarray, np.ndarray]:
    """(V mm³, c mm, I mm⁵ 3×3 about c) of a closed triangle mesh at density 1
    (divergence theorem over signed tetrahedra from the origin; Tonon 2004)."""
    a, b, c = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    d = (
        a[:, 0] * (b[:, 1] * c[:, 2] - b[:, 2] * c[:, 1])
        - a[:, 1] * (b[:, 0] * c[:, 2] - b[:, 2] * c[:, 0])
        + a[:, 2] * (b[:, 0] * c[:, 1] - b[:, 1] * c[:, 0])
    )  # 6 × signed tet volume
    s = a + b + c
    vol = d.sum() / 6
    m1 = (d[:, None] / 24 * s).sum(0)

    def sq(i, j):
        return (d / 120 * (a[:, i] * a[:, j] + b[:, i] * b[:, j] + c[:, i] * c[:, j] + s[:, i] * s[:, j])).sum()

    m2 = np.array([sq(0, 0), sq(1, 1), sq(2, 2), sq(0, 1), sq(1, 2), sq(2, 0)])
    if vol < 0:  # inward winding (mirrored copies): flip every integral
        vol, m1, m2 = -vol, -m1, -m2
    cen = m1 / vol
    xx, yy, zz = m2[0] - vol * cen[0] ** 2, m2[1] - vol * cen[1] ** 2, m2[2] - vol * cen[2] ** 2
    xy, yz, zx = m2[3] - vol * cen[0] * cen[1], m2[4] - vol * cen[1] * cen[2], m2[5] - vol * cen[2] * cen[0]
    return vol, cen, np.array([[yy + zz, -xy, -zx], [-xy, xx + zz, -yz], [-zx, -yz, xx + yy]])


@dataclass(frozen=True, eq=False)
class Body:
    m: float  # kg
    c: np.ndarray  # mm (CAD frame)
    I: np.ndarray  # kg·mm² 3×3 about c


def combine(items) -> Body:
    """Sum of Bodies -> one rigid body (parallel-axis shift to the joint centroid)."""
    items = list(items)
    m = sum(x.m for x in items)
    if not m:
        return Body(0.0, np.zeros(3), np.zeros((3, 3)))
    c = np.asarray(sum(x.m * x.c for x in items) / m)
    inertia = np.zeros((3, 3))
    for x in items:
        d = x.c - c
        inertia += x.I + x.m * ((d @ d) * np.eye(3) - np.outer(d, d))
    return Body(m, c, inertia)


def body_props(ids, meshes: dict, by_id: dict, density: dict) -> Body:
    """One rigid body from catalog part ids (CAD frame)."""
    out = []
    for i in ids:
        e = by_id[i]
        rho = density.get(e["finish"])
        if rho is None:
            raise ValueError(f"no density for finish {e['finish']} ({e['name']})")
        vol, c, inertia = mesh_props(meshes[i].V, meshes[i].F)
        k = rho * 1e-9  # kg per mm³
        out.append(Body(k * vol, c, k * inertia))
    return combine(out)


def gearbox(rig: dict, a: Assumed = ASSUMED) -> dict:
    """The drive: ratio N, efficiency η^stages, its rotating groups (kg·m² about their own
    axes: printed pulleys, belts as m·r² at their small pulley's pitch radius) and their
    crank-side inertia reflected through the stage losses (forward power flow):
    τ_crank = η·N·(τ_m − J·N·q̈)."""
    gb = rig.get("gearbox")
    if not gb:
        raise ValueError("rig.json has no gearbox (build with cad/full_gearbox.step)")
    s1, s2 = gb["stages"]
    n, n2, eta = gb["ratio"], s2["ratio"], a.stage_efficiency

    def axis(grp: str) -> float:
        return a.density["matte"] * 1e-15 * gb["groups"][grp]["I_axis_mm5"]

    def belt(s: dict) -> float:
        return a.density["belt"] * 1e-9 * s["belt_mm3"] * ((s["z_drive"] * s["pitch_mm"] * 1e-3) / (2 * math.pi)) ** 2

    groups = {
        "motor": axis("motor"),
        "intermediate": axis("intermediate"),
        "output": axis("output"),
        "belt1": belt(s1),
        "belt2": belt(s2),
    }
    inertia = eta**2 * n**2 * (a.rotor_inertia + groups["motor"] + groups["belt1"]) + eta * n2**2 * (
        groups["intermediate"] + groups["belt2"]
    )
    return {"ratio": n, "efficiency": eta ** len(gb["stages"]), "inertia": inertia, "groups": groups}


@dataclass(frozen=True, eq=False)
class Mech:
    legs: list  # [leg][body k, rig.bodies order] Body
    platform: Body  # plate + payload
    ratio: float
    efficiency: float
    rotor_inertia: float  # kg·m², motor shaft
    drive_inertia: float  # kg·m², at the crank
    groups: dict


def mech_model(meshes: dict, catalog: dict, rig: dict, a: Assumed = ASSUMED) -> Mech:
    """Per leg body + platform (plate, payload) + the drive (`gearbox`)."""
    by_id = {e["id"]: e for e in catalog["parts"]}
    legs = [[body_props(g["bodies"][b], meshes, by_id, a.density) for b in rig["bodies"]] for g in rig["legs"]]
    plate = body_props(rig["platform"]["ids"], meshes, by_id, a.density)
    # payload offset is given in the plate frame at home -> CAD frame (home = R·x_cad + t)
    ctr, home = np.asarray(rig["platform"]["center"], float), zero_placement_of(rig)
    R, t = np.asarray(home["R"], float).reshape(3, 3), np.asarray(home["t"], float)
    payload = Body(a.payload_m, R.T @ (ctr + np.asarray(a.payload_c) - t), np.zeros((3, 3)))
    gb = gearbox(rig, a)
    return Mech(
        legs,
        combine(x for x in (plate, payload) if x.m > 0),
        gb["ratio"],
        gb["efficiency"],
        a.rotor_inertia,
        gb["inertia"],
        gb["groups"],
    )
