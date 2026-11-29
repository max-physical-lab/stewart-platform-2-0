"""Stamp A decomposition bench (untracked): the 12 crank_yoke clamps (clamp_a and clamp_b, 6 legs) through
twin/decomp.convex_pieces_many: cold cache (pool), warm cache (disk), and whether the warm pieces are byte-identical to
the cold ones. Usage: uv run python -I tools/stampa_decompbench.py ASSETS_DIR"""

import json
import os
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
cache = tempfile.mkdtemp(prefix="decomp-bench-")
os.environ["SP2_DECOMP_CACHE"] = cache  # before twin.decomp reads it: a fresh cache for the cold run
from twin import decomp  # noqa: E402


def mesh_inputs(d: str) -> list:
    z = np.load(f"{d}/collision.npz", allow_pickle=True)
    cat = {p["name"]: p["id"] for p in json.load(open(f"{d}/catalog.json"))["parts"]}
    out = []
    for leg in range(6):
        for part in ("clamp_a", "clamp_b"):
            i = list(z["ids"]).index(cat[f"legs/leg_{leg}/crank_yoke/{part}"])
            V = z["V"][z["voff"][i]:z["voff"][i + 1]]
            F = z["F"][z["foff"][i]:z["foff"][i + 1]].copy()
            R = z["reversed"][z["foff"][i]:z["foff"][i + 1]]
            F[R] = F[R][:, ::-1]
            out.append((V, F, 48))
    return out


def main() -> None:
    ins = mesh_inputs(sys.argv[1])
    t0 = time.time()
    cold = decomp.convex_pieces_many(ins)
    t_cold = time.time() - t0
    t0 = time.time()
    warm = decomp.convex_pieces_many(ins)
    t_warm = time.time() - t0
    same = all(len(a) == len(b) and all(np.array_equal(x, y) for x, y in zip(a, b)) for a, b in zip(cold, warm))
    print(f"12 clamps: cold {t_cold:.1f} s (pool of {min(len(ins), os.cpu_count() or 1)}), warm {t_warm:.2f} s, "
          f"pieces per part {sorted({len(c) for c in cold})}, warm == cold bytewise: {same}")


if __name__ == "__main__":
    main()
