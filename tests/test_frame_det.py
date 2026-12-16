"""What the detector said of a camera frame reaches the tape and comes back (#1012)."""

from __future__ import annotations

import numpy as np

from host.tapes.columns import DET, Frames, det_columns, det_row
from host.tapes.sources import CAMERA
from host.tapes.tapeout import detection
from vision.source import Grab
from vision.tap import TapSource


def test_a_frame_keeps_what_the_detector_said_and_says_nothing_it_did_not():
    frames = Frames()
    frames.add(
        1.0,
        np.array([[3.0, 4.0]]),
        0.9,
        None,
        det_row(20.5, 0.75, {"mode": "acquire", "drop_q": 2, "drop_drv": 0, "det_ms": 31.5}),
    )
    frames.add(1.1, None, 1.0, None, det_row(None, None, {"mode": None, "drop_q": 3, "drop_drv": 1}))
    frames.add(1.2, None, 1.1, None)
    said = [detection(row) for row in frames.det.arr(len(DET))]
    assert said == [
        {"d_px": 20.5, "conf": 0.75, "drop_q": 2, "drop_drv": 0, "det_ms": 31.5, "mode": "acquire"},
        {"drop_q": 3, "drop_drv": 1},
        {},
    ]
    assert set(said[0]) <= {f.name for f in CAMERA.fields}  # each key on file is declared by its source
    np.testing.assert_array_equal(
        np.array([det_row(s.get("d_px"), s.get("conf"), s) for s in said]), frames.det.arr(len(DET))
    )


def test_a_run_saved_before_a_column_was_added_says_nothing_there():
    old = det_columns(
        det_row(20.5, 0.75, {"mode": "track", "drop_q": 0, "drop_drv": 3})[:-1] * np.ones((1, len(DET) - 1))
    )
    assert detection(old[0]) == {"d_px": 20.5, "conf": 0.75, "drop_q": 0, "drop_drv": 3, "mode": "track"}


def test_a_tap_counts_the_frames_its_consumer_was_too_busy_to_take():
    tap = TapSource({})

    def put(n: int) -> None:
        for k in range(n):
            tap.put(Grab(None, float(k), None, k))

    put(4)  # (before the first read: nobody was there to take them)
    tap.read()
    put(1)
    tap.read()
    assert tap.skipped == 0
    put(12)  # (busy for twelve frames: the newest is taken, eleven are skipped)
    tap.read()
    assert tap.skipped == 11
