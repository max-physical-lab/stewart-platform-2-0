"""Stamp A localisation (diagnostic): for each clamp_b x clamp_b row of the probe (60 N drag, t 0.370 s, the j26 pose), the
deepest proxy-proxy overlap, the piece of each proxy that holds it, each piece's outside overhang to its own part within 3 mm
of the contact, and whether that piece is a plane-cut side or an uncut decomposition piece.
Pieces: the build's path (uncut batch, cut_planes) on the assets' collision meshes (CAD mm), placed by the walker's pose.
Overlap: the separating-axis depth over both pieces' facet normals (exact for convex polytopes when the minimising axis is a facet
normal; a lower bound otherwise). Usage: uv run python -I tools/stampa_local.py"""

import json
import sys
from pathlib import Path

import numpy as np
import trimesh
from scipy.spatial import ConvexHull

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from balance.collapse import drag  # noqa: E402
from balance.contacts import DRAG_N  # noqa: E402
from balance.plant import ASSETS  # noqa: E402
from balance.through import samples  # noqa: E402
from space.trajectory import Walker  # noqa: E402
from twin.decomp import MAX_PIECES, convex_pieces_many  # noqa: E402
from twin.fat import surface_points  # noqa: E402
from twin.outer import outer  # noqa: E402
from twin.planes import cut_planes  # noqa: E402
from twin.proxies import PAD, TOL  # noqa: E402

ROWS = [("legs/leg_4/crank_yoke/clamp_b", "legs/leg_5/crank_yoke/clamp_b", (50.0, 86.6), (-0.87, 0.5)),
        ("legs/leg_0/crank_yoke/clamp_b", "legs/leg_1/crank_yoke/clamp_b", (-100.0, 0.0), (0.0, -1.0)),
        ("legs/leg_2/crank_yoke/clamp_b", "legs/leg_3/crank_yoke/clamp_b", (50.0, -86.6), (0.87, 0.5))]
T = 0.37
LOCAL = 3.0  # mm around the contact where the overhang is read


def sat_depth(A: np.ndarray, B: np.ndarray) -> tuple[float, np.ndarray]:
    """Penetration depth (mm, > 0 overlapping) of two convex point sets over their facet normals, and the contact point."""
    axes = np.vstack([ConvexHull(X).equations[:, :3] for X in (A, B)])
    pa, pb = A @ axes.T, B @ axes.T  # n_axes columns: projections
    overlap = np.minimum(pa.max(0), pb.max(0)) - np.maximum(pa.min(0), pb.min(0))
    k = int(np.argmin(overlap))
    n = axes[k]
    a_top = A[int(np.argmax(A @ n))]
    b_bot = B[int(np.argmin(B @ n))]
    return float(overlap[k]), 0.5 * (a_top + b_bot)


def local_overhang(grown: np.ndarray, V: np.ndarray, F: np.ndarray, pc: np.ndarray) -> float:
    """The grown piece's outside overhang to its part within LOCAL mm of pc (CAD frame): the farthest surface sample of the
    piece that lies outside the part, from the part's surface (the restriction of twin/fat.py overhang)."""
    mesh = trimesh.Trimesh(V, F)
    hull = ConvexHull(grown)
    s = surface_points(grown, hull.simplices)
    s = s[np.linalg.norm(s - pc, axis=1) <= LOCAL]
    s = s[~mesh.contains(s)] if len(s) else s
    if len(s) == 0:
        return 0.0
    _, dist, _ = trimesh.proximity.closest_point(mesh, s)
    return float(dist.max())


def part_pieces(V: np.ndarray, F: np.ndarray) -> tuple[list[np.ndarray], list[np.ndarray], bool]:
    """(grown pieces, uncut pieces, cut?) of one part by the build's path."""
    uncut = convex_pieces_many([(V, F, MAX_PIECES)])[0]
    cut = cut_planes({"p": (V, F, TOL)}, {"p": uncut}, PAD)["p"]
    return [outer(p, PAD + TOL, TOL) for p in cut], uncut, cut is not uncut


def main() -> None:
    xml = ASSETS / "stewart.xml"
    rig = json.loads((ASSETS / "rig.json").read_text())
    walker = Walker()
    C = walker.C
    names = list(C.names)
    ids = {e["name"]: e["id"] for e in json.loads((ASSETS / "catalog.json").read_text())["parts"]}
    z = np.load(ASSETS / "collision.npz", allow_pickle=True)

    def mesh_of(nm: str):
        i = list(z["ids"]).index(ids[nm])
        V = z["V"][z["voff"][i]:z["voff"][i + 1]].astype(float)
        F = z["F"][z["foff"][i]:z["foff"][i + 1]].copy()
        R = z["reversed"][z["foff"][i]:z["foff"][i + 1]]
        F[R] = F[R][:, ::-1]
        return V, F

    for a, b, point, u in ROWS:
        plant, f = drag(xml, point, DRAG_N * np.r_[u, 0.0], T + 0.05, T + 0.05)
        smp = samples(plant.m, rig, f)
        k = int(np.argmin(np.abs(np.asarray(f.t) - T)))
        st = walker.joints(smp[k]["pose"], np.asarray(smp[k]["joints"], float))
        R, t = C.placed(st)
        pieces = {}
        for nm in (a, b):
            V, F = mesh_of(nm)
            pieces[nm] = (V, F, *part_pieces(V, F))
        world = {nm: [g @ R[names.index(nm)].T + t[names.index(nm)] for g in pieces[nm][2]] for nm in (a, b)}
        best = (0.0, None)
        for ia_, pa in enumerate(world[a]):
            for ib_, pb in enumerate(world[b]):
                d, pc = sat_depth(pa, pb)
                if d > best[0]:
                    best = (d, (ia_, ib_, pc))
        print(f"== {a} x {b} | t {f.t[k]:.3f} | pieces {len(pieces[a][2])} / {len(pieces[b][2])} | "
              f"cut {pieces[a][4]} / {pieces[b][4]}", flush=True)
        if best[1] is None:
            print("  no proxy-proxy overlap", flush=True)
            continue
        ia_, ib_, pc_world = best[1][0], best[1][1], best[1][2]
        print(f"  deepest proxy-proxy overlap {best[0]:.3f} mm at world {np.round(pc_world, 2).tolist()} "
              f"({a} piece {ia_}, {b} piece {ib_})", flush=True)
        for nm, idx in ((a, ia_), (b, ib_)):
            V, F, grown, uncut, cut_ = pieces[nm]
            i = names.index(nm)
            pc_cad = (pc_world - t[i]) @ R[i]  # world -> CAD of this part
            over_local = local_overhang(grown[idx], V, F, pc_cad)
            hull_over = max((local_overhang(g, V, F, pc_cad) for g in grown), default=0.0)
            origin = "plane-cut side" if cut_ else "uncut decomposition piece"
            print(f"  {nm} piece {idx} ({origin}, {len(grown)} pieces): local outside overhang {over_local:.3f} mm "
                  f"within {LOCAL} mm; the part's worst local overhang {hull_over:.3f} mm", flush=True)


if __name__ == "__main__":
    main()
