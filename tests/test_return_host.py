"""Return on the simulated machine (host/returner.py through returning/trial.py): the host alone sees a
thrown ball, strikes it once, and it comes down near the target."""

import json
from pathlib import Path

import pytest

from balance.camera import Camera
from host.returner import target_of
from returning.limits import Sheets

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("learn", [True, False])
def test_one_return(learn):
    Sheets()  # raises (run `npm run space`) when motion_space.json has no home.strike: a missing build product fails, it does not skip
    from dataclasses import replace

    from host.returner import SPEC
    from returning.trial import run

    cam = Camera(json.loads((ROOT / "web" / "assets" / "rig.json").read_text()))
    T = target_of(cam, 30.0, 1000.0, 180.0)
    m, _ = run({"aim": [0, 0], "height": 300, "azimuth": 0, "distance": 1200, "apex": 900}, T, "golf",
                spec=replace(SPEC, learn=learn))
    assert m["struck"] and m["contacts"] == 1, m
    assert m["jumps"] == 0 and not m["tripped"], m
    assert m["err"] is not None and m["err"] < 3 * m["sigma_L"], m  # within its own prediction (31 mm vs σ_L 53)
    k = m["kappa"]
    if learn:  # the strike read and taken (its frames: the throw ends ~0.3 s after the contact)
        assert k["n"] == 1 and abs(k["mean"] - 1) < 0.05 and k["sd"] < 0.025, k
    else:
        assert k["n"] == 0 and k["mean"] == 1.0, k
