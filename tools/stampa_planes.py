"""Stamp A plane cuts (untracked): the clamp sliced by the planes of its two faces nearest the spike, each half decomposed by
CoACD (twin/decomp), the overhang of the grown pieces. Usage: uv run python -I tools/stampa_planes.py ASSETS PART"""

import json
import sys
from pathlib import Path

import numpy as np
import trimesh
from scipy.spatial import ConvexHull, KDTree

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from twin.decomp import convex_pieces  # noqa: E402
from twin.fat import overhang, surface_points  # noqa: E402
from twin.outer import outer  # noqa: E402
from twin.proxies import PAD, TOL  # noqa: E402


def grown_overhang(parts: list[tuple[np.ndarray, np.ndarray]], V, F) -> float:
    worst = 0.0
    for v, f in parts:
        for p in convex_pieces(v, f, 32):
            g = outer(p, PAD + TOL, TOL)
            worst = max(worst, overhang(g, V, F))
    return worst


def main() -> None:
    d, name = sys.argv[1], sys.argv[2]
    z = np.load(f"{d}/collision.npz", allow_pickle=True)
    cat = {p["name"]: p["id"] for p in json.load(open(f"{d}/catalog.json"))["parts"]}
    i = list(z["ids"]).index(cat[name])
    V = z["V"][z["voff"][i]:z["voff"][i + 1]]
    F = z["F"][z["foff"][i]:z["foff"][i + 1]].copy()
    R = z["reversed"][z["foff"][i]:z["foff"][i + 1]]
    F[R] = F[R][:, ::-1]
    print(f"baseline (32 pieces, no planes): {grown_overhang([(V, F)], V, F):.3f} mm", flush=True)
    tree = KDTree(surface_points(V, F))
    spike = None
    worst = -1.0
    for p in convex_pieces(V, F, 32):
        g = outer(p, PAD + TOL, TOL)
        hull = ConvexHull(g)
        samp = surface_points(g, hull.simplices)
        dist, _ = tree.query(samp)
        if dist.max() > worst:
            worst, spike = float(dist.max()), samp[int(np.argmax(dist))]
    mesh = trimesh.Trimesh(V, F, process=False)
    centres = mesh.triangles_center
    near = np.argsort(np.linalg.norm(centres - spike, axis=1))[:2]
    halves = [(V, F)]
    for fi in near:
        o, n = centres[fi], mesh.face_normals[fi]
        if np.dot(n, spike - o) < 0:
            n = -n
        new = []
        for v, f in halves:
            m = trimesh.Trimesh(v, f, process=False)
            for sgn in (1.0, -1.0):
                h = trimesh.intersections.slice_mesh_plane(m, sgn * n, o, cap=True)
                if h is not None and len(h.faces) > 0:
                    new.append((np.asarray(h.vertices), np.asarray(h.faces)))
        halves = new
    print(f"spike {np.round(spike, 2).tolist()}, cut faces {near.tolist()}, {len(halves)} halves", flush=True)
    print(f"with the 2 planes: {grown_overhang(halves, V, F):.3f} mm", flush=True)


if __name__ == "__main__":
    main()
