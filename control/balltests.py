"""The ball tests: what a Balance is asked at each level, in one table that the simulator, the hub, the client and the report read.

The model is an arm's pose control: the ball is the tool, the plate is the arm. A mode moves one thing at a time, so a failure says which part
to look at:

    G  goals    the point the ball is to rest at jumps; nothing pushes the ball

Each mode has levels, each harder than the one before. A test (`G4`) with a seed is a `Program`: the same orders at the same times on every machine.

A run has three parts. The start: the ball is brought to CENTRE and has to stay within REST_MM of it for REST_S; how it got there is recorded and not
scored. The program: SECS long, its clock from the end of the start, played by the host's own tick (host/session/ballplay.py). The end: the ball is brought
to CENTRE and left at rest on a level plate (host/session/modes.py). host/base/balljudge.py judges a run, evals/balltests.py climbs the levels."""

from __future__ import annotations

import math
import random
from dataclasses import asdict, dataclass
from typing import Any

CENTRE = (0.0, 0.0)  # mm, plate: where every run starts and ends
REACH_MM = 100.0  # a point's farthest from the centre: 20 inside the rail (host/base/tracking.py RAIL_MM), for the approach's overshoot
SECS = 24.0  # s a program lasts: six pushes or points at the slowest rate, a 30 s run with its start and end

REST_MM, REST_S = 20.0, 0.5  # the ball rests at CENTRE: within this of it, for this long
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


ARRIVE_S, ARRIVE_MM = 1.5, 10.0  # G: a point is reached within this long, and kept, to this distance

LEVELS: dict[str, tuple[Goals, ...]] = {
    "G": (
        Goals((40.0, 40.0), 4.0, arrive_s=ARRIVE_S),
        Goals((40.0, 80.0), 3.0, arrive_s=ARRIVE_S),
        Goals((40.0, 80.0), 4.0, back=1.2),
        Goals((60.0, 100.0), 1.0),
        Goals((80.0, 100.0), 0.6),
        Goals((200.0, 200.0), 0.45),  # from one side of the reach to the other
    ),
}
TESTS = tuple(f"{mode}{n}" for mode, levels in LEVELS.items() for n in range(1, len(levels) + 1))


@dataclass(frozen=True)
class Program:
    """One run's orders and its pass marks. Times are s from the program's start, points mm on the plate."""

    test: str
    seed: int
    secs: float
    targets: tuple[tuple[float, float, float], ...] = ()  # (t, x, y), increasing in t
    arrive_s: float | None = None
    arrive_mm: float = ARRIVE_MM

    def to_dict(self) -> dict[str, Any]:
        """As a tape keeps it: what was asked of that run, whatever the table says later."""
        return {**asdict(self), "targets": [list(x) for x in self.targets]}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Program:
        return cls(**{**d, "targets": tuple((float(t), float(x), float(y)) for t, x, y in d["targets"])})


def program(test: str, seed: int) -> Program:
    """The test `test` (TESTS) as `seed` draws it. ValueError: no such test, or a seed that is no whole number from 0."""
    if test not in TESTS:
        raise ValueError(f"test {test!r}: one of {', '.join(TESTS)}")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError(f"seed {seed!r}: a whole number from 0")
    level = LEVELS[test[0]][int(test[1:]) - 1]
    rng = random.Random(f"{test}/{seed}")  # (a string seed: the same draws in every process and on every machine)
    return Program(test, seed, SECS, _points(rng, level), level.arrive_s)


def _points(rng: random.Random, level: Goals) -> tuple[tuple[float, float, float], ...]:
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
