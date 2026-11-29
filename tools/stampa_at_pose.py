"""Stamp A static contacts at the probe's poses (diagnostic): no stepping. For each clamp_b x clamp_b row of the probe (pose at
t 0.370 s), qpos from the walker IK (plate free joint from the pose, each leg's chain joints from the IK), mj_forward, then
the clamp_b proxies' contacts (MuJoCo's d.contact: pieces, depth, point), the equality (connect) residual, and each piece's
outside overhang to its own part within 3 mm of the contact (CAD frame, the walker's placement of the part).
Usage: uv run python -I tools/stampa_at_pose.py   (ASSETS = the model to read: the j26 products for the j26 contacts)"""

import json
import sys
from pathlib import Path

import mujoco
import numpy as np
import trimesh
from scipy.spatial import ConvexHull
from scipy.spatial.transform import Rotation

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from balance.kin import pose_rotation  # noqa: E402
from balance.plant import ASSETS, MM  # noqa: E402
from balance.through import pieces  # noqa: E402
from space.trajectory import Walker  # noqa: E402
from twin.fat import surface_points  # noqa: E402
from twin.proxies import covering  # noqa: E402

ROWS = [("legs/leg_4/crank_yoke/clamp_b", "legs/leg_5/crank_yoke/clamp_b", [-102.15, 22.65, -44.46, -12.31, 1.88, 36.13]),
        ("legs/leg_0/crank_yoke/clamp_b", "legs/leg_1/crank_yoke/clamp_b", [29.06, -98.89, -43.17, 5.28, -11.96, 36.35]),
        ("legs/leg_2/crank_yoke/clamp_b", "legs/leg_3/crank_yoke/clamp_b", [67.59, 86.1, -47.16, 6.52, 7.15, 35.01])]
LOCAL = 3.0  # mm


def qpos_at(m, rig: dict, pose: np.ndarray, joints: np.ndarray) -> np.ndarray:
    """MuJoCo qpos at a pose: the plate's free joint (origin = center + pose translation, R = pose_rotation), each leg's chain
    joints as samples() reads them (balance/through.py)."""
    q = np.zeros(m.nq)
    pb = m.body("plate").id
    jadr = m.body_jntadr[pb]
    assert m.jnt_type[jadr] == mujoco.mjtJoint.mjJNT_FREE, "the plate is not a free joint"
    a = m.jnt_qposadr[jadr]
    center = np.asarray(rig["platform"]["center"], float)
    q[a:a + 3] = (center + pose[:3]) * MM
    qx, qy, qz, qw = Rotation.from_matrix(pose_rotation(*pose[3:])).as_quat()
    q[a + 3:a + 7] = [qw, qx, qy, qz]
    for i in range(len(rig["legs"])):
        for k, j in enumerate(rig["chain"]):
            q[m.jnt_qposadr[m.joint(f"{j}{i}").id]] = joints[i][k]
    return q


def connect_residual(m, d) -> float:
    """Largest connect-equality residual (mm) at d: the two anchors' world points."""
    worst = 0.0
    for e in range(m.neq):
        if m.eq_type[e] != mujoco.mjtEq.mjEQ_CONNECT or not d.eq_active[e]:
            continue
        b1, b2 = m.eq_obj1id[e], m.eq_obj2id[e]
        p1 = d.xpos[b1] + d.xmat[b1].reshape(3, 3) @ m.eq_data[e, 0:3]
        p2 = d.xpos[b2] + d.xmat[b2].reshape(3, 3) @ m.eq_data[e, 3:6]
        worst = max(worst, float(np.linalg.norm(p1 - p2)) / MM)
    return worst


def local_overhang(grown_cad: np.ndarray, V: np.ndarray, F: np.ndarray, pc: np.ndarray) -> float:
    """The grown piece's outside overhang to its part within LOCAL mm of pc (CAD frame)."""
    mesh = trimesh.Trimesh(V, F)
    s = surface_points(grown_cad, ConvexHull(grown_cad).simplices)
    s = s[np.linalg.norm(s - pc, axis=1) <= LOCAL]
    s = s[~mesh.contains(s)] if len(s) else s
    if len(s) == 0:
        return 0.0
    return float(trimesh.proximity.closest_point(mesh, s)[1].max())


def main() -> None:
    xml = ASSETS / "stewart.xml"
    rig = json.loads((ASSETS / "rig.json").read_text())
    m = mujoco.MjModel.from_xml_path(str(xml))
    d = mujoco.MjData(m)
    walker = Walker()
    C = walker.C
    names = list(C.names)
    mnames = [m.geom(i).name for i in range(m.ngeom)]
    for a, b, pose_l in ROWS:
        pose = np.asarray(pose_l, float)
        ik = walker.P.solve(pose)
        joints = np.asarray(ik.q, float)
        d.qpos[:] = qpos_at(m, rig, pose, joints)
        mujoco.mj_forward(m, d)
        pa, pb = covering(a), covering(b)
        assert pa is not None and pb is not None
        ga, gb = set(pieces(pa, mnames)), set(pieces(pb, mnames))
        contacts = []
        for c in d.contact[:d.ncon]:
            n1, n2 = m.geom(c.geom1).name, m.geom(c.geom2).name
            if (n1 in ga and n2 in gb) or (n1 in gb and n2 in ga):
                contacts.append((c.dist / MM, n1, n2, c.pos / MM))
        resid = connect_residual(m, d)
        st0 = walker.joints(pose, joints)
        R0, t0 = C.placed(st0)
        i0 = names.index(a)
        cad_c = (np.asarray(C.parts[i0]["V"], float) @ R0[i0].T + t0[i0]).mean(axis=0)
        gids = [m.geom(g).id for g in ga]
        mj_c = np.mean([d.geom_xpos[g] / MM for g in gids], axis=0)
        print(f"  frame check: neq {m.neq} | part centroid walker {np.round(cad_c, 2).tolist()} vs MuJoCo proxies {np.round(mj_c, 2).tolist()}", flush=True)
        print(f"== {a} x {b} | pose {pose_l} | proxy contacts {len(contacts)} | connect residual {resid:.3f} mm", flush=True)
        if not contacts:
            continue
        dist, n1, n2, pc = min(contacts, key=lambda c: c[0])
        st = walker.joints(pose, joints)
        R, t = C.placed(st)
        print(f"  deepest {dist:.3f} mm: {n1} x {n2} at world {np.round(pc, 2).tolist()}", flush=True)
        for nm, gn in ((a, n1), (b, n2)):
            i = names.index(nm)
            V = np.asarray(C.parts[i]["V"], float)
            F = np.asarray(C.parts[i]["F"], int)
            gid = m.geom(gn).id
            mid = m.geom_dataid[gid]
            va, vn = m.mesh_vertadr[mid], m.mesh_vertnum[mid]
            world = m.mesh_vert[va:va + vn] / MM
            world = world @ d.geom_xmat[gid].reshape(3, 3).T / 1.0 + d.geom_xpos[gid] / MM
            grown_cad = (world - t[i]) @ R[i]
            pc_cad = (pc - t[i]) @ R[i]
            over = local_overhang(grown_cad, V, F, pc_cad)
            print(f"  {nm} piece {gn}: local outside overhang {over:.3f} mm within {LOCAL} mm of the contact", flush=True)


if __name__ == "__main__":
    main()
