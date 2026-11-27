"""Leg operators on a design scene (design/method/legops.mjs): each edits the
rig's joint frames and the parts' meshes together. A part moved rigidly
keeps its mesh (and its cached BVH) and gets a rest transform (mesh -> CAD,
space/collide.py); only a stretched part gets a new mesh. The mounts move
with the chain in CAD and their bolted transform cancels the move, so a
mount stays where the plate layout puts it (design/variant.py).

  stretch(s, body, Δ)   crank (pivot -> lower joint) or rod (lower -> upper)
                        longer by Δ: the stretched bodies are cut at the
                        middle of their largest vertex-free span along the
                        axis; what lies beyond moves Δ with the distal
                        chain, faces across the cut lengthen. `resweep`
                        lists the joints whose two bodies no longer keep
                        their relative geometry.
  extension(s, e)       the chain above A slides out along A with a study spacer
  base(s, γ, ρ, ref)    each leg (drive + chain) rigidly about z: its crank
                        pivot to pair half-angle γ (deg) and radius ρ (mm);
                        the shared frame follows the nearest leg by sector
                        (design/frame.py)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

from space.jsjson import hypot, number
from space.scene import Mesh, Scene

from .frame import frame_follows
from .mesh import I3, ID, T, apply, apply4, compose, compose4, cylinder, f32, from_unit_vectors, inv, nest, rz, verts
from twin.legnames import root

DEG = np.pi / 180


class Infeasible(ValueError):
    """A variant the operators cannot build (a study reports it infeasible)."""
    infeasible = True


@dataclass
class DesignScene:
    """A space Scene (meshes, catalog, rig, rest) plus what the operators record."""
    meshes: dict
    catalog: dict
    rig: dict
    rest: dict = field(default_factory=dict)  # part id -> (R, t): mesh -> CAD
    resweep: list = field(default_factory=list)
    plate_radius: float | None = None

    def scene(self) -> Scene:
        """The same meshes, rig and rest as a space Scene (what Collider reads)."""
        return Scene(self.meshes, self.catalog, self.rig, self.rest)


def of(scene) -> DesignScene:
    return DesignScene(scene.meshes, scene.catalog, scene.rig, dict(scene.rest or {}))


def copy(s) -> DesignScene:
    return DesignScene(dict(s.meshes), {**s.catalog, "parts": list(s.catalog["parts"])},
                       {**s.rig, "legs": list(s.rig["legs"])}, dict(s.rest), list(s.resweep), s.plate_radius)


def move_rest(s, pid: str, G: tuple) -> None:
    s.rest[pid] = compose(G, s.rest.get(pid, ID))


def move_leg(g: dict, G: tuple, joints=lambda k: True, turn: bool = False) -> dict:
    """A rigid move G of a leg's joint frames (points, axes) and, when it
    turns (base), its drive pulleys; the mount's bolted transform M -> M·G⁻¹."""
    out = {**g, "joints": [{**j, "point": apply(G, j["point"]).tolist(), "dir": (G[0] @ np.array(j["dir"])).tolist()}
                           if joints(k) else j for k, j in enumerate(g["joints"])],
           "mount": nest(compose(T(g["mount"]), inv(G)))}
    if turn and g.get("drive"):
        out["drive"] = {**g["drive"], "groups": [{**x, "point": apply(G, x["point"]).tolist(),
                                                  "dir": (G[0] @ np.array(x["dir"])).tolist()}
                                                 for x in g["drive"]["groups"]]}
    return out


def _along(V, o, a) -> np.ndarray:
    return (V - o) @ a


def cut_of(s, ids, o, a, lo, hi) -> tuple:
    """Largest vertex-free span of the parts' vertices along axis a (from o),
    inside (lo, hi) -> (cut: its middle, width)."""
    u = np.concatenate([_along(verts(s, pid), o, a) for pid in ids]) if ids else np.zeros(0)
    u = np.sort(u[(u > lo) & (u < hi)])
    x = np.concatenate([[lo], u, [hi]])
    gaps = np.diff(x)
    k = int(np.argmax(gaps))  # the first widest, as the JS's strict >
    return (x[k + 1] + x[k]) / 2, float(gaps[k])


