"""The platform's joints at a pose, the IK branch tracked from call to call: what the pages are drawn from (host/session/hostframe.py Drawn) and what a
recording's document holds (host/served/tape_export.py). A module of its own with only the IK behind it: the run-files child solves joints without the
simulator or the session (#621: through hostframe it loaded MuJoCo and aiohttp)."""

from __future__ import annotations

from plant import joints
from space.tracked_platform import Platform


class Aim:
    """The target's full IK on the host (space/tracked_platform.py, not the control loop's crank IK), its branch tracked from call to call (the
    gimbals nearest the last's). Only the rig: no plant."""

    def __init__(self, rig: dict):
        self._aim = Platform(rig)

    def target(self, pose) -> list | None:
        r = self._aim.solve(pose)
        if not r.ok:  # the way from the last target may be what fails (a flip, out of reach between): from pose 0
            self._aim.reset()
            r = self._aim.solve(pose)
        return joints.rounded(r.q) if r.ok else None  # unreachable: none (the pages keep the last)
