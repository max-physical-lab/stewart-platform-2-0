"""design/fullmodel.py against design/fullmodel.mjs on the built twin: the
stiffness at each pose (the study's objective) and the full model's worst
cases, from the same poses (run `npm run assets` first)."""

import json
import subprocess
from pathlib import Path

import numpy as np
import pytest

from design.fullmodel import crank_stiffness, full_model, stiffness_each
from mech.model import mech_model
from space.scene import load_scene

ROOT = Path(__file__).resolve().parent.parent
POSES = [[0, 0, 0, 0, 0, 0], [10, -5, 8, 4, -6, 9], [0, 0, -20, 0, 0, 0], [-15, 12, 5, -10, 8, -15], [0, 0, 400, 0, 0, 0]]
JS = """
import { readFileSync } from 'node:fs';
import { crankStiffness, fullModel, stiffnessEach } from './design/fullmodel.mjs';
import { mechModel } from './web/sim/params.js';
import { loadScene } from './design/scene.mjs';
const poses = JSON.parse(process.argv[1]), scene = await loadScene();
const servo = JSON.parse(readFileSync('web/assets/servo.json')).params;
const k = crankStiffness(mechModel(scene, scene.rig), servo);
console.log(JSON.stringify({ k, each: stiffnessEach(scene.rig, poses, k), full: fullModel(scene, scene.rig, servo, poses.slice(0, 4)) }));
"""


@pytest.fixture(scope="module")
def js():
    out = subprocess.run(["node", "--input-type=module", "-e", JS, json.dumps(POSES)], cwd=ROOT, capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def test_the_stiffness_and_the_full_model_are_the_js(js):
    s = load_scene()
    servo = json.loads((ROOT / "web" / "assets" / "servo.json").read_text())["params"]
    k = crank_stiffness(mech_model(s.meshes, s.catalog, s.rig), servo)
    assert k == pytest.approx(js["k"], rel=1e-12)
    each = stiffness_each(s.rig, POSES, k)
    assert [e is None for e in each] == [e is None for e in js["each"]] and each[-1] is None  # z 400: out of reach
    for a, b in zip(each, js["each"]):
        if a:
            assert a["stiffT"] == pytest.approx(b["stiffT"], rel=1e-9) and a["stiffR"] == pytest.approx(b["stiffR"], rel=1e-9)
    full = full_model(s.meshes, s.catalog, s.rig, servo, POSES[:4])
    for key, v in js["full"].items():
        if key != "home":
            assert np.isclose(full[key], v, rtol=1e-8), (key, full[key], v)
