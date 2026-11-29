"""Stamp A class check (diagnostic): the planes class (crank_yoke and rod_yoke clamps, every leg) through the build's own path,
on the assets' collision meshes: the uncut batch, cut_planes (one batch for the halves), then each cut piece's grown proxy:
its overhang (twin/fat.py overhang) and the mesh's coverage (twin/fat.py uncovered). Prints one row per part.
Usage: uv run python -I tools/stampa_class.py ASSETS"""

import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from twin.decomp import MAX_PIECES, convex_pieces_many  # noqa: E402
from twin.fat import overhang, uncovered  # noqa: E402
from twin.outer import outer  # noqa: E402
from twin.planes import cut_planes  # noqa: E402
from twin.proxies import PAD, TOL  # noqa: E402


def names() -> list[str]:
    return [f"legs/leg_{i}/{w}" for i in range(6) for w in ("crank_yoke/clamp_a", "crank_yoke/clamp_b",
                                                              "rod_yoke/clamp_a", "rod_yoke/clamp_b")]


def main() -> None:
    d = sys.argv[1]
    z = np.load(f"{d}/collision.npz", allow_pickle=True)
    cat = {p["name"]: p["id"] for p in json.load(open(f"{d}/catalog.json"))["parts"]}
    parts = {}
    for nm in sys.argv[2:] or names():
        i = list(z["ids"]).index(cat[nm])
        V = z["V"][z["voff"][i]:z["voff"][i + 1]].astype(float)
        F = z["F"][z["foff"][i]:z["foff"][i + 1]].copy()
        R = z["reversed"][z["foff"][i]:z["foff"][i + 1]]
        F[R] = F[R][:, ::-1]
        parts[nm] = (V, F)
    t0 = time.time()
    uncut = dict(zip(parts, convex_pieces_many([(V, F, MAX_PIECES) for V, F in parts.values()])))
    print(f"uncut batch: {time.time() - t0:.0f} s", flush=True)
    t1 = time.time()
    cut = cut_planes({nm: (V, F, TOL) for nm, (V, F) in parts.items()}, uncut, PAD)
    print(f"cut batch: {time.time() - t1:.0f} s", flush=True)
    for nm, (V, F) in parts.items():
        grown = [outer(p, PAD + TOL, TOL) for p in cut[nm]]
        over = max(overhang(g, V, F) for g in grown)
        cover = uncovered(grown, V, F)
        print(f"{nm}: uncut {len(uncut[nm])} cut {len(cut[nm])} pieces, overhang {over:.3f} mm, uncovered {cover:.4f} mm"
              f"{'  COVER FAIL' if cover > 1e-9 else ''}", flush=True)


if __name__ == "__main__":
    main()
