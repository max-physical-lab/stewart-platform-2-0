"""design/variant.py and design/ops.py against the JS they ported (design/variant.mjs,
design/method/ops.mjs + legops.mjs) on the same designs (tests/js_design.mjs's
answers, frozen: tests/jsfixture.py): the same rig (1e-9), the same placed parts (every
part's mesh: counts, sums, bounds, sample vertices) and the same collision
verdicts at sample poses (the pairs; not the contact segment counts, which
follow each side's triangulation: the JS splits long facets).

Deliberate difference: variant.mjs extend() translates float32 meshes; here
the moved parts get exact rest transforms, so placed vertices differ by up
to a float32 rounding (≤ 1.5e-5 mm at these coordinates) and the plate disk
covering them by as much (PLACED, RADIUS).
"""

import json

import numpy as np
import pytest

from design.ops import Ops, materialize
from design.variant import current_design, design_scene
from space.bvh import BVHs
from space.collide import CLEAR, Collider
from space.limits import Limits
from space.platform import Platform
from space.scene import load_scene
from tests import jsfixture
from tests.conftest import _built

pytestmark = pytest.mark.usefixtures("js_meshes")  # decided at the JS's mesh margin (no slack)

RIG, PLACED, RADIUS = 1e-9, 1e-4, 1e-4
OPS = 3e-5  # mm: both sides on exact rest transforms, the JS's materialized float32
NEAR = 0.02  # mm: a clearance this close to CLEAR may be reported by one side only
POSES = [[0, 0, 0, 0, 0, 0], [20, 0, 0, 0, 0, 0], [0, -15, 10, 0, 0, 12], [0, 0, -20, 10, -6, 0], [0, 0, 0, 0, 14, 0]]


def _cases(b: dict) -> list:
    e0 = b["e"]
    return [
        ("variant", {"r": b["r"], "beta": b["beta"], "e": e0, "radius": 140}, POSES),
        ("variant", {"r": 110, "beta": 9.6, "e": e0 + 5}, POSES),
        ("variant", {"r": 125, "beta": 12, "e": e0, "radius": 150}, None),
        ("variant", {"r": 100, "beta": 6, "e": e0 + 10}, POSES[:2]),
        ("ops", {}, None),
        ("ops", {"r": 110, "beta": 9.6, "e": e0 + 5}, None),
        ("ops", {"rod": b["rod"] + 10}, POSES[:3]),
        ("ops", {"rod": b["rod"] - 10, "r": 120}, None),
        ("ops", {"crank": b["crank"] + 5}, POSES[:3]),
        ("ops", {"rho": b["rho"] + 10}, POSES[:3]),
        ("ops", {"gamma": 18.8}, POSES[:2]),
        ("ops", {"gamma": 18.7}, None),
        ("ops", {"scale": 0.96, "crank": 71.4, "rod": 170}, POSES[:2]),
        ("ops", {"crank": b["crank"] - 20}, None),
        ("ops", {"e": e0 - 1}, None),
    ]


@pytest.fixture(scope="module")
def runs():
    _built("model.glb")
    scene = load_scene()
    ops = Ops(scene)
    cases = _cases(ops.built)
    arg = json.dumps([{"mode": m, "design": d, **({"poses": p} if p else {})} for m, d, p in cases])
    js = jsfixture.load("design_variants", "meshes", "catalog", "rig", "joint_limits", cases=json.loads(arg))
    py = [design_scene(scene, d) if m == "variant" else ops.build(d) for m, d, _ in cases]
    return scene, ops, cases, py, js


def _same(a, b, tol, at=""):
    if isinstance(a, dict) and isinstance(b, dict):
        assert sorted(a) == sorted(b), f"{at}: keys {sorted(set(a) ^ set(b))}"
        for k in a:
            _same(a[k], b[k], RADIUS if k == "radius" else tol, f"{at}.{k}")
    elif isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        assert len(a) == len(b), f"{at}: length {len(a)} vs {len(b)}"
        for n, (x, y) in enumerate(zip(a, b)):
            _same(x, y, tol, f"{at}[{n}]")
    elif isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        assert abs(a - b) <= tol, f"{at}: {a} vs {b}"
    else:
        assert a == b, f"{at}: {a!r} vs {b!r}"


def test_built_parameters_match(runs):
    _, ops, _, _, js = runs
    _same(ops.built, js["built"], RIG, "built")