STRETCH = {"crank": ("pivot", "lower", ("crank", "crank_yoke"), 1), "rod": ("lower", "upper", ("rod",), 3)}


def stretch(s0, body: str, delta: float):
    if not delta:
        return s0
    frm, to, bodies, first = STRETCH[body]
    s, names = copy(s0), {p["id"]: p["name"] for p in s0.catalog["parts"]}
    resweep, order = set(s.resweep), s.rig["bodies"]
    legs = []
    for g in s.rig["legs"]:
        status = {}  # part id -> 'moved' | 'stretched' (else fixed)
        o, v = np.array(g[frm], float), np.array(g[to], float) - np.array(g[frm], float)
        length = float(np.linalg.norm(v))
        a = v * (1 / length)
        own = [pid for b in bodies for pid in g["bodies"][b] if "/drive/" not in names[pid]]
        cut, width = cut_of(s, own, o, a, 0, length)
        if delta <= -width:
            raise Infeasible(f"{body} {number(delta)} mm shorter: more than its stretchable span {width:.1f} mm")
        d = a * delta
        G = (I3, d)
        for pid in (p for b in order[order.index(bodies[-1]) + 1:] for p in g["bodies"][b]):
            move_rest(s, pid, G)
            status[pid] = "moved"
        for pid in own:
            x = _along(verts(s, pid), o, a)
            if (x < cut).all():
                continue
            if (x > cut).all():
                move_rest(s, pid, G)
                status[pid] = "moved"
                continue
            status[pid] = "stretched"
            Q, m = s.rest.get(pid, ID), s.meshes[pid]
            dl = Q[0].T @ d
            s.meshes[pid] = Mesh(f32(m.V + np.where((x > cut)[:, None], dl, 0.0)), m.F)  # the cut's triangles deform: slack unrecorded (SLACK_MAX)

        def state(b):
            st = [status.get(pid, "fixed") for pid in g["bodies"][b]]  # noqa: B023 (called within this iteration)
            if not st:
                return "fixed"
            return st[0] if all(y == st[0] for y in st) and st[0] != "stretched" else "mixed"
        states = ["fixed", *map(state, order)]
        for j, y in enumerate(states[1:]):  # joint j links chain j (0: the static drive) and j + 1
            if y != states[j] or y == "mixed":
                resweep.add(j)
        moved = move_leg(g, G, lambda k: k >= first)
        lower = (np.array(g["lower"]) + d) if body == "crank" else np.array(g["lower"], float)
        upper = np.array(g["upper"]) + d
        legs.append({**moved, "lower": lower.tolist(), "upper": upper.tolist(),
                     "crank_len": float(np.linalg.norm(lower - np.array(g["pivot"]))),
                     "rod_len": float(np.linalg.norm(upper - lower))})
    s.rig["legs"], s.resweep = legs, sorted(resweep)
    return s


def spacer(rig: dict, i: int, start: float, de: float, hub_r: float) -> Mesh:
    """Study spacer of leg i: a cylinder of radius hub_r along A from `start`
    (along A from its point) for de (three.js CylinderGeometry placed)."""
    J = rig["legs"][i]["joints"][0]
    w = np.array(J["dir"], float)
    mid = np.array(J["point"], float) + w * (start + de / 2)
    return apply4(cylinder(hub_r, de, 64), compose4(mid, from_unit_vectors([0, 1, 0], w)))


