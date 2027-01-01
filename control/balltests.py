"""The ball tests: what a Balance is asked at each level, in one table that the simulator, the hub, the client and the report read.

The model is an arm's pose control: the ball is the tool, the plate is the arm. A mode moves one thing at a time, so a failure says which part
to look at:

    G  goals    the point the ball is to rest at jumps; nothing pushes the ball
    H  hold     the point stays; the ball is thrown through it, as a hand's push there would send it, as fast as the level says
    F  follow   the point the ball is to be at goes along a path; nothing pushes the ball

Each mode has levels, each harder than the one before. A test (`G4`) with a seed is a `Program`: the same orders at the same times on every machine.

A run has three parts. The start: the ball is brought to CENTRE and has to stay within REST_MM of it for REST_S; how it got there is recorded and not
scored. The program: SECS long, its clock from the end of the start, played by the host's own tick (host/session/ballplay.py). The end: the ball is brought
to CENTRE and left at rest on the plate it lies still on, the level or the tilt that held it there (host/session/modes.py). host/base/balljudge.py judges a run, evals/balltests.py climbs the levels."""

from __future__ import annotations

import math
import random
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from control.reference import Path

CENTRE = (0.0, 0.0)  # mm, plate: where every run starts and ends
REACH_MM = 100.0  # a point's or a path's farthest from the centre: 20 inside the rail (host/base/ballscore.py RAIL_MM), for the approach's overshoot
SECS = 24.0  # s a program lasts: four pushes, or six points at the slowest rate; a 30 s run with its start and end

REST_MM, REST_S = 20.0, 0.5  # the ball rests at CENTRE: within this of it, for this long
REST_V = 30.0  # mm/s: a ball slower than this is at rest (a push then gives it the speed it is to)
START_S = (
    10.0  # s the start may take (a ball at the rail is home in 2.3 s, REAL 12-24); past it there is nothing to judge
)
SEEN_MIN = 0.95  # of the program's time: a run that saw the ball less is void


@dataclass(frozen=True)
class Goals:
    """A level of G: every `every` s a new point `step` mm (shortest, longest) from the one before, on a bearing the seed draws; `back`: called CENTRE
    again that many s after each; `arrive_s`: each point is to be reached, and kept to the next, within that (None: only the rail is judged)."""

    step: tuple[float, float]
    every: float
    back: float | None = None
    arrive_s: float | None = None


@dataclass(frozen=True)
class Pushes:
    """A level of H: every PUSH_EVERY_S the ball goes through CENTRE at `speed` (mm/s), on a bearing the seed draws, and is to stay there. Its run-up is
    from a point `run_up` mm before CENTRE."""

    speed: float
    run_up: float = 90.0  # (at 300 mm/s the ball needs 88 to come to speed: control/pointplan.py `throw`)


@dataclass(frozen=True)
class Follow:
    """A level of F: a path of `shape` (control/reference.py SHAPES; `irregular`: the one `drawn` draws), `size` mm at its farthest from the centre, gone
    round once every `lap` s. It grows from the centre to that size in `ramp` s, and shrinks back to it at the end. The run's seed turns it about the
    centre. On the way, every HANDLE_EVERY_S, the ball is handled as `do` says, each time over `over` s (the shorter, the sharper):

        back    it goes back the way it came
        stop    it stops where it is for REST_ON_WAY_S
        change  it goes over to the next of the curves `to`, round and round
        push    it is pushed off its path at `speed` mm/s, on a bearing the seed draws
    """

    shape: str
    size: float
    lap: float
    drawn: int = 0
    do: str = ""
    over: float = 0.0
    to: tuple[Follow, ...] = ()
    speed: float = 0.0
    ramp: float = 3.0


ARRIVE_S, ARRIVE_MM = 1.5, 10.0  # G: a point is reached within this long, and kept, to this distance
BACK_S, BACK_MM = 1.5, 20.0  # H: this long after a push the ball is within this of CENTRE again, and stays
PUSH_EVERY_S = 6.0  # H: s from one push to the next
PUSH_AT_S = 1.8  # s from the order to where its run-up starts to the push
PUSH_WAIT_S = 0.6  # s the push then waits for the ball to rest there
FULL_RAMP_S = 6.0  # F, the levels that find the limit: grown in this, a path asks the plate to turn 2 % faster than a full lap does; in 3 s, 14 %
HANDLE_EVERY_S = 4.0  # F: s from one handling of the ball to the next: four in a run
REST_ON_WAY_S = 1.5  # F: s from the stop to the start again
OFF_MM = (15.0, 40.0)  # F: the ball's distance from where it is to be, in the whole program: rms and largest

