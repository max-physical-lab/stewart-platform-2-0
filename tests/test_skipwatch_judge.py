"""host/cal/skipwatch.Model, the judge every skip, vision and calibration path runs: its outputs on fixed synthetic stills are the base
code's (tests/skipwatch_judge_golden.json, generated before the board frame was built through boardfit.BoardCal). The camera, the
corners and each crank error agree within 1e-12, across a lens with and without the cover, and the surface under the plate.

The golden is generated from base 9666fcab by the script beside this file, which is not a test (no test_ prefix):
    uv run python -I tests/make_skipwatch_judge_golden.py <out.json>     (from the worktree root)
Regenerate only when the judge's outputs are meant to change; a changed golden is a changed judge.
"""

import json
from pathlib import Path

import numpy as np
import pytest

from host.calrun import skipwatch as SW
from plant.plant import ASSETS

GOLD = json.loads((Path(__file__).parent / "skipwatch_judge_golden.json").read_text())
TOL = 1e-12


@pytest.mark.parametrize("case", range(len(GOLD["cases"])))
def test_the_judge_matches_the_base_code(case):
    c = GOLD["cases"][case]
    m = SW.Model(json.loads((ASSETS / "rig.json").read_text()), SW.Baseline(**c["baseline"]))
    s, x = c["still"], c["expect"]
    e, rms = m.crank_error(np.array(s["q"]), np.array(s["ids"]), np.array(s["px"]))
    assert np.abs(e - np.array(x["e"])).max() <= TOL, (e, x["e"])
    assert abs(rms - x["rms"]) <= TOL
    assert np.abs(m.L - np.array(x["L"])).max() <= TOL
    assert np.abs(np.array([m.cam.project(m.cam.center + np.asarray(p), np.eye(3)) for p in [[10.0, -5.0, 40.0], [1.0, 2.0, 3.0]]])
                  - np.array(x["proj"])).max() <= TOL
    assert np.abs(np.array([m.cam.f, m.cam.cover_t, m.cam.plate_t, m.cam.plate_top]) - np.array(x["cam"])).max() <= TOL
