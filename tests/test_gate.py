"""plant/gate.py: the bounds hold (no geom moves farther than D_g between two configurations, no
point of a geom farther than `_moved` reads off its poses), and a plant whose pairs are gated is the
ungated one bit for bit, through falls onto its own parts (the pairs in contact) and onto its stops,
and through fast swings (pairs shut, renewed from their poses and opened at pace).

The built model declares no pairs (every proxy a dynamic contact: twin/proxies.py), so the gate is off
there; it gates a model with declared pairs (an MJX model needs its pairs listed): PAIRED, the built one
pair-only, its pairs the ones these falls touch in it."""

import json
import math
import re
import xml.etree.ElementTree as ET

import mujoco
import numpy as np
import pytest

from evals.collapse import put
from evals.contacts import CARRIED
from plant import gate as gatemath
from plant.gate import Gate, reach
from kin.crank import CrankIK
from plant.plant import ASSETS, Plant
from space.trajectory import place
from twin.proxies import CONTACT

pytestmark = pytest.mark.usefixtures("single_rate")  # the Python plant's bits (tests/conftest.py)
PAIRED: list = []  # the pair-only model's path (the `paired` fixture, autouse)
PAIR = {**CONTACT, "friction": "0.3 0.3 0.005 0.0001 0.0001"}  # the same as an explicit <pair>


def declare(xml: str, pairs) -> str:
    """MJCF text with exactly these proxy pairs as <contact><pair> (idempotent; its excludes kept)."""
    root = ET.fromstring(xml)
    contact = root.find("contact")
    if contact is None:
        contact = ET.SubElement(root, "contact")
    for p in contact.findall("pair"):
        contact.remove(p)
    for a, b in sorted({tuple(sorted(p)) for p in pairs}):
        ET.SubElement(contact, "pair", {"geom1": a, "geom2": b, **PAIR})
    ET.indent(root)
    return ET.tostring(root, encoding="unicode")


def _beside(tmp, xml: str):
    """stewart XML at tmp with the built assets beside it (plant/fresh.py reads them there)."""
    for f in ASSETS.iterdir():
        if f.name != "stewart.xml":
            (tmp / f.name).symlink_to(f)
    (tmp / "stewart.xml").write_text(xml)
    return tmp / "stewart.xml"


@pytest.fixture(scope="module", autouse=True)
def paired(tmp_path_factory):
    """The built model pair-only (the proxies off the dynamic contacts, the plate the ball's alone) with the
    proxy pairs the dynamic model touches through the FALLS declared."""
    touched = set()
    for how in FALLS:
        p = Plant(None, powered=False, fast=False)
        if FALLS[how] is not None:
            put(p, place([json.loads(CARRIED.read_text())["poses"][FALLS[how]]])[0])
        for _ in range(1200):
            p.step()
            names = [(p.m.geom(int(c.geom1)).name, p.m.geom(int(c.geom2)).name) for c in p.d.contact[: p.d.ncon]]
            touched |= {tuple(sorted(n)) for n in names if all(x.startswith("px_") or x == "plate" for x in n)}
    assert touched
    xml = re.sub(
        r'(<geom [^>]*name="px_[^"]*"[^>]*?)contype="\d+" conaffinity="\d+"',
        r'\1contype="0" conaffinity="0"',
        (ASSETS / "stewart.xml").read_text(),
    )
    xml = re.sub(r'(<geom name="plate" [^>]*?)contype="\d+" conaffinity="\d+"', r'\1contype="1" conaffinity="1"', xml)
    PAIRED[:] = [_beside(tmp_path_factory.mktemp("paired"), declare(xml, touched))]
    yield
    PAIRED.clear()


@pytest.mark.parametrize("dofs", [4, None])
def test_no_geom_moves_farther_than_its_bound(dofs):
    """Random walks (4 dofs at a time, or all of them by up to a radian): every geom of a pair moves by
    at most its D_g."""
    p = Plant(None, xml=PAIRED[0], fast=False)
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
        moved = (
            np.linalg.norm(d.geom_xpos[g.geom] - x0, axis=1)
            + np.linalg.norm(d.geom_xmat[g.geom].reshape(-1, 3, 3) - R0, ord=2, axis=(1, 2)) * m.geom_rbound[g.geom]
        )
        g.qprev[:] = q0
        bound = _bound(g, d.qpos)
        whole = np.array([cut == 0 for _, cut in g.items])  # a geom's whole chain: its motion in the world
        assert (moved[whole] <= bound[whole] + 1e-12).all(), (moved - bound)[whole].max()
        # a geom's chain cut below the joints it shares with a pair's other geom: its points in the frame of
        # the body the last shared joint moves (the pair's distance is the same in any frame)
        for k in np.flatnonzero(~whole):
            gid, cut = g.items[k]
            body = int(m.jnt_bodyid[gatemath.joints(m, int(m.geom_bodyid[gid]))[cut - 1]])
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
            mv = (
                np.linalg.norm(pose[1][0] - pose[0][0])
                + np.linalg.norm(pose[1][1] - pose[0][1], 2) * m.geom_rbound[gid]
            )
            assert mv <= bound[k] + 1e-12, (gid, cut, mv, bound[k])


