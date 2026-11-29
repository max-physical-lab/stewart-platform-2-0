"""Stamp A render (untracked): the clamp's mesh with the worst overhang point (default CoACD, 32 pieces) and the two mesh faces
nearest it, as a PNG. Usage: uv run python -I tools/stampa_render.py ASSETS PART OUT.png"""

import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from mpl_toolkits.mplot3d.art3d import Poly3DCollection  # noqa: E402
from scipy.spatial import KDTree  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from twin.decomp import convex_pieces  # noqa: E402
from twin.fat import surface_points  # noqa: E402
from twin.outer import outer  # noqa: E402
from twin.proxies import PAD, TOL  # noqa: E402


def main() -> None:
    d, name, out = sys.argv[1], sys.argv[2], sys.argv[3]
    z = np.load(f"{d}/collision.npz", allow_pickle=True)
    cat = {p["name"]: p["id"] for p in json.load(open(f"{d}/catalog.json"))["parts"]}
    i = list(z["ids"]).index(cat[name])
    V = z["V"][z["voff"][i]:z["voff"][i + 1]]
    F = z["F"][z["foff"][i]:z["foff"][i + 1]].copy()
    R = z["reversed"][z["foff"][i]:z["foff"][i + 1]]
    F[R] = F[R][:, ::-1]
    tree = KDTree(surface_points(V, F))
    worst = (-1.0, None)
    for p in convex_pieces(V, F, 32):
        g = outer(p, PAD + TOL, TOL)
        from scipy.spatial import ConvexHull  # noqa: PLC0415
        hull = ConvexHull(g)
        samp = surface_points(g, hull.simplices)
        dist, _ = tree.query(samp)
        j = int(np.argmax(dist))
        if dist[j] > worst[0]:
            worst = (float(dist[j]), samp[j])
    over, spike = worst
    tri = V[F]
    dist_face = np.linalg.norm(tri.mean(axis=1) - spike, axis=1)
    near = np.argsort(dist_face)[:2]
    fig = plt.figure(figsize=(8, 7))
    ax = fig.add_subplot(projection="3d")
    ax.add_collection3d(Poly3DCollection(tri, facecolor="0.8", edgecolor="0.5", linewidth=0.1, alpha=0.6))
    ax.add_collection3d(Poly3DCollection(tri[near], facecolor="tab:red", edgecolor="k", linewidth=0.5, alpha=0.9))
    ax.scatter(*spike, color="magenta", s=60, label=f"spike, overhang {over:.2f} mm")
    lo, hi = V.min(axis=0), V.max(axis=0)
    ax.set_xlim(lo[0], hi[0]); ax.set_ylim(lo[1], hi[1]); ax.set_zlim(lo[2], hi[2])
    ax.set_title(f"{name} (CAD mm): the spike point and its two nearest faces (red)")
    ax.legend(loc="upper left")
    fig.savefig(out, dpi=110)
    print(f"spike {np.round(spike, 2).tolist()} overhang {over:.3f} mm, nearest faces {near.tolist()}, "
          f"their centres {np.round(tri[near].mean(axis=1), 2).tolist()}, normals "
          f"{np.round(np.cross(tri[near][:, 1] - tri[near][:, 0], tri[near][:, 2] - tri[near][:, 0]), 3).tolist()}",
          flush=True)


if __name__ == "__main__":
    main()
