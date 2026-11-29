"""Stamp A transient (untracked): the leg-1 plate_lower × rod_yoke/clamp_a pair over the j10 drag (60 N at [-100, 0] toward
[0, -1]), sample by sample: the mesh signed distance (twin/space.py report on the real meshes, d < 0 penetrating) and the
proxy gap (balance/through.py held). Prints a series, the mesh-distance peak and its time, and at the peak: the platform
pose, the cranks, the loops' opening (equality violation), and m_eff along the contact normal.
Usage: uv run python -I tools/stampa_transient.py [T_MAX_S]"""

import sys
from pathlib import Path

import mujoco
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from balance.collapse import drag  # noqa: E402
from balance.contacts import DRAG_N  # noqa: E402
from balance.plant import ASSETS, Plant  # noqa: E402
from balance.through import held  # noqa: E402
from twin.proxies import covering  # noqa: E402
from twin.space import Space  # noqa: E402

A, B = "legs/leg_1/mount/plate_lower", "legs/leg_1/rod_yoke/clamp_a"
POINT, U = np.array([-100.0, 0.0]), np.array([0.0, -1.0])


def m_eff(m, d, pa: str, pb: str) -> float:
    """1/(J M^-1 J^T) along the first contact's normal between the two proxies (mj_jac, mj_solveM)."""
    for c in range(d.ncon):
        con = d.contact[c]
        g1, g2 = m.geom(con.geom1).name, m.geom(con.geom2).name
        if {g1.rsplit(".", 1)[0], g2.rsplit(".", 1)[0]} != {pa, pb}:
            continue
        n = con.frame[:3]
        Jn = np.zeros(m.nv)
        for g in (con.geom1, con.geom2):
            jp, jr = np.zeros((3, m.nv)), np.zeros((3, m.nv))
            mujoco.mj_jac(m, d, jp, jr, con.pos, m.geom_bodyid[g])
            Jn += (1.0 if g == con.geom1 else -1.0) * (n @ jp)
        x = np.zeros((1, m.nv))  # mj_solveM takes (n, nv): one row, x = M^-1 J^T
        mujoco.mj_solveM(m, d, x, Jn.reshape(1, -1).copy())
        return 1.0 / float(Jn @ x[0])
    return float("nan")


def mesh_d(space: Space, pose) -> float:
    """The pair's mesh signed distance at `pose` (mm, < 0 penetrating) from the collider's own check at a 20 mm margin:
    Space.report lists only pairs inside its 1.5 mm margin, so a distance beyond that reads absent there, not nan.
    inf: beyond 20 mm. Raises on a non-finite distance (never a silent nan)."""
    sp = space.srv.space
    coll = sp.collider
    assert coll is not None  # the engine builds the full space (twin/space.py report asserts it too)
    with space.srv.lock:
        r = space._platform().solve(pose)
        if not r.ok:
            raise RuntimeError(f"pose {pose} does not close: the platform cannot be there")
        st = coll.placement.pose_state(r)
        rep = coll.check(st, margin=20.0)
        for c in rep["collisions"]:
            if {c["a"], c["b"]} == {A, B}:
                d = -float(coll.depth(st, c["a"], c["b"]))
                if not np.isfinite(d):
                    raise RuntimeError(f"non-finite mesh distance for {A} x {B} at {pose}")
                return d
        for n in rep["near"]:
            if {n["a"], n["b"]} == {A, B}:
                d = float(n["d"])
                if not np.isfinite(d):
                    raise RuntimeError(f"non-finite mesh distance for {A} x {B} at {pose}")
                return d
    return float("inf")


def main() -> None:
    t_max = float(sys.argv[1]) if len(sys.argv) > 1 else 1.0
    pa, pb = covering(A), covering(B)
    assert pa and pb  # both parts have proxies (twin/proxies.py)
    xml = ASSETS / "stewart.xml"
    _, f = drag(xml, POINT, DRAG_N * np.r_[U, 0.0], t_max, t_max)
    plant = Plant(ball=None, xml=xml, powered=False, surveyed=False)
    m, d = plant.m, plant.d
    space = Space()
    try:
        rows = []
        for k in range(len(f.t)):
            mesh = mesh_d(space, f.poses[k])
            gap = held(m, d, f.qpos[k], pa, pb)
            rows.append((float(f.t[k]), mesh, np.nan if gap is None else gap, k))
            if k % 20 == 0:
                print(f"t {f.t[k]:.3f} s  mesh d {mesh:.3f} mm (inf: beyond 20 mm)  proxy gap {rows[-1][2]:.3f} mm", flush=True)
    finally:
        space.close()
    finite = [r for r in rows if not np.isnan(r[1])]
    if not finite:
        print("mesh never within the report's margin: no mesh contact at any sample")
        return
    t_pk, mesh_pk, _, k = min(finite, key=lambda r: r[1])
    print(f"peak: mesh d {mesh_pk:.3f} mm at t {t_pk:.3f} s (min over {len(finite)} samples in the margin)")
    print(f"at the peak: platform pose {np.round(f.poses[k], 3).tolist()}, cranks {np.round(f.cranks[k], 3).tolist()}, "
          f"loops open {float(f.gaps[k]):.4f} mm")
    qk = np.asarray(f.qpos[k], float)
    mujoco.mj_forward(m, d)
    d.qpos[:] = qk
    mujoco.mj_forward(m, d)
    print(f"m_eff at the peak: {m_eff(m, d, pa, pb):.4g} kg")


if __name__ == "__main__":
    main()