def test_no_point_of_a_geom_moves_farther_than_its_poses_say():
    """_moved (a shut pair's bound renewed from its geoms' poses) against points of each geom at its
    bounding radius, across random configurations (up to a radian per dof)."""
    p = Plant(None, xml=PAIRED[0], fast=False)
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
            moved = np.linalg.norm(
                d.geom_xpos[gid] + pts @ d.geom_xmat[gid].reshape(3, 3).T - (x0[k] + pts @ R0[k].T), axis=1
            ).max()
            assert moved <= gatemath.moved(d.geom_xpos, d.geom_xmat, m.geom_rbound, gid, snap, 0, 1), (gid, moved)


def _chain_pairs_plant(tmp_path):
    """A plant of the built assets whose only declared pairs are the chain pairs, declared here and not
    surveyed: each leg's mount (its first piece, px_mount_lower<i>.0: every piece rides the same body, so
    one stands for all; all 96 x 192 per leg would be 110k pairs) against every piece of both its rod yokes
    (px_rod_yoke_{a,b}<i>.<k>): a mount and a yoke on one leg share joints above them, so the gate keeps
    the yoke's pose in the mount's frame (_moved_rel). Returns (plant, {(mount piece, yoke piece)})."""
    xml = (ASSETS / "stewart.xml").read_text()
    pairs = {
        (f"px_mount_lower{i}.0", y) for i in range(6) for y in re.findall(rf'name="(px_rod_yoke_[ab]{i}\.\d+)"', xml)
    }
    return Plant(None, xml=_beside(tmp_path, declare(xml, pairs)), fast=False), pairs


def test_no_point_moves_farther_in_its_pair_frame_than_the_poses_say(tmp_path):
    """_moved_rel (a pair with joints above both: geom b's pose in geom a's frame) against points of b at
    its bounding radius, in a's frame, across random configurations. The pairs are declared, not
    surveyed (the formula under test does not depend on which pairs the survey finds): the 12 mount x
    rod-yoke chains, every yoke piece."""
    p, declared = _chain_pairs_plant(tmp_path)
    m, d, g = p.m, p.d, Gate(p.m, p.d)
    rng = np.random.default_rng(3)
    u = rng.normal(size=(64, 3))
    u /= np.linalg.norm(u, axis=1)[:, None]
    pairs = np.flatnonzero(g.pg[:, 2])
    names = {tuple(sorted(m.geom(int(i)).name for i in g.pg[k, :2])) for k in pairs}
    assert names == {tuple(sorted(x)) for x in declared} and len(pairs) == m.npair == len(declared)  # all chain pairs
    stems = {tuple(sorted(re.sub(r"\.\d+$", "", n) for n in pr)) for pr in names}
    assert stems == {(f"px_mount_lower{i}", f"px_rod_yoke_{h}{i}") for i in range(6) for h in "ab"}, stems  # exactly 12
    snap = np.zeros((len(pairs), 25))
    mujoco.mj_kinematics(m, d)

    def frame(k):
        a, b = (g.pg[k, 0], g.pg[k, 1]) if g.pg[k, 2] == 1 else (g.pg[k, 1], g.pg[k, 0])
        return a, b, d.geom_xmat[a].reshape(3, 3), d.geom_xpos[a]

    for _ in range(40):
        pts0 = []
        for i, k in enumerate(pairs):
            a, b, Ra, xa = frame(k)
            snap[i, 1:13] = [gatemath.rel(d.geom_xpos, d.geom_xmat, a, b, j) for j in range(12)]
            Rb = d.geom_xmat[b].reshape(3, 3)
            pts0.append((d.geom_xpos[b] + u * m.geom_rbound[b] @ Rb.T - xa) @ Ra)
        mujoco.mj_integratePos(m, d.qpos, rng.uniform(-1, 1, m.nv), 1.0)
        mujoco.mj_kinematics(m, d)
        for i, k in enumerate(pairs):
            a, b, Ra, xa = frame(k)
            Rb = d.geom_xmat[b].reshape(3, 3)
            moved = np.linalg.norm((d.geom_xpos[b] + u * m.geom_rbound[b] @ Rb.T - xa) @ Ra - pts0[i], axis=1).max()
            assert moved <= gatemath.moved_rel(d.geom_xpos, d.geom_xmat, m.geom_rbound, a, b, snap, i), (k, moved)


