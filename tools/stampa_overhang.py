"""Stamp A overhang sweep (untracked): for one part, CoACD's convex pieces at several concavity thresholds and piece caps:
the piece count, the grown proxies' overhang (directed Hausdorff to the part, twin/fat.py) and the wall time.
Usage: uv run python -I tools/stampa_overhang.py ASSETS_DIR PART_NAME"""

import json
import sys
import time
from pathlib import Path

import coacd
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from twin.decomp import SEED  # noqa: E402
from twin.fat import overhang  # noqa: E402
from twin.outer import outer  # noqa: E402
from twin.proxies import PAD, TOL  # noqa: E402

SETTINGS = [(0.02, 48, 2000, 'off'), (0.01, 96, 2000, 'off'), (0.005, 96, 2000, 'off'), (0.0025, -1, 2000, 'off'), (0.02, -1, 2000, 'off'), (0.02, 48, 2000, 'auto')]


def main() -> None:
    d, name = sys.argv[1], sys.argv[2]
    z = np.load(f"{d}/collision.npz", allow_pickle=True)
    cat = {p["name"]: p["id"] for p in json.load(open(f"{d}/catalog.json"))["parts"]}
    i = list(z["ids"]).index(cat[name])
    V = z["V"][z["voff"][i]:z["voff"][i + 1]]
    F = z["F"][z["foff"][i]:z["foff"][i + 1]].copy()
    R = z["reversed"][z["foff"][i]:z["foff"][i + 1]]
    F[R] = F[R][:, ::-1]
    for thr, cap, res, pre in SETTINGS:
        t0 = time.time()
        parts = coacd.run_coacd(coacd.Mesh(V.astype(float), F.astype(int)), threshold=thr, max_convex_hull=cap, resolution=res, preprocess_mode=pre, seed=SEED)
        pieces = [np.asarray(v, float) for v, _ in parts]
        grown = [outer(p, PAD + TOL, TOL) for p in pieces]
        over = max(overhang(g, V, F) for g in grown)
        print(f"{name} thr {thr} cap {cap} res {res} pre {pre}: {len(pieces)} pieces, overhang {over:.3f} mm (gate {PAD + TOL:.2f}), "
              f"{time.time() - t0:.0f} s", flush=True)


if __name__ == "__main__":
    main()
