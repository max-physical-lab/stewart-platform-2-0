"""Poses in order: from home, a smoothstep move to each pose and a dwell on it (host/session/posehold.py `waypoints`; the camera stage and the
leg mapping record it with one move and one dwell for every pose, host/calrun/calroutine.py). The path ends held on the last pose (a routine need not return home)."""

from __future__ import annotations

from host.routines.model import AXES
from host.routines.schema import Param
from host.rules.scriptmath import Script
from host.session.posehold import MIN_MOVE, waypoints

NAME, VERSION = "waypoints", 1
DOC = "Poses in order from home: a smooth move to each, then a dwell"
_POSE = tuple(
    Param(a, "num", 0.0, "mm" if i < 3 else "deg", -1000.0 if i < 3 else -180.0, 1000.0 if i < 3 else 180.0, f"{a} of the pose") for i, a in enumerate(AXES)
)
COLUMNS = (
    *_POSE,
    Param("move", "num", 1.0, "s", MIN_MOVE, 600.0, "time to reach this pose from the one before (home for the first)"),
    Param("dwell", "num", 0.5, "s", 0.0, 600.0, "time held on this pose"),
)
SCHEMA = (Param("points", "table", [{"z": 5.0, "move": 1.0, "dwell": 0.5}, {"z": 0.0, "move": 1.0, "dwell": 0.5}], doc="the poses, in order", columns=COLUMNS),)


def build(p: dict) -> Script:
    pts = p["points"]
    return waypoints([[r[a] for a in AXES] for r in pts], [r["move"] for r in pts], [r["dwell"] for r in pts])


def f_max(p: dict) -> None:
    return None