def test_the_reaches_are_the_same_at_every_configuration():
    """R_jg (anchor to anchor, then to the geom) read at random configurations is the one taken at qpos0."""
    p = Plant(None, xml=PAIRED[0], fast=False)
    m, g = p.m, Gate(p.m, p.d)
    d = mujoco.MjData(m)
    rng = np.random.default_rng(1)
    k = np.repeat(np.arange(len(g.geom)), np.diff(g.gr))
    for _ in range(20):
        mujoco.mj_integratePos(m, d.qpos, rng.uniform(-3, 3, m.nv), 1.0)
        mujoco.mj_kinematics(m, d)
        r = np.array([reach(m, d, int(j), int(g.geom[i])) for i, j in zip(k, g.gj, strict=True)])
        assert np.allclose(r, g.gv, rtol=0, atol=1e-12), np.abs(r - g.gv).max()
    assert g.gv.max() < m.stat.extent, (
        g.gv.max(),
        m.stat.extent,
    )  # the machine's size, not the tree's offsets summed (up to 2.8 m)


def _bound(g, qpos):
    """D_g from the kernel's own update (a pair-less call: only the motion part)."""
    from plant.gate import update

    f, i = np.zeros(0), np.zeros(0, np.int64)
    geoms = (g.geom, np.zeros((0, 3)), np.zeros((0, 9)), f)
    update(
        0,
        0,
        qpos,
        0,
        f,
        f,
        f,
        f,
        i,
        i,
        np.zeros((0, 3), np.int64),
        geoms,
        g.gr,
        g.gj,
        g.gv,
        g.jt,
        g.ja,
        g.qprev,
        np.zeros((0, 25)),
        f,
        i,
        i,
        g.turn,
        g.shift,
        g.D,
        np.zeros(4, np.int64),
    )
    return g.D.copy()


def _pair_contacts(p) -> int:
    pairs = {tuple(sorted(x)) for x in zip(p.m.pair_geom1.tolist(), p.m.pair_geom2.tolist(), strict=True)}
    return sum(tuple(sorted((int(c.geom1), int(c.geom2)))) in pairs for c in p.d.contact[: p.d.ncon])


# carried.json poses whose release slumps onto the parts (declared pairs in contact within 700 steps; 12-01 on felix's
# assets, 1200 steps each: 2 at once, 5 at 623, 7 at 463; the pitched 8 and yawed 9 since come to rest touching none)
FALLS = {"zero": None, "low": 2, "rolled": 5, "tilted": 7}


@pytest.mark.parametrize("how", FALLS)
def test_a_gated_plant_is_the_ungated_one(how):
    """Unpowered, released at pose zero (onto the R1 stops) or at a carried pose (onto the parts:
    the pairs touch), the gated plant is the ungated one bit for bit."""
    ref, fast = Plant("golf", xml=PAIRED[0], powered=False, fast=False), Plant("golf", xml=PAIRED[0], powered=False)
    assert fast.batches and fast.gate is not None and not ref.batches
    if FALLS[how] is not None:
        (at,) = place([json.loads(CARRIED.read_text())["poses"][FALLS[how]]])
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
        gated.append(int(fast.gate.gated.sum()))
    st = fast.gate.stats
    print(how, "pair contacts at most", touched, "gated at most", max(gated), "of", fast.m.npair, "stats", st)
    assert (touched > 0) == (how != "zero") and max(gated) > 0.6 * fast.m.npair, (touched, max(gated))
    assert st[2] / (st[0] * fast.m.npair) > 0.5, st


def test_a_gated_plant_is_the_ungated_one_through_swings():
    """Powered, swinging from zero to the tilted fall's pose and back at 2 Hz (pairs measured, shut and opened at
    pace): the gated plant is the ungated one bit for bit. (A heave no longer comes near the declared pairs: ±30 and
    ±45 mm at 4 Hz measured each pair once, at the start, on the 108.6 mm crank; this swing 241 times, felix 12-01.)"""
    gated, ref = Plant("golf", xml=PAIRED[0]), Plant("golf", xml=PAIRED[0], gating=False)
    ik = CrankIK(gated.rig)
    target = np.array(json.loads(CARRIED.read_text())["poses"][FALLS["tilted"]])
    for p in (gated, ref):
        p.step()
    while gated.s < 5000:
        q = ik.solve(0.5 * (1 - math.cos(2 * math.pi * 2 * gated.t)) * target)
        for p in (gated, ref):
            p.f5(p.ratio * q, 3000.0, 0)
            p.run(p.s + 12)
    assert np.array_equal(ref.d.qpos.view(np.int64), gated.d.qpos.view(np.int64))
    assert np.array_equal(ref.d.qvel.view(np.int64), gated.d.qvel.view(np.int64))
    assert gated.gate is not None
    st = gated.gate.stats
    print("stats", st, "shut share", st[2] / (st[0] * gated.m.npair))
    assert st[1] > 2 * gated.m.npair and st[2] / (st[0] * gated.m.npair) > 0.5, st  # measured while moving, mostly shut
    assert st[3] > st[1] / 2, (
        st
    )  # renewed from the poses, not only measured (the plate sways on its legs: near pairs are measured more)