LEVELS: dict[str, tuple[Goals | Pushes | Follow, ...]] = {
    "G": (
        Goals((40.0, 40.0), 4.0, arrive_s=ARRIVE_S),
        Goals((40.0, 80.0), 3.0, arrive_s=ARRIVE_S),
        Goals((40.0, 80.0), 4.0, back=1.2),
        Goals((60.0, 100.0), 1.0),
        Goals((80.0, 100.0), 0.6),
        Goals((200.0, 200.0), 0.45),  # from one side of the reach to the other
    ),
    "H": (  # (the slowest from nearer: a ball that friction holds on its way is through CENTRE BACK_S before the next order all the same)
        Pushes(50.0, 60.0),
        *(Pushes(v) for v in (100.0, 150.0, 200.0, 250.0, 300.0)),
    ),
    "F": (  # the first six each ask for more tilt than the one before; the ball's fastest:
        Follow("circle", 40.0, 6.0),  # 42 mm/s
        Follow("circle", 60.0, 4.0),  # 94
        Follow("figure8", 60.0, 4.0),  # 133
        Follow("circle", 60.0, 2.5),  # 151
        Follow("irregular", 80.0, 7.5, drawn=4),  # 184
        Follow("circle", 60.0, 1.8),  # 209
        Follow("circle", 60.0, 1.5),  # 251, faster
        Follow("circle", 90.0, 1.9),  # 298, farther out
        Follow(
            "circle",
            80.0,
            2.4,
            do="change",
            over=1.2,
            to=(Follow("figure8", 80.0, 3.2), Follow("irregular", 80.0, 7.5, drawn=4), Follow("circle", 80.0, 2.4)),
        ),
        Follow("circle", 80.0, 2.5, do="stop", over=0.8),
        Follow("circle", 80.0, 3.0, do="back", over=0.8),
        Follow("circle", 60.0, 2.5, do="push", over=1.2, speed=150.0),
        Follow("figure8", 100.0, 2.6),  # 342
        Follow("circle", 100.0, 1.7, ramp=FULL_RAMP_S),  # 370
        Follow("circle", 100.0, 1.6, ramp=FULL_RAMP_S),  # 393, all but the law's fastest (evals/pathlimits.py)
        Follow("circle", 100.0, 1.5, ramp=FULL_RAMP_S),  # 419, past it
        Follow("circle", 100.0, 1.35, ramp=FULL_RAMP_S),  # 465, all but the whole cone
    ),
}
TESTS = tuple(f"{mode}{n}" for mode, levels in LEVELS.items() for n in range(1, len(levels) + 1))
TESTABLE = TESTS + ("ID",)  # what `--test` takes: the levels, and the ball-id programme
# (control/ballid.py TEST) - a programme, not a level: no ladder climbs it and no verdict passes it


Rows = tuple[tuple[float, float, float], ...]


@dataclass(frozen=True)
class Program:
    """One run's orders and its pass marks. Times are s from the program's start, points mm on the plate."""

    test: str
    seed: int
    secs: float
    targets: Rows = ()  # (t, x, y), increasing in t
    pushes: Rows = ()  # (t, vx, vy mm/s), increasing in t: CENTRE is the target from each on
    arrive_s: float | None = None
    arrive_mm: float = ARRIVE_MM
    path: Path | None = None  # what the ball is to follow, from 0 to `secs`
    off_mm: tuple[float, float] = OFF_MM

    def to_dict(self) -> dict[str, Any]:
        """As a tape keeps it: what was asked of that run, whatever the table says later."""
        return {**asdict(self), "targets": [list(x) for x in self.targets], "pushes": [list(x) for x in self.pushes]}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Program:
        """`to_dict`'s, or one a tape kept before there were pushes or paths."""
        rows = {k: tuple((float(t), float(x), float(y)) for t, x, y in d.get(k, ())) for k in ("targets", "pushes")}
        if path := d.get("path"):
            from control.reference import Path  # lazy: numpy (the verb table reads this module, and loads without it)

            path = Path.from_dict(path)
        return cls(**{**d, **rows, "path": path, "off_mm": tuple(d.get("off_mm", OFF_MM))})


