"""The pose-hold motion of the leg mapping's probe (ident/wiring_motion.py), as the waypoints generator's parameters."""

from __future__ import annotations

from host.routines.model import AXES


def holds(poses, dwell: float, move: float) -> dict:
    """The waypoints generator's params for the plate taken through `poses` (mm, deg about home), a `move` s to each and `dwell` s held there (the
    pose-hold recording: host/session/posehold.py windows says where each dwell is in script time)."""
    return {
        "points": [{**dict(zip(AXES, map(float, pose), strict=True)), "move": move, "dwell": dwell} for pose in poses]
    }
