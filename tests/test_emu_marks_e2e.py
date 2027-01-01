"""End to end on the emulator: the session opened with the emulator's marker camera (camera="emu-marks": host/emu/markwire.py's
rows, host/emu/emumarkcam.py's frames on the tick) carries the board's corners: frames with the ChArUco ids it saw and their pixels, inside
the image. The emulator loads the simulator (Plant: the stale-assets gate, run after the stamp)."""

import time

import numpy as np

from host.served import sessionopen
from host.sense.marker import N_IDS, USABLE
from host.session import machsel
from tests.emufix import SCALE, powered


def test_the_emulators_camera_sees_the_board_corners(monkeypatch):
    s = sessionopen.open_session(
        machsel.parse("emu"), scale=SCALE, emu=powered({"booted": True, "seed": 3}), camera="emu-marks"
    )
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
        assert marks, (
            "no frame with a corner in view",
            len(seen),
            s.runner.sensor.report(),
            s.runner.ticks,
            s.machine.status().state,
        )
        ids = np.concatenate([f.ids for f in marks])
        assert ids.min() >= 0 and ids.max() < N_IDS and USABLE[ids].all()  # only corners that are printed on the plate
        assert all(np.isfinite(f.marks).all() and f.marks.shape == (len(f.ids), 2) for f in marks)
        assert any(len(f.ids) >= 3 for f in marks)  # enough corners for a pose: six coordinates
    finally:
        s.close()
