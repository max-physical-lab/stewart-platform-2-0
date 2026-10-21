"""Body pairs of the MJCF whose proxies provably never touch over the joints that move them (B1): every
collidable body pair whose relative pose depends on at most two joints — through the frame (a crank and a
drive or the frame: A; a crank_yoke and the world, two legs' cranks: A, Rc / A_i, A_j) or along one leg (bodies
two joints apart) — swept over those joints' whole ranges in the model (a joint the model does not limit: a
full turn; a limited one widened by SOFT, past the soft limit's give), the rest of the chain wherever it is: their
relative pose does not depend on it. Not the plate's side (a pair through P needs the plate's pose, the loop:
balance/through.py `apart` is the gate that would accept these, with the rebuild).

The proof, per cell of the joints' box (center q, half-widths h): every proxy point moves at most
  one joint:             r_a·h_a                      (an arc ≥ its chord; r_a the farthest vertex from axis a)
  two, on one chain:     r_b·h_b + (r_a + r_b·h_b)·h_a (b turns first, then a carries the point and b's axis:
                                                        space/clearance.py's form)
  two, on two bodies:    each body's own one-joint bound
so dist(cell) ≥ dist(q) − (bound of i + bound of k) − TOL (dist: mj_geomDistance between the convex proxies,
GJK within its tolerance: TOL above it). A cell whose bound is positive is clear; one whose center touches
(dist ≤ 0) disproves the pair; else it splits (its widest joint), to DEPTH; a pair is apart
when every cell clears. A distance to an axis is convex, so its maximum over a convex proxy is at a vertex.

    uv run python -m balance.sweep [xml]   (prints the proven pairs; with_excludes writes them into an MJCF)"""

from __future__ import annotations

import collections
import json
import math
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import mujoco
import numpy as np

from space.pairs import _node

from .through import collidable, member

ASSETS = Path(__file__).resolve().parent.parent / "web" / "assets"
SOFT = math.radians(10.0)  # ASSUMED: a limited joint's range widened by its soft limit's give under impact (0.1°
# at rest; 10° is a chosen margin, not a measured bound: the pairs it proves stay apart to 30°)
TOL = 2e-6  # m: GJK's distance error allowed for (MuJoCo's convex distance is within ~1e-9 m; 2 µm above it)
DEPTH = 18  # splits of a pair's box at most (a cell of a full turn split 18 times: 0.0014°)


def _verts(m, d, g) -> np.ndarray:
    """Geom g's convex proxy's vertices in the world (its mesh's)."""
    if m.geom_type[g] != mujoco.mjtGeom.mjGEOM_MESH:
        raise ValueError(f"balance.sweep: geom {m.geom(g).name} is not a convex mesh proxy")
    mid = int(m.geom_dataid[g])
    a, n = int(m.mesh_vertadr[mid]), int(m.mesh_vertnum[mid])
    return m.mesh_vert[a:a + n] @ d.geom_xmat[g].reshape(3, 3).T + d.geom_xpos[g]


def _reach(V, d, j) -> float:
    """The farthest of V from joint j's axis (world, now)."""
    v = V - d.xanchor[j]
    w = d.xaxis[j] / np.linalg.norm(d.xaxis[j])
    return float(np.sqrt(np.maximum((v * v).sum(1) - (v @ w) ** 2, 0)).max())


def _joints(ma, mb, xa, xb, rig, m) -> list[list[int]]:
    """The joints moving each body relative to the other: [i's (from S or the lower body), k's] as joint ids."""
    chain = rig["chain"]
    if ma.leg >= 0 and ma.leg == mb.leg:
        lo, hi = sorted((xa, xb))
        moving = [m.joint(f"{chain[c]}{ma.leg}").id for c in range(lo, hi)]
        return [[], moving] if xb > xa else [moving, []]
    return [[m.joint(f"{chain[c]}{mem.leg}").id for c in range(x)] if mem.leg >= 0 else [] for mem, x in ((ma, xa), (mb, xb))]


def _box(m, js) -> np.ndarray:
    return np.array([(m.jnt_range[j][0] - SOFT, m.jnt_range[j][1] + SOFT) if m.jnt_limited[j] else (-math.pi, math.pi)
                     for j in js]).reshape(-1, 2)


def _bound(m, d, geoms, js, h) -> float:
    """How far any point of these geoms moves over the cell (h: the half-widths of js, upstream first)."""
    if not js:
        return 0.0
    out = 0.0
    for g in geoms:
        V = _verts(m, d, g)
        if len(js) == 1:
            out = max(out, _reach(V, d, js[0]) * h[0])
        else:
            ra, rb = _reach(V, d, js[0]), _reach(V, d, js[1])
            out = max(out, rb * h[1] + (ra + rb * h[1]) * h[0])
    return out


