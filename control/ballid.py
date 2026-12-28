"""What is this ball? The rocking programme that tells: played on a hub through `mode balance --test ID`
(host/served/realmodes.py; the same orders on the simulator, the emulator and the real machine, as every
ball test), and in the simulator study (evals/ballid.py, which reads the card off it). This module is
the one home of the programme; the estimator and the card are evals/ballidfit.py and evals/ballid.py,
which a hub does not import - a hub only plays what is here.

`programme`: a 4 s wake circle, then `SECS` s of rocking (3-6 deg of tilt) in nine segments of 6-7 s -
figure-8s and circles of different sizes, laps and turns, one irregular - as a control/balltests.py
Program whose path is a control/reference.py Path (CLAUDE.md rule 10: a path the balancer follows; the
host believes in a tennis ball throughout - the filter and the law may keep believing so).

Why this shape (Fisher information, D-optimal design as in robot payload identification: Swevers et
al., Optimal robot excitation and identification; Pintelon & Schoukens, System Identification):
k is told from the tilt's gain, the offset from a pull that turns with the ball (wavelength the
circumference), drag from a force that turns with the velocity, the level from a constant. One
circle at one speed confounds all four (the offset's regressor is collinear with the tilt's there -
the Fisher score of a plain circle is ~15x worse than a varied programme's, and measured single-run
k from ordinary path tests scattered -1.6..2 for one tennis ball). Varied directions, laps and
speeds (a figure-8's speed runs 0 to its max inside a lap) decorrelate the four; the tilt amplitude
is set by the acceleration cap (720 mm/s^2 of path acceleration per segment = 6.5 deg for the believed tennis
ball), the reach by the rail (path within 62 mm).

The wake is the ball rolling before the programme proper begins: the path spirals out to 62 mm over
its 3 s ramp at under 60 mm/s, so a ball that friction holds comes loose toward a point still slow and
a full reach away (the push on it grows to its breakaway within the ramp), instead of far behind a
running path, which threw it across the plate. A shorter fade or a wider path threw a heavy ball off
the plate at the fade's acceleration spike.

No level to pass: ID is in no ladder (control/balltests.py LEVELS, TESTABLE). A run of it is judged
only for the rail and the camera (host/base/balljudge.py); whether the ball kept to the path at the
levels' marks is not asked, and the card is read from the recording, not from a verdict.

Measured in simulation (evals/ballid.py --study, the card at 60 s, drawn balls it was not tuned on):
seeds 600-699: k off by 0.075 rms (bias +0.017), 95 % within twice the stated error, the offset off by
0.08 mm rms; seeds 700-899: 0.055 rms (bias +0.010), 97 % within twice the stated error, offset 0.08 mm
rms. A heavy side is told from 0.6 mm on for a tennis ball (its felt pulls alike, evals/ballidfit.py SKIN) and
from 0.1 mm for a smooth one. No ball of the 300 reached the rail (the farthest came to 98 mm; the rail is at 120 mm).
"""

from __future__ import annotations

import math

from control.balltests import Program
from control.reference import Path, asks, path

TEST = "ID"  # the --test name a hub plays this programme by (no level, control/balltests.py TESTABLE)
SECS = 60.0  # s the programme lasts on a hub
HOST_K = 0.55  # the tennis ball the host believes in (hw/ball.py BALLS["tennis"].k)
A_CAP = 720.0  # mm/s^2 of path acceleration per segment: (1+HOST_K)*A_CAP/G_MM of tilt = 6.5 deg;
# the fades between segments spike the asked acceleration briefly (tests/test_ballid.py pins the assembled
# numbers: peak tilt 6.5 deg inside a segment, far inside the certified cone)
REACH = 62.0  # mm: the path's farthest from the centre (the rail is at 120, control/balltests.py REACH_MM=100)
FADE = 3.0  # s: the blend between segments (a shorter fade's spike threw a heavy ball off the plate)
SPEED = 330.0  # mm/s: the path's fastest point
WAKE = (4.0, "circle", REACH, 8.0, 0.0, 0)  # (seconds, shape, size mm, lap s, turn rad, drawn): the
# opening the ball rolls on before the programme proper (the module docstring)
# (seconds, shape, size mm, lap s, turn rad, drawn): nine segments, 60 s. Every 20 s the mix repeats
# turned and resized, so even a 10 s prefix holds two shapes at two speeds.
SEGMENTS = (
    (7.0, "figure8", 62.0, 2.6, 0.0, 0),
    (7.0, "circle", 48.0, 1.8, 0.0, 0),
    (6.0, "figure8", 54.0, 2.2, 1.57, 0),
    (7.0, "circle", 66.0, 2.4, 0.0, 0),
    (7.0, "figure8", 58.0, 2.3, 0.7, 0),
    (6.0, "irregular", 68.0, 6.0, 0.0, 4),
    (7.0, "figure8", 66.0, 2.8, 2.1, 0),
    (7.0, "circle", 52.0, 2.0, 0.0, 0),
    (6.0, "figure8", 50.0, 1.9, 1.3, 0),
)


def _seg_terms(shape, size, lap, turn, drawn):
    """One segment's curve terms, scaled so the segment meets the caps on its own (the blend of two
    capped curves stays capped, bar the fade's cross terms, which the assembled check below catches)."""
    probe = path(shape, size, lap, 3.0, max(20.0, 3 * lap), drawn, turn)
    a = asks(probe)
    s = min(1.0, A_CAP / a["accel"], REACH / a["reach"], SPEED / a["speed"])

    def down4(v: float) -> float:  # toward zero: rounding a scaled term up would pass the cap
        return math.copysign(math.floor(abs(v) * 1e4) / 1e4, v)

    return tuple((k, down4(x * s), down4(y * s)) for k, x, y in probe.terms)


def programme(secs: float | None = None, seed: int = 0) -> Program:
    """The rocking programme of `secs` s (default SECS) as a ball-test Program named TEST, its path the
    Balancer follows. `seed`: the run's seed, kept in the Program (the programme itself is one, undrawn).
    ValueError: a seed that is no whole number from 0."""
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError(f"seed {seed!r}: a whole number from 0")
    secs = SECS if secs is None else float(secs)
    out = Path(_seg_terms(WAKE[1], WAKE[2], WAKE[3], WAKE[4], WAKE[5]), WAKE[3], 3.0, secs)
    at = WAKE[0]  # cumulative segment ends are the change times
    for dur, shape, size, lap, turn, drawn in SEGMENTS:
        if at >= secs - 1.3:
            break
        out = out.change(at, FADE, _seg_terms(shape, size, lap, turn, drawn), lap)
        at += dur
    return Program(TEST, seed, secs, path=out)