def program(test: str, seed: int) -> Program:
    """The test `test` (TESTS) as `seed` draws it. ValueError: no such test, or a seed that is no whole number from 0."""
    if test not in TESTS:
        raise ValueError(f"test {test!r}: one of {', '.join(TESTS)}")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError(f"seed {seed!r}: a whole number from 0")
    level = LEVELS[test[0]][int(test[1:]) - 1]
    rng = random.Random(f"{test}/{seed}")  # (a string seed: the same draws in every process and on every machine)
    if isinstance(level, Pushes):
        targets, pushes = _pushes(rng, level)
        return Program(test, seed, SECS, targets, pushes)
    if isinstance(level, Follow):
        return Program(test, seed, SECS, path=_way(rng, level))
    return Program(test, seed, SECS, _points(rng, level), arrive_s=level.arrive_s)


def round_speed(test: str) -> float | None:
    """mm/s of the ball at a level of F that is a circle gone round and nothing more (None: any other test)."""
    level = LEVELS[test[0]][int(test[1:]) - 1]
    if isinstance(level, Follow) and level.shape == "circle" and not level.do:
        return 2 * math.pi * level.size / level.lap
    return None


def _way(rng: random.Random, level: Follow) -> Path:
    from control.reference import path  # lazy: numpy

    turn = rng.uniform(0, 2 * math.pi)

    def curve(c: Follow) -> Path:
        return path(c.shape, c.size, c.lap, c.ramp, SECS, c.drawn, turn)

    out = curve(level)
    times = [level.ramp + HANDLE_EVERY_S * (n + 0.5) for n in range(int((SECS - 2 * level.ramp) / HANDLE_EVERY_S))]
    for n, at in enumerate(times if level.do else ()):
        if level.do == "back":
            out = out.back(at, level.over)
        elif level.do == "stop":
            out = out.stop(at, at + REST_ON_WAY_S, level.over)
        elif level.do == "change":
            c = curve(level.to[n % len(level.to)])
            out = out.change(at, level.over, c.terms, c.lap)
        else:
            bearing = rng.uniform(0, 2 * math.pi)
            out = out.kick(at, level.over, *(round(level.speed * f(bearing), 1) for f in (math.cos, math.sin)))
    return out


def _points(rng: random.Random, level: Goals) -> Rows:
    out: list[tuple[float, float, float]] = []
    at = CENTRE
    for n in range(round(SECS / level.every)):
        when = n * level.every
        at = _step(rng, at, rng.uniform(*level.step))
        out.append((round(when, 3), round(at[0], 1), round(at[1], 1)))
        if level.back is not None:
            out.append((round(when + level.back, 3), *CENTRE))
            at = CENTRE
    return tuple(out)


def _pushes(rng: random.Random, level: Pushes) -> tuple[Rows, Rows]:
    """(the points the pushes start from, the pushes)."""
    targets, pushes = [], []
    for n in range(round(SECS / PUSH_EVERY_S)):
        a, when = rng.uniform(-math.pi, math.pi), n * PUSH_EVERY_S
        x, y = math.cos(a), math.sin(a)
        targets.append((round(when, 3), round(-level.run_up * x, 1), round(-level.run_up * y, 1)))
        pushes.append((round(when + PUSH_AT_S, 3), round(level.speed * x, 1), round(level.speed * y, 1)))
    return tuple(targets), tuple(pushes)


def _step(rng: random.Random, at: tuple[float, float], d: float) -> tuple[float, float]:
    """A point `d` mm from `at` inside the reach, on a random bearing among those that stay in it; a step longer than the way to the far side of the
    reach is cut to it."""
    r = math.hypot(*at)
    d = min(d, r + REACH_MM)
    turn = math.pi  # how far the bearing may be from straight through the centre
    if r > 0:
        turn = math.acos(min(1.0, max(-1.0, (r * r + d * d - REACH_MM * REACH_MM) / (2 * r * d))))
    a = math.atan2(-at[1], -at[0]) + rng.uniform(-turn, turn)
    return at[0] + d * math.cos(a), at[1] + d * math.sin(a)
