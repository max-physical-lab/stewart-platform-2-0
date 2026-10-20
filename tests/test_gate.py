"""balance/gate.py: the bounds hold (no geom moves farther than D_g between two configurations, no
point of a geom farther than `_moved` reads off its poses), and a plant whose pairs are gated is the
ungated one bit for bit, through falls onto its own parts (the pairs in contact) and onto its stops,
and through fast heaves (pairs shut, renewed from their poses and opened at pace)."""

import json
import math
import re

import mujoco
import numpy as np
import pytest

from balance.collapse import put
from balance.contacts import CARRIED
from balance.gate import Gate, _joints, _moved, _moved_rel, _rel, reach
from balance.kin import CrankIK
from balance.params import DETENT, DETENTS, FRICTION, OMEGA_C
from balance.plant import Plant
from balance.stepper import Stepper
from space.trajectory import place

pytestmark = pytest.mark.usefixtures("single_rate")  # the Python plant's bits (tests/conftest.py)


@pytest.mark.parametrize("dofs", [4, None])
def test_no_geom_moves_farther_than_its_bound(dofs):
    """Random walks (4 dofs at a time, or all of them by up to a radian): every geom of a pair moves by
    at most its D_g."""
    p = Plant(None, fast=False)
    m, d, g = p.m, p.d, Gate(p.m, p.d)
    rng = np.random.default_rng(0)
    mujoco.mj_kinematics(m, d)
    for _ in range(200):
        q0 = d.qpos.copy()
        x0, R0 = d.geom_xpos[g.geom].copy(), d.geom_xmat[g.geom].reshape(-1, 3, 3).copy()
        dq = np.zeros(m.nv)
        if dofs:
            dq[rng.choice(m.nv, dofs, replace=False)] = rng.normal(0, 0.3, dofs)
        else:
            dq[:] = rng.uniform(-1, 1, m.nv)
        mujoco.mj_integratePos(m, d.qpos, dq, 1.0)
        mujoco.mj_kinematics(m, d)
        # a point of geom g at radius ≤ rbound moves by ≤ |Δx| + ‖ΔR‖₂·rbound
        moved = np.linalg.norm(d.geom_xpos[g.geom] - x0, axis=1) + np.linalg.norm(
            d.geom_xmat[g.geom].reshape(-1, 3, 3) - R0, ord=2, axis=(1, 2)) * m.geom_rbound[g.geom]
        g.qprev[:] = q0
        bound = _bound(g, d.qpos)
        whole = np.array([cut == 0 for _, cut in g.items])  # a geom's whole chain: its motion in the world
        assert (moved[whole] <= bound[whole] + 1e-12).all(), (moved - bound)[whole].max()
        # a geom's chain cut below the joints it shares with a pair's other geom: its points in the frame of
        # the body the last shared joint moves (the pair's distance is the same in any frame)
        for k in np.flatnonzero(~whole):
            gid, cut = g.items[k]
            body = int(m.jnt_bodyid[_joints(m, int(m.geom_bodyid[gid]))[cut - 1]])
            pose = []
            for x, R, q in ((x0[k], R0[k], q0), (d.geom_xpos[gid], d.geom_xmat[gid].reshape(3, 3), None)):
                if q is not None:
                    q1 = d.qpos.copy()
                    d.qpos[:] = q
                    mujoco.mj_kinematics(m, d)
                xb, Rb = d.xpos[body].copy(), d.xmat[body].reshape(3, 3).copy()
                if q is not None:
                    d.qpos[:] = q1
                    mujoco.mj_kinematics(m, d)
                pose.append((Rb.T @ (x - xb), Rb.T @ R))
            mv = np.linalg.norm(pose[1][0] - pose[0][0]) + np.linalg.norm(pose[1][1] - pose[0][1], 2) * m.geom_rbound[gid]
            assert mv <= bound[k] + 1e-12, (gid, cut, mv, bound[k])


