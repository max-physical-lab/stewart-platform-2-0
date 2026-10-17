"""space/limits.py is web/collide/limits.js + design/limits.mjs: the same
signatures, the same swept ranges and culprits, the same violations; the
JSON it writes is the JS's character for character."""

import json
import subprocess
from pathlib import Path

import numpy as np
import pytest

from space.collide import CLEAR, Collider
from space.jsjson import pretty, stringify
from space.limits import Limits, leg_signature, partner_signature, sweep_limits, sweep_partners
from space.platform import Platform
from space.scene import ASSETS, load_scene

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def setup():
    scene = load_scene()
    return scene, Collider(scene), json.loads((ASSETS / "joint_limits.json").read_text())


def _same(got, want):
    assert (got is None) == (want is None)
    if got:
        assert abs(got["q"] - want["q"]) < 1e-9 and (got["a"], got["b"]) == (want["a"], want["b"])


def test_signatures_are_the_js_ones(setup):
    scene, _, data = setup
    assert leg_signature(scene.rig) == data["signature"]
    assert partner_signature(scene.rig, scene.catalog) == data["partners"]["signature"]


def test_a_leg_sweeps_to_the_ranges_in_joint_limits_json(setup):
    scene, C, data = setup
    leg = 3  # an odd leg: its drive is mirrored
    table = sweep_limits(C, which=lambda l, j: l == leg)
    for j, row in enumerate(table[leg]):
        _same(row["min"], data["table"][leg][j]["min"])
        _same(row["max"], data["table"][leg][j]["max"])
    partners = sweep_partners(C, Platform(scene.rig), CLEAR, which=lambda l, j: l == leg)
    for j, row in enumerate(partners[leg]):
        want = data["partners"]["table"][leg][j]
        assert (row is None) == (want is None)
        if row:
            assert abs(row["center"] - want["center"]) < 1e-9
            _same(row["min"], want["min"])
            _same(row["max"], want["max"])


def test_violations_are_the_js_ones(setup):
    scene, _, data = setup
    L = Limits(data, scene.rig, scene.catalog)
    rng = np.random.default_rng(4)
    qs = [rng.normal(0, s, (6, 6)) for s in (0.3, 0.8, 1.5, 3.0)]
    out = subprocess.run(["node", "tests/js_ref.mjs", "viol", *[json.dumps(q.tolist()) for q in qs]], cwd=ROOT,
                         check=True, capture_output=True, text=True).stdout
    for q, want in zip(qs, json.loads(out)):
        got = L.violations(q)
        assert [(v["leg"], v["joint"], v.get("partner", False), v["limitDeg"]) for v in got] == \
            [(v["leg"], v["joint"], v.get("partner", False), v["limitDeg"]) for v in want]
    with pytest.raises(ValueError, match="different leg geometry"):
        Limits({**data, "signature": "0"}, scene.rig)


def test_json_is_written_as_the_js_writes_it(setup):
    rng = np.random.default_rng(2)
    vals = [0.0, -0.0, 1e-7, 1e-6, 1e21, 1e16, 1e-5, 5e-324, 180.0, 0.1 + 0.2]
    vals += (rng.uniform(-1e3, 1e3, 500) * 10.0 ** rng.integers(-12, 25, 500)).tolist()
    doc = [vals, {"a": [1, None, True, "x/é"], "b": 2.5}]
    js = subprocess.run(["node", "-e", "const v = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
                         "process.stdout.write(JSON.stringify(v) + '\\n' + JSON.stringify(v, null, 1))"],
                        input=json.dumps(doc), capture_output=True, text=True, check=True).stdout
    assert js == stringify(doc) + "\n" + pretty(doc)
    text = (ASSETS / "joint_limits.json").read_text()
    assert pretty(json.loads(text)) == text
