"""The emulator's marker camera as the host's sensor: host/emu/markwire.py's rows off a pipe, as host/sense/marker.py MarkFrames.

It is host/emu/emucam.py's EmuCam with the marker row: the same times (plant t mapped to the host's by theta, ready clamped to the host's
now), the same thread and queue, and each frame carries the corners it saw: `ids` (ChArUco ids), `marks` (their px), `px` (the first of
them, as the ball frames have one). A frame with no corner seen has no `marks`, as the sensor's own."""

from __future__ import annotations

import numpy as np

from host.emu.markwire import MARK_ROW
from host.emu.emucam import EmuCam
from host.sense.marker import MarkFrame

NO_TRUTH = np.full(2, np.nan)


class EmuMarkCam(EmuCam):
    def __init__(self, fd: int, cam, theta, now, autostart: bool = True):
        """As EmuCam (fd: the pipe's read end; cam: hw.camera.Camera; theta(): G474 − host s; now(): the host's clock)."""
        super().__init__(fd, cam, theta, now, truth=False, autostart=False)
        self.row = MARK_ROW  # the wire is the marker row (EmuCam reads its ball row)
        if autostart:
            self.thread.start()

    def frame(self, row: bytes) -> MarkFrame:
        vals = self.row.unpack(row)
        t, ready = vals[0], vals[1]
        theta, now = self.theta(), self.now()
        t_h, ready_h = t - theta, ready - theta
        self.lat.append(ready_h - t_h)
        px = np.array(vals[2:]).reshape(-1, 2)
        ids = np.flatnonzero(np.isfinite(px).all(1))
        marks = px[ids] if len(ids) else None
        first = None if marks is None else marks[0]
        return MarkFrame(t_h, min(ready_h, now), first, NO_TRUTH, ids=ids if marks is not None else None, marks=marks)