def pair_apart(m, d, gi, gk, ji, jk) -> tuple[bool, int, float]:
    """Whether geoms gi (moved by joints ji) and gk (by jk) never touch over the joints' boxes -> (apart, cells
    evaluated, the least center distance seen)."""
    js = ji + jk
    box = _box(m, js)
    todo, cells, least = [(box[:, 0].copy(), box[:, 1].copy(), 0)], 0, math.inf
    pairs = [(a, b) for a in gi for b in gk if collidable(m, a, b)]
    while todo:
        lo, hi, depth = todo.pop()
        q, h = (lo + hi) / 2, (hi - lo) / 2
        mujoco.mj_resetData(m, d)
        for j, v in zip(js, q):
            d.qpos[m.jnt_qposadr[j]] = v
        mujoco.mj_kinematics(m, d)
        cells += 1
        dist = min(mujoco.mj_geomDistance(m, d, a, b, 1.0, None) for a, b in pairs)
        least = min(least, dist)
        if dist <= 0:
            return False, cells, least
        move = _bound(m, d, gi, ji, h[:len(ji)]) + _bound(m, d, gk, jk, h[len(ji):])
        if dist - move - TOL > 0:
            continue
        if depth >= DEPTH:
            return False, cells, least
        s = int(np.argmax(h))
        mid = q[s]
        a_hi, b_lo = hi.copy(), lo.copy()
        a_hi[s], b_lo[s] = mid, mid
        todo += [(lo, a_hi, depth + 1), (b_lo, hi, depth + 1)]
    return True, cells, least


def _geoms(m) -> dict:
    out = collections.defaultdict(list)
    for g in range(m.ngeom):
        if m.geom_contype[g] or m.geom_conaffinity[g]:
            out[int(m.geom_bodyid[g])].append(g)
    return out


def prove(m, d, rig, geoms, ba, bb) -> tuple[bool, int, float, list] | None:
    """Bodies ba, bb swept -> (apart, cells, closest center distance, the joints), or None: not a pair this
    proves (not collidable, not the machine's, through the plate, or moved by none or more than two joints)."""
    if not any(collidable(m, a, b) for a in geoms[ba] for b in geoms[bb]):
        return None
    Pn = len(rig["bodies"])
    ma, mb = member(m.body(ba).name, rig), member(m.body(bb).name, rig)
    if ma is None or mb is None or Pn in (_node(ma, Pn), _node(mb, Pn)):
        return None
    ji, jk = _joints(ma, mb, _node(ma, Pn), _node(mb, Pn), rig, m)
    if not 0 < len(ji) + len(jk) <= 2:
        return None
    return *pair_apart(m, d, geoms[ba], geoms[bb], ji, jk), ji + jk


def proven_apart(m, rig) -> dict:
    """{(body a, body b): proof text} for the collidable body pairs (S-side, ≤ 2 joints) proven apart."""
    d, geoms, out = mujoco.MjData(m), _geoms(m), {}
    bodies = sorted(geoms)
    for x, ba in enumerate(bodies):
        for bb in bodies[x + 1:]:
            r = prove(m, d, rig, geoms, ba, bb)
            if r and r[0]:
                names = ", ".join(m.joint(j).name for j in r[3])
                out[(m.body(ba).name, m.body(bb).name)] = \
                    f"swept over {names} (limited: range ± SOFT; else a full turn): {r[1]} cells, " \
                    f"least cell-center distance {r[2] / 1e-3:.2f} mm"
    return out


def with_excludes(xml: str, pairs) -> str:
    """MJCF text with <contact><exclude> for these body pairs added (idempotent)."""
    root = ET.fromstring(xml)
    contact = root.find("contact")
    if contact is None:
        contact = ET.SubElement(root, "contact")
    have = {tuple(sorted((e.get("body1", ""), e.get("body2", "")))) for e in contact.findall("exclude")}
    for a, b in sorted({tuple(sorted(p)) for p in pairs} - have):
        ET.SubElement(contact, "exclude", body1=a, body2=b)
    ET.indent(root)
    return ET.tostring(root, encoding="unicode")


def main(argv: list) -> dict:
    path = Path(argv[0]) if argv else ASSETS / "stewart.xml"
    m = mujoco.MjModel.from_xml_path(str(path))
    out = proven_apart(m, json.loads((ASSETS / "rig.json").read_text()))
    for (a, b), why in sorted(out.items()):
        print(f"{a} × {b}: {why}")
    print(f"{len(out)} body pairs proven apart")
    return out


if __name__ == "__main__":
    main(sys.argv[1:])
