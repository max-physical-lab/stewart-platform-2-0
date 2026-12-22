"""The platform's limits, as data. Numbers only (REST_DEG is read once from cad/hardware.json): each safety layer reads them from here, so one
definition per number. Theta is a leg's crank angle (90 = vertical up, 0 = horizontal out); the crank map (to_crank/to_target) is
defined here.

  MOVE_SPEED            a `move`'s speed: a share (0,1] of the rig's budget (the platform's plan_move speed)
  WAY_SPEED             a way home's share (0,1] of the fastest move (host/session/homeplan.py)
  TORQUE_SHARE          the share of the fitted acceleration ceiling a plan may use
  PARK_POSE, PARK_TOL   the park pose, and how near it the encoders must say before `park` releases (host/served/realpark.py)
  FK_SEEDS, FK_STARTS   poses FK's Newton also starts from when pose 0 does not converge (the park pose's height among them)
  HOME_TOL              deg of theta a leg may sit from pose 0 and still be at home (the release check, the skip monitor's rest check)
  NULL_MOVE             pose units: a move shorter than this in every axis is none (the planner; the zeros gate)
  EASE                  s: the ramp a pause or a resume takes to reach full rate
  MAP_SIGN, MAP_OFFSET, REST_DEG   the crank map (to_crank/to_target below) and the crank angle of pose 0
"""

import json
from collections.abc import Iterable
from typing import Protocol

import numpy as np
from numpy.typing import ArrayLike, NDArray

from core.paths import hardware_json

PLATFORM = "platform"  # the served rig: the Stewart platform (the one rig a machine is served as)
MOVE_SPEED = {PLATFORM: 0.6}  # a `move`'s share of the platform's budget (the Move page's slider: web/control/move.js)
# A way home (a script's, a Balance trial's) is a move too: its share of the fastest move. 0.25: the user's, 2026-12-07 (0.5, then 0.4, felt abrupt on the real machine).
WAY_SPEED = 0.25
# Share of the fitted acceleration ceiling a plan may use; the rest is the
# servo's feedback headroom (delays, leg-to-leg skew, model error).
# 0.8 is chosen, not derived: the three headroom terms above were never measured (a sweep of 0.6-1.0 on the emulator would show the knee).
TORQUE_SHARE = 0.8
# The park pose: the one place it is said (`park`, an optional verb, moves here then releases; release itself is safe anywhere, the user's).
# x, y, z mm, roll, pitch, yaw deg from pose 0. z 135 (the user's, 2026-12-12): the cranks stand ~80 deg up, so the load's torque on them is
# near its least (released here with the barrier and a ball it moved 0.4 mm in 20 s; at home it sank, which the user accepts).
PARK_POSE = (0.0, 0.0, 135.0, 0.0, 0.0, 0.0)
# Newton from pose 0 does not reach the high poses (the park pose: #1085): these heights cover the reach, 138 above the park pose's 135.
FK_SEEDS = tuple((0.0, 0.0, z, 0.0, 0.0, 0.0) for z in (40.0, 80.0, 120.0, 138.0))
FK_STARTS = (
    (0.0,) * 6,
    *FK_SEEDS,
)  # pose 0 and the far seeds: the starts an FK that is a function of q alone takes (kin/crank.py forward_unique)
PARK_TOL = (1.0, 0.5)  # mm, deg: the measured pose this near PARK_POSE is parked (chosen)


def at_park(pose: Iterable[float]) -> bool:
    """The one at-park rule: `pose` within PARK_TOL of PARK_POSE (the server's release check and the client's park verdict)."""
    off = [abs(float(a) - b) for a, b in zip(pose, PARK_POSE, strict=True)]
    return max(off[:3]) <= PARK_TOL[0] and max(off[3:]) <= PARK_TOL[1]


HOME_TOL = 0.5  # deg: at pose 0 to within this (the release check, the skip monitor's rest check); awaits its real-machine check
NULL_MOVE = 1e-9  # pose units: a move shorter than this in every axis is none, planned at T = 0 (the planner's plan_move; the zeros gate reads it for a 0 s plan)
EASE = 0.8  # s: chosen, not derived (the ramp time v_peak / a_max, with a_max from the servo fit, is not applied)

# The crank map (the one definition: to_crank/to_target below): a leg's crank angle q = MAP_SIGN·θ + MAP_OFFSET, θ the bench's theta
# (90 = vertical up). Even legs are mirrored (REST_DEG − θ), odd legs are not (θ − REST_DEG); the map is its own inverse per leg.
MAP_SIGN = (-1.0, 1.0, -1.0, 1.0, -1.0, 1.0)
# The crank angle of pose 0 above the CAD's horizontal: cad/hardware.json crank_rest_deg, the one number (twin/crank.py builds it; hello.restDeg,
# host/session/hostframe.py, and the skip monitor's rest read it too). At q = 0 a leg reads θ = REST_DEG: that is the map's offset.
REST_DEG = float(json.loads(hardware_json().read_text())["crank_rest_deg"])
MAP_OFFSET = (REST_DEG, -REST_DEG, REST_DEG, -REST_DEG, REST_DEG, -REST_DEG)

_SIGN = np.asarray(MAP_SIGN, float)
_OFFSET = np.asarray(MAP_OFFSET, float)


class CrankIk(Protocol):
    """The IK the crank map asks (kin/crank.py CrankIK): reach a pose on a branch, forward a crank vector to its pose."""

    def reach(
        self, pose: ArrayLike, prev: ArrayLike | None = None
    ) -> tuple[NDArray[np.float64], NDArray[np.bool_]]: ...

    def forward(self, q: ArrayLike, guess: ArrayLike | None = None) -> ArrayLike: ...


def to_crank(
    rig: str, target: ArrayLike, *, ik: CrankIk | None = None, q0: ArrayLike | None = None
) -> NDArray[np.float64]:
    """The crank angles (deg, six) that `target` means on `rig`: a theta vector ("crank") or a pose ("platform", through `ik`)."""
    if rig == "crank":
        return _SIGN * np.asarray(target, float) + _OFFSET
    if rig == "platform":
        if ik is None:
            raise ValueError("to_crank('platform') needs the host's IK")
        q, ok = ik.reach(np.asarray(target, float), np.zeros(6) if q0 is None else np.asarray(q0, float))
        if not np.all(ok):
            raise ValueError("to_crank('platform'): the pose is out of reach")
        return np.degrees(q)
    raise ValueError(f"rig {rig!r}: 'crank' or 'platform'")


def to_target(
    rig: str, q: ArrayLike, *, ik: CrankIk | None = None, guess: ArrayLike | None = None
) -> NDArray[np.float64]:
    """The inverse of `to_crank`: the theta (deg) of crank angles q (deg) in bench coordinates, or the pose they close on (platform: `q` rad)."""
    if rig == "crank":
        return _SIGN * (np.asarray(q, float) - _OFFSET)
    if rig == "platform":
        if ik is None:
            raise ValueError("to_target('platform') needs the host's IK")
        return np.asarray(ik.forward(np.asarray(q, float), guess), float)
    raise ValueError(f"rig {rig!r}: 'crank' or 'platform'")
