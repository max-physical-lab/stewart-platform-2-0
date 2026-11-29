"""Stamp A cut-side clean-up check (diagnostic): for each planes-class part, the spike's two cut planes through twin/planes, and
each closed-side candidate before and after the clean-up (twin/planes._clean): watertight, volume, degenerate and duplicate
face counts. Shows which clean-up step opens a side. Usage: uv run python -I tools/stampa_clean.py ASSETS"""

import json
import sys
from pathlib import Path

import numpy as np
import trimesh

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from twin.decomp import MAX_PIECES, convex_pieces_many  # noqa: E402
from twin.fat import overhang_point  # noqa: E402
from twin.outer import outer  # noqa: E402
from twin.planes import CUTS, _side, pick_planes  # noqa: E402
from twin.proxies import PAD, TOL  # noqa: E402


def names() -> list[str]:
    return [f"legs/leg_{i}/{w}" for i in range(6) for w in ("crank_yoke/clamp_a", "crank_yoke/clamp_b",
                                                              "rod_yoke/clamp_a", "rod_yoke/clamp_b")]


def main() -> None:
    d = sys.argv[1]
    z = np.load(f"{d}/collision.npz", allow_pickle=True)
    cat = {p["name"]: p["id"] for p in json.load(open(f"{d}/catalog.json"))["parts"]}
    for nm in sys.argv[2:] or names():
        i = list(z["ids"]).index(cat[nm])
        V = z["V"][z["voff"][i]:z["voff"][i + 1]].astype(float)
        F = z["F"][z["foff"][i]:z["foff"][i + 1]].copy()
        R = z["reversed"][z["foff"][i]:z["foff"][i + 1]]
        F[R] = F[R][:, ::-1]
        uncut = convex_pieces_many([(V, F, MAX_PIECES)])[0]
        worst, spike = 0.0, None
        for p in uncut:
            over, at = overhang_point(outer(p, PAD + TOL, TOL), V, F)
            if over > worst:
                worst, spike = over, at
        if spike is None:
            print(f"{nm}: no spike", flush=True)
            continue
        m0 = trimesh.Trimesh(V, F)
        for o, n in pick_planes(V, F, spike, CUTS)[:1]:  # the first wall: the halves the build starts from
            for sgn in (1.0, -1.0):
                h = _side(m0, sgn * n, o)
                if len(h.faces) == 0 or h.volume <= 1.0:
                    print(f"{nm} side {sgn:+.0f}: empty", flush=True)
                    continue
                raw = trimesh.Trimesh(h.vertices, h.faces)
                deg = int((raw.area_faces < 1e-12).sum())
                dup = len(raw.faces) - len(raw.unique_faces()) if len(raw.faces) else 0
                c = trimesh.Trimesh(raw.vertices, raw.faces)
                c.update_faces(c.nondegenerate_faces())
                c.update_faces(c.unique_faces())
                c.fix_normals()
                print(f"{nm} side {sgn:+.0f}: raw wt {raw.is_watertight} vol {raw.volume:.0f} degenerate {deg} dup {dup} | "
                      f"cleaned wt {c.is_watertight} vol {c.volume:.0f}", flush=True)


if __name__ == "__main__":
    main()