def test_rigs_and_infeasibility_match(runs):
    _, _, cases, py, js = runs
    for (mode, d, _), p, j in zip(cases, py, js["cases"]):
        what = f"{mode} {d}"
        if "infeasible" in j:
            assert p is None or isinstance(p, dict), what
            if isinstance(p, dict):
                assert p["infeasible"].split(":")[0] == j["infeasible"].split(":")[0], what
            continue
        assert not isinstance(p, dict) and p is not None, f"{what}: {p}"
        _same(json.loads(json.dumps(p.rig)), j["rig"], RIG, what)
        assert abs(p.plate_radius - j["plateRadius"]) <= (RADIUS if mode == "variant" else RIG), what
        if mode == "ops":
            assert p.resweep == j["resweep"], what


def test_placed_parts_match(runs):
    _, _, cases, py, js = runs
    for (mode, d, _), p, j in zip(cases, py, js["cases"]):
        if "infeasible" in j:
            continue
        meshes = materialize(p)
        assert [e["id"] for e in p.catalog["parts"]] == list(j["parts"]), f"{mode} {d}: part ids"
        for e in p.catalog["parts"]:
            s, m = j["parts"][e["id"]], meshes[e["id"]]
            what = f"{mode} {d} {e['name']}"
            assert e["name"] == s["name"] and len(m.V) == s["n"] and len(m.F) == s["facets"], what
            tol = PLACED if mode == "variant" else OPS
            assert np.abs(m.V.mean(0) - np.array(s["sum"]) / s["n"]).max() <= tol, what
            for got, want in ((m.V.min(0), s["lo"]), (m.V.max(0), s["hi"]),
                              (m.V[[0, len(m.V) // 3, 2 * len(m.V) // 3, len(m.V) - 1]], s["at"])):
                assert np.abs(got - np.array(want)).max() <= tol, what


def _verdicts(scene_, poses, table, cache):
    C, P = Collider(scene_, cache=cache), Platform(scene_.rig)
    try:
        limits = Limits(table, scene_.rig)
    except ValueError:  # stretched legs: the meshes decide
        limits = None
    out = []
    for pose in poses:
        P.reset()
        r = P.solve(pose)
        if not r.ok:
            out.append({"ok": False})
            continue
        rep = C.check(C.placement.pose_state(r), CLEAR, limits)
        out.append({"ok": True, "limits": limits is not None, "collisions": rep["collisions"], "near": rep["near"]})
    return out


def test_collision_verdicts_match(runs, joint_limits_json):
    _, _, cases, py, js = runs
    checked, hits, near, cache = 0, 0, 0, BVHs()  # one cache across the designs, as a study's worker
    for (mode, d, poses), p, j in zip(cases, py, js["cases"]):
        if not poses or "infeasible" in j:
            continue
        solved = checked
        for pose, a, b in zip(poses, _verdicts(p, poses, joint_limits_json, cache), j["verdicts"]):
            what = f"{mode} {d} at {pose}"
            assert a["ok"] == b["ok"], what
            if not a["ok"]:
                continue
            assert a["limits"] == b["limits"], what
            key = lambda c: (c["kind"], c["a"], c["b"])  # noqa: E731
            assert sorted(map(key, a["collisions"])) == sorted(map(key, b["collisions"])), what
            na = {key(n): n["d"] for n in a["near"]}
            nb = {key(n): n["d"] for n in b["near"]}
            for k in set(na) | set(nb):
                if k in na and k in nb:
                    assert abs(na[k] - nb[k]) <= 1e-4, f"{what} {k}: {na[k]} vs {nb[k]}"
                else:
                    assert (na[k] if k in na else nb[k]) >= CLEAR - NEAR, f"{what} {k}: one side only"
            checked, hits, near = checked + 1, hits + len(a["collisions"]), near + len(na)
        assert checked > solved, f"{mode} {d}: no pose solved"
    assert checked >= 20 and hits >= 3 and near >= 3, (checked, hits, near)  # the poses exercise both


def test_built_design_reads_back():
    scene = load_scene()
    d = current_design(scene.rig)
    s = design_scene(scene, d)
    assert s is not None
    assert abs(s.plate_radius - d["radius"]) < 1e-12 and s.rest == {}


def test_the_motion_space_refuses_a_design_collider():
    from types import SimpleNamespace
    from typing import Any

    from space.probe import Probe
    with pytest.raises(ValueError, match="rest transforms"):  # its bounds take a slot's transform as the mesh's
        stub: Any = SimpleNamespace(_moved=True)  # (not a Collider: only the flag matters)
        Probe(stub)
