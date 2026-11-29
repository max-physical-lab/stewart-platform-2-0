"""Stamp A contact sink (untracked): the leg-1 plate_lower × rod_yoke/clamp_a row under the 60 N drag at [-100, 0] toward
[0, -1] (j10), for each solimp dmax: the mesh depth at the final pose (twin/space.py report, d < 0 penetrating), the proxy
gap, and the contact's real constraint force and effective mass (MuJoCo efc_force, 1/efc_diagApprox).
Usage: uv run python -I tools/stampa_sink.py [DRAG_S]"""

import sys
from pathlib import Path

import mujoco
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from balance.collapse import drag  # noqa: E402
from balance.contacts import DRAG_N  # noqa: E402
from balance.plant import ASSETS  # noqa: E402
from balance.through import held  # noqa: E402
from twin.proxies import covering  # noqa: E402
from twin.space import Space  # noqa: E402

A, B = "legs/leg_1/mount/plate_lower", "legs/leg_1/rod_yoke/clamp_a"
POINT, U = np.array([-100.0, 0.0]), np.array([0.0, -1.0])
DMAX = (0.95, 0.99, 0.995, 0.999)
BASE = (ASSETS / "stewart.xml").read_text()


def contact_rows(m, d, pa: str, pb: str):
    """The efc rows of contacts between the two proxies' geoms: (normal force N, effective mass kg)."""
    names = {m.geom(i).name for i in range(m.ngeom)}
    out = []
    for c in range(d.ncon):
        g1, g2 = m.geom(d.contact[c].geom1).name, m.geom(d.contact[c].geom2).name
        if {g1.rsplit(".", 1)[0], g2.rsplit(".", 1)[0]} == {pa, pb} and g1 in names and g2 in names:
            k = d.contact[c].efc_address
            out.append((float(d.efc_force[k]), float("nan")))  # m_eff: efc_diagApprox is not exposed by this mujoco build
    return out


def main() -> None:
    drag_s = float(sys.argv[1]) if len(sys.argv) > 1 else 0.4
    pa, pb = covering(A), covering(B)
    assert pa and pb  # both parts have proxies (twin/proxies.py)
    for dm in DMAX:
        xml = ASSETS / f"stewart_sink_{dm}.xml"
        xml.write_text(BASE.replace('solimp="0.9 0.95 0.001"', f'solimp="0.9 {dm} 0.001"'))
        plant, f = drag(xml, POINT, DRAG_N * np.r_[U, 0.0], drag_s, 3.0)
        m, d = plant.m, plant.d
        mujoco.mj_forward(m, d)
        rows = contact_rows(m, d, pa, pb)
        gap = held(m, d, f.qpos[-1], pa, pb)
        space = Space()
        try:
            rep = space.report(f.poses[-1])
            hit = [p for p in rep.get("pairs", []) if {p["a"], p["b"]} == {A, B}]
            mesh = f"{hit[0]['d']:.3f}" if hit else "apart"
        finally:
            space.close()
        force = ", ".join(f"F {x:.2f} N m_eff {y:.4g} kg" for x, y in rows) or "no contact rows"
        print(f"dmax {dm}: mesh d {mesh} mm | proxy gap {gap if gap is None else round(gap, 3)} mm | {force}")
        xml.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
