"""balance/gate.py: the bound holds (no geom moves farther than D_g between two configurations), and
a plant whose pairs are gated is the ungated one bit for bit, through falls onto its own parts (the
pairs in contact) and onto its stops."""

import json

import mujoco
import numpy as np
import pytest

from balance.collapse import put
from balance.contacts import CARRIED
from balance.gate import Gate
from balance.plant import Plant
from space.trajectory import place


def test_no_geom_moves_farther_than_its_bound():
    p = Plant(None, fast=False)
    m, d, g = p.m, p.d, Gate(p.m, p.d)
    rng = np.random.default_rng(0)
    mujoco.mj_kinematics(m, d)
    for _ in range(200):
        q0 = d.qpos.copy()
        x0, R0 = d.geom_xpos[g.geom].copy(), d.geom_xmat[g.geom].reshape(-1, 3, 3).copy()
        dq = np.zeros(m.nv)
        dq[rng.choice(m.nv, 4, replace=False)] = rng.normal(0, 0.3, 4)
        mujoco.mj_integratePos(m, d.qpos, dq, 1.0)
        mujoco.mj_kinematics(m, d)
        # a point of geom g at radius ≤ rbound moves by ≤ |Δx| + ‖ΔR‖₂·rbound
        moved = np.linalg.norm(d.geom_xpos[g.geom] - x0, axis=1) + np.linalg.norm(
            d.geom_xmat[g.geom].reshape(-1, 3, 3) - R0, ord=2, axis=(1, 2)) * m.geom_rbound[g.geom]
        g.qprev[:] = q0
        bound = _bound(g, d.qpos)
        assert (moved <= bound + 1e-12).all(), (moved - bound).max()


def _bound(g, qpos):
    """D_g from the kernel's own update (a pair-less call: only the motion part)."""
    from balance.gate import update  # noqa: PLC0415
    f, i = np.zeros(0), np.zeros(0, np.int64)
    update(0, 0, qpos, 0, f, f, f, f, i, i, np.zeros((0, 2), np.int64), g.geom, g.gr, g.gj, g.gv, g.jt, g.ja,
           g.qprev, f, f, i, i, g.turn, g.shift, g.D, np.zeros(3, np.int64))
    return g.D.copy()


def _pair_contacts(p) -> int:
    pairs = {tuple(sorted(x)) for x in zip(p.m.pair_geom1.tolist(), p.m.pair_geom2.tolist())}
    return sum(tuple(sorted((int(c.geom1), int(c.geom2)))) in pairs for c in p.d.contact[:p.d.ncon])


# carried.json poses whose release slumps onto the parts (declared pairs in contact within ~700 steps)
FALLS = {"zero": None, "low": 2, "pitched": 8, "yawed": 9}


@pytest.mark.parametrize("how", FALLS)
def test_a_gated_plant_is_the_ungated_one(how):
    """Unpowered, released at pose zero (onto the R1 stops) or at a carried pose (onto the parts:
    the pairs touch), the gated plant is the ungated one bit for bit."""
    ref, fast = Plant("golf", powered=False, fast=False), Plant("golf", powered=False)
    assert fast._stepper.gate is not None and ref._stepper is None
    if FALLS[how] is not None:
        at, = place([json.loads(CARRIED.read_text())["poses"][FALLS[how]]])
        for p in (ref, fast):
            put(p, at)
    touched, gated = 0, []
    for k in range(12):
        for _ in range(100):
            ref.step()
        fast.run(fast.s + 100)
        assert np.array_equal(ref.d.qpos.view(np.int64), fast.d.qpos.view(np.int64)), (how, k)
        assert np.array_equal(ref.d.qvel.view(np.int64), fast.d.qvel.view(np.int64)), (how, k)
        touched = max(touched, _pair_contacts(ref))
        gated.append(int(fast._stepper.gate.gated.sum()))
    st = fast._stepper.gate.stats
    print(how, "pair contacts at most", touched, "gated at most", max(gated), "of", fast.m.npair, "stats", st)
    assert (touched > 0) == (how != "zero") and max(gated) > 0.8 * fast.m.npair, (touched, max(gated))
    assert st[2] / (st[0] * fast.m.npair) > 0.5, st
