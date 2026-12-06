"""The shadow: a simulator fed the bytes that crossed a real (or emulated) machine's link, run offline on a raw log (python -m
host.shadow.replay) to measure the residual between the sim and the real machine. Not on any live page.

  machine   the shadow's C firmware machine on a ball-less Plant, in the real host's encoder frame
  events    the link's records decoded into typed events
  metrics   residuals in encoder space at the real read times, and the windows
  anchor    servo-pull anchoring (min-jerk to the real reading)
  engine    Shadow: tape host, runner, metrics; feed(records, theta) replays the records
  replay    the raw log through Shadow, in link time: the offline entry point
"""
