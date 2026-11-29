"""The host clock against a source's clock: one anchor, shared by VisionSensor (the camera in this process) and RemoteSensor
(camd's frames over the socket), so the two never disagree about a jump.

`offset` = host clock − source clock. It is taken at the first frame and again when the host's clock is not the source's steady
companion: a rebuilt plant starts its time over (a different clock by more than JUMP_S) and is re-anchored; a paused plant stands
still while the camera runs on, so its clock is re-anchored at every frame.
"""

from __future__ import annotations

JUMP_S = 0.1  # s: host clock − source clock moving this far from its anchor is a jump (a rebuilt plant), not drift (a chunk is 4 ms × timescale)


class Anchor:
    def __init__(self) -> None:
        self.offset: float | None = None
        self.last_now: float | None = None

    def update(self, now: float, src_now: float) -> bool:
        """Takes one frame's host time `now` and source time `src_now`; True when the offset jumped (re-anchored)."""
        d = now - src_now
        jumped = self.offset is not None and abs(d - self.offset) > JUMP_S
        if jumped:
            self.offset = None
        if self.offset is None or now == self.last_now:
            self.offset = d
        self.last_now = now
        return jumped
