"""Return on the simulated machine (host/returner.py through returning/trial.py): the host alone sees a
thrown ball, strikes it once, and it comes down near the target."""

import json
from pathlib import Path

import pytest

from balance.camera import Camera
from host.returner import target_of
from returning.limits import Sheets

ROOT = Path(__file__).resolve().parent.parent


def test_one_return():
    try:
        Sheets()
    except RuntimeError as e:
        pytest.skip(str(e))
    from returning.trial import run

    cam = Camera(json.loads((ROOT / "web" / "assets" / "rig.json").read_text()))
    T = target_of(cam, 30.0, 1000.0, 180.0)
    m, _ = run({"aim": [0, 0], "height": 300, "azimuth": 0, "distance": 1200, "apex": 900}, T, "golf")
    assert m["struck"] and m["contacts"] == 1, m
    assert m["jumps"] == 0 and not m["tripped"], m
    assert m["err"] is not None and m["err"] < 3 * m["sigma_L"], m  # within its own prediction (31 mm vs σ_L 53)
