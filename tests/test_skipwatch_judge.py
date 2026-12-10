"""host/cal/skipwatch.Model, the judge every skip, vision and calibration path runs: its outputs on fixed synthetic stills are the base
code's (tests/skipwatch_judge_golden.json, generated before the board frame was built through boardfit.BoardCal). The camera, the
corners and each crank error agree within 1e-12, across a lens with and without the cover, and the surface under the plate.

The golden is generated from base 9666fcab by the script beside this file, which is not a test (no test_ prefix):
    uv run python -I tests/make_skipwatch_judge_golden.py <out JSON>     (from the worktree root)
Regenerate only when the judge's outputs are meant to change; a changed golden is a changed judge.
"""

import json
from pathlib import Path

import numpy as np
import pytest

from host.calrun import skipwatch as SW
from plant.plant import ASSETS

GOLD = json.loads((Path(__file__).parent / "skipwatch_judge_golden.json").read_text())
# the golden was recorded on macOS; another platform's libm and BLAS differ in the last bits, and the solve amplifies them,
# so the check is an absolute floor plus a relative tolerance on the golden's value (not a bit or 1e-12 absolute)
TOL = 1e-12  # absolute floor
RTOL = 1e-9  # relative to the golden value


def _close(got, want) -> bool:
    got, want = np.asarray(got, float), np.asarray(want, float)
    return bool(np.all(np.abs(got - want) <= TOL + RTOL * np.abs(want)))


@pytest.mark.parametrize("case", range(len(GOLD["cases"])))
def test_the_judge_matches_the_base_code(case):
    c = GOLD["cases"][case]
    m = SW.Model(json.loads((ASSETS / "rig.json").read_text()), SW.Baseline(**c["baseline"]))
    s, x = c["still"], c["expect"]
    e, rms = m.crank_error(np.array(s["q"]), np.array(s["ids"]), np.array(s["px"]))
    assert _close(e, x["e"]), (e, x["e"])
    assert _close(rms, x["rms"])
    assert _close(m.L, x["L"])
    assert _close([m.cam.project(m.cam.center + np.asarray(p), np.eye(3)) for p in [[10.0, -5.0, 40.0], [1.0, 2.0, 3.0]]], x["proj"])
    assert _close([m.cam.f, m.cam.cover_t, m.cam.plate_t, m.cam.plate_top], x["cam"])


def test_a_reading_whole_turns_off_is_judged_from_the_cameras_pose():
    """A reading several motor turns off (12-07: drives unpowered while the plate slumped) gives FK no start from the reading;
    the judge then starts from the camera's own pose, and returns the same truth: the error grows by exactly the turns."""
    from host.link.calmodel import TURN

    c = GOLD["cases"][0]
    m = SW.Model(json.loads((ASSETS / "rig.json").read_text()), SW.Baseline(**c["baseline"]))
    s = c["still"]
    k = np.array([0, 4, -2, 1, -3, 4])
    e, rms = m.crank_error(np.array(s["q"]) - k * TURN, np.array(s["ids"]), np.array(s["px"]))
    assert np.allclose(e, np.asarray(c["expect"]["e"]) + np.degrees(k * TURN), atol=1e-6), e
    assert abs(rms - c["expect"]["rms"]) < 1e-6


def test_the_judge_child_does_not_load_the_path_cli():
    """#482 (12-11): core/paths.py imports its CLI (hwc.ops.ops_cli, ~1 MB of the judge child's footprint) in main() only. A top-level
    import brings it back into the judge's process, for nothing. Checked in a fresh interpreter, as the spawned child imports its target."""
    import subprocess
    import sys

    root = Path(__file__).resolve().parent.parent
    code = "import sys, host.camera.visionwork; sys.exit(3 if 'hwc.ops.ops_cli' in sys.modules else 0)"
    r = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, "the judge's imports load hwc.ops.ops_cli: core/paths.py imports the CLI in main() only"
