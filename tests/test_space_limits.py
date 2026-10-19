"""space/limits.py is what web/collide/limits.js + design/limits.mjs were: the
same signatures, the same swept ranges and culprits, the same violations as
the JS answered (frozen: tests/jsfixture.py); the JSON it writes is
JSON.stringify's character for character."""

import json
import subprocess

import numpy as np
import pytest

from space import collide
from space.collide import CLEAR, Collider
from space.jsjson import fixed, pretty, stringify
from space.limits import (
    Limits,
    leg_signature,
    partner_signature,
    sweep_limits,
    sweep_partners,
)
from space.platform import Platform
from space.scene import ASSETS, load_scene
from tests import jsfixture

pytestmark = pytest.mark.usefixtures("js_meshes")  # decided at the JS's mesh margin (no slack)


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


def _rows(got, want):
    for j, (row, w) in enumerate(zip(got, want)):
        assert (row is None) == (w is None), j
        if row:
            assert abs(row.get("center", 0) - w.get("center", 0)) < 1e-9
            _same(row["min"], w["min"])
            _same(row["max"], w["max"])


@pytest.fixture
def built(monkeypatch):
    """The collider joint_limits.json was swept with: the collision meshes at their slack
    (for this test only: the module's others are the JS's)."""
    from twin.tessellation import SLACK_MAX  # noqa: PLC0415
    monkeypatch.setattr(collide, "SLACK", 2 * SLACK_MAX)
    return Collider(load_scene(meshes="collision"))


@pytest.mark.parametrize("leg", [0, 3])  # an even leg and an odd one (its drive mirrored)
def test_a_leg_sweeps_to_the_ranges_in_joint_limits_json(setup, built, leg):
    scene, _, data = setup
    C = built
    table = sweep_limits(C, which=lambda l, j: l == leg)
    _rows(table[leg], data["table"][leg])
    partners = sweep_partners(C, Platform(scene.rig), CLEAR, which=lambda l, j: l == leg)
    _rows(partners[leg], data["partners"]["table"][leg])
    doc = {"signature": data["signature"], "table": table, "partners": partners}  # what the CLI writes
    assert json.loads(pretty(doc)) == json.loads(json.dumps(doc, default=float))


def test_partners_at_another_margin_sweep_as_the_js_does(setup):
    """Another margin, another step (from the turning body's radius). With this
    CAD every partner range is free from 1.5 to 1.8 mm, and from 2 mm the forks
    are already too close at zero, so the march's bisection runs only in the
    joint sweeps (the same march)."""
    scene, C, _ = setup
    want = jsfixture.load("limits_partners", "meshes", "catalog", "rig", margin=1.8, leg=1)
    _rows(sweep_partners(C, Platform(scene.rig), 1.8, which=lambda l, j: l == 1)[1], want)
    with pytest.raises(RuntimeError, match="closer than 2.0 mm at zero"):
        sweep_partners(C, Platform(scene.rig), 2.0, which=lambda l, j: l == 1)


def violation_cases():
    """(q, slack) cases and their JSON (as the JS was asked)."""
    rng = np.random.default_rng(4)
    cases = [(rng.normal(0, s, (6, 6)), sl) for s in (0.3, 0.8, 1.5, 3.0) for sl in (None, 0.05)]
    return cases, [json.dumps({"q": q.tolist(), "slack": None if sl is None else np.full((6, 6), sl).tolist()})
                   for q, sl in cases]


def test_violations_are_the_js_ones(setup):
    scene, _, data = setup
    L = Limits(data, scene.rig, scene.catalog)
    cases, args = violation_cases()
    out = jsfixture.load("limits_violations", "rig", "catalog", "joint_limits", cases=args)
    keys, seen = ("kind", "leg", "joint", "a", "b"), 0
    for (q, sl), want in zip(cases, out, strict=True):
        got = L.violations(q, slack=None if sl is None else np.full((6, 6), sl))
        assert len(got) == len(want)
        seen += len(got)
        for g, w in zip(got, want):
            assert all(g[k] == w[k] for k in keys) and g.get("partner", False) == w.get("partner", False)
            assert all(abs(g[k] - w[k]) < 1e-9 for k in ("qDeg", "limitDeg", "slackDeg"))
    assert seen >= 20  # the cases do reach the tables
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
    assert stringify(np.float64(2.5)) == pretty(np.float64(2.5)) == "2.5" and stringify(np.int64(3)) == "3"
    assert stringify(10 ** 21) == "1e+21" and fixed(0.0078125, 6) == "0.007813" and fixed(-2.5625, 3) == "-2.563"
    assert fixed(-1e-9, 6) == "-0.000000" and fixed(-0.0, 6) == "0.000000"
    text = (ASSETS / "joint_limits.json").read_text()
    assert pretty(json.loads(text)) == text
