"""Stamp A decomposition check (untracked): twin/decomp.py's convex pieces of one part: count, their volume over the part's,
and how far the part's own vertices lie outside the union (mm; 0 = covered). Usage: uv run python -I tools/stampa_decomp.py
ASSETS_DIR PART_NAME (a catalog name, e.g. legs/leg_0/crank_yoke/clamp_b)."""

import json
import sys
from pathlib import Path

import numpy as np
from scipy.spatial import ConvexHull

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from twin.decomp import convex_pieces  # noqa: E402


def main() -> None:
    d, name = sys.argv[1], sys.argv[2]
    z = np.load(f"{d}/collision.npz", allow_pickle=True)
    cat = {p["name"]: p["id"] for p in json.load(open(f"{d}/catalog.json"))["parts"]}
    i = list(z["ids"]).index(cat[name])
    V = z["V"][z["voff"][i]:z["voff"][i + 1]]
    F = z["F"][z["foff"][i]:z["foff"][i + 1]].copy()
    R = z["reversed"][z["foff"][i]:z["foff"][i + 1]]
    F[R] = F[R][:, ::-1]
    a, b, c = (V[F[:, k]] for k in range(3))
    vol = abs(np.einsum("ij,ij->i", a, np.cross(b, c)).sum()) / 6
    pieces = convex_pieces(V, F)
    hulls = [ConvexHull(p) for p in pieces]
    total = sum(h.volume for h in hulls)
    # per vertex: the least outside distance over the pieces (<= 0: inside some piece)
    worst = np.full(len(V), np.inf)
    for h in hulls:
        s = (V @ h.equations[:, :3].T + h.equations[:, 3]).max(axis=1)
        worst = np.minimum(worst, s)
    print(f"{name}: part {vol:.0f} mm3, {len(pieces)} convex pieces, sum of hulls {total / vol:.2f}x, "
          f"vertices outside every piece: {int((worst > 0).sum())} of {len(V)}, max outside {max(0.0, worst.max()):.3f} mm")


if __name__ == "__main__":
    main()
