"""Stamp A axis cuts (untracked): the clamp's steps cut (twin/cuts.py steps) along each principal axis of the part: the pieces
and the grown proxies' overhang. Usage: uv run python -I tools/stampa_axiscut.py ASSETS PART"""

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from twin.cuts import steps  # noqa: E402
from twin.fat import overhang  # noqa: E402
from twin.outer import outer  # noqa: E402
from twin.proxies import PAD, TOL  # noqa: E402


def main() -> None:
    d, name = sys.argv[1], sys.argv[2]
    z = np.load(f"{d}/collision.npz", allow_pickle=True)
    cat = {p["name"]: p["id"] for p in json.load(open(f"{d}/catalog.json"))["parts"]}
    i = list(z["ids"]).index(cat[name])
    V = z["V"][z["voff"][i]:z["voff"][i + 1]]
    F = z["F"][z["foff"][i]:z["foff"][i + 1]].copy()
    R = z["reversed"][z["foff"][i]:z["foff"][i + 1]]
    F[R] = F[R][:, ::-1]
    axes = np.linalg.svd(V - V.mean(axis=0), full_matrices=False)[2]
    for k, w in enumerate(axes):
        cut = steps(V, F, w)
        grown = [outer(piece, PAD + TOL, TOL) for piece in cut]
        over = max(overhang(g, V, F) for g in grown)
        print(f"{name} steps along principal axis {k} {np.round(w, 3).tolist()}: {len(cut)} pieces, overhang {over:.3f} mm "
              f"(gate {PAD + TOL:.2f})", flush=True)


if __name__ == "__main__":
    main()
