"""Stamp A decomposition check (untracked): one part's convex pieces: count, volume over the part's, the mesh points the
pieces leave out (max outside, mm), and the grown proxies' margin around the mesh (min over points of the depth inside
the best grown proxy, mm). Pass: margin >= PAD - uncovered (the grown proxy holds every point with PAD, less what the
pieces miss). Usage: uv run python -I tools/stampa_decomp.py ASSETS_DIR PART_NAME [MAX_PIECES]"""

import json
import sys
from pathlib import Path

import numpy as np
from scipy.spatial import ConvexHull

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from twin.decomp import MAX_PIECES, convex_pieces  # noqa: E402
from twin.outer import outer  # noqa: E402
from twin.proxies import PAD, TOL  # noqa: E402


def depth_in(verts: np.ndarray, pts: np.ndarray) -> np.ndarray:
    eq = ConvexHull(verts).equations
    return -(pts @ eq[:, :3].T + eq[:, 3]).max(axis=1)


def main() -> None:
    d, name = sys.argv[1], sys.argv[2]
    cap = int(sys.argv[3]) if len(sys.argv) > 3 else MAX_PIECES
    z = np.load(f"{d}/collision.npz", allow_pickle=True)
    cat = {p["name"]: p["id"] for p in json.load(open(f"{d}/catalog.json"))["parts"]}
    i = list(z["ids"]).index(cat[name])
    V = z["V"][z["voff"][i]:z["voff"][i + 1]]
    F = z["F"][z["foff"][i]:z["foff"][i + 1]].copy()
    R = z["reversed"][z["foff"][i]:z["foff"][i + 1]]
    F[R] = F[R][:, ::-1]
    a, b, c = (V[F[:, k]] for k in range(3))
    vol = abs(np.einsum("ij,ij->i", a, np.cross(b, c)).sum()) / 6
    pieces = convex_pieces(V, F, cap)
    total = sum(ConvexHull(p).volume for p in pieces)
    worst = np.full(len(V), np.inf)  # least outside distance over the pieces (> 0: outside every piece)
    for p in pieces:
        eq = ConvexHull(p).equations
        worst = np.minimum(worst, (V @ eq[:, :3].T + eq[:, 3]).max(axis=1))
    uncovered = max(0.0, float(worst.max()))
    margin = np.full(len(V), -np.inf)
    for p in pieces:
        margin = np.maximum(margin, depth_in(outer(p, PAD + TOL, TOL), V))
    m = float(margin.min())
    ok = m >= PAD - uncovered - 1e-9
    print(f"{name}: part {vol:.0f} mm3, {len(pieces)} pieces, sum {total / vol:.2f}x, uncovered {uncovered:.4f} mm, "
          f"grown-proxy margin {m:.4f} mm (PAD {PAD}), {'PASS' if ok else 'FAIL'}")


if __name__ == "__main__":
    main()
