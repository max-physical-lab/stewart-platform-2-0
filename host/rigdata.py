"""The crank-level rig's limits, as data (P1.14b2: rig limits are data; crankrig defines none). Numbers only: each rig's safety layer reads them
from here, so one definition per number. Theta is a leg's crank angle as the bench calls it (90 = vertical up, 0 = horizontal out).

  HOLD_ERR / RAMP_ERR   deg a leg may read from its command (held / ramped) before Stop
  RUN_PEAK              deg/s: the one bound of a run's speed (a cosine's peak, a traj's fastest sample step)
  TH_MIN..TH_MAX        theta a `move` may ask for; a traj may span 0..TRAJ_TH_MAX
  MOVE_PEAK_MAX         deg/s: the fastest `move`;  TRIM_PEAK: deg/s, how fast a trim turns a leg (a speed, not a bound)
  TRAJ_START_TOL, TRAJ_DT, TRAJ_MIN_N: a traj's start tolerance (deg), its sample step (s), its least samples
  EASE                  s: the ramp a pause or a resume takes to reach full rate
"""

HOLD_ERR, RAMP_ERR = 4.0, 4.0
TH_MIN, TH_MAX = 0.0, 95.0
MOVE_PEAK_MAX = 15.0
RUN_PEAK = 600.0
TRIM_PEAK = 60.0
TRAJ_TH_MAX = 100.0
TRAJ_START_TOL = 0.5
TRAJ_DT = (0.002, 0.1)
TRAJ_MIN_N = 3
EASE = 0.8