def test_no_point_of_a_geom_moves_farther_than_its_poses_say():
    """_moved (a shut pair's bound renewed from its geoms' poses) against points of each geom at its
    bounding radius, across random configurations (up to a radian per dof)."""
    p = Plant(None, fast=False)
    m, d, g = p.m, p.d, Gate(p.m, p.d)
    rng = np.random.default_rng(2)
    u = rng.normal(size=(64, 3))
    u /= np.linalg.norm(u, axis=1)[:, None]
    snap = np.zeros((1, 25))
    for _ in range(40):
        snap[0, 1:4], snap[0, 4:13] = 0.0, 0.0
        x0, R0 = d.geom_xpos[g.geom].copy(), d.geom_xmat[g.geom].reshape(-1, 3, 3).copy()
        mujoco.mj_integratePos(m, d.qpos, rng.uniform(-1, 1, m.nv), 1.0)
        mujoco.mj_kinematics(m, d)
        for k, gid in enumerate(g.geom):
            snap[0, 1:4], snap[0, 4:13] = x0[k], R0[k].ravel()
            pts = u * m.geom_rbound[gid]
            moved = np.linalg.norm(d.geom_xpos[gid] + pts @ d.geom_xmat[gid].reshape(3, 3).T
                                   - (x0[k] + pts @ R0[k].T), axis=1).max()
            assert moved <= _moved(d.geom_xpos, d.geom_xmat, m.geom_rbound, gid, snap, 0, 1), (gid, moved)


def test_no_point_moves_farther_in_its_pair_frame_than_the_poses_say():
    """_moved_rel (a pair with joints above both: geom b's pose in geom a's frame) against points of b at
    its bounding radius, in a's frame, across random configurations."""
    p = Plant(None, fast=False)
    m, d, g = p.m, p.d, Gate(p.m, p.d)
    rng = np.random.default_rng(3)
    u = rng.normal(size=(64, 3))
    u /= np.linalg.norm(u, axis=1)[:, None]
    pairs = np.flatnonzero(g.pg[:, 2])
    stems = {tuple(sorted(re.sub(r"\d.*", "", m.geom(int(i)).name) for i in g.pg[k, :2])) for k in pairs}
    # each leg's rod yokes and its mount; for which legs the survey (balance/contacts.py) declares them is its
    # result, whatever the collapses reach: 12 of the possible 12 in one build, 11 in the next
    assert len(pairs) >= 6 and stems <= {("px_mount_lower", "px_rod_yoke_a"), ("px_mount_lower", "px_rod_yoke_b")}, stems
    snap = np.zeros((len(pairs), 25))
    mujoco.mj_kinematics(m, d)

    def frame(k):
        a, b = (g.pg[k, 0], g.pg[k, 1]) if g.pg[k, 2] == 1 else (g.pg[k, 1], g.pg[k, 0])
        return a, b, d.geom_xmat[a].reshape(3, 3), d.geom_xpos[a]

    for _ in range(40):
        pts0 = []
        for i, k in enumerate(pairs):
            a, b, Ra, xa = frame(k)
            snap[i, 1:13] = [_rel(d.geom_xpos, d.geom_xmat, a, b, j) for j in range(12)]
            Rb = d.geom_xmat[b].reshape(3, 3)
            pts0.append((d.geom_xpos[b] + u * m.geom_rbound[b] @ Rb.T - xa) @ Ra)
        mujoco.mj_integratePos(m, d.qpos, rng.uniform(-1, 1, m.nv), 1.0)
        mujoco.mj_kinematics(m, d)
        for i, k in enumerate(pairs):
            a, b, Ra, xa = frame(k)
            Rb = d.geom_xmat[b].reshape(3, 3)
            moved = np.linalg.norm((d.geom_xpos[b] + u * m.geom_rbound[b] @ Rb.T - xa) @ Ra - pts0[i], axis=1).max()
            assert moved <= _moved_rel(d.geom_xpos, d.geom_xmat, m.geom_rbound, a, b, snap, i), (k, moved)


