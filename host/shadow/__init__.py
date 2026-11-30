"""The shadow twin (docs/unify-plan/05): a simulator fed the bytes that crossed a real (or emulated) machine's link, beside it.

  wiretap   the read-only byte tap on LinkCore (both directions, link-clock stamps; never blocks, never raises)
  machine   the shadow's C firmware machine on a ball-less Plant, in the real host's encoder frame (child process only)
  events    the link's records decoded into typed events (live and offline share it)
  metrics   residuals in encoder space at the real read times, windows, the state machine
  anchor    servo-pull anchoring (min-jerk to the real reading)
  engine    the child-process Shadow: tape host, runner, metrics; feed(records, info) -> frame.shadow block
"""
