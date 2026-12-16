"""The built assets (web/assets: motion_space JSON, joint_limits JSON, the
meshes) and the host's scripts, live on the Python space (space/): what
ce37fe91^:tests/{space,home,collide} asserted of them
before the JS twin went. Run `npm run assets` first."""

import json
import re

import numpy as np
import pytest

from host.session.scenarios import SCENARIOS
from space.collide import CLEAR, Collider
from space.error import ERR
from space.home import DIRECTIONS, best, tilt
from space.legkin import compose
from space.limits import Limits, swept_state
from space.tracked_platform import Platform
from space.scene import ASSETS, load_scene
from space.space import FAST, Space, run, space_signature

I3 = np.eye(3)
BY = re.compile(r"^[+-](x|y|z|roll|pitch|yaw|crank [0-5])$")


@pytest.fixture(scope="module")
def scene():
    return load_scene()


@pytest.fixture(scope="module")
def file(joint_limits_json):
    return joint_limits_json


@pytest.fixture(scope="module")
def ms():
    return json.loads((ASSETS / "motion_space.json").read_text())


@pytest.fixture(scope="module")
def C(scene):
    return Collider(scene)


@pytest.fixture(scope="module")
def limits(scene, file):
    return Limits(file, scene.rig, scene.catalog)


@pytest.fixture(scope="module")
def current(scene, file, ms):
    assert ms["signature"] == space_signature(scene.rig, scene.catalog, file, CLEAR, dict(ERR)), (
        "motion_space.json is stale: run `npm run space`"
    )  # the scripts' certificate rests on it
    return ms


@pytest.fixture(scope="module")
def machine(scene, C, limits):
    return Space(scene.rig, C, limits, err=ERR)  # what the host streams in


@pytest.fixture(scope="module")
def kin(scene, limits):
    return Space(scene.rig, None, limits)  # IK and the tables: ms per cone


# --- ce37fe91^:tests/space.test.mjs -----------------------------------------


def _routes(script) -> list:
    """Target lists to walk (offsets from home): a script on one line through
    home is walked to its two farthest points, any other sample to sample (1 ms)."""
    poses = np.array([script.trajectory(k * 1e-3) for k in range(round(script.duration * 1000) + 1)], float)
    norms = np.linalg.norm(poses, axis=1)
    far = poses[int(np.argmax(norms))]  # the first farthest, as the JS's reduce
    n = float(np.linalg.norm(far))
    if n == 0:
        return [[far]]  # it stays at home
    along = poses @ far / n
    if np.all(np.abs(poses - along[:, None] * far / n) < 1e-9):
        return [[far * (s / n)] for s in (max(0.0, along.max()), min(0.0, along.min()))]
    return [list(poses)]


def test_every_host_script_stays_in_the_machines_motion_space_about_home(machine, current):
    """host/session/scenarios.py streams them ungated as offsets from motion_space JSON's
    home, where its move home ends; MuJoCo's R1 range is the last stop. On the fast wall, the one
    every commanded pose keeps to (host/safety/guard.py): a script between the walls planned a way out
    inline when another was picked."""
    base = np.array(current["home"]["pose"], float)
    for name, script in SCENARIOS.items():
        for targets in _routes(script):
            P = machine.platform()
            assert machine.segment(P, base, meshes=FAST)["stop"] is None, f"zero → home {base}"
            for off in targets:
                r = machine.segment(P, base + off, meshes=FAST)
                assert r["stop"] is None, f"{name} → {np.round(base + off, 2)}: {r['stop']}"


def test_motion_space_json_is_current_and_self_consistent(current):
    ms = current
    assert [ms["margin"], ms["err"]] == [CLEAR, dict(ERR)]  # the machine's space
    for k, e in enumerate(ms["extents"]):
        assert e["min"] < 0 < e["max"], k
        assert e["at"]["min"][k] == e["min"] and e["at"]["max"][k] == e["max"], k
        for by in (e["by"]["min"], e["by"]["max"]):
            assert BY.match(by), (k, by)
    for leg, c in enumerate(ms["crank"]):
        assert c["min"] < -ms["crankMargin"] and c["max"] > ms["crankMargin"], (leg, c)


# --- ce37fe91^:tests/home.test.mjs ------------------------------------------


