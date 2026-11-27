"""The built design and the design operators, live (design/variant.py,
design/ops.py, design/legops.py, design/coverage.py): what ce37fe91^:tests/{design,ops}.test.mjs
asserted of the built twin before the JS went. The built rig
realizes cad/plate_design.json, a study extension stacks on the built hub,
the plate causes no contact along the task axes; the built parameters
rebuild the twin, the plate and extension operators are design_scene's,
stretches lengthen only their body, base layouts move each leg rigidly.
Run `npm run assets` first."""

import json
from pathlib import Path

import numpy as np
import pytest

from design.coverage import directions, evaluate
from design.legops import base_layout
from design.mesh import ID, apply
from design.ops import Ops, materialize, shape_of
from design.variant import beta_max, current_design, design_scene, extend, plate_for
from space.collide import Collider
from space.limits import Limits
from space.platform import Platform
from space.scene import ASSETS, load_scene

DESIGN = json.loads((Path(__file__).resolve().parent.parent / "cad" / "plate_design.json").read_text())


@pytest.fixture(scope="module")
def scene():
    return load_scene()


@pytest.fixture(scope="module")
def ops(scene):
    return Ops(scene)


def _near(u, v, tol, what):
    u, v = np.asarray(u, float), np.asarray(v, float)
    assert np.abs(u - v).max() <= tol, f"{what}: {u} vs {v}"


# --- ce37fe91^:tests/design.test.mjs ----------------------------------------

def test_the_built_rig_realizes_the_design_parameters(scene):
    d = current_design(scene.rig)
    assert abs(d["r"] - DESIGN["r"]) < 1e-6, d["r"]
    assert abs(d["beta"] - DESIGN["beta"]) < 1e-6, d["beta"]
    # with the built hub (cad/arm.step) the extension is the hub's at its seat, not the study's e
    assert d["e"] == (scene.rig["crank_extension"] if scene.rig.get("crank_hub") else DESIGN["e"]), "crank extension"
    assert all(g["check"]["hole_fit_mm"] < 1e-3 for g in scene.rig["legs"])
    assert d["radius"] == DESIGN["radius"], "built plate radius"  # a stock size: at least the mounts + rim
    assert DESIGN["radius"] >= plate_for(scene, scene.rig)[1] - 1e-9
    with pytest.raises(ValueError, match="the mounts need"):
        plate_for(scene, scene.rig, 130)


def test_a_study_extension_stacks_its_spacer_on_the_built_hub_face(scene):
    """The chain moves on along A, the hub's gearbox face with it; the new
    spacer fills from where that face sat (the hub carries the built e)."""
    rig, e0, de = scene.rig, current_design(scene.rig)["e"], 10
    ext = extend(scene, rig, e0 + de)
    assert ext.rig["crank_extension"] == e0 + de
    ids = {p["name"]: p["id"] for p in scene.catalog["parts"]}
    for i, g in enumerate(rig["legs"]):
        point, w = np.array(g["joints"][0]["point"]), np.array(g["joints"][0]["dir"])
        span = lambda V: (((V - point) @ w).min(), ((V - point) @ w).max())  # noqa: B023
        hub_id = ids[f"legs/leg_{i}/crank/hub"]
        hub0 = span(scene.meshes[hub_id].V)[0]
        hub = span(materialize(ext)[hub_id].V)[0]
        fresh = span(ext.meshes[f"ext-{i}"].V)
        assert abs(hub - hub0 - de) < 1e-4, f"leg {i}: hub moved {hub - hub0}"
        assert abs(fresh[0] - hub0) < 1e-4 and abs(fresh[1] - hub) < 1e-4, f"leg {i}: new spacer {fresh}"
        assert rig.get("crank_hub") and f"legs/leg_{i}/crank/extension" not in ids, "the hub carries e"
    with pytest.raises(ValueError, match="already extended"):
        extend(ext, ext.rig, e0 + 2 * de)
    with pytest.raises(ValueError, match="below the built"):
        extend(scene, rig, e0 - 1)


def test_plate_designs_keep_each_pair_a_pair(scene):
    """0 < β < half the gap between pairs (60° for the CAD pairs 120° apart)."""
    cap = beta_max(scene.rig)
    assert 0 < cap <= 180, cap
    for beta in (0, cap, cap + 1):
        with pytest.raises(ValueError, match="pairs would merge"):
            design_scene(scene, {"r": 120, "beta": beta})
    assert design_scene(scene, {"r": 120, "beta": cap - 1})


