"""Is a sighting the ball on the plate? The one place that is decided (host/session/modes.py Balance.frame asks); vision/
only finds sphere-like outlines of about the ball's size and says where they are and how big.

The validation gate of a tracker, with the ball's own physics as the bound:

- height, from the apparent diameter: more than AIR_MM above the plate is a ball in the air (read onto the plate it was a
  phantom 140 mm out that tilted the plate to its cap under a throw still 2.4 m up, Pitcher, process 273); more than SUNK_MM
  below is not a ball;
- place: within reach of the last one taken, SLACK_MM + V_MAX × the time since. The reach is from where it was seen, not
  from the filter's prediction: a push is an impulse no prediction holds, and a filter that followed something else
  predicts that thing;
- one out of reach, or after GAP_S without one taken, is read on the second sighting that agrees with it: one stray outline
  cannot move the ball, and a ball lost to something else (a hand taken for it, REAL 2026-12-12) is taken back a frame later.
"""

from __future__ import annotations

import math

AIR_MM = 20.0  # mm: the ball on the plate read at most 14 mm up, poked with a rod (99.9 % ≤ 9.2; 7127 REAL sightings 2026-12-12)
SUNK_MM = 30.0  # mm below the plate: 0.1 % of REAL 2026-12-12 sightings of the ball read lower than 27 mm
SLACK_MM = 15.0  # mm: the pixel reading and the pose belief; consecutive REAL sightings step <= 7.5 mm (99.9 %)
V_MAX = 2000.0  # mm/s: a ball faster than this has left the plate (REAL: 0.85 m/s at 99.9 %)
GAP_S = 0.05  # s: past it the track is old (frames come every 8–10 ms)

Sighting = tuple[float, float, float]  # (exposure s, x mm, y mm)


def _reach(a: Sighting, b: Sighting) -> bool:
    return math.hypot(b[1] - a[1], b[2] - a[2]) <= SLACK_MM + V_MAX * (b[0] - a[0])


class BallGate:
    def __init__(self):
        self.last: Sighting | None = None  # the last one taken
        self.other: Sighting | None = None  # the last one the track did not explain

    def judge(self, t: float, xy, height: float | None) -> str:
        """The sighting at `xy` (plate mm) at exposure `t`. "track": the ball followed; "new": a ball somewhere the followed
        one cannot be (or the first): what was known of the old is void; else why it is not read: "air", "sunk", "far",
        "unconfirmed". `height`: its center above where a resting ball's is, mm (None: no apparent diameter to tell)."""
        if height is not None and height > AIR_MM:
            return "air"
        if height is not None and height < -SUNK_MM:
            return "sunk"
        now = (t, float(xy[0]), float(xy[1]))
        fresh = self.last is not None and t - self.last[0] <= GAP_S
        near = self.last is not None and _reach(self.last, now)
        confirmed = self.other is not None and 0 < t - self.other[0] <= GAP_S and _reach(self.other, now)
        if not (fresh and near) and not confirmed:
            self.other = now
            return "far" if fresh else "unconfirmed"
        self.last, self.other = now, None
        return "track" if near else "new"
