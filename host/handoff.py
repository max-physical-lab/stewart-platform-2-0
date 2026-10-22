"""Catch's hand-off height to Balance, apart from host/catchspec.py so a module that needs only the number (host/extfeed.py) does not load catching/stroke.py."""

HAND_HOP = 10.0  # mm: a hop lower than this is Balance's: too short (~90 ms) to plan in time
# (n_min frames 25 ms + latency ≤ 40 + plan_delay 10 + commit 20); a ping-pong ball left hopping 1–8 mm
# for 0.5 s with nothing in control rolled off at 170 mm/s (gates)
