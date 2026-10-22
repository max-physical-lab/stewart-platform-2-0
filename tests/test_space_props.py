"""The motion space's properties (ce37fe91^:tests/{space,error}.test.mjs
ported, live on space/): the probe decides exactly what check() reports, the
partner tables replace their pairs' meshes, a walk stops before the first
violation it samples in steps that cannot skip a contact, and the machine's
space is the design's shrunk by the operational error. Needs the built
assets (`npm run assets`)."""

import json

import numpy as np
import pytest

from design.coverage import violation
from space.bvh import BVHs
from space.collide import CLEAR, Collider
from space.error import ERR, slack
from space.extent import CrankObjective, climb
from space.kin import DEG, ZERO, apply, pose_T, rot_dist, screw
from space.limits import Limits, partner_signature, partner_state, sweep_partners
from space.pairs import decider
from space.platform import Platform
from space.scene import ASSETS, Mesh, Scene, load_scene
from space.space import TOL, Space, run

Y60, BASE2 = [0, -60, 0, 0, 0, 0], [10, -5, 20, 3, -4, 8]


@pytest.fixture(scope="module")
def tw():
    scene = load_scene()
    C = Collider(scene)
    file = json.loads((ASSETS / "joint_limits.json").read_text())
    joints = Limits(file, scene.rig)  # joint tables only: the partner pairs stay on the meshes
    limits = Limits(file, scene.rig, scene.catalog)
    return {"scene": scene, "rig": scene.rig, "C": C, "file": file, "joints": joints, "limits": limits,
            "space": Space(scene.rig, C, limits), "machine": Space(scene.rig, C, limits, err=ERR), "bvhs": BVHs()}


def poses(n, seed=13):
    """The JS's deterministic poses (Park–Miller) over a box wider than the motion space (many violate)."""
    s = seed

    def rnd():
        nonlocal s
        s = (s * 16807) % 2147483647
        return s / 2147483647 * 2 - 1
    for _ in range(n):
        yield np.array([60 * rnd(), 50 * rnd(), 20 + 40 * rnd(), 14 * rnd(), 14 * rnd(), 50 * rnd()])


# a box's 12 outward facets over its corners m = x + 2y + 4z (bits: the + side)
BOX_F = np.array([[0, 4, 6], [0, 6, 2], [1, 3, 7], [1, 7, 5], [0, 1, 5], [0, 5, 4],
                  [2, 6, 7], [2, 7, 3], [0, 2, 3], [0, 3, 1], [4, 5, 7], [4, 7, 6]])


def planted(scene, center, size, name) -> Scene:
    """The scene with a static box added (CAD coordinates)."""
    c, h = np.asarray(center, float), np.asarray(size, float) / 2
    V = np.array([[c[k] + (h[k] if m >> k & 1 else -h[k]) for k in range(3)] for m in range(8)])
    pid = f"planted-{name}"
    entry = {"id": pid, "name": f"frame/{name}", "volume": float(np.prod(size)), "centroid": c.tolist(),
             "bbox": [(c - h).tolist(), (c + h).tolist()]}
    return Scene({**scene.meshes, pid: Mesh(V, BOX_F)}, {**scene.catalog, "parts": [*scene.catalog["parts"], entry]},
                 {**scene.rig, "frame": [*scene.rig["frame"], pid]})


def test_platform_save_restore_returns_the_tracked_branch_exactly(tw):
    P = Platform(tw["rig"])
    a = P.solve([8, -6, 12, 4, -3, 10])
    s = P.save()
    assert a.ok and P.solve([-20, 15, 30, -6, 5, -25]).ok
    P.restore(s)
    assert P.last().tolist() == [8, -6, 12, 4, -3, 10]
    b = P.solve([8, -6, 12, 4, -3, 10])
    assert np.array_equal(b.q, a.q)


