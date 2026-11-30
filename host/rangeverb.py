"""The sliders' feasible intervals (`ranges`, lease free, coalesced): the one handler both machines register (host/commands.py sim,
host/served/realcmd.py real): the wall the page's pose is walked on (host/safety/wallgate.py), answered to the asking page later. The real rig with
no motion space (the crank-level rig: its wall is None) refuses it."""

from __future__ import annotations

from .poseio import as_pose


def ranges(wall, page, msg: dict) -> None:
    """{type: ranges, pose, box?}: `box` is [lo, hi], the sliders' tracks (no walk past them)."""
    if wall is None:
        raise ValueError("ranges: this rig has no motion space (the crank-level rig)")
    box = msg.get("box")
    wall.ranges(page, as_pose(msg["pose"]), None if box is None else [as_pose(box[0]), as_pose(box[1])])
