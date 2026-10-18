"""design/fullmodel.py against design/fullmodel.mjs on the built twin: the
stiffness at each pose (the study's objective) and the full model's worst
cases, from the same poses (the JS's, recorded: tests/fixtures/js_fullmodel.json,
tests/frozen.py; run `npm run assets` first)."""

import json

import numpy as np
import pytest

from design.fullmodel import crank_stiffness, full_model, stiffness_each
from mech.model import mech_model
from space.scene import load_scene
from tests.frozen import MATERIALS, RIG, ROOT, SERVO, TWIN, frozen


@pytest.fixture(scope="module")
def js():
    return frozen("js_fullmodel", [RIG, SERVO, MATERIALS, TWIN])


def test_the_stiffness_and_the_full_model_are_the_js(js):
    s = load_scene()
    servo = json.loads((ROOT / "web" / "assets" / "servo.json").read_text())["params"]
    k = crank_stiffness(mech_model(s.meshes, s.catalog, s.rig), servo)
    assert k == pytest.approx(js["k"], rel=1e-12)
    poses = js["poses"]
    each = stiffness_each(s.rig, poses, k)
    assert [e is None for e in each] == [e is None for e in js["each"]] and each[-1] is None  # z 400: out of reach
    for a, b in zip(each, js["each"]):
        if a:
            assert a["stiffT"] == pytest.approx(b["stiffT"], rel=1e-9) and a["stiffR"] == pytest.approx(b["stiffR"], rel=1e-9)
    full = full_model(s.meshes, s.catalog, s.rig, servo, poses[:4])
    for key, v in js["full"].items():
        if key != "home":
            assert np.isclose(full[key], v, rtol=1e-8), (key, full[key], v)