def test_the_reaches_are_the_same_at_every_configuration():
    """R_jg (anchor to anchor, then to the geom) read at random configurations is the one taken at qpos0."""
    p = Plant(None, fast=False)
    m, g = p.m, Gate(p.m, p.d)
    d = mujoco.MjData(m)
    rng = np.random.default_rng(1)
    k = np.repeat(np.arange(len(g.geom)), np.diff(g.gr))
    for _ in range(20):
        mujoco.mj_integratePos(m, d.qpos, rng.uniform(-3, 3, m.nv), 1.0)
        mujoco.mj_kinematics(m, d)
        r = np.array([reach(m, d, int(j), int(g.geom[i])) for i, j in zip(k, g.gj)])
        assert np.allclose(r, g.gv, rtol=0, atol=1e-12), np.abs(r - g.gv).max()
    assert g.gv.max() < 0.3, g.gv.max()  # the machine's size, not the tree's offsets summed (up to 2.8 m)


def _bound(g, qpos):
    """D_g from the kernel's own update (a pair-less call: only the motion part)."""
    from balance.gate import update  # noqa: PLC0415
    f, i = np.zeros(0), np.zeros(0, np.int64)
    geoms = (g.geom, np.zeros((0, 3)), np.zeros((0, 9)), f)
    update(0, 0, qpos, 0, f, f, f, f, i, i, np.zeros((0, 3), np.int64), geoms, g.gr, g.gj, g.gv, g.jt, g.ja,
           g.qprev, np.zeros((0, 25)), f, i, i, g.turn, g.shift, g.D, np.zeros(4, np.int64))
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
    assert fast._stepper is not None and fast._stepper.gate is not None and ref._stepper is None
    if FALLS[how] is not None:
        at, = place([json.loads(CARRIED.read_text())["poses"][FALLS[how]]])
        for p in (ref, fast):
            put(p, at)
    touched, gated = 0, []
    for k in range(12):
        for _ in range(100):  # touches counted every step: a slump's first one can be gone by the chunk's end
            ref.step()
            touched = max(touched, _pair_contacts(ref))
        fast.run(fast.s + 100)
        assert np.array_equal(ref.d.qpos.view(np.int64), fast.d.qpos.view(np.int64)), (how, k)
        assert np.array_equal(ref.d.qvel.view(np.int64), fast.d.qvel.view(np.int64)), (how, k)
        gated.append(int(fast._stepper.gate.gated.sum()))
    st = fast._stepper.gate.stats
    print(how, "pair contacts at most", touched, "gated at most", max(gated), "of", fast.m.npair, "stats", st)
    assert (touched > 0) == (how != "zero") and max(gated) > 0.8 * fast.m.npair, (touched, max(gated))
    assert st[2] / (st[0] * fast.m.npair) > 0.5, st


def test_a_gated_plant_is_the_ungated_one_through_heaves():
    """Powered, heaving ±30 mm at 4 Hz (pairs measured, shut and opened at pace): the gated plant is
    the ungated one bit for bit."""
    gated, ref = Plant("golf"), Plant("golf")
    ref._stepper = Stepper(ref, ref.bank, (DETENT, DETENTS, FRICTION, OMEGA_C), gating=False)
    ik = CrankIK(gated.rig)
    for p in (gated, ref):
        p.step()
    while gated.s < 5000:
        q = ik.solve([0, 0, 30 * math.sin(2 * math.pi * 4 * gated.t), 0, 0, 0])
        for p in (gated, ref):
            p.f5(p.ratio * q, 3000.0, 0)
            p.run(p.s + 12)
    assert np.array_equal(ref.d.qpos.view(np.int64), gated.d.qpos.view(np.int64))
    assert np.array_equal(ref.d.qvel.view(np.int64), gated.d.qvel.view(np.int64))
    assert gated._stepper is not None and gated._stepper.gate is not None
    st = gated._stepper.gate.stats
    print("stats", st, "shut share", st[2] / (st[0] * gated.m.npair))
    assert st[1] > 2 * gated.m.npair and st[2] / (st[0] * gated.m.npair) > 0.5, st  # measured while moving, mostly shut
    assert st[3] > st[1], st  # renewed from the poses more often than measured
