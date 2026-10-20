"""Design variants (design/variant.mjs). A top-plate design places each leg's
upper gimbal center at radius r (mm) and angle φ_pair ± β (deg) on the
plate, φ_pair = the CAD plate's pair azimuths (rig.platform.pairs, measured
by the build); each mount keeps its orientation relative to its radial
direction. Home is re-solved (level plate, every crank at its CAD angle).

A crank extension e (docs/mechanics.md §5) is a leg change: every leg's
crank and the chain above it slide outward along A on a study spacer
(design/legops.py extension; the JS clones and translates the meshes, here
they get rest transforms: the same placement, exact instead of float32).
The plate disk is the smallest covering every mount footprint plus RIM, or
a given stock radius that must cover them too.
"""

from __future__ import annotations

import numpy as np

from space.jsjson import hypot, number

from .legops import DesignScene, extension, of
from .mesh import T, apply, apply4, az, compose, cylinder, nest, rot_x, rz, translation, verts, wrap

DEG = np.pi / 180
PLATE = "platform/moving_plate"
RIM = 3.0  # mm of plate beyond the outermost mount edge


def _pairs(rig: dict) -> list:
    pairs = rig["platform"].get("pairs")
    if not pairs:
        raise ValueError("rig.json has no platform.pairs: run `npm run build`")
    return pairs


def beta_max(rig: dict) -> float:
    """Largest pair half-angle (deg): half the smallest gap between the pair azimuths."""
    p = sorted(((x % 360) + 360) % 360 for x in _pairs(rig))
    return min((x - p[i - 1]) if i else (x + 360 - p[-1]) for i, x in enumerate(p)) / 2


def layout(rig: dict) -> list:
    """Per leg: its home gimbal center U, pair (deg) and side (±1)."""
    pairs, out = _pairs(rig), []
    for g in rig["legs"]:
        U = apply(T(g["mount"]), g["upper"])
        pair = pairs[0]
        for p in pairs[1:]:  # the first nearest, as the JS's reduce
            if abs(wrap(az(U) - p * DEG)) < abs(wrap(az(U) - pair * DEG)):
                pair = p
        out.append({"U": U, "pair": pair, "side": float(np.sign(wrap(az(U) - pair * DEG)))})
    for p in pairs:  # nearest-pair assignment holds while 0 < built β < beta_max
        sides = sorted(m["side"] for m in out if m["pair"] == p)
        if sides != [-1, 1]:
            raise ValueError(f"pair {number(p)}°: legs on sides {sides} (built β not in (0, {number(beta_max(rig))})°?)")
    return out


def built_extension(rig: dict) -> float:
    e = rig.get("crank_extension")
    if not isinstance(e, (int, float)) or not np.isfinite(e):
        raise ValueError("rig.json has no crank_extension: run `npm run build`")
    return e


def built_radius(rig: dict) -> float:
    r = rig["platform"].get("radius")
    if not isinstance(r, (int, float)) or not np.isfinite(r):
        raise ValueError("rig.json has no platform.radius: run `npm run build`")
    return r


def current_design(rig: dict) -> dict:
    """The built rig's (r, β), the same for every leg, its extension e and plate radius."""
    d = [{"r": hypot(m["U"][0], m["U"][1]), "beta": float(abs(wrap(az(m["U"]) - m["pair"] * DEG)) / DEG)}
         for m in layout(rig)]
    if any(abs(x["r"] - d[0]["r"]) > 1e-6 or abs(x["beta"] - d[0]["beta"]) > 1e-6 for x in d):
        raise ValueError(f"legs disagree on the plate design: {d}")
    return {**d[0], "e": built_extension(rig), "radius": built_radius(rig)}


def _lift(g: dict, M: tuple):
    """Plate lift (from CAD height) closing the leg with its crank at the CAD angle."""
    v = apply(M, g["upper"]) - np.array(g["lower"], float)
    L = float(np.linalg.norm(np.subtract(g["upper"], g["lower"])))
    disc = v[2] ** 2 - (v[0] ** 2 + v[1] ** 2 + v[2] ** 2) + L * L
    return None if disc < 0 else -v[2] + np.sqrt(disc)


