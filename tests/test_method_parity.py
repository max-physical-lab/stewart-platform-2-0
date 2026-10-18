"""design/method/ (Python) against the JS it ports, on the synthetic worlds of
tests/method_worlds.{mjs,py}: the same decisions, tables and certificates
(the whole result but wall times). Event order is not compared: it follows
when each evaluation finishes (here the synthetic evaluator never waits, so
Python finishes a boundary search before the next starts and predicts the
next from it; the JS interleaves them), and with it the probe counts of the
funnel's concurrent calibration. The decide scenarios log the same events."""

import collections
import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from design.method.spec import design_key, lattice, load_spec, normalize, spec_hash

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
import method_worlds  # noqa: E402

BUILT = {"r": 117.49999996365177, "beta": 8.900000008421681, "e": 5}


@pytest.fixture(scope="module")
def both():
    js = json.loads(subprocess.run(["node", "tests/method_worlds.mjs"], cwd=ROOT, capture_output=True, text=True, check=True).stdout)
    return js, method_worlds.run_all()


@pytest.mark.parametrize("name", list(method_worlds.SCENARIOS))
def test_the_python_search_decides_as_the_js(both, name):
    js, py = both
    assert py[name]["out"] == js[name]["out"]
    if name.startswith("decide"):
        count = lambda ev: collections.Counter(json.dumps(e, sort_keys=True) for e in ev)  # noqa: E731
        assert count(py[name]["events"]) == count(js[name]["events"])


def test_a_study_keeps_its_hash_across_the_port(tmp_path):
    script = ("import { loadSpec } from './design/method/spec.mjs';"
              f"const b = {json.dumps(BUILT)};"
              "for (const f of process.argv.slice(1)) console.log(loadSpec(f, b).hash);")
    files = sorted(str(p) for p in (ROOT / "design" / "studies").glob("*.json"))
    js = subprocess.run(["node", "--input-type=module", "-e", script, *files], cwd=ROOT, capture_output=True, text=True,
                        check=True).stdout.split()
    assert [load_spec(f, BUILT)[1] for f in files] == js and len(js) >= 3


def test_spec_checks_and_keys():
    assert lattice({"lo": 8.5, "hi": 9, "step": 0.1}) == [8.5, 8.6, 8.7, 8.8, 8.9, 9]
    assert len(lattice({"lo": 90, "hi": 160, "step": 2.5})) == 29
    s = normalize(method_worlds.SPEC1, {"r": 117.5, "beta": 8.9, "e": 5})
    assert s["task"] == {"half": [25, 25, 25, 15, 15, 20], "clear": 1.5} and s["decision"]["tie"] == 0.02
    assert spec_hash(s) == spec_hash(normalize({**method_worlds.SPEC1, "notes": "x", "run": {"workers": 3}}, BUILT | {"r": 117.5, "beta": 8.9}))
    for bad, msg in [({"name": "Bad Name"}, "kebab-case"), ({"extra": 1}, "unknown key"),
                     ({"design": {**method_worlds.SPEC1["design"], "fixed": {"q": 1}}}, "unknown parameter q"),
                     ({"design": {**method_worlds.SPEC1["design"], "fixed": {"r": 100}}}, "listed twice"),
                     ({"search": {"strategy": "funnel"}}, "needs fidelity.proxy")]:
        with pytest.raises(ValueError, match=msg):
            normalize({**method_worlds.SPEC1, **bad}, BUILT)
    assert design_key({"r": 117.5, "beta": 8.9, "e": 5, "baseline": True}) == "beta=8.900000/e=5.000000/r=117.500000"
    assert design_key({"e": -1e-7}) == "e=0.000000"


def test_the_built_twins_parameters_are_the_js_bits():
    """A study's spec prints the built values and its hash is of them: they
    must be the JS's exactly (Math.hypot: space/jsjson.hypot)."""
    from design.ops import built_params  # noqa: PLC0415
    from space.jsjson import hypot, number  # noqa: PLC0415
    rng = np.random.default_rng(3)
    xs = [list(rng.normal(size=k) * 10.0 ** rng.integers(-3, 4)) for k in (2, 3, 6) for _ in range(400)]
    js = ("import fs from 'node:fs'; import { builtParams } from './design/method/ops.mjs';"
          "const xs = JSON.parse(fs.readFileSync(0));"
          "console.log(JSON.stringify([xs.map((x) => Math.hypot(...x)), builtParams(JSON.parse(fs.readFileSync('web/assets/rig.json')))]));")
    h, built = json.loads(subprocess.run(["node", "--input-type=module", "-e", js], cwd=ROOT, input=json.dumps(xs),
                                         capture_output=True, text=True, check=True).stdout)
    assert [hypot(*x) for x in xs] == h
    edge = ("[[], [0, NaN], [NaN, Infinity], [-Infinity, NaN], [-0], [-0, -0], [5e-324, 5e-324], [1e308, 1e308],"
            " [2.2250738585072014e-308, 1e-310]]")
    js_edge = subprocess.run(["node", "-e", f"console.log(JSON.stringify({edge}.map((x) => String(Math.hypot(...x)))))"],
                             capture_output=True, text=True, check=True).stdout
    nan, inf = math.nan, math.inf
    py_edge = [hypot(*x) for x in ([], [0, nan], [nan, inf], [-inf, nan], [-0.0], [-0.0, -0.0], [5e-324, 5e-324],
                                   [1e308, 1e308], [2.2250738585072014e-308, 1e-310])]
    assert [{"nan": "NaN", "inf": "Infinity"}.get(str(v), number(v)) for v in py_edge] == json.loads(js_edge)
    assert built_params(json.loads((ROOT / "web" / "assets" / "rig.json").read_text())) == built
