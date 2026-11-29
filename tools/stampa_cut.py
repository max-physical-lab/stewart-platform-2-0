"""Stamp A cut run (untracked): twin/planes.cut_pieces on one part: the piece count, the worst outside overhang after the cuts.
Usage: uv run python -I tools/stampa_cut.py ASSETS PART"""

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from twin.fat import overhang_point  # noqa: E402
from twin.outer import outer  # noqa: E402
from twin.decomp import convex_pieces  # noqa: E402
from twin.planes import cut_planes  # noqa: E402


def main() -> None:
    d, name = sys.argv[1], sys.argv[2]
    z = np.load(f"{d}/collision.npz", allow_pickle=True)
    cat = {p["name"]: p["id"] for p in json.load(open(f"{d}/catalog.json"))["parts"]}
    i = list(z["ids"]).index(cat[name])
    V = z["V"][z["voff"][i]:z["voff"][i + 1]]
    F = z["F"][z["foff"][i]:z["foff"][i + 1]].copy()
    R = z["reversed"][z["foff"][i]:z["foff"][i + 1]]
    F[R] = F[R][:, ::-1]
    pieces = cut_planes({"p": (V, F, 0.1)}, {"p": convex_pieces(V, F)}, 0.1)["p"]
    worst = max(overhang_point(outer(p, 0.2, 0.1), V, F)[0] for p in pieces)
    print(f"{name}: {len(pieces)} pieces after the cuts, worst outside overhang {worst:.3f} mm", flush=True)


if __name__ == "__main__":
    main()
