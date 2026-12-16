"""ident/latency.py: the track takes the encoders' zero error out before the FK (the host's own track, `trim`)."""

import numpy as np
import pytest

from kin.crank import CrankIK
from hw.camera import CameraSpec
from ident import latency, sim

LAT = 0.025  # s: the sim camera's true latency
ZERO = np.radians([1.0, -1.0, 1.0, -1.0, 1.0, -1.0])  # a 1° encoder zero error on every leg


def test_estimate_uses_trim(rig_json):
    w = sim.World(zero=ZERO, camera=CameraSpec(latency=LAT), seed=3)
    run, marks, cam = sim.shake(w, 5.0)
    ik = CrankIK(rig_json)
    raw = latency.estimate(run, ik, cam, marks)
    trimmed = latency.estimate(run, ik, cam, marks, trim=ZERO)
    print(
        f"latency: untrimmed {raw['tau'] - LAT:+.6f} s (sd {raw['sd']:.2e}); trimmed {trimmed['tau'] - LAT:+.6f} s (sd {trimmed['sd']:.2e})"
    )
    assert abs(trimmed["tau"] - LAT) <= max(trimmed["sd"], 0.5e-3), trimmed


def test_a_minimum_outside_the_span_is_no_latency(rig_json):
    run, marks, cam = sim.shake(sim.World(camera=CameraSpec(latency=LAT), seed=3), 5.0)
    with pytest.raises(latency.NoMinimum):
        latency.estimate(run, CrankIK(rig_json), cam, marks, span=(0.0, 0.01))
