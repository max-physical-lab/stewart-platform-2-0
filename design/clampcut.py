"""Geometry what-ifs on the rod yokes' clamp_a, in the collision model (never a STEP edit, CLAUDE.md rule 7):

  cut_mesh(mesh, n, h)    the part with everything beyond the plane n·x = h removed (n a unit vector in the part's
                          CAD frame): triangles that cross the plane are split on it, every vertex beyond it is
                          moved onto it (a flat face, the sheets over it fold flat: no volume), zero-area triangles
                          dropped. Each new triangle keeps its parent's slack; the part's certificate is the mesh itself.
  facing(scene, C, ...)   for each pair of adjacent legs' clamp_a, the face of each part that looks at the other:
                          its separation direction at home snapped to the part's dominant face normals.
  shave(scene, depth)     the scene with every clamp_a's facing face cut `depth` mm back (support − depth).
  drop_pairs(C, pred)     a collider without the pairs pred(name_a, name_b) selects (the what-if "these parts
                          never meet"); Tables.load skips their clearance tables (C.dropped).
"""

from __future__ import annotations

import numpy as np

from space.scene import Mesh, Scene

CLAMP = "rod_yoke/clamp_"  # + a or b
EPS = 1e-9


def _clip(poly: list, s: list, keep_beyond: bool) -> list:
    """The part of a convex polygon (vertex list, signed distances s) on one side of s = 0."""
    out = []
    for a in range(len(poly)):
        b = (a + 1) % len(poly)
        if (s[a] > 0) == keep_beyond:
            out.append((poly[a], s[a]))
        if (s[a] > 0) != (s[b] > 0):
            u = s[a] / (s[a] - s[b])
            out.append((poly[a] + u * (poly[b] - poly[a]), 0.0))
    return out


def cut_mesh(mesh: Mesh, n, h: float) -> Mesh:
    """mesh with the part beyond n·x = h cut away (see the module)."""
    n = np.asarray(n, float) / np.linalg.norm(n)
    V, F = mesh.V, mesh.F
    S = mesh.S if mesh.S is not None and len(mesh.S) else np.zeros(len(F))
    s = V @ n - h
    beyond = s > EPS
    cnt = beyond[F].sum(1)
    newV, newF, newS = [V], [], []
    base = len(V)
    keep = (cnt == 0) | (cnt == 3)
    newF.append(F[keep])
    newS.append(S[keep])
    for t in np.flatnonzero(~keep):
        poly = [V[i] for i in F[t]]
        st = [float(s[i]) for i in F[t]]
        for side in (False, True):
            ring = _clip(poly, st, side)
            if len(ring) < 3:
                continue
            idx = []
            for p, _ in ring:
                newV.append(p[None])
                idx.append(base)
                base += 1
            for k in range(1, len(idx) - 1):
                newF.append(np.array([[idx[0], idx[k], idx[k + 1]]]))
                newS.append(np.array([S[t]]))
    V2, F2, S2 = np.concatenate(newV), np.concatenate(newF).astype(np.int64), np.concatenate(newS)
    d = V2 @ n - h
    V2 = V2 - np.where(d > EPS, d, 0.0)[:, None] * n
    tri = V2[F2]
    area = np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1) / 2
    ok = area > 1e-9
    return Mesh(V2, F2[ok], S2[ok], None)


def normals(mesh: Mesh, k: int = 6) -> np.ndarray:
    """The k dominant face normals of a mesh (area-clustered, ±: both signs kept), unit rows."""
    tri = mesh.V[mesh.F]
    cr = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    A = np.linalg.norm(cr, axis=1) / 2
    nr = cr / np.maximum(2 * A, 1e-30)[:, None]
    used, out = np.zeros(len(A), bool), []
    for j in np.argsort(-A):
        if used[j]:
            continue
        used |= (nr @ nr[j] > 0.9998)
        out.append(nr[j])
        if len(out) == k:
            break
    return np.array(out)


def clamps(scene: Scene, tag: str = "a") -> dict:
    """{leg: part id} of the rod yokes' clamp_<tag>."""
    out = {}
    for e in scene.catalog["parts"]:
        nm = e["name"]
        if nm.endswith(CLAMP + tag):
            out[int(nm.split("/")[1].split("_")[1])] = e["id"]
    return out


def facing(scene: Scene, C, state, tag: str = "a") -> dict:
    """{leg: (unit normal in the part's CAD frame, cosine with the separation direction)} for each clamp_a, its
    face looking at its partner in the adjacent leg (legs 2p, 2p+1), measured at `state` (a collider state)."""
    import coal  # noqa: PLC0415
    ids, names = clamps(scene, tag), C.names
    at = {nm: n for n, nm in enumerate(names)}
    R, t = C.placed(state)
    out = {}
    for a in (0, 2, 4):
        i, k = at[f"legs/leg_{a}/{CLAMP}{tag}"], at[f"legs/leg_{a + 1}/{CLAMP}{tag}"]
        d, pa, pb = C.distance(i, k, [coal.Transform3s(R[n], t[n]) for n in range(len(R))])
        v = (pb - pa) / np.linalg.norm(pb - pa)
        for part, leg, w in ((i, a, v), (k, a + 1, -v)):
            loc = R[part].T @ w
            cand = normals(scene.meshes[ids[leg]])
            j = int(np.argmax(cand @ loc))
            out[leg] = (cand[j], float(cand[j] @ loc))
    return out


def shave(scene: Scene, face: dict, depth: float, tag: str = "a") -> Scene:
    """scene with each clamp_<tag>'s facing face cut back `depth` mm (from the support of the part along it)."""
    ids, meshes = clamps(scene, tag), dict(scene.meshes)
    for leg, pid in ids.items():
        n = face[leg][0]
        m = meshes[pid]
        meshes[pid] = cut_mesh(m, n, float((m.V @ n).max()) - depth)
    return Scene(meshes, scene.catalog, scene.rig, scene.rest, scene.render)


def drop_pairs(C, pred) -> list:
    """Remove from collider C every pair pred(name_a, name_b) selects -> the dropped (a, b) names. Call before a
    Probe is made on C (Probe.of): it takes the pairs as they are then."""
    drop = {n for n, (i, k, *_) in enumerate(C.pairs) if pred(C.names[i], C.names[k])}
    keep = np.array([n not in drop for n in range(len(C.pairs))], bool)
    gone = [(C.names[C.pairs[n][0]], C.names[C.pairs[n][1]]) for n in sorted(drop)]
    C.pairs = [p for p, ok in zip(C.pairs, keep, strict=True) if ok]
    for name in ("I", "K", "joint", "partner", "mount", "is_self", "_ps"):
        setattr(C, name, getattr(C, name)[keep])
    C._all = np.arange(len(C.pairs), dtype=np.int64)
    C._bases, C._pair_of = {}, None
    C.dropped = set(gone) | getattr(C, "dropped", set())
    return gone
