"""The shared frame under a base layout (design/method/legops.mjs frameFollows):
each frame part is split into per-leg sectors (bisectors between neighboring
built pivots, by facet centroid) and every sector moves with its leg (the
housing is redesigned with the layout). The split depends on the built
layout only: cached per frame mesh (and so its BVH).
"""

from __future__ import annotations

import numpy as np

from space.scene import Mesh

from .mesh import f32

DEG = np.pi / 180
_SECTORS: dict = {}  # (id(mesh), azimuths) -> (mesh, sector meshes)


def sectors(src: Mesh, azs: tuple) -> list:
    """src's facets by the nearest azimuth of their centroid -> one mesh per
    azimuth (non-indexed, as the JS's), None where a sector is empty."""
    key = (id(src), azs)
    hit = _SECTORS.get(key)
    if hit and hit[0] is src:
        return hit[1]
    T = src.V[src.F]  # facets×3×3
    c = (T[:, 0, :2] + T[:, 1, :2] + T[:, 2, :2]) / 3
    ang = np.arctan2(c[:, 1], c[:, 0])
    d = np.abs(np.arctan2(np.sin(ang[:, None] - np.array(azs)), np.cos(ang[:, None] - np.array(azs))))
    near = np.argmin(d, 1)  # the first nearest, as the JS's strict <
    out = []
    for leg in range(len(azs)):
        tri = T[near == leg].reshape(-1, 3)
        out.append(Mesh(f32(tri), np.arange(len(tri)).reshape(-1, 3)) if len(tri) else None)
    _SECTORS[key] = (src, out)
    return out


def frame_follows(s, G: list, ref: dict):
    """s with every shared frame part (not a leg's static drive, which base
    moved whole) replaced by its sectors, each at its leg's move G[leg]."""
    azs = tuple(m["pair"] + m["side"] * ref["gamma"] * DEG for m in ref["legs"])
    part = {p["id"]: p for p in s.catalog["parts"]}
    shared = [pid for pid in s.rig["frame"] if not part[pid]["name"].startswith("legs/")]
    frame = set(shared)
    ids = [pid for pid in s.rig["frame"] if pid not in frame]
    for pid in shared:
        for leg, mesh in enumerate(sectors(s.meshes[pid], azs)):
            if mesh is None:
                continue
            sid = f"{pid}@{leg}"
            s.meshes[sid] = mesh
            s.catalog["parts"].append({**part[pid], "id": sid, "name": f"{part[pid]['name']}@leg{leg}"})
            s.rest[sid] = G[leg]
            ids.append(sid)
    s.catalog["parts"] = [p for p in s.catalog["parts"] if p["id"] not in frame]
    s.rig["frame"] = ids
    return s