def test_no_plate_caused_contact_at_home_or_along_any_task_axis_up_to_its_reach(scene):
    """The reach itself ends at leg range limits (docs/mechanics.md §5)."""
    limits = Limits(json.loads((ASSETS / "joint_limits.json").read_text()), scene.rig)  # leg tables, no partners
    res = evaluate(scene.rig, Collider(scene), limits, directions(0))
    assert res["home"]["violation"] is None, res["home"]["violation"]
    assert len(res["rays"]) == 12
    for r in res["rays"]:
        assert (r["stop"] or {}).get("cls") != "design", f"axis {r['dir']} at s={r['s']}: {r['stop']}"
        assert r["s"] > 0.3, f"axis {r['dir']}: reach {r['s']} of the task half-range"


# --- ce37fe91^:tests/ops.test.mjs -------------------------------------------

def test_the_built_parameters_rebuild_the_built_twin(scene, ops):
    """Plate disk: the smallest."""
    d = ops.build(ops.built)
    assert len(d.rest) == 0, "nothing moved"
    for i, g in enumerate(d.rig["legs"]):
        g0 = scene.rig["legs"][i]
        for k, j in enumerate(g["joints"]):
            _near(j["point"], g0["joints"][k]["point"], 1e-9, f"leg {i} joint {k}")
            _near(j["dir"], g0["joints"][k]["dir"], 1e-12, f"leg {i} axis {k}")
        _near(g["mount"]["t"], g0["mount"]["t"], 1e-6, f"leg {i} mount")
    assert abs(d.plate_radius - plate_for(scene, scene.rig)[1]) <= 1e-8  # two float64 sums over the collision mesh's vertices


def test_plate_and_extension_operators_match_design_scene(scene, ops):
    p = {"r": 110, "beta": 9.6, "e": ops.built["e"] + 5}
    d, ref = ops.build({**ops.built, **p}), design_scene(scene, p)
    assert ref is not None
    geo, want = materialize(d), materialize(ref)
    assert set(geo) == set(want)
    for pid, m in want.items():
        assert geo[pid].V.shape == m.V.shape and np.array_equal(geo[pid].F, m.F), pid
        _near(geo[pid].V, m.V, 1e-4, pid)
    for i, g in enumerate(d.rig["legs"]):
        g1 = ref.rig["legs"][i]
        for k, j in enumerate(g["joints"]):
            _near(j["point"], g1["joints"][k]["point"], 1e-9, f"leg {i} joint {k}")
        _near(g["mount"]["t"], g1["mount"]["t"], 1e-9, f"leg {i} mount")
    assert abs(d.plate_radius - ref.plate_radius) <= 1e-4
    _near(d.rig["platform"]["home"]["t"], ref.rig["platform"]["home"]["t"], 1e-9, "home")


RESWEPT = {"rod": [2, 3], "crank": [1, 2]}  # the crank stretch lengthens the crank_yoke clamps only


@pytest.mark.parametrize("body, delta, frm, to", [("rod", 10, "lower", "upper"), ("rod", -10, "lower", "upper"),
                                                  ("crank", 5, "pivot", "lower")])
def test_a_stretch_lengthens_only_its_body_and_closes_at_home(scene, ops, body, delta, frm, to):
    """The distal chain moves rigidly; re-swept: the joints whose two bodies
    change relative geometry."""
    B = ops.built
    p = {**B, body: B[body] + delta}
    d = ops.build(p)
    assert shape_of(p, B)
    assert ops.shape(p).resweep == RESWEPT[body]
    Platform(d.rig)  # raises unless every leg closes at home
    for i, g in enumerate(d.rig["legs"]):
        g0 = scene.rig["legs"][i]
        a = np.subtract(g0[to], g0[frm]) / np.linalg.norm(np.subtract(g0[to], g0[frm]))
        assert abs(np.linalg.norm(np.subtract(g[to], g[frm])) - (B[body] + delta)) <= 1e-6, f"{body} leg {i}"
        crank = np.linalg.norm(np.subtract(g["lower"], g["pivot"])) - np.linalg.norm(np.subtract(g0["lower"], g0["pivot"]))
        assert abs(crank - (delta if body == "crank" else 0)) <= 1e-6, f"crank of leg {i}"
        for pid in g["bodies"]["mount"]:
            _near(d.rest[pid][1], a * delta, 1e-9, f"{pid} moves with the chain")


