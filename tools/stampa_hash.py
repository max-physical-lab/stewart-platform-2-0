"""Stamp A piece-set hash (untracked-style diagnostic): the convex pieces of one planes part as a sha256, so the old serial
cut (twin/planes.cut_pieces, cf04c75a) and the batched one (twin/planes.cut_planes) can be compared on the same machine.
Usage: uv run python -I tools/stampa_hash.py REPO_ROOT ASSETS_DIR PART_NAME   (pad = tol = 0.1, as tools/stampa_cut.py)"""

import hashlib
import json
import sys

import numpy as np


def main() -> None:
    root, d, name = sys.argv[1], sys.argv[2], sys.argv[3]
    sys.path.insert(0, root)
    from twin import planes  # noqa: PLC0415
    from twin.decomp import convex_pieces  # noqa: PLC0415

    z = np.load(f"{d}/collision.npz", allow_pickle=True)
    cat = {p["name"]: p["id"] for p in json.load(open(f"{d}/catalog.json"))["parts"]}
    i = list(z["ids"]).index(cat[name])
    V = z["V"][z["voff"][i]:z["voff"][i + 1]]
    F = z["F"][z["foff"][i]:z["foff"][i + 1]].copy()
    R = z["reversed"][z["foff"][i]:z["foff"][i + 1]]
    F[R] = F[R][:, ::-1]
    if hasattr(planes, "cut_planes"):
        pieces = planes.cut_planes({"p": (V, F, 0.1)}, {"p": convex_pieces(V, F)}, 0.1)["p"]
    else:
        pieces = planes.cut_pieces(V, F, 0.1, 0.1)
    h = hashlib.sha256()
    for p in pieces:
        h.update(np.ascontiguousarray(p, float).tobytes())
    print(f"{name}: {len(pieces)} pieces, sha256 {h.hexdigest()}", flush=True)


if __name__ == "__main__":  # the pool's workers re-import this module under spawn (macOS)
    main()
