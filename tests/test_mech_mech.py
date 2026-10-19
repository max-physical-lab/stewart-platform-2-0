"""mech/mech.py against design/mech.mjs: the same mech.json numbers on the built twin
(frozen: tests/jsfixture.py)."""

import json

import numpy as np
import pytest

from mech.mech import mech_json
from space.jsjson import stringify
from tests import jsfixture
from tests.conftest import _built

JS_RPM = 1500  # the frozen JS's motor-speed cap (mech.json now: balance/servo.py RPM_MAX)

pytestmark = pytest.mark.usefixtures("js_meshes")  # the JS's meshes and margin (its masses, its coverage)


def _walk(a, b, path=""):
    """Every (path, python value, js value) leaf pair; keys must match."""
    if isinstance(b, dict):
        assert isinstance(a, dict) and set(a) == set(b), (path, sorted(set(a) ^ set(b)))
        for k in b:
            yield from _walk(a[k], b[k], f"{path}.{k}")
    elif isinstance(b, list):
        assert len(a) == len(b), path
        for i, (x, y) in enumerate(zip(a, b)):
            yield from _walk(x, y, f"{path}[{i}]")
    else:
        yield path, a, b


@pytest.fixture(scope="module")
def both():
    _built("joint_limits.json", "npm run limits")
    js = jsfixture.load("mech", "meshes", "catalog", "rig", "servo", "materials", "joint_limits")
    with jsfixture.frozen_servo():  # the servo the JS ran on
        return json.loads(stringify(mech_json(rpm=JS_RPM))), js


def test_mech_json_matches_js(both):
    # measured: <= 1.9e-11 relative on every number (the FD dynamics' IK roundoff); the file itself is JSON.stringify's
    py, js = both
    worst = 0.0
    for path, a, b in _walk(py, js):
        if isinstance(b, (int, float)) and not isinstance(b, bool) and isinstance(a, (int, float)):
            rel = abs(a - b) / max(abs(b), 1e-300) if b else abs(a)
            worst = max(worst, rel)
            assert rel <= 1e-6, (path, a, b)
        else:
            assert a == b, (path, a, b)
    print(f"worst relative difference {worst:.2e}")
    assert py["samples"] == js["samples"] and np.isfinite(py["optimalRatio"])