def test_probe_is_check_and_space_check_is_coverage_violation(tw):
    rig, C, sp = tw["rig"], tw["C"], tw["space"]
    P, Q, S = Platform(rig), Platform(rig), Platform(rig)
    n = bad = 0
    for pose in poses(200):
        P.reset()
        r = P.solve(pose)
        if not r.ok:
            continue
        st = C.placement.pose_state(r)
        rep = C.check(st, CLEAR, tw["joints"])
        p = sp.prober.probe(st, CLEAR, tw["limits"])
        found = bool(rep["collisions"] or rep["near"])
        assert bool(p) == found, (pose.tolist(), p)
        if p and p.get("kind") != "joint":  # the culprit is one of the pairs check() names
            pairs = {(c["a"], c["b"]) for c in rep["collisions"] + rep["near"]}
            assert (p["a"], p["b"]) in pairs, (pose.tolist(), p, pairs)
        if n < 40:  # the design study's definition (meshes for the partner pairs)
            Q.reset()
            S.reset()
            assert bool(violation(Q, C, tw["joints"], pose)) == bool(sp.check(S, pose)["stop"]), pose.tolist()
        n += 1
        bad += found
        if n == 120:
            break
    assert n == 120
    assert 25 <= bad <= 95, f"{bad} of {n} violate: the sample must have both"


def test_partner_reduction_the_swept_placement_is_the_pose_placement(tw):
    """The crank turns about A from the frame; the fork about R3 from its bolted
    mount — whatever the pose, as partner_state places them."""
    rig, C = tw["rig"], tw["C"]
    P = Platform(rig)
    zero, last = C.placement.pose_state(P.solve(ZERO)), len(rig["chain"]) - 1
    rel = lambda A, B: (A[0].T @ B[0], A[0].T @ (B[1] - A[1]))  # noqa: E731 (A⁻¹·B)
    same = lambda A, B: rot_dist(A[0], B[0]) < 1e-9 and np.linalg.norm(A[1] - B[1]) < 1e-9  # noqa: E731
    n = 0
    for pose in poses(40, 5):
        P.reset()
        r = P.solve(pose / 3)
        if not r.ok:
            continue
        st = C.placement.pose_state(r)
        for leg in range(len(rig["legs"])):
            crank = partner_state(rig, zero, leg, 0, st.leg_q[leg][0] / DEG)
            assert same(crank.leg_T(leg, 0), st.leg_T(leg, 0)), f"leg {leg} crank"
            fork = partner_state(rig, zero, leg, last, st.leg_q[leg][last] / DEG)
            assert same(rel(fork.leg_T(leg, last), fork.leg_T(leg, last - 1)),
                        rel(st.leg_T(leg, last), st.leg_T(leg, last - 1))), f"leg {leg} fork"
        n += 1
    assert n >= 30


def test_a_part_planted_in_the_crank_sweep_closes_its_partner_range_where_the_meshes_do(tw):
    scene, rig, file = tw["scene"], tw["rig"], tw["file"]
    A = rig["legs"][0]["joints"][0]
    p0, w = np.array(A["point"], float), np.array(A["dir"], float)
    collides = {e["id"] for e in scene.catalog["parts"] if e.get("collide") is not False}
    V = np.concatenate([scene.meshes[i].V for i in rig["legs"][0]["bodies"]["crank"] if i in collides])
    v = V - p0
    tip = V[np.argmax(np.linalg.norm(v - (v @ w)[:, None] * w, axis=1))]  # the crank's point farthest from A
    s = planted(scene, apply(screw(p0, w, 40 * DEG), tip), [6, 6, 6], "planted_box")  # where it is at q_A = 40°
    C2 = Collider(s, cache=tw["bvhs"])
    row = sweep_partners(C2, Platform(s.rig), CLEAR, which=lambda leg, j: leg == 0 and j == 0)[0][0]
    assert row["max"] and 20 < row["max"]["q"] < 40, row["max"]
    assert "frame/planted_box" in (row["max"]["a"], row["max"]["b"])
    # the table, as Limits reads it, and the meshes agree on both sides of the edge
    table = [list(r) for r in file["partners"]["table"]]
    table[0][0] = row
    L = Limits({**file, "partners": {**file["partners"], "signature": partner_signature(rig, s.catalog), "table": table}},
               rig, s.catalog)
    home = C2.placement.pose_state(Platform(rig).solve(ZERO))
    sub = C2.subset(lambda X, Y, kind: (lambda d: bool(d and not d[2] and d[0] == 0 and d[1] == 0))(
        decider(X["m"], Y["m"], rig)))
    for q, hit in ((row["max"]["q"] - 0.1, False), (row["max"]["q"] + 0.1, True)):
        st = partner_state(s.rig, home, 0, 0, q)
        rep = C2.check(st, CLEAR, subset=sub)
        assert bool(rep["collisions"] or rep["near"]) == hit, f"mesh at {q}"
        assert any(x.get("partner") for x in L.violations(st.leg_q)) == hit, f"table at {q}"
    with pytest.raises(ValueError, match="partners were swept for another assembly"):  # the real table: refused
        Limits(file, rig, s.catalog)


