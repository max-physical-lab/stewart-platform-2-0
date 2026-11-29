"""Stamp A side audit (diagnostic): one planes part, its worst-spike plane cuts, and every closed side the cut keeps or drops
(volume, watertight, faces before/after the clean-up). Usage: uv run python -I tools/stampa_side.py ASSETS PART"""

import json
import sys
from pathlib import Path

import numpy as np
import trimesh

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from twin.decomp import convex_pieces  # noqa: E402
from twin.fat import overhang_point  # noqa: E402
from twin.outer import outer  # noqa: E402
from twin.planes import CUTS, pick_planes  # noqa: E402


def main() -> None:
    d, name = sys.argv[1], sys.argv[2]
    z = np.load(f"{d}/collision.npz", allow_pickle=True)
    cat = {p["name"]: p["id"] for p in json.load(open(f"{d}/catalog.json"))["parts"]}
    i = list(z["ids"]).index(cat[name])
    V = z["V"][z["voff"][i]:z["voff"][i + 1]].astype(float)
    F = z["F"][z["foff"][i]:z["foff"][i + 1]].copy()
    R = z["reversed"][z["foff"][i]:z["foff"][i + 1]]
    F[R] = F[R][:, ::-1]
    m = trimesh.Trimesh(V, F)
    print(f"{name}: mesh vol {m.volume:.1f} watertight {m.is_watertight} faces {len(F)}", flush=True)
    pieces = convex_pieces(V, F)
    worst, spike = 0.0, None
    for p in pieces:
        over, at = overhang_point(outer(p, 0.2, 0.1), V, F)
        if over > worst:
            worst, spike = over, at
    print(f"uncut: {len(pieces)} pieces, worst overhang {worst:.3f} at {spike}", flush=True)
    if spike is None:
        return
    planes = pick_planes(V, F, spike, CUTS)
    for o, n in planes:
        print(f"plane origin {np.round(o, 3).tolist()} normal {np.round(n, 3).tolist()}", flush=True)
    meshes = [(V, F)]
    for o, n in planes:
        out = []
        for v, f in meshes:
            mm = trimesh.Trimesh(v, f)
            for sgn in (1.0, -1.0):
                h = trimesh.intersections.slice_mesh_plane(mm, sgn * n, o, cap=True)
                if h is None or len(h.faces) == 0:
                    print(f"  side {sgn:+.0f}: empty", flush=True)
                    continue
                raw = trimesh.Trimesh(h.vertices, h.faces)
                faces0 = len(raw.faces)
                raw.update_faces(raw.nondegenerate_faces())
                raw.update_faces(raw.unique_faces())
                raw.fix_normals()
                keep = raw.is_watertight and raw.volume > 1.0
                print(f"  side {sgn:+.0f}: faces {faces0} -> {len(raw.faces)}, watertight {raw.is_watertight}, "
                      f"vol {raw.volume:.1f}, {'kept' if keep else 'DROPPED'}", flush=True)
                if keep:
                    out.append((np.asarray(raw.vertices), np.asarray(raw.faces)))
        meshes = out
    print(f"sides kept: {len(meshes)}", flush=True)


if __name__ == "__main__":
    main()