def variant(rig: dict, r: float, beta: float):
    """-> rig with moved mounts, new home and center (None if a leg cannot close)."""
    cap = beta_max(rig)
    if not (0 < beta < cap):
        raise ValueError(f"β {number(beta)}°: want 0 < β < {number(cap)}° (pairs would merge)")
    if not r > 0:
        raise ValueError(f"r {number(r)} mm: want > 0")
    L, h0, moved = layout(rig), rig["platform"]["home"]["t"][2], []
    for g, m in zip(rig["legs"], L):
        a = (m["pair"] + m["side"] * beta) * DEG
        Rm, tm = T(g["mount"])
        M = compose((rz(a - az(m["U"])), np.zeros(3)), (Rm, tm - [0, 0, h0]))  # at CAD height
        now = apply(M, g["upper"])
        moved.append((M[0], M[1] + [r * np.cos(a) - now[0], r * np.sin(a) - now[1], 0]))
    found = [_lift(g, M) for g, M in zip(rig["legs"], moved)]
    lifts = [x for x in found if x is not None]
    if len(lifts) < len(found):
        return None
    if max(lifts) - min(lifts) > 1e-6:
        raise ValueError(f"legs disagree on home: {lifts}")
    h = float(lifts[0])
    legs = [{**g, "mount": nest((M[0], M[1] + [0, 0, h]))} for g, M in zip(rig["legs"], moved)]
    U = np.array([apply(T(g["mount"]), g["upper"]) for g in legs])
    center = (U.sum(0) / len(U)).tolist()
    return {**rig, "legs": legs, "platform": {**rig["platform"], "home": {"R": rig["platform"]["home"]["R"],
                                                                          "t": [0, 0, h]}, "center": center}}


def extend(scene, rig: dict, e: float):
    """The crank chain of every leg slid out to the total extension e (a
    built scene only once) -> DesignScene with rig.crank_extension = e. The
    mounts stay bolted where they were: it closes at home only after variant()."""
    if not np.isfinite(e):
        raise ValueError(f"crank extension {e}: not a number")
    built = built_extension(rig)
    if e - built < -1e-9:
        raise ValueError(f"crank extension {number(e)} mm: below the built {number(built)} mm")
    s = of(scene)
    s.rig = rig
    if e - built < 1e-9:
        return s
    if any(p["id"].startswith("ext-") for p in scene.catalog["parts"]):
        raise ValueError("scene is already extended by a study")
    return extension(s, e)


def plate_for(s, rig: dict, radius: float | None = None) -> tuple:
    """Plate disk for a design -> (plate id, radius, Mesh): the radius covers
    every mount footprint + RIM, or is the given one, which must cover them."""
    plate = next(p for p in s.catalog["parts"] if p["name"] == PLATE)
    lo, hi = plate["bbox"]
    reach = 0.0
    for g in rig["legs"]:
        M = T(g["mount"])
        for pid in g["bodies"]["mount"]:
            V = apply_all(M, verts(s, pid))
            reach = max(reach, float(np.hypot(V[:, 0], V[:, 1]).max()))
    if radius is not None and not radius >= reach + RIM - 1e-9:
        raise ValueError(f"plate radius {number(radius)} mm: the mounts need {reach + RIM:.3f} (footprint + {number(RIM)} mm rim)")
    R = reach + RIM if radius is None else radius
    disk = apply4(apply4(cylinder(R, hi[2] - lo[2], 128), rot_x(np.pi / 2)), translation([0, 0, (lo[2] + hi[2]) / 2]))
    return plate["id"], R, disk


def apply_all(G: tuple, V: np.ndarray) -> np.ndarray:
    return V @ G[0].T + G[1]


def design_scene(scene, design: dict, extended=None):
    """A design's whole scene: crank extension, plate layout, plate disk ->
    DesignScene (plate_radius set), or None if a leg cannot close at home.
    extended = extend(scene, scene.rig, e), when cached; e defaults to the
    built extension, radius to the smallest disk."""
    e = design.get("e")
    e = built_extension(scene.rig) if e is None else e
    ext = extended if extended is not None else extend(scene, scene.rig, e)
    rig = variant(ext.rig, design["r"], design["beta"])
    if rig is None:
        return None
    pid, R, disk = plate_for(ext, rig, design.get("radius"))
    return DesignScene({**ext.meshes, pid: disk}, ext.catalog, {**rig, "platform": {**rig["platform"], "radius": R}},
                       ext.rest, list(ext.resweep), R)
