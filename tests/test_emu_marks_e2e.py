"""X32, end to end on the emulator: the session opened with the emulator's marker camera (camera="emu-marks": host/emu/markwire.py's
rows, host/emumarkcam.py's frames on the tick) carries the board's corners: frames with the ChArUco ids it saw and their pixels, inside
the image. The emulator loads the simulator (Plant: the stale-assets gate, X2: run after the stamp, by the x2-rerun runner removed in 3417ee79)."""

import time

import numpy as np

from ident.marker import N_IDS
from host import machsel
from host.realsession import Session

SCALE = 0.25


def test_the_emulators_camera_sees_the_board_corners(monkeypatch):
    s = Session.open(machsel.parse("emu"), scale=SCALE, emu={"booted": True, "seed": 3}, link_timeout=0.4, camera="emu-marks")
    try:
        assert s.runner is not None and s.runner.sensor is not None
        inner = s.runner.sensor.sensor
        seen, update = [], inner.update

        def spy():
            out = update()
            seen.extend(out)
            return out
        monkeypatch.setattr(inner, "update", spy)  # (the tick's poll reads through this attribute)
        end = time.monotonic() + 15
        while time.monotonic() < end and not any(f.ids is not None and len(f.ids) >= 3 for f in seen):
            time.sleep(0.05)
        marks = [f for f in seen if f.marks is not None]
        assert marks, ("no frame with a corner in view", len(seen), s.runner.sensor.report(), s.runner.ticks, s.machine.status().state)
        ids = np.concatenate([f.ids for f in marks])
        assert ids.min() >= 0 and ids.max() < N_IDS
        assert all(np.isfinite(f.marks).all() and f.marks.shape == (len(f.ids), 2) for f in marks)
        assert any(len(f.ids) >= 3 for f in marks)  # enough corners for a pose: six coordinates
    finally:
        s.close()
