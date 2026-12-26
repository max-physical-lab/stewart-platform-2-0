"""Is a sighting the ball on the plate, and how big is that ball? The one place both are decided (host/session/modes.py
Balance.frame asks); vision/ only finds sphere-like outlines of any ball's size and says where they are and how big.

The size (BallSize): the configured ball, or another that shows itself. One view cannot tell a small near ball from a big
far disc, so a sighting is read as the radius a ball resting on the plate would need to look so; another radius than the
configured is a ball's once such sightings stay alike and move — a round thing of the room does not (the camera is fixed).
Sightings continuous with a known ball whose resting radius walks gradually away are that ball leaving the plate (lifted
by hand): they teach no size, for a new ball appears at its size, not by walking from the known one's.
A ball at rest does not move by itself, and with no ball tracked nothing moves the plate (REAL and SIM: it was never seen), so
(Nudge) the plate goes sideways and back under an outline that stays still: a ball rides along, a thing of the room does not.
The other ball an earlier trial saw is read with from the first sighting (recall).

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

R_MM = (12.0, 50.0)  # mm: the balls read (vision/cli.py BALL_MM looks for the same)
SAME = 0.08  # resting radii of one ball differ less (the detector's diameter |p95| 1.5 %, x 1.15 in the radius)
HOLD_S = 0.3  # s: alike for this long, and moved, is a ball of that size
MOVED_PX = 8.0  # px: the detector's noise on a still outline is under 1 px
STILL_S = (
    1.0  # s an outline of another size is watched, unmoved and with no ball tracked, before the plate moves to tell
)
NUDGE_MM = 6.0  # mm the plate goes sideways and back; MOVED_PX is about 2 mm at the plate
NUDGE_S = (
    1.0  # s: peak 144 mm/s², a lean of 0.85°, under every ball's breakaway (hw/ballsample.py: 1.0° at least): it rides
)

Sighting = tuple[float, float, float]  # (exposure s, x mm, y mm)
Outline = tuple[float, float, float]  # (u px, v px, resting radius mm)


def _reach(a: Sighting, b: Sighting) -> bool:
    return math.hypot(b[1] - a[1], b[2] - a[2]) <= SLACK_MM + V_MAX * (b[0] - a[0])


class BallSize:
    def __init__(self, radius_mm: float):
        self.prior = self.other = float(radius_mm)  # the configured ball, and the last other one that showed itself
        self._run: list | None = None  # sightings alike: [first t, last t, first u, v, mean radius, count, moved]
        self._prev: tuple[float, float] | None = None  # (t, resting radius) of the last sighting with a diameter
        self._home: float | None = None  # a known radius this sighting stream stands at (None: at no known ball)
        self._away = False  # the stream walked gradually from _home: that ball is off the plate, teaching no size

    def recall(self, radius_mm: float | None) -> None:
        """The other ball an earlier trial saw (host/served/seenball.py): known from the first sighting, learned over as any other."""
        if radius_mm is not None and R_MM[0] <= radius_mm <= R_MM[1]:
            self.other = float(radius_mm)

    def radius(self, t: float, px, rest: float | None) -> float:
        """The radius (mm) to read the sighting at pixel `px` with: of the two balls known, the one it looks more like.
        `rest`: the radius a ball resting on the plate would need to look so (None: no apparent diameter to tell)."""
        if rest is None:
            return self.prior
        self._stream(t, float(rest))
        if R_MM[0] <= rest <= R_MM[1]:
            self._learn(t, float(px[0]), float(px[1]), rest)
        return min((self.prior, self.other), key=lambda r: abs(r - rest))

    def _stream(self, t: float, rest: float) -> None:
        """Where this sighting stream stands: at a known ball (`_home`), walked away from it (`_away`), or at
        neither. A stream starts where it stands; after a gap it is the same stream only at the same resting
        radius (a ball the detector blinked on), else another thing has taken the camera."""
        known = min((self.prior, self.other), key=lambda r: abs(r - rest))
        near = abs(rest - known) <= SAME * known
        prev = self._prev
        if prev is None or (t - prev[0] > GAP_S and abs(rest - prev[1]) > SAME * prev[1]):
            self._home, self._away = (known if near else None), False
        elif self._home is None:
            self._home = known if near else None
        elif abs(rest - self._home) <= SAME * self._home:
            self._away = False
        elif self._away:
            if abs(rest - prev[1]) > SAME * prev[1]:  # jumped: another thing appeared
                self._home, self._away = (known if near else None), False
        elif abs(rest - prev[1]) <= SAME * prev[1]:
            self._away = True
        else:
            self._home, self._away = (known if near else None), False
        self._prev = (t, rest)

    def still(self, t: float) -> Outline | None:
        """The outline of another size that is in view at host time `t` and has not moved for STILL_S (None: none)."""
        run = self._run
        if (
            run is None
            or self._away
            or run[6]
            or t - run[1] > STILL_S / 4
            or run[1] - run[0] < STILL_S
            or abs(run[4] - self.prior) <= SAME * self.prior
        ):
            return None
        return run[2], run[3], run[4]

    def _learn(self, t: float, u: float, v: float, rest: float) -> None:
        if self._away:  # the known ball off the plate: its resting radius is its height, not its size
            self._run = None
            return
        run = self._run
        if run is None or t - run[1] > GAP_S or abs(rest - run[4]) > SAME * run[4]:
            self._run = [t, t, u, v, rest, 1, False]
            return
        run[1], run[5] = t, min(run[5] + 1, 50)
        run[4] += (rest - run[4]) / run[5]
        run[6] = run[6] or math.hypot(u - run[2], v - run[3]) >= MOVED_PX
        if run[6] and t - run[0] >= HOLD_S:
            self.other = (
                self.prior if abs(run[4] - self.prior) <= SAME * self.prior else run[4]
            )  # (the same ball, read a bit off)


class Nudge:
    """The plate's x offset that tells a still ball from a thing of the room: once per outline, out and back with no step in
    position, speed or acceleration (64 s³(1−s)³)."""

    def __init__(self):
        self.t0 = -math.inf
        self.tried: list[Outline] = []

    def __call__(self, t: float, still: Outline | None) -> float:
        """The offset (mm) at host time `t`; `still`: the outline to tell about (None: none, or a ball is tracked). A nudge
        begun is finished whatever `still` becomes."""
        if t - self.t0 >= NUDGE_S:
            if still is None or any(
                math.hypot(still[0] - u, still[1] - v) < MOVED_PX and abs(still[2] - r) <= SAME * r
                for u, v, r in self.tried
            ):
                return 0.0
            self.tried.append(still)
            self.t0 = t
        s = (t - self.t0) / NUDGE_S
        return NUDGE_MM * 64.0 * (s * (1.0 - s)) ** 3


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