def extension(s0, e: float):
    """Crank extension to e (total, mm) on rest transforms (variant.py extend)."""
    built = s0.rig["crank_extension"]
    if not np.isfinite(e) or e - built < -1e-9:
        raise Infeasible(f"crank extension {number(e)} mm: below the built {number(built)} mm")
    de = e - built
    if de < 1e-9:
        return s0
    s, names = copy(s0), {p["id"]: p["name"] for p in s0.catalog["parts"]}
    hub_r = (s.rig.get("gearbox") or {}).get("output_hub_r")
    if not hub_r:
        raise ValueError("rig.json has no gearbox.output_hub_r: run `npm run build`")
    legs = []
    for i, g in enumerate(s.rig["legs"]):
        w, p0 = np.array(g["joints"][0]["dir"], float), np.array(g["joints"][0]["point"], float)
        d = w * de
        G = (I3, d)
        for b in s.rig["bodies"]:  # the gearbox output (drive/) and built spacers turn with the crank but stay put
            for pid in g["bodies"][b]:
                if not names[pid].startswith(f"{root(i)}/drive/") and names[pid] != f"{root(i)}/crank/extension":
                    move_rest(s, pid, G)
        hub = next(p["id"] for p in s0.catalog["parts"] if p["name"] == f"{root(i)}/crank/hub")
        pid = f"ext-{i}"  # from the hub's gearbox-side face back to where it sat
        s.meshes[pid] = spacer(s0.rig, i, float(_along(verts(s0, hub), p0, w).min()), de, hub_r)
        s.catalog["parts"].append({"id": pid, "name": f"{root(i)}/crank/extension_study", "finish": "matte"})
        moved = move_leg(g, G, lambda k: k >= 1)
        legs.append({**moved, **{k: (np.array(g[k]) + d).tolist() for k in ("lower", "upper", "pivot")},
                     "bodies": {**g["bodies"], "crank": [*g["bodies"]["crank"], pid]}})
    s.rig["legs"], s.rig["crank_extension"] = legs, e
    return s


def base_layout(rig: dict) -> dict:
    """The base layout: per leg its pair azimuth, side (±1); γ0 (deg), ρ0 (mm)."""
    p = [np.array(g["pivot"], float) for g in rig["legs"]]
    A = [float(np.arctan2(x[1], x[0])) for x in p]
    wrap = lambda x: float(np.arctan2(np.sin(x), np.cos(x)))  # noqa: E731
    legs = []
    for i, x in enumerate(p):
        mate = None
        for j in range(len(p)):
            if j != i and (mate is None or abs(wrap(A[j] - A[i])) < abs(wrap(A[mate] - A[i]))):
                mate = j
        assert mate is not None
        pair = float(np.arctan2(np.sin(A[i]) + np.sin(A[mate]), np.cos(A[i]) + np.cos(A[mate])))
        legs.append({"pair": pair, "side": float(np.sign(wrap(A[i] - pair))),
                     "gamma": abs(wrap(A[i] - pair)) / DEG, "rho": hypot(x[0], x[1])})
    g0, r0 = legs[0]["gamma"], legs[0]["rho"]
    if any(abs(m["gamma"] - g0) > 1e-6 or abs(m["rho"] - r0) > 1e-6 for m in legs):
        raise ValueError("legs disagree on the base layout")
    return {"legs": legs, "gamma": g0, "rho": r0}


def base(s0, gamma: float, rho: float, ref: dict):
    """Rigid move of each leg: pivot from (γ0, ρ0) to (γ, ρ) about z. ref =
    base_layout of the built rig (pivots before any study extension)."""
    if abs(gamma - ref["gamma"]) < 1e-6 and abs(rho - ref["rho"]) < 1e-6:  # lattice resolution
        return s0
    s, G = copy(s0), []
    for m in ref["legs"]:
        a, a0 = m["pair"] + m["side"] * gamma * DEG, m["pair"] + m["side"] * ref["gamma"] * DEG
        G.append(compose((I3, np.array([np.cos(a) * (rho - ref["rho"]), np.sin(a) * (rho - ref["rho"]), 0])),
                         (rz(a - a0), np.zeros(3))))
    for p in s.catalog["parts"]:
        leg = re.match(r"^legs/leg_(\d+)/", p["name"])
        if leg:
            move_rest(s, p["id"], G[int(leg[1])])
    s.rig["legs"] = [{**move_leg(g, G[i], turn=True),
                      **{k: apply(G[i], g[k]).tolist() for k in ("lower", "upper", "pivot")}}
                     for i, g in enumerate(s.rig["legs"])]
    return frame_follows(s, G, ref)
