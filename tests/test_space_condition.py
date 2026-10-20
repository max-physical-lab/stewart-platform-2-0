"""The machine's conditioning margin (space/condition.py): σ_min(Ã) is
mech/singular.py's, a pose under COND (or one whose error ball dips under it)
stops as `condition`, and the poses the modes keep to clear it (the task box
about home; the docstring's survey covers the rest)."""

import json

import numpy as np

from mech.singular import metrics
from space import condition
from space.error import ERR
from space.kinematic import kinematic, stop_text
from space.platform import Platform
from space.scene import ASSETS

RIG = json.loads((ASSETS / "rig.json").read_text())
HOME = np.array(json.loads((ASSETS / "motion_space.json").read_text())["home"]["pose"], float)
NEAR = np.array([-38.75, 122.31, -36.72, 3.71, 4.63, -9.94])  # SEARCH 12's +y extreme: σ_min 0.039


def test_sigma_is_mech_singulars():
    P, rng, n = Platform(RIG), np.random.default_rng(2), 0
    for q in HOME + rng.uniform(-1, 1, (40, 6)) * [25, 25, 25, 15, 15, 20]:
        r = P.solve(q)
        if r.ok:
            assert abs(float(condition.sigma(P, r.q, r.Tp)) - metrics(P, r, q)["sA"]) < 1e-9
            n += 1
    assert n > 30


def test_the_machine_stops_under_the_margin_and_the_design_geometry_does_not():
    P = Platform(RIG)
    k = kinematic(P, NEAR, None, err=ERR)
    assert k["stop"] and k["stop"]["type"] == "condition" and k["stop"]["sigma"] < condition.COND
    assert "σ_min" in stop_text(k["stop"])
    assert kinematic(Platform(RIG), NEAR, None)["stop"] is None  # no error: the geometry alone (host/nominal.py)


def test_the_task_box_about_home_clears_it():
    P, rng = Platform(RIG), np.random.default_rng(3)
    for q in HOME + rng.uniform(-1, 1, (60, 6)) * [25, 25, 25, 15, 15, 20]:
        P.reset()
        k = kinematic(P, q, None, err=ERR)
        assert not k["stop"] or k["stop"]["type"] != "condition", (q, k["stop"])