def test_the_tilt_cone_at_zero_is_the_r1_stops_and_widens_with_z0_up_to_reach(kin):
    rows = [run(tilt(kin, kin.platform(), z0)) for z0 in (0, 15, 35, 50)]
    zero, _, mid, high = rows
    assert abs(zero["cone"] - 15.6) < 0.1 and zero["worst"]["stop"]["joint"] == "R1", zero[
        "worst"
    ]  # (the 108.6 mm crank; 10.3 before)
    assert mid["cone"] > 25 and mid["cone"] > zero["cone"] * 2.5, mid["cone"]
    assert high["worst"]["stop"]["type"] == "reach", high["worst"]
    assert len(zero["reach"]) == DIRECTIONS
    assert all(t >= zero["cone"] for t in zero["reach"])
    assert best(rows)["z0"] == 35


def test_home_is_0_0_z0_with_the_widest_certified_cone_it_measured(kin, current):
    home = current["home"]
    assert [x for k, x in enumerate(home["pose"]) if k != 2] == [0, 0, 0, 0, 0]
    bases = [b for b in home["bases"] if not b.get("stop")]
    assert len(bases) >= 10 and any(b["z0"] == home["pose"][2] for b in bases)
    assert best(bases)["z0"] == home["pose"][2]
    for b in bases[::3]:  # certified ⊆ kinematic: the meshes and the error only narrow the cone
        assert b["cone"] <= run(tilt(kin, kin.platform(), b["z0"]))["cone"] + 1e-6, b["z0"]


def test_tilt_leaves_p_at_its_base_also_when_abandoned_an_unreachable_base_says_why(kin):
    base = [0, 0, 30, 0, 0, 0]
    P = kin.platform()
    run(tilt(kin, P, 30, directions=6))
    assert np.allclose(P.last(), base)
    Q = kin.platform()
    g = tilt(kin, Q, 30)  # kinematic: one yield per direction
    for _ in range(5):
        next(g)
    assert not np.allclose(Q.last(), base)  # at direction 4's end
    g.close()
    assert np.allclose(Q.last(), base)
    far = run(tilt(kin, kin.platform(), 200))
    assert far["stop"]["type"] == "reach" and "cone" not in far


# --- ce37fe91^:tests/collide.test.mjs ---------------------------------------


def test_the_cad_file_as_modeled_is_collision_free(C):
    """Designed interfaces (a joint's bearing zone) excluded."""
    assert C.check(C.placement.cad_state())["collisions"] == []


def test_an_intruding_body_is_reported_by_part_name_kind_and_contact_segments(scene, C):
    rig, st = scene.rig, C.placement.cad_state()
    k = 2 + 6 * 1 + rig["bodies"].index("rod_yoke")  # leg 1's rod_yoke onto leg 0's upper joint
    d = np.subtract(rig["legs"][0]["upper"], rig["legs"][1]["upper"])
    st.R[k], st.t[k] = compose((I3, d), (st.R[k], st.t[k]))
    hits = [c for c in C.check(st)["collisions"] if c["kind"] == "leg-leg"]
    assert any("leg_0/" in c["a"] + c["b"] and re.search(r"leg_1/rod_yoke/", c["a"] + c["b"]) for c in hits), hits
    assert all(c["count"] > 0 and len(c["segs"]) > 0 and len(c["segs"][0]) == 6 for c in hits)


def test_a_clearance_reports_closest_points_on_both_parts(scene, C):
    """|pa − pb| = d."""
    r = Platform(scene.rig).solve([5, 3, 10, 4, -3, 6])
    near = C.check(C.placement.pose_state(r), margin=3)["near"]
    assert near
    for n in near:
        assert abs(np.linalg.norm(np.subtract(n["pa"], n["pb"])) - n["d"]) < 1e-6, (n["a"], n["b"])


def test_r2_swung_to_112_drives_rod_yoke_into_the_mount(scene, C):
    """Non-adjacent bodies are not exempted."""
    rig = scene.rig
    hits = C.check(swept_state(C.placement, rig, 0, rig["chain"].index("R2"), 112))["collisions"]
    assert any("leg_0/mount/" in c["a"] + c["b"] and "leg_0/rod_yoke/" in c["a"] + c["b"] for c in hits), hits
