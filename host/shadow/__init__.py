"""The shadow twin (docs/unify-plan/05): a simulator fed the bytes that crossed a real (or emulated) machine's link, beside it.

  wiretap   the read-only byte tap on LinkCore (both directions, link-clock stamps; never blocks, never raises)
  machine   the shadow's SimMachine on a ball-less Plant, at the C firmware's F5 speed (child process only)
  events    the link's records decoded into typed events (live and offline share it)
  metrics   residuals in encoder space at the real read times, windows, the state machine
  anchor    servo-pull anchoring (min-jerk to the real reading)
  engine    the child-process Shadow: tape host, runner, metrics; feed(records, info) -> frame.shadow block
"""