def certify(S, frm, res, n):
    """Feasible all along [frm, stop] in n fine steps, infeasible 2·max(TOL) past it."""
    P, frm = S.platform(), np.asarray(frm, float)
    if frm.any():
        assert S.check(P, frm)["stop"] is None
    for i in range(1, n + 1):
        pose = frm + i / n * (res["pose"] - frm)
        assert S.check(P, pose)["stop"] is None, f"infeasible at {pose.tolist()}"
    d = res["pose"] - frm
    past = res["pose"] + d / np.linalg.norm(d) * 2 * TOL.max()
    assert S.check(P, past)["stop"] is not None, f"feasible past the stop at {past.tolist()}"


def test_segment_stops_at_a_mesh_boundary_with_no_violation_before_it(tw):
    sp = tw["space"]  # −y: the rod_yoke clamps
    P = sp.platform()
    res = sp.segment(P, Y60)
    assert res["stop"] and "rod_yoke" in res["stop"]["a"] + res["stop"]["b"], res["stop"]
    assert -50 < res["pose"][1] < -40, res["pose"]
    assert np.array_equal(P.last(), res["pose"])  # P is left at the last feasible pose
    certify(sp, ZERO, res, 180)


def test_segment_does_not_step_over_a_thin_wall_in_the_plates_way(tw):
    scene, rig, C = tw["scene"], tw["rig"], tw["C"]
    st = C.placement.pose_state(Platform(rig).solve(ZERO))
    pid = rig["platform"]["ids"][0]
    V, k = scene.meshes[pid].V, C.placement.slot[pid]
    lo, hi = V.min(0), V.max(0)
    corners = np.array([[hi[a] if m >> a & 1 else lo[a] for a in range(3)] for m in range(8)]) @ st.R[k].T + st.t[k]
    clo, chi = corners.min(0), corners.max(0)
    # 0.2 mm thick, 10 mm beyond the plate's +x edge, as tall as the plate
    s = planted(scene, [chi[0] + 10.1, (chi[1] + clo[1]) / 2, (chi[2] + clo[2]) / 2],
                [0.2, chi[1] - clo[1], chi[2] - clo[2]], "planted_wall")
    S = Space(s.rig, Collider(s, cache=tw["bvhs"]), tw["joints"])
    res = S.segment(S.platform(), [40, 0, 0, 0, 0, 0])
    assert res["stop"] and "frame/planted_wall" in (res["stop"]["a"], res["stop"]["b"]), res["stop"]
    assert 7 < res["pose"][0] < 10, res["pose"]
    certify(S, ZERO, res, 100)


def test_a_climb_lands_where_a_fine_walk_along_its_path_lands(tw):
    """Leg 2 driven to its crank minimum passes close to its branch point: a
    nearest-angle IK once ended this climb on the other branch (−180° vs −38°)."""
    rig = tw["rig"]
    K = Space(rig, None, tw["limits"])
    P = K.platform()
    res = run(climb(K, P, CrankObjective(2, -1), meshes=False))
    R = Platform(rig)
    for a, b in zip(res["path"][:-1], res["path"][1:]):
        for k in range(1, 51):
            assert R.solve(a + k / 50 * (b - a)).ok
    assert abs(R.last_q()[2][0] - P.last_q()[2][0]) < 1e-9, (R.last_q()[2][0] / DEG, P.last_q()[2][0] / DEG)


