"""Stamp A pose check (diagnostic): the three clamp_b x clamp_b rows of the probe (60 N drag, t 0.37 s) at their placement:
the walker's mesh depth (space/depth.py, as the probe prints it) and an independent penetration of the two watertight meshes
(trimesh: surface samples of each inside the other, the distance to its surface). Usage: uv run python -I tools/stampa_pose.py"""

import json
import sys
from pathlib import Path

import numpy as np
import trimesh

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from balance.collapse import drag  # noqa: E402
from balance.contacts import DRAG_N  # noqa: E402
from balance.plant import ASSETS  # noqa: E402
from balance.through import samples  # noqa: E402
from space.trajectory import Walker  # noqa: E402
from twin.fat import surface_points  # noqa: E402

ROWS = [("legs/leg_4/crank_yoke/clamp_b", "legs/leg_5/crank_yoke/clamp_b", (50.0, 86.6), (-0.87, 0.5)),
        ("legs/leg_0/crank_yoke/clamp_b", "legs/leg_1/crank_yoke/clamp_b", (-100.0, 0.0), (0.0, -1.0)),
        ("legs/leg_2/crank_yoke/clamp_b", "legs/leg_3/crank_yoke/clamp_b", (50.0, -86.6), (0.87, 0.5))]
T = 0.37


def inside_depth(pts_a: np.ndarray, mesh_b: trimesh.Trimesh) -> float:
    """The deepest of pts_a inside mesh_b: its distance to mesh_b's surface (mm, 0 when none is inside)."""
    inside = pts_a[mesh_b.contains(pts_a)]
    if len(inside) == 0:
        return 0.0
    _, dist, _ = trimesh.proximity.closest_point(mesh_b, inside)
    return float(dist.max())


def main() -> None:
    xml = ASSETS / "stewart.xml"
    rig = json.loads((ASSETS / "rig.json").read_text())
    walker = Walker()
    C = walker.C
    names = list(C.names)
    for a, b, point, u in ROWS:
        plant, f = drag(xml, point, DRAG_N * np.r_[u, 0.0], T + 0.05, T + 0.05)
        smp = samples(plant.m, rig, f)
        k = int(np.argmin(np.abs(np.asarray(f.t) - T)))
        st = walker.joints(smp[k]["pose"], np.asarray(smp[k]["joints"], float))
        walker_d = float(C.depth(st, a, b))
        R, t = C.placed(st)
        ia, ib = names.index(a), names.index(b)
        meshes = []
        for i in (ia, ib):
            V = np.asarray(C.parts[i]["V"], float)
            F = np.asarray(C.parts[i]["F"], int)
            meshes.append((V @ R[i].T + t[i], F))
        ma, mb = (trimesh.Trimesh(v, f_, process=True) for v, f_ in meshes)
        sa = surface_points(meshes[0][0], meshes[0][1])
        sb = surface_points(meshes[1][0], meshes[1][1])
        pen = max(inside_depth(sa, mb), inside_depth(sb, ma))
        print(f"{a} x {b} | t {f.t[k]:.3f} | walker d {-walker_d:.4f} mm (probe) | trimesh penetration {pen:.4f} mm | "
              f"watertight {ma.is_watertight} {mb.is_watertight} | volume {ma.volume:.0f} {mb.volume:.0f}", flush=True)


if __name__ == "__main__":
    main()
