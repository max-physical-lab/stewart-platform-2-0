"""Stamp A static sink (untracked): the leg-1 plate_lower × rod_yoke/clamp_a contact at the row's 0.38 s state (j10: the
60 N drag at [-100, 0] toward [0, -1]), held 30 s under the same load, for each solimp dmax. Reports the steady proxy
penetration at 30 s, its drift over the last 5 s, the contact-force jitter, the steps' µs, and the effective mass
m_eff = 1/(J M^-1 J^T) along the contact normal (mj_jac at the contact, mj_solveM). Usage: uv run python -I
tools/stampa_static.py [DMAX ...]"""

import sys
import time
from pathlib import Path

import mujoco
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from balance.collapse import drag  # noqa: E402
from balance.contacts import DRAG_N  # noqa: E402
from balance.plant import ASSETS, Plant  # noqa: E402
from balance.through import held  # noqa: E402
from twin.proxies import covering  # noqa: E402

A, B = "legs/leg_1/mount/plate_lower", "legs/leg_1/rod_yoke/clamp_a"
POINT, U = np.array([-100.0, 0.0]), np.array([0.0, -1.0])
HOLD_S, T38 = 30.0, 0.38
BASE = (ASSETS / "stewart.xml").read_text()


def variant(dm: float) -> Path:
    p = ASSETS / f"stewart_static_{dm}.xml"
    p.write_text(BASE.replace('solimp="0.9 0.95 0.001"', f'solimp="0.9 {dm} 0.001"'))
    return p


def state_at_row() -> np.ndarray:
    """qpos at the row's 0.38 s (the drag with the base model, sampled at t = 0.38)."""
    _, f = drag(ASSETS / "stewart.xml", POINT, DRAG_N * np.r_[U, 0.0], T38 + 0.02, 3.0)
    i = int(np.argmin(np.abs(np.asarray(f.t) - T38)))
    return np.asarray(f.qpos[i], float)


def m_eff(m, d, pa: str, pb: str) -> float:
    """1/(J M^-1 J^T) for the first contact between the two proxies' geoms, along its normal."""
    for c in range(d.ncon):
        con = d.contact[c]
        g1, g2 = m.geom(con.geom1).name, m.geom(con.geom2).name
        if {g1.rsplit(".", 1)[0], g2.rsplit(".", 1)[0]} != {pa, pb}:
            continue
        n = con.frame[:3]
        Jn = np.zeros(m.nv)
        for g in (con.geom1, con.geom2):
            body = m.geom_bodyid[g]
            jp, jr = np.zeros((3, m.nv)), np.zeros((3, m.nv))
            mujoco.mj_jac(m, d, jp, jr, con.pos, body)
            Jn += (1.0 if g == con.geom1 else -1.0) * (n @ jp)
        x = np.zeros((m.nv, 1))
        mujoco.mj_solveM(m, d, x, Jn.reshape(-1, 1).copy())  # x = M^-1 J^T
        return 1.0 / float(Jn @ x[:, 0])
    return float("nan")


def main() -> None:
    dmaxs = [float(a) for a in sys.argv[1:]] or [0.985, 0.987, 0.989, 0.99, 0.991, 0.993]
    pa, pb = covering(A), covering(B)
    assert pa and pb  # both parts have proxies (twin/proxies.py)
    q38 = state_at_row()
    for dm in dmaxs:
        xml = variant(dm)
        plant = Plant(ball=None, xml=xml, powered=False, surveyed=False)  # this model, at rest
        m, d = plant.m, plant.d
        d.qpos[:] = q38
        mujoco.mj_forward(m, d)
        plate = m.body("plate").id
        r3 = np.r_[POINT - d.xpos[plate][:2], 0.0]
        F = DRAG_N * np.r_[U, 0.0]
        t0 = time.time()
        steps = int(HOLD_S / m.opt.timestep)
        gaps, forces = [], []
        print(f"dmax {dm}: holding {HOLD_S:.0f} s ({steps} steps)", flush=True)
        for k in range(steps):
            d.xfrc_applied[plate, :3] = F[:3]
            d.xfrc_applied[plate, 3:] = np.cross(r3, F[:3])  # the push at the drag point: force and its moment
            mujoco.mj_step(m, d)
            if k % 10000 == 0 and k:
                print(f"dmax {dm}: step {k}/{steps}, t {k * m.opt.timestep:.1f} s, {time.time() - t0:.0f} s elapsed", flush=True)
            if k % 50 == 0:
                g = held(m, d, d.qpos.copy(), pa, pb)
                gaps.append((k * m.opt.timestep, np.nan if g is None else g))
        dt_us = (time.time() - t0) / steps * 1e6
        tail = [g for t, g in gaps if t >= HOLD_S - 5.0 and not np.isnan(g)]
        end = gaps[-1][1]
        drift = (max(tail) - min(tail)) if tail else float("nan")
        meff = m_eff(m, d, pa, pb)
        print(f"dmax {dm}: steady proxy sink {-end:.4f} mm (end at {HOLD_S:.0f} s), drift last 5 s {drift:.4f} mm, "
              f"{dt_us:.1f} us/step, m_eff {meff:.4g} kg")
        xml.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
