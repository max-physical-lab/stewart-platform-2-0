"""The collision heat field at a pose: every part in a collision or a near miss of the report
(space/report.py), its facets near what it meets refined to RES mm, and at
each vertex the signed distance to the nearest partner (< 0 inside it). The
page (web/control/heat.js) only colors and draws them.

Facets come from the parts' meshes (the collider's, each in its own frame).
Only those that can come within FADE of a partner are kept; refinement cuts
the longest piece of all first under one BUDGET, so when it binds every part
is left at the same resolution (space/nbrefine.py). The sign is the
angle-weighted pseudo-normal's at the closest point (space/nbnear.py). A
point in a partner's bearing zone (the joint the two bodies share: contact by
design) has no distance to that partner. All of it in numba: 0.2–1.3 s a pose
(the per-point coal calls it replaced took 35.7 s on 9 collisions).
"""

from __future__ import annotations

import base64
import time

import numpy as np

from source.arrays import shared

from . import nbnear, nbrefine
from .terms import CLEAR

FADE = 4.0  # mm: farther (or deeper) is not drawn
RES = 1.25  # mm: longest edge of a refined facet
COARSE = 8.0  # mm: a facet longer than this is bounded from its centroid
BUDGET = 80000  # facets in all
FAR = nbrefine.FAR


B64_ROWS = 6144  # rows a piece: 12 bytes (pos) or 4 (d) a row, so each piece is a multiple of 3 bytes and the pieces' base64 is the whole's


def b64(a) -> str:
    """The array as base64 of its float32 bytes, encoded in pieces: one call on a few MB holds the GIL for ms (measured 12-10)."""
    a = np.asarray(a)
    return "".join(
        base64.b64encode(np.ascontiguousarray(a[i : i + B64_ROWS], np.float32).tobytes()).decode()
        for i in range(0, len(a), B64_ROWS)
    )


def geometry(jobs: list, packed: tuple) -> tuple:
    """jobs [(partners [(part index, R, t: the job's frame -> the
    partner's, zone dict or None)], R, t: the job's frame -> world)],
    packed: Heat.packed() (nbnear.pack's nine arrays over the collider's parts) -> the kernels' G (space/nbrefine.py)."""
    rows = [q for partners, _, _ in jobs for q in partners]
    f = lambda x, *shape: np.ascontiguousarray(np.asarray(x, float).reshape(-1, *shape))
    z = lambda k, none: [q[3][k] if q[3] else none for q in rows]
    return (
        *packed,
        np.array([q[0] for q in rows], np.int64),
        f([q[1] for q in rows], 3, 3),
        f([q[2] for q in rows], 3),
        np.array([q[3] is not None for q in rows], np.bool_),
        f(z("center", [0.0] * 3), 3),
        f(z("dir", [0.0] * 3), 3),
        f(z("radial", 0.0)),
        f(z("axial", 0.0)),
        np.cumsum([0] + [len(p) for p, _, _ in jobs]).astype(np.int64),
        f([R for _, R, _ in jobs], 3, 3),
        f([t for _, _, t in jobs], 3),
    )


def facets(F: list, G: tuple, res: float = RES, budget: int = BUDGET) -> list:
    """Each job's facets (n×3×3, its frame) -> its kept, refined facets."""
    F0 = np.ascontiguousarray(np.concatenate([np.asarray(f, float).reshape(-1, 3, 3) for f in F]))
    FJ = np.repeat(np.arange(len(F)), [len(f) for f in F]).astype(np.int64)
    out, oj = nbrefine.refine(F0, FJ, G, res, budget, FADE, COARSE)
    return [out[oj == j] for j in range(len(F))]


def signed(X, j: int, G: tuple) -> np.ndarray:
    """Signed distance at points X (job j's frame) to the nearest partner its zone does not hold."""
    uniq, inv = nbnear.unique_rows(np.round(np.asarray(X, float), 4))
    return nbrefine.signed(np.ascontiguousarray(uniq), j, G)[inv.ravel()]


def _rel(R, t, x: int, y: int) -> tuple:
    """Part x's frame -> part y's."""
    return R[y].T @ R[x], R[y].T @ (t[x] - t[y])


class Heat:
    def __init__(self, inspector):
        self.ins, self.C = inspector, inspector.C
        self.by_name = {p["name"]: n for n, p in enumerate(self.C.parts)}
        self._packed: tuple | None = None

    def packed(self) -> tuple:
        """The parts' surfaces, nbnear.pack's nine arrays over all the collider's parts in their order (a partner is its index there).
        The trees are the collider's own: `C.T` is nbtree.pack of the same meshes the surfaces are built from (space/bvh.py, read-only
        mapped). The pseudo-normals are one read-only set per machine and meshes (source/arrays.py), built at the first partner.
        No surface is built or packed privately per heat (measured 12-11: the private copies were 29 MB kept and 21 MB packed a clash)."""
        if self._packed is None:
            meshes = [(p["V"], p["F"]) for p in self.C.parts]
            normals = lambda: (np.concatenate([nbnear.surface(V, F)[1] for V, F in meshes]),)
            (NT,) = shared("heat-normals", __file__, [a for V, F in meshes for a in (V, F)], normals)
            self._packed = (*self.C.T, NT)
        return self._packed

    def field(self, pose) -> dict:
        t0 = time.perf_counter()
        st, rep = self.ins.check(pose)
        if st is None:
            return rep
        out = self.ins.summary(st, rep)
        R, t = self.C.placed(st)
        partners = {}
        for c in out["collisions"] + out["near"]:
            for x, y in ((c["a"], c["b"]), (c["b"], c["a"])):
                if x in self.by_name and y in self.by_name:
                    partners.setdefault(self.by_name[x], []).append((self.by_name[y], c.get("zone")))
        xs = list(partners)
        parts, n = [], 0
        if xs:
            G = geometry([([(y, *_rel(R, t, x, y), z) for y, z in partners[x]], R[x], t[x]) for x in xs], self.packed())
            kept = facets([self.C.parts[x]["V"][self.C.parts[x]["F"]] for x in xs], G)
            for j, (x, f) in enumerate(zip(xs, kept, strict=True)):
                if len(f):
                    pts = f.reshape(-1, 3)
                    parts.append(
                        {"id": self.ins.id_of[self.C.parts[x]["name"]], "pos": b64(pts), "d": b64(signed(pts, j, G))}
                    )
                    n += len(f)
        out["heat"] = {
            "parts": parts,
            "facets": n,
            "fade": FADE,
            "clear": CLEAR,
            "ms": round(1e3 * (time.perf_counter() - t0)),
        }
        return out
