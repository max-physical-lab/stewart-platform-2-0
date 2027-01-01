"""The platform's limits, as data. Numbers only (REST_DEG is read once from cad/hardware.json): each safety layer reads them from here, so one
definition per number. Theta is a leg's crank angle (90 = vertical up, 0 = horizontal out); the crank map is host/rules/rigmap.py.

  MOVE_SPEED            a `move`'s speed: a share (0,1] of the rig's budget (the platform's plan_move speed)
  WAY_V_*, WAY_A_*      a fixed way's plate limits: peak speed and acceleration (host/session/homeplan.py)
  TORQUE_SHARE          the share of the fitted acceleration ceiling a plan may use
  PARK_POSE, PARK_TOL   the park pose, and how near it the encoders must say before `park` releases (host/served/realpark.py)
  FK_SEEDS, FK_STARTS   poses FK's Newton also starts from when pose 0 does not converge (the park pose's height among them)
  HOME_TOL              deg of theta a leg may sit from pose 0 and still be at home (the release check, the skip monitor's rest check)
  MAP_SIGN, MAP_OFFSET, REST_DEG   the crank map (host/rules/rigmap.py) and the crank angle of pose 0
"""

import json
from collections.abc import Iterable
from typing import Any

from core.paths import hardware_json

PLATFORM = "platform"  # the served rig: the Stewart platform (the one rig a machine is served as)
MOVE_SPEED = {PLATFORM: 0.6}  # a `move`'s share of the platform's budget (the Move page's slider: web/control/move.js)
# A fixed way (any way home, any way to the park pose: its ends are not the operator's choice of the
# moment) is timed for the plate, not as a share of the motors: peak speed and acceleration of the
# plate (translation: norm of x,y,z in mm; tilt: norm of roll,pitch,yaw in deg).
WAY_V_MM_S, WAY_V_DEG_S = 40.0, 8.0
WAY_A_MM_S2, WAY_A_DEG_S2 = 40.0, 16.0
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

# The crank map (the one definition, host/rules/rigmap.py): a leg's crank angle q = MAP_SIGN·θ + MAP_OFFSET, θ the bench's theta
# (90 = vertical up). Even legs are mirrored (REST_DEG − θ), odd legs are not (θ − REST_DEG); the map is its own inverse per leg.
MAP_SIGN = (-1.0, 1.0, -1.0, 1.0, -1.0, 1.0)
# The crank angle of pose 0 above the CAD's horizontal: cad/hardware.json crank_rest_deg, the one number (twin/crank.py builds it; hello.restDeg,
# host/session/hostframe.py, and the skip monitor's rest read it too). At q = 0 a leg reads θ = REST_DEG: that is the map's offset.
REST_DEG = float(json.loads(hardware_json().read_text())["crank_rest_deg"])
MAP_OFFSET = (REST_DEG, -REST_DEG, REST_DEG, -REST_DEG, REST_DEG, -REST_DEG)


def rig_of_hello(hello: dict[str, Any]) -> str:
    """The rig a hub's hello names (hello.machineInfo.rig, host/session/hostframe.py), else the platform."""
    info: dict[str, Any] = hello.get("machineInfo") or {}
    return str(info.get("rig") or hello.get("rig") or PLATFORM)
