"""python -m design.study's per-design work (design/study.py run: coverage.py
and the full model) against node design/study.mjs on the same designs: the
same reach and stop on every ray, home verdict, validity and fault count,
σ_min and κ (design/coverage_parity.py compares them), and the same full
model over the task poses and the reached ones (1e-8 relative)."""

import json
import os
import subprocess

import pytest

from design import study
from design.coverage import reclassify
from design.coverage_parity import compare
from design.variant import current_design
from space.scene import load_scene
from tests.conftest import ROOT, _built

DIRS, REFINE = 3, 2
# an extended design's masses: the JS translates float32 meshes, Python moves them exactly
# (design/variant.py), so its mass properties differ at ~1e-8 (accT 1.4e-8 measured)
REL_E = 1e-6


@pytest.fixture(scope="module")
def studies(tmp_path_factory):
    _built("model.glb")
    scene = load_scene()
    e0 = current_design(scene.rig)["e"]
    designs = [{"r": 110, "beta": 9.6, "e": e0 + 5}, {"r": 100, "beta": 6, "e": e0}, {"r": 128, "beta": 14, "e": e0}]
    f = tmp_path_factory.mktemp("cov") / "designs.json"
    f.write_text(json.dumps(designs))
    out = f"test_coverage_parity_js_{os.getpid()}"
    run = subprocess.run(["node", str(ROOT / "design" / "study.mjs"), "--designs", str(f), "--workers", "1",
                          "--dirs", str(DIRS), "--refine", str(REFINE), "--out", out],
                         capture_output=True, text=True)
    if run.returncode:
        raise RuntimeError(f"design/study.mjs failed:\n{run.stderr}")
    try:
        js = json.loads((ROOT / "design" / "out" / f"{out}.json").read_text())
    finally:
        for f in (ROOT / "design" / "out").glob(f"{out}.json*"):
            f.unlink()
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
            _close(a[k], b[k], f"{at}.{k}", rel)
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
