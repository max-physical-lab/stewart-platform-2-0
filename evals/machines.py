"""The machine a simulated run stands in for: which ball lies on the plate, how the plate leans, its camera and how it is built, all drawn from the run's
seed. The one source of it, for the ball tests (evals/balltests.py), the gap to REAL (evals/simgap.py) and whatever learns in simulation.

    measured   the ball as hw/ballsample.py draws it, the machine within what was measured on REAL (MACHINE) and, how it is built, far wider (BUILD)
    learned    what REAL's recordings allow (evals/allowed.py), its numbers drawn together: held against recordings not learned from, it says if that is right
    training   `learned`, and one machine in WIDE_EACH `wide`, for what no recording had yet: what a policy is trained on
    wide       every number that decides how the ball and the plate move, over all that is physically possible (hw/ballsample.py RANGES, WIDE): what REAL's
               recordings are read against to say which of it they allow

`Drawn.numbers` has every number that was drawn, by name, so a run's row says which machine it was."""

from __future__ import annotations

import json
import math
from functools import cache
from pathlib import Path
from typing import NamedTuple

import numpy as np

from evals.perturb import Perturb
from hw.ball import BALLS
from hw.ballsample import RANGES, Range, of_run
from hw.beat import WIRE_S
from hw.camera import CameraSpec

# the machine a simulated run stands in for: a run draws its own from these. A measurement on REAL says where a range lies; how the machine is built and ages
# (springs, drives) is drawn far wider than it was measured, so that a law is judged on machines it was not tuned on
MACHINE = {
    "roll_deg": Range(
        -0.8,
        2.1,
        "MEASURED, REAL: 1.1 to 2.1 the lean the plate settled at under a ball at rest, 17 runs of 12-25 before Recalibrate measured the level; after it "
        "0.1 to 0.7 deg of lean are left, any way (evals/simgap.py, 20 runs of 12-26)",
    ),
    "pitch_deg": Range(-0.9, 0.8, "MEASURED with roll_deg: -0.9 to 0.6 before, 0.7 at the most after"),
    "latency_ms": Range(
        24.0,
        26.0,
        "MEASURED, REAL: exposure to the host, 24.6 to 25.1 the median of each of 20 runs of 12-25, 95 % of the frames under 26.3 at the most",
    ),
    "noise_px": Range(
        0.02,
        0.15,
        "MEASURED, REAL: what a frame of a rolling ball is off the parabola through the three before it is a noise of 0.007 to 0.014 mm (tennis, ping-pong, soft "
        "baseball; 30 ball tests) and of 0.033 to 0.055 (a capsule-toy ball; 4), at 0.33 mm a px. At rest it is 0.004 to 0.006: the 0.014 to 0.046 that a "
        "resting ball's sightings scatter by is a slow wander, not a noise from frame to frame",
        log=True,
    ),
}
BUILD = {  # x the simulated machine's own (evals/perturb.py)
    "side": Range(
        0.4,
        2.5,
        "MEASURED x 1: the plate rings sideways at 13.5 Hz (plant/sway.py). ASSUMED: 0.63 to 1.6 of that frequency",
        log=True,
    ),
    "tilt": Range(0.4, 2.5, "MEASURED x 1: it rings in tilt near 20 Hz. ASSUMED: as side", log=True),
    "ring": Range(0.5, 2.0, "MEASURED: 0.07 of critical along x, 0.21 along y, x 1 between them", log=True),
    "kp": Range(
        0.4,
        1.2,
        "MEASURED, REAL 12-25: asked for 0.2 mm at 12 Hz the encoders follow 45 deg late, the fitted servo (x 1) 17: x 0.4",
        log=True,
    ),
    "kv": Range(0.8, 1.25, "ASSUMED", log=True),
    "td": Range(0.5, 2.0, "ASSUMED", log=True),
    "j0": Range(0.8, 1.25, "ASSUMED", log=True),
}

# `wide`: these of hw/ballsample.py RANGES are what a ball of a known size and weight may still be; its lean and drives as below
BALL = (
    "k",
    "roll_deg",
    "breakaway_deg",
    "give_mm",
    "relief_deg",
    "relief_mm",
    "steep_deg",
    "steep_share",
    "heavy_mm",
    "sight_mm",
    "sight_len_mm",
)
WIDE = {
    "roll_deg": Range(-3.0, 3.0, "ASSUMED: twice the lean measured"),
    "pitch_deg": Range(-3.0, 3.0, "ASSUMED: as roll_deg"),
    "latency_ms": MACHINE["latency_ms"],
    "noise_px": Range(0.04, 0.4, "ASSUMED: to four times the measured scatter", log=True),
    **BUILD,
}