def test_slice_kinematic_contains_scan_contains_certify_where_a_segment_stops(tw):
    sp = tw["space"]
    P = sp.platform()
    ends = {y["pass"]: y for y in sp.slice(P, 3, +1) if "value" in y}
    assert np.array_equal(P.last(), ZERO)
    assert ends["kinematic"]["value"] >= ends["scan"]["value"] >= ends["certify"]["value"]
    assert 15 < ends["certify"]["value"] < 20, ends
    seg = sp.segment(sp.platform(), [0, 0, 0, ends["kinematic"]["value"] + 1, 0, 0])
    assert abs(seg["pose"][3] - ends["certify"]["value"]) <= 2 * TOL[3], (seg["pose"][3], ends["certify"]["value"])
    assert ends["certify"]["stop"]["type"] == seg["stop"]["type"]


def test_refusals_the_error_without_joint_tables_and_a_path_of_no_poses(tw):
    with pytest.raises(ValueError, match="joint tables"):
        Space(tw["rig"], tw["C"], err=ERR)
    with pytest.raises(ValueError, match="no poses"):
        next(tw["space"].path(tw["space"].platform(), []))


def test_a_mesh_without_area_is_refused_not_skipped(tw):
    """ce37fe91^:tests/collide.test.mjs: a part whose mesh is one degenerate facet, or none."""
    scene = tw["scene"]
    pid = next(e["id"] for e in scene.catalog["parts"] if e["name"] == "legs/leg_0/rod/rod")
    flat = Mesh(np.array([[0, 0, 0], [1, 0, 0], [2, 0, 0]], float), np.array([[0, 1, 2]]))
    for mesh in (flat, Mesh(np.zeros((0, 3)), np.zeros((0, 3), np.int64))):
        with pytest.raises(ValueError, match=r"leg_0/rod/rod\): mesh has no facet with area"):
            Collider(Scene({**scene.meshes, pid: mesh}, scene.catalog, scene.rig))


def test_the_twelve_extremes_are_e_and_e_over_rho_away(tw):
    """+ then − along x, y, z (the rotation center moved e), then turned about
    x, y, z (the center kept, turned e/ρ rad)."""
    m = tw["machine"]
    P = m.platform()
    m.segment(P, BASE2)
    ball = slack(P, ERR)["ball"][:12]
    center = np.asarray(tw["rig"]["platform"]["center"], float)
    T0 = pose_T(P.last(), center)
    c = lambda T: T[1] + T[0] @ center  # noqa: E731
    for k, r in enumerate(ball):
        moved, turned = np.linalg.norm(c(r.Tp) - c(T0)), rot_dist(r.Tp[0], T0[0])
        if k % 6 < 3:
            assert abs(moved - ERR["e"]) < 1e-9 and turned < 1e-12, (k, moved, turned)
        else:
            assert moved < 1e-9 and abs(turned - ERR["e"] / ERR["rho"]) < 1e-12, (k, moved, turned)


def test_the_machine_space_is_the_design_space_shrunk_by_the_error(tw):
    """Clearance and joint stops come earlier: the clamps' gap closes ~0.06 mm
    per mm of −y, the error's share ~0.08 mm: ~1.5 mm earlier (the JS's numbers)."""
    sp, m = tw["space"], tw["machine"]
    y, ym = sp.segment(sp.platform(), Y60), m.segment(m.platform(), Y60)
    assert ym["pose"][1] > y["pose"][1] + 0.5, (ym["pose"][1], y["pose"][1])
    assert ym["stop"].get("need", 0) > CLEAR and "rod_yoke" in ym["stop"]["a"], ym["stop"]
    assert sp.check(sp.platform(), ym["pose"])["stop"] is None  # inside the design space
    z = m.segment(m.platform(), [0, 0, -30, 0, 0, 0])
    assert z["stop"]["type"] == "joint" and z["stop"]["slackDeg"] > 0.5 and "R1" in z["stop"]["joint"], z["stop"]
    zd = sp.segment(sp.platform(), [0, 0, -30, 0, 0, 0])
    assert z["pose"][2] > zd["pose"][2] + 1, (z["pose"][2], zd["pose"][2])
