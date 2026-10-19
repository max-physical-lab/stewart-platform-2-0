"""design/fullmodel.py against design/fullmodel.mjs on the built twin (frozen:
tests/jsfixture.py): the stiffness at each pose (the study's objective) and
the full model's worst cases, from the same poses (run `npm run assets` first)."""

import json
from pathlib import Path

import numpy as np
import pytest

from design.fullmodel import crank_stiffness, full_model, stiffness_each
from mech.model import mech_model
from space.scene import load_scene
from tests import jsfixture

ROOT = Path(__file__).resolve().parent.parent
POSES = [[0, 0, 0, 0, 0, 0], [10, -5, 8, 4, -6, 9], [0, 0, -20, 0, 0, 0], [-15, 12, 5, -10, 8, -15], [0, 0, 400, 0, 0, 0]]


@pytest.fixture(scope="module")
def js():
    return jsfixture.load("fullmodel", "meshes", "catalog", "rig", "servo", "materials", poses=POSES)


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
    full = full_model(s.meshes, s.catalog, s.rig, servo, POSES[:4], rpm=1500)  # the frozen JS's cap
    for key, v in js["full"].items():
        if key != "home":
            assert np.isclose(full[key], v, rtol=1e-8), (key, full[key], v)