WIDE_EACH = 5
SEEN_WELL = {"sight_mm": 0.0, "sight_len_mm": 1.0}  # of a ball nothing was learned of in this


class Drawn(NamedTuple):
    level: list[float]  # deg, roll and pitch: what the host does not know of the plate's lean
    camera: CameraSpec
    build: Perturb
    ball: str  # the spec of the ball on the plate (hw/ballsample.py)
    numbers: dict[str, float]


def range_of(name: str) -> Range:
    """The range of the number `name` of a `wide` machine (`lean_deg`: how far it leans, any way)."""
    if name == "lean_deg":
        return Range(0.0, math.hypot(WIDE["roll_deg"].hi, WIDE["pitch_deg"].hi), WIDE["roll_deg"].origin)
    return RANGES[name] if name in BALL else WIDE[name]


def _drawn(m: dict[str, float], ball: str, more: dict[str, float]) -> Drawn:
    return Drawn(
        [round(m["roll_deg"], 3), round(m["pitch_deg"], 3)],
        CameraSpec(latency=m["latency_ms"] / 1000, noise_px=m["noise_px"], wire=WIRE_S),
        Perturb(**{name: round(m[name], 3) for name in BUILD}),
        ball,
        {**{("lean_" + n if n in ("roll_deg", "pitch_deg") else n): v for n, v in m.items()}, **more},
    )


def measured(truth: str, seed: int, attempt: int = 0) -> Drawn:
    """The machine of run `seed` (a shard or a rerun draws the same) with the ball `truth` (hw/ballsample.py of_run)."""
    rng = np.random.default_rng([seed, 1, attempt])
    m = {name: r.draw(rng) for name, r in {**MACHINE, **BUILD}.items()}
    return _drawn(m, of_run(truth, seed), {})


def wide(name: str, seed: int) -> Drawn:
    """A machine with a ball of the size and weight of `name` (hw/ball.py BALLS) and everything else of it unknown."""
    rng = np.random.default_rng([seed, 2])
    m = {n: r.draw(rng) for n, r in WIDE.items()}
    b = {n: RANGES[n].draw(rng) for n in BALL}
    return _drawn(m, ball_spec(name, b, seed), b)


@cache
def _allowed(name: str) -> tuple[dict[str, float], ...]:
    file = Path(__file__).with_name(f"allowed_{name}.json")
    if not file.exists():
        raise ValueError(f"no recordings of {name} were learned from: there is no {file.name} (evals/allowed.py)")
    doc = json.loads(file.read_text())
    return tuple(dict(zip(doc["names"], m, strict=True)) for m in doc["machines"])


def learned(name: str, seed: int) -> Drawn:
    """A machine that would have looked like REAL did with the ball `name`."""
    some = _allowed(name)
    rng = np.random.default_rng([seed, 3])
    got, way = some[int(rng.integers(len(some)))], rng.uniform(0.0, 2.0 * math.pi)
    lean = {"roll_deg": got["lean_deg"] * math.cos(way), "pitch_deg": got["lean_deg"] * math.sin(way)}
    m = {n: lean[n] if n in lean else got[n] for n in WIDE}
    b = {**SEEN_WELL, **{n: got[n] for n in BALL if n in got}}
    return _drawn(m, ball_spec(name, b, seed), b)


def training(name: str, seed: int) -> Drawn:
    return wide(name, seed) if seed % WIDE_EACH == WIDE_EACH - 1 else learned(name, seed)


def ball_spec(name: str, b: dict[str, float], seed: int) -> str:
    """The spec of a ball `name` with the numbers `b` (BALL); where its unevenness lies is the seed's."""
    r = BALLS[name].radius

    def slope(deg: float) -> float:
        return math.tan(math.radians(max(0.0, deg)))

    roll_s = r * slope(b["breakaway_deg"])
    fields = {
        "k": b["k"],
        "roll": min(roll_s, r * slope(b["roll_deg"])),
        "roll_s": roll_s,
        "give": max(0.0, b["give_mm"]) * 1e-3,
        "relief": slope(b["relief_deg"]),
        "relief_len": b["relief_mm"] * 1e-3,
        "relief_seed": seed,
        "steep": slope(b["steep_deg"]),
        "steep_share": b["steep_share"],
        "heavy": b["heavy_mm"] * 1e-3,
        "sight": b["sight_mm"] * 1e-3,
        "sight_len": b["sight_len_mm"] * 1e-3,
    }
    return f"{name}:" + ",".join(f"{n}={v:.4g}" for n, v in fields.items())
