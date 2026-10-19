"""python -m design.study's per-design work (design/study.py run: coverage.py
and the full model) against design/study.mjs on the same designs (frozen:
tests/jsfixture.py): the
same reach and stop on every ray, home verdict, validity and fault count,
σ_min and κ (design/coverage_parity.py compares them), and the same full
model over the task poses and the reached ones (1e-8 relative)."""

import pytest

from balance.servo import RPM_MAX
from design import study
from design.coverage import reclassify
from design.coverage_parity import compare
from design.variant import current_design
from space.scene import load_scene
from tests import jsfixture
from tests.conftest import _built

pytestmark = pytest.mark.usefixtures("js_meshes")  # decided at the JS's mesh margin (no slack)

DIRS, REFINE = 3, 2
# an extended design's masses: the JS translates float32 meshes, Python moves them exactly
# (design/variant.py), so its mass properties differ at ~1e-8 (accT 1.4e-8 measured)
REL_E = 1e-6
JS_RPM = 1500  # the frozen JS's motor-speed cap: the speed limits are linear in it (design/fullmodel.py)


def designs_of(e0):
    return [{"r": 110, "beta": 9.6, "e": e0 + 5}, {"r": 100, "beta": 6, "e": e0}, {"r": 128, "beta": 14, "e": e0}]


@pytest.fixture(scope="module")
def studies():
    _built("model.glb")
    scene = load_scene()
    e0 = current_design(scene.rig)["e"]
    designs = designs_of(e0)
    js = jsfixture.load("coverage_study", "meshes", "catalog", "rig", "joint_limits", "servo", "materials",
                        designs=designs, dirs=DIRS, refine=REFINE, seed=11)
    with jsfixture.frozen_servo():  # the servo the JS ran on
        study._init({"dirs": DIRS, "seed": 11, "refine": REFINE, "coverage": True, "full": True, "homeOnly": False}, None)
        py = [study.run(d) for d in [{**current_design(scene.rig), "baseline": True}, *designs]]
    return js, py


def test_same_reach_and_stops(studies):
    js, py = studies
    r = compare(js, py)
    assert r["designs"] == 4 and r["rays"] == 4 * (12 + DIRS), r
    assert not r["diffs"], r["diffs"][:5]
    kinds = {(ray["stop"] or {}).get("type") for x in py for ray in x["rays"]}
    assert {"joint", "collision"} <= kinds, kinds  # the rays end on more than one kind of stop
    assert any(not x["valid"] for x in py) and any(x["valid"] for x in py)


def test_reclassify_keeps_a_fresh_result(studies):
    _, py = studies
    for x in py:
        y = reclassify(x)
        assert (y["valid"], y["faults"]) == (x["valid"], x["faults"])


def _close(a, b, at, rel):
    if isinstance(a, dict):
        assert a.keys() == b.keys(), at
        for k in a:
            _close(a[k], b[k] * RPM_MAX / JS_RPM if k in ("velT", "velR") else b[k], f"{at}.{k}", rel)
    elif isinstance(a, (int, float)) and not isinstance(a, bool):
        assert abs(a - b) <= rel * max(abs(b), 1e-12), f"{at}: {a} vs {b}"
    else:
        assert a == b, at


def test_same_full_model(studies):
    js, py = studies
    e0 = py[0]["design"]["e"]
    for a, b in zip(py, js, strict=True):
        assert a["design"] == b["design"]
        for k in ("full", "fullReach"):
            assert (k in a) == (k in b), (a["design"], k)
            if k in b:
                _close(a[k], b[k], f"{a['design']} {k}", 1e-8 if a["design"]["e"] == e0 else REL_E)
    assert sum("fullReach" in x for x in py) >= 3
