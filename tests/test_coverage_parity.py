"""design/coverage.py against design/evaluate.mjs (run by node through
design/study.mjs --full 0): the same designs × rays give the same reach and
stop on every ray, home verdict, validity and fault count, σ_min and κ
(design/coverage_parity.py compares them)."""

import json
import subprocess

import pytest

from design.coverage import directions, evaluate, reclassify
from design.coverage_parity import compare
from design.variant import current_design, design_scene
from space.bvh import BVHs
from space.collide import Collider
from space.limits import Limits
from space.scene import ASSETS, load_scene
from tests.conftest import ROOT, _built

DIRS, REFINE = 3, 2


@pytest.fixture(scope="module")
def studies(tmp_path_factory):
    _built("model.glb")
    scene = load_scene()
    e0 = current_design(scene.rig)["e"]
    designs = [{"r": 110, "beta": 9.6, "e": e0 + 5}, {"r": 100, "beta": 6, "e": e0}, {"r": 128, "beta": 14, "e": e0}]
    f = tmp_path_factory.mktemp("cov") / "designs.json"
    f.write_text(json.dumps(designs))
    out = "test_coverage_parity_js"
    run = subprocess.run(["node", str(ROOT / "design" / "study.mjs"), "--designs", str(f), "--workers", "1",
                          "--dirs", str(DIRS), "--refine", str(REFINE), "--full", "0", "--out", out],
                         capture_output=True, text=True)
    if run.returncode:
        raise RuntimeError(f"design/study.mjs failed:\n{run.stderr}")
    path = ROOT / "design" / "out" / f"{out}.json"
    js = json.loads(path.read_text())
    path.unlink()
    (ROOT / "design" / "out" / f"{out}.jsonl").unlink()
    limits = Limits(json.loads((ASSETS / "joint_limits.json").read_text()), scene.rig)
    py, cache = [], BVHs()
    for d in [{**current_design(scene.rig), "baseline": True}, *designs]:
        s = design_scene(scene, d)
        py.append({"design": d, "plateRadius": s.plate_radius,
                   **evaluate(s.rig, Collider(s, cache=cache), limits, directions(DIRS), REFINE), "refine": REFINE})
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
