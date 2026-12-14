"""What the detector said of a camera frame reaches the tape and comes back (#1012)."""

from __future__ import annotations

import numpy as np

from host.tapes.columns import DET, Frames, det_row
from host.tapes.sources import CAMERA
from host.tapes.tapeout import _detection


def test_a_frame_keeps_what_the_detector_said_and_says_nothing_it_did_not():
    frames = Frames()
    frames.add(1.0, np.array([[3.0, 4.0]]), 0.9, None, det_row(20.5, {"conf": 0.75, "mode": "acquire", "drop_q": 2, "drop_drv": 0}))
    frames.add(1.1, None, 1.0, None, det_row(None, {"conf": None, "mode": None, "drop_q": 3, "drop_drv": 1}))
    frames.add(1.2, None, 1.1, None)
    said = [_detection(row) for row in frames.det.arr(len(DET))]
    assert said == [{"d_px": 20.5, "conf": 0.75, "drop_q": 2, "drop_drv": 0, "mode": "acquire"}, {"drop_q": 3, "drop_drv": 1}, {}]
    assert set(said[0]) <= {f.name for f in CAMERA.fields}  # each key on file is declared by its source
    np.testing.assert_array_equal(np.array([det_row(s.get("d_px"), s) for s in said]), frames.det.arr(len(DET)))
