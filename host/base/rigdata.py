"""The crank-level rig's limits, as data. Numbers only (REST_DEG is read once from cad/hardware.json): each rig's safety layer reads them
from here, so one definition per number. Theta is a leg's crank angle as the bench calls it (90 = vertical up, 0 = horizontal out).

  HOLD_ERR / RAMP_ERR   deg a leg may read from its command (held / ramped) before Stop
  RUN_PEAK              deg/s: the one bound of a run's speed (a cosine's peak, a traj's fastest sample step)
  TH_MIN..TH_MAX        theta a `move` may ask for; a traj may span 0..TRAJ_TH_MAX
  MOVE_PEAK_MAX         deg/s: the crank rig's move budget W (CrankBudget); TRIM_PEAK: deg/s, how fast a trim turns a leg (a speed, not a bound)
  MOVE_SPEED            a `move`'s speed per rig: a share (0,1] of the rig's own budget (the platform's plan_move speed; the crank's W)
  WAY_SPEED             a way home's share (0,1] of the fastest move (host/session/homeplan.py)
  FK_SEEDS              poses FK's Newton also starts from when pose 0 does not converge (the park pose's height among them)
    FK_STARTS             pose 0 and FK_SEEDS: every start an FK of q alone tries, the one pose they agree on taken
  PARK_POSE, PARK_TOL   the platform's park pose, and how near it the encoders must say before `park` releases (host/served/realpark.py)
  TRAJ_START_TOL, TRAJ_DT, TRAJ_MIN_N: a traj's start tolerance (deg), its sample step (s), its least samples
  HOME_TOL              deg of theta a leg may sit from pose 0 and still be at home (the release check, the skip monitor's rest check)
  EASE                  s: the ramp a pause or a resume takes to reach full rate
"""

import json

from core.paths import hardware_json

# Tracking-error stops, from the rig's own runs (196 runs, all on the real port /dev/cu.usbmodem101, read from felix, 2026-11-29).
# Held (speed < 0.5 deg/s): per-run max |e| median 0.112, p99 0.228, max 0.276 deg; MAD sigma 0.037 deg. The derived bound
# T_hold = 2 x q99 = 0.46 deg; 4.0 is 8.7 x that, so a held leg stuck at 0.5-4 deg is not seen. 0 of 196 held runs trip 4.0.
# Ramped (speed >= 0.5 deg/s): per-run max median 1.08, p99 2.32, max 4.73 deg (a mid-speed turn: acceleration-related model error).
# The derived bound T_ramp = 2 x q99 = 4.6 deg; 1 of 196 ramp runs exceeds 4.0. The values stay 4.0; the derived ones are not applied.
HOLD_ERR, RAMP_ERR = 4.0, 4.0
# deg: the crank range a move may ask for. Open: not yet compared with the crank angles the full space reaches (-2.5..+1.5 rad, host/link/linkcore.py Q_MAX).
TH_MIN, TH_MAX = 0.0, 95.0
MOVE_PEAK_MAX = 15.0  # deg/s: chosen, no derivation
# A `move`'s speed is one share (0,1] of the rig's budget. The platform's default is the Move page's slider (60 %, web/control/move.js).
# The crank's default reproduces the old PEAK of 7 deg/s: the move's peak is speed · W (host/cranklevel/rigverbs.py move), W = MOVE_PEAK_MAX = 15 deg/s,
# so the share is 7 / 15 and 7/15 · 15 = 7 deg/s.
PLATFORM, CRANK = (
    "platform",
    "crank-level",
)  # the two rigs a machine is served as (the one definition: every module imports it from here)
MOVE_SPEED = {PLATFORM: 0.6, CRANK: 7.0 / MOVE_PEAK_MAX}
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
RUN_PEAK = 600.0  # deg/s: chosen, no derivation (the physical candidate is the drive's rpm_max x RPM / N, host/rules/plan.py; not applied)
TRIM_PEAK = 60.0
TRAJ_TH_MAX = 100.0
TRAJ_START_TOL = 0.5
HOME_TOL = 0.5  # deg: at pose 0 to within this (the board release check, host/calrun/boardrec.py; the skip monitor's rest check); awaits its real-machine check
TRAJ_DT = (0.002, 0.1)
TRAJ_MIN_N = 3
EASE = 0.8  # s: chosen, not derived (the ramp time v_peak / a_max, with a_max from the servo fit, is not applied)
# s: an Enable not on by then is a failed one (the crank rig's; the platform's Enable is held to its own wait). Measured power enable -> on
# (71 runs in the jsonl record): p99 and max 52 ms; W-C raw (14): p50 1.5 ms. Firmware bound FW_SETTLE x FW_ENABLE_TRIES ~= 0.1 s.
# 6.0 is 100 x the measured max and has no written source; 0.5 s is the proposed value and is not applied.
ENABLE_TIMEOUT = 6.0

# The crank-level rig's map (the one definition, host/rules/rigmap.py): a leg's crank angle q = MAP_SIGN·θ + MAP_OFFSET, θ the bench's theta
# (90 = vertical up). Even legs are mirrored (REST_DEG − θ), odd legs are not (θ − REST_DEG); the map is its own inverse per leg.
MAP_SIGN = (-1.0, 1.0, -1.0, 1.0, -1.0, 1.0)
# The crank angle of pose 0 above the CAD's horizontal: cad/hardware.json crank_rest_deg, the one number (twin/crank.py builds it; hello.restDeg,
# host/session/hostframe.py, and the skip monitor's rest read it too). At q = 0 a leg reads θ = REST_DEG: that is the map's offset.
REST_DEG = float(json.loads(hardware_json().read_text())["crank_rest_deg"])
MAP_OFFSET = (REST_DEG, -REST_DEG, REST_DEG, -REST_DEG, REST_DEG, -REST_DEG)