def test_stretch_shapes_are_exact_and_refuse_what_cannot_be_built(ops):
    B = ops.built
    assert shape_of({**B, "rod": B["rod"] + 1e-7}, B) is None, "below 1e-6 mm: the built legs"
    # scaled legs: two stretches the same to 6 decimals (1 ulp, 1.4e-14, apart) are two shapes
    s1 = shape_of({**B, "scale": 0.96, "crank": 71.4, "rod": 170}, B)
    s2 = shape_of({**B, "scale": 1.02, "crank": 67.2, "rod": 160}, B)
    assert s1 is not None and s2 is not None
    assert f"{s1['delta']['crank']:.6f}" == f"{s2['delta']['crank']:.6f}"
    assert s1["key"] != s2["key"], "the shape key is exact"
    assert "stretchable span" in ops.build({**B, "crank": B["crank"] - 20})["infeasible"]
    assert "below the built" in ops.build({**B, "e": B["e"] - 1})["infeasible"]
    assert ops.shape({**B, "rod": B["rod"] + 10, "crank": B["crank"] + 5}).resweep == [1, 2, 3]
    # a lattice value that is the built one up to float noise stretches nothing
    assert ops.shape({**B, "crank": B["crank"] + 2, "rod": B["rod"] + 1e-7}).resweep == RESWEPT["crank"]


def test_a_base_layout_moves_each_leg_rigidly_to_gamma_rho(scene, ops):
    """The leg's own geometry (and so its joint limits) is unchanged."""
    B = ops.built
    d = ops.build({**B, "rho": B["rho"] + 10})
    lay = base_layout(d.rig)
    assert abs(lay["gamma"] - B["gamma"]) <= 1e-9 and abs(lay["rho"] - (B["rho"] + 10)) <= 1e-9
    Platform(d.rig)
    for i, g in enumerate(d.rig["legs"]):
        g0 = scene.rig["legs"][i]
        G = d.rest.get(g0["bodies"]["crank"][0], ID)
        for k, j in enumerate(g["joints"]):
            _near(j["point"], apply(G, g0["joints"][k]["point"]), 1e-9, f"leg {i} joint {k}")
            assert np.dot(j["dir"], G[0] @ np.array(g0["joints"][k]["dir"])) > 1 - 1e-12, f"leg {i} axis {k}"
        for b in scene.rig["bodies"]:
            for pid in g0["bodies"][b]:
                _near(d.rest[pid][1], G[1], 1e-9, pid)


def test_overlapping_drives_are_infeasible(ops):
    """The built pairs' driver housings touch: touching is not contact,
    crossing is. At the built ρ they stay tangent down to γ 18.8°; at 18.7°
    the motor blocks cross."""
    B = ops.built
    assert "drives" in ops.build({**B, "gamma": 8})["infeasible"]
    assert not isinstance(ops.build({**B, "rho": B["rho"] + 10}), dict)
    assert not isinstance(ops.build({**B, "gamma": 18.8}), dict)
    assert "drives" in ops.build({**B, "gamma": 18.7})["infeasible"]


def test_the_full_model_acceleration_capability_equals_the_sampled_worst_direction(scene):
    """ce37fe91^:tests/design.test.mjs: accT is the exact radius of the ball of translational
    accelerations a·u inside the torque box |M·Jq·a·u + g| ≤ τ_lim
    (design/fullmodel.py: min over the drives of (τ_lim − |g_i|)/|(M·Jq)_i,xyz|):
    densely sampled directions only find that worst case, never a worse one."""
    from design.fullmodel import full_model
    from mech.dynamics import Dynamics
    from mech.model import mech_model
    servo = json.loads((ASSETS / "servo.json").read_text())["params"]
    pose = [5, -8, 10, 6, -4, 9]
    fm = full_model(scene.meshes, scene.catalog, scene.rig, servo, [pose])
    assert fm is not None
    P = Platform(scene.rig)
    P.solve(pose)
    m = Dynamics(P, mech_model(scene.meshes, scene.catalog, scene.rig)).model(pose)
    MJ, g = m["M"] @ m["Jq"], m["g"]
    x, u = 7, []  # the JS's seeded directions: 40000 draws in the cube, kept in the shell 0.2 ≤ |u| ≤ 1
    for _ in range(40000):
        d = []
        for _ in range(3):
            x = (x * 16807) % 2147483647
            d.append(x / 2147483647 * 2 - 1)
        if 0.2 <= np.linalg.norm(d) <= 1:
            u.append(d)
    u = np.array(u)
    c = (u / np.linalg.norm(u, axis=1)[:, None]) @ MJ[:, :3].T  # drive torque per unit acceleration
    worst = ((fm["tauLim"] - np.sign(c) * g) / np.abs(c)).min()
    assert worst >= fm["accT"] * (1 - 1e-9), f"sampled {worst} below the analytic {fm['accT']}"
    assert worst <= fm["accT"] * 1.02, f"sampled {worst} vs analytic {fm['accT']}"
