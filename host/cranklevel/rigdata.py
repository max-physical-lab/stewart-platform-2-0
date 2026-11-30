"""The crank-level rig's limits, as data (P1.14b2: rig limits are data). Numbers only: each rig's safety layer reads them
from here, so one definition per number. Theta is a leg's crank angle as the bench calls it (90 = vertical up, 0 = horizontal out).

  HOLD_ERR / RAMP_ERR   deg a leg may read from its command (held / ramped) before Stop
  RUN_PEAK              deg/s: the one bound of a run's speed (a cosine's peak, a traj's fastest sample step)
  TH_MIN..TH_MAX        theta a `move` may ask for; a traj may span 0..TRAJ_TH_MAX
  MOVE_PEAK_MAX         deg/s: the crank rig's move budget W (CrankBudget); TRIM_PEAK: deg/s, how fast a trim turns a leg (a speed, not a bound)
  MOVE_SPEED            a `move`'s speed per rig: a share (0,1] of the rig's own budget (the platform's plan_move speed; the crank's W)
  TRAJ_START_TOL, TRAJ_DT, TRAJ_MIN_N: a traj's start tolerance (deg), its sample step (s), its least samples
  EASE                  s: the ramp a pause or a resume takes to reach full rate
"""

HOLD_ERR, RAMP_ERR = 4.0, 4.0
TH_MIN, TH_MAX = 0.0, 95.0
MOVE_PEAK_MAX = 15.0
# A `move`'s speed is one share (0,1] of the rig's budget. The platform's default is the Move page's slider (60 %, web/control/move.js).
# The crank's default reproduces the old PEAK of 7 deg/s: the move's peak is speed · W (host/cranklevel/rigverbs.py move), W = MOVE_PEAK_MAX = 15 deg/s,
# so the share is 7 / 15 and 7/15 · 15 = 7 deg/s.
MOVE_SPEED = {"platform": 0.6, "crank-level": 7.0 / MOVE_PEAK_MAX}
RUN_PEAK = 600.0
TRIM_PEAK = 60.0
TRAJ_TH_MAX = 100.0
TRAJ_START_TOL = 0.5
TRAJ_DT = (0.002, 0.1)
TRAJ_MIN_N = 3
EASE = 0.8
ENABLE_TIMEOUT = 6.0  # s: an Enable not on by then is a failed one (the crank rig's; the platform's Enable is held to its own wait)

# The crank-level rig's map (the one definition, host/cranklevel/rigmap.py): a leg's crank angle q = MAP_SIGN·θ + MAP_OFFSET, θ the bench's theta
# (90 = vertical up). Even legs are mirrored (16 − θ), odd legs are not (θ − 16); the map is its own inverse per leg.
MAP_SIGN = (-1.0, 1.0, -1.0, 1.0, -1.0, 1.0)
MAP_OFFSET = (16.0, -16.0, 16.0, -16.0, 16.0, -16.0)
