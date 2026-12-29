"""Unknown balls: the one source of randomized and overridden balls (the controller benchmark, agentbench's "unknown ball" task, the
emulated hub's `--truth-ball`). A ball is named by a spec string, so a flag, an env var, a hub verb and a recording all carry it as text:

    tennis                     a ball of hw/ball.py BALLS
    rand:7                     sample_ball(7): the same ball for the same seed, on every machine
    tennis:roll_s=3e-3,mass=0.05    a ball of BALLS with fields replaced (the field names of hw.ball.Ball); tennis:relief=0 is the round one
    tennis:draw=7              the 7th draw of a ball of BALLS: what was measured to differ (OWN) drawn, the rest as in BALLS

`resolve(spec)` is the only reader, `of_run` gives the ball of a study's run. Every range below states where it comes from. Level bias is not here: it belongs to the plate (the IMU's
z offset, ±1.3°, #605), the same for every ball, so a ball sampler that drew it would mix two things.

What the host believes is not the ball's business: a hub's belief is its `--ball` (a name of BALLS); the physics is the truth ball. Zero
calibration is a truth that differs from the belief.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, fields, replace

import numpy as np

from hw.ball import BALLS, CONTACT_W, Ball, damping_ratio

RAND = "rand"  # the head of a spec that draws every number of the ball


@dataclass(frozen=True)
class Range:
    lo: float
    hi: float
    origin: str  # where the bounds come from (the measurement or the catalog), and what is only assumed
    log: bool = False  # drawn uniformly in the logarithm (a scale, not an offset)

    def draw(self, rng: np.random.Generator) -> float:
        if self.log:
            return float(math.exp(rng.uniform(math.log(self.lo), math.log(self.hi))))
        return float(rng.uniform(self.lo, self.hi))


RANGES: dict[str, Range] = {
    "breakaway_deg": Range(
        1.0,
        4.2,
        "MEASURED, REAL tennis ball: 2.1° (docs/simulation.md); the upper bound, a surface that holds twice as much, is ASSUMED. It is the surface's own hold: a "
        "ball's dents and heavy side hold it too and are drawn on their own (relief_deg, steep_deg, heavy_mm), as the tennis ball laid on the plate went at "
        "6.6–7.2° (12-24), 2.1 + 0.7 + 4.0. roll_s = radius·tan(angle).",
    ),
    "radius": Range(
        0.020,
        0.0343,
        "CATALOG: a ping-pong ball's 20 mm (ITTF) to a tennis ball's upper 68.6 mm diameter (ITF Appendix I); golf 21.3 mm and tennis 33.5 mm lie inside",
        log=True,
    ),
    "density": Range(
        80.0,
        1130.0,
        "CATALOG: mean density, mass over the sphere's volume: ping-pong 2.7 g at 20 mm 81 kg/m³ (a shell) to golf 45.93 g at 21.3 mm 1129 kg/m³ (tennis: 366); "
        "mass is drawn through it so no ball is lighter than a shell or denser than a golf ball for its size",
        log=True,
    ),
    "k": Range(
        0.4,
        0.86,
        "PHYSICS: I = k·m·r², the solid sphere 2/5 to the thin shell 2/3 (hw/ball.py: ping-pong 0.66, tennis 0.55, golf 0.40); MEASURED above it: all of a "
        "REAL ball's F levels in one fit read ping-pong 0.75 (95 %: 0.66–0.85) and a soft baseball 0.75 (0.63–0.86, less the reading's own bias on a dented "
        "ball); one 40 s run alone scatters over 0.45–0.9, so no single run is a bound",
    ),
    "restitution": Range(
        0.70,
        0.90,
        "CATALOG: tennis 0.75, golf 0.80, ping-pong 0.87 (hw/ball.py), ASSUMED on the PMMA plate, not measured here",
    ),
    "mu": Range(0.18, 0.5, "ASSUMED, as hw/ball.py: kinetic friction, golf 0.18 (Cross 2002) to tennis 0.5"),
    "mu_s": Range(
        0.4,
        0.7,
        "ASSUMED, as hw/ball.py: MuJoCo's contact friction, the catalog's 0.4 to tennis 0.6 and a margin; raised to mu when below it",
    ),
    "roll_deg": Range(
        0.15,
        3.2,
        "MEASURED 1.4 for the REAL tennis ball (docs/simulation.md), the bounds ASSUMED: the upper one is the resistance the balance law's filter leaves room "
        "for (control/estimator.py bias_max). roll = radius·tan(angle), at most roll_s: where the draw is over the breakaway, the ball has none above its "
        "rolling resistance",
    ),
    "cd": Range(
        0.47,
        0.55,
        "CATALOG: smooth sphere 0.47 (golf, ping-pong) to the fuzzy tennis ball 0.55 (Mehta and Pallis 2001)",
    ),
    "softness": Range(
        0.0,
        1.0,
        "CATALOG: 0 the hard contact of golf and ping-pong (2000 rad/s, 1 ms at 8 m/s), 1 tennis (400 rad/s, 5 ms at 10 m/s), log-interpolated",
    ),
    "ex": Range(
        0.0, 0.1, "CATALOG: tangential restitution of a gripping impact, tennis and ping-pong 0, golf 0.1 (Cross 2002)"
    ),
    "give_mm": Range(
        -0.5,
        2.0,
        "MEASURED 1.0 for the REAL tennis ball (docs/simulation.md). A draw below 0 is a smooth ball, none (golf and ping-pong: ASSUMED). The upper bound, "
        "a felt twice as soft, is ASSUMED",
    ),
    "relief_deg": Range(
        -0.5,
        1.5,
        "MEASURED 0.7 for the REAL tennis ball between its steep places (docs/simulation.md). A draw below 0 is a round ball, none (golf and ping-pong: "
        "ASSUMED). The upper bound, twice as uneven, is ASSUMED",
    ),
    "relief_mm": Range(
        2.7,
        6.1,
        "MEASURED, REAL tennis ball: 4.2 as one length, 2.7 and 6.1 as two (docs/simulation.md); another ball's is ASSUMED to lie between them",
    ),
    "steep_deg": Range(
        -2.0,
        5.0,
        "MEASURED 4.0 for the REAL tennis ball (docs/simulation.md). A draw below 0 is a ball without steep places (golf and ping-pong: ASSUMED). The upper "
        "bound is ASSUMED",
    ),
    "steep_share": Range(
        0.2,
        0.4,
        "MEASURED 0.3 for the REAL tennis ball, the bounds what its recordings still allow (docs/simulation.md)",
    ),
    "heavy_mm": Range(
        0.0,
        2.0,
        "MEASURED, REAL soft baseball: 247 mm/s² over 9 runs of 12-27 (its centre of mass about 1.6 mm off its middle: 247 mm/s² · 33.5 mm · 1.9 / 9810); "
        "MEASURED, REAL ping-pong ball: its centre of mass 0.44 mm off its middle, its pull 116 mm/s² (#2123); the upper bound ASSUMED past the soft baseball's",
    ),
    "sight_mm": Range(
        0.0,
        0.3,
        "MEASURED, REAL capsule-toy ball: its sightings above 6 Hz are 0.11 mm rms at rest and 0.21 at 30 to 100 mm/s, a tennis ball's 0.02 and 0.06; the "
        "tilt gives a fiftieth of the acceleration they would be. An error of 0.21 mm that is another after 1 mm of way fits best. The upper bound, and that "
        "a ball's print or seam does it, ASSUMED",
    ),
    "sight_len_mm": Range(
        1.0, 8.0, "MEASURED with sight_mm: 1 fits better than 2 and more; the upper bound ASSUMED", log=True
    ),
}

# what a ball of BALLS does not do alike every time it is put on the plate, as measured on the ball itself
OWN: dict[str, dict[str, Range]] = {
    "tennis": {
        "roll_deg": Range(
            0.9,
            1.5,
            "MEASURED, REAL tennis ball: passes of one place in both directions, 0.91 ± 0.13° at 20 to 40 mm/s and 1.20 ± 0.13° at 40 to 80; a simulated ball "
            "of 1.25° reads 0.74 and 1.01 there, one of 1.4° 0.95 and 1.12, one of 1.5° 0.93 and 1.27; the lower bound: over 20 ball tests of 12-26 it drags by 63 to 123 mm/s² (evals/simgap.py), "
            "simulated balls of 1.3 to 1.5° by 77 to 171",
        ),
        "relief_deg": Range(
            0.5,
            0.8,
            "MEASURED, REAL tennis ball: 0.5° with steep places on 0.4 of the surface fits its ball tests as well as 0.7° with 0.3; 0.9° does not",
        ),
        "steep_share": Range(0.25, 0.4, "MEASURED with relief_deg"),
    },
    "pingpong": {
        "heavy_mm": Range(
            0.3,
            0.5,
            "MEASURED, REAL ping-pong ball: its centre of mass 0.44 mm off its middle (#2123); the machines its ball tests of 12-26 allow (evals/allowed_pingpong.json) "
            "have half their balls from 0.29 to 0.46. A ball without pulls itself about by 7 to 13 mm/s² where REAL's does by 81 to 138 and one of 0.44 by 65 to 110",
        ),
        "roll_deg": Range(
            0.2,
            0.6,
            "MEASURED with heavy_mm: on 11 ball tests of 12-26 it drags by 10 to 53 mm/s², simulated ones of 0.24° by 24 to 36",
        ),
        "relief_deg": Range(
            0.0, 0.6, "MEASURED with heavy_mm: the middle half of what those ball tests allow; 0 is a round ball"
        ),
    },
}

_HARD = (CONTACT_W, 1.0e-3, 8.0)  # contact_w, tau, tau_v of ping-pong (hw/ball.py)
_SOFT = (400.0, 5.0e-3, 10.0)  # tennis (hw/ball.py)


def sample_ball(seed: int) -> Ball:
    """A ball drawn from RANGES: the same seed gives the same ball. Its name is its spec (`rand:<seed>`), so it is not one of BALLS (the plant
    certifies a tilt cap only for those) and a recording carries what makes it again."""
    rng = np.random.default_rng(int(seed))
    r = {name: rg.draw(rng) for name, rg in RANGES.items()}
    radius = r["radius"]
    mass = r["density"] * 4 / 3 * math.pi * radius**3
    roll_s = radius * math.tan(math.radians(r["breakaway_deg"]))
    u = r["softness"]
    cw, tau, tv = (math.exp((1 - u) * math.log(h) + u * math.log(s)) for h, s in zip(_HARD, _SOFT, strict=True))
    ball = Ball(
        f"rand:{int(seed)}",
        radius,
        mass,
        r["k"],
        r["restitution"],
        mu=r["mu"],
        ex=r["ex"],
        mu_s=max(r["mu_s"], r["mu"]),
        roll=min(roll_s, radius * math.tan(math.radians(r["roll_deg"]))),
        roll_s=roll_s,
        cd=r["cd"],
        tau=tau,
        tau_v=tv,
        contact_w=cw,
        give=max(0.0, r["give_mm"]) * 1e-3,
        relief=math.tan(math.radians(max(0.0, r["relief_deg"]))),
        relief_len=r["relief_mm"] * 1e-3,
        relief_seed=float(seed),
        steep=math.tan(math.radians(max(0.0, r["steep_deg"]))),
        steep_share=r["steep_share"],
        heavy=r["heavy_mm"] * 1e-3,
        sight=r["sight_mm"] * 1e-3,
        sight_len=r["sight_len_mm"] * 1e-3,
    )
    check(ball)
    return ball


def _drawn(base: Ball, seed: int) -> Ball:
    """`base` with what OWN says of it drawn; its unevenness and its steep places lie differently under it for every seed."""
    if (own := OWN.get(base.name)) is None:
        raise ValueError(
            f"nothing of {base.name} was measured to differ from one time to the next (only of {', '.join(OWN)})"
        )
    rng = np.random.default_rng(seed)
    as_field: dict[str, Callable[[float], tuple[str, float]]] = {
        "roll_deg": lambda x: ("roll", base.radius * math.tan(math.radians(x))),
        "relief_deg": lambda x: ("relief", math.tan(math.radians(x))),
        "steep_share": lambda x: ("steep_share", x),
        "heavy_mm": lambda x: ("heavy", x * 1e-3),
    }
    return replace(base, **dict(as_field[name](rg.draw(rng)) for name, rg in own.items()), relief_seed=float(seed))


def _bad_rolling(b: Ball) -> list[str]:
    bad: list[str] = []
    if not (b.roll >= 0 and (b.roll_s == 0 or b.roll_s >= b.roll)):
        bad.append(f"rolling resistance: roll {b.roll:g} must be at most the breakaway roll_s {b.roll_s:g}")
    if not (b.give >= 0 and b.relief >= 0 and b.steep >= 0):
        bad.append(f"give {b.give:g}, relief {b.relief:g} and steep {b.steep:g} must not be negative")
    if not (b.heavy >= 0 and b.heavy < b.radius):
        bad.append(f"heavy {b.heavy:g}: its centre of mass must lie off its middle by less than its radius")
    if not (b.sight >= 0 and b.sight_len > 0):
        bad.append(f"sight {b.sight:g} must not be negative, sight_len {b.sight_len:g} must be positive")
    if not (b.relief_len > 0 and b.steep_len > 0 and 0 <= b.steep_share <= 1):
        bad.append(
            f"relief_len {b.relief_len:g} and steep_len {b.steep_len:g} must be positive, steep_share {b.steep_share:g} from 0 to 1"
        )
    return bad


def check(b: Ball) -> None:
    """ValueError naming what is not a physical ball (every ball `resolve` returns passes it)."""
    bad: list[str] = []
    if not (b.radius > 0 and b.mass > 0):
        bad.append("radius and mass must be positive")
    elif b.mass / (4 / 3 * math.pi * b.radius**3) > 22000:
        bad.append("denser than osmium")
    k = RANGES["k"]
    if not k.lo - 1e-9 <= b.k <= k.hi + 1e-9:
        bad.append(f"k {b.k:g}: between a solid sphere's 0.4 and the REAL ping-pong ball's measured {k.hi:g} (RANGES)")
    if not 0 < b.restitution < 1:
        bad.append(f"restitution {b.restitution:g}: need 0 < e < 1")
    else:
        damping_ratio(b.restitution)
    if not (b.mu > 0 and b.mu_s >= b.mu):
        bad.append(f"friction: mu {b.mu:g} must be positive and at most mu_s {b.mu_s:g}")
    bad += _bad_rolling(b)
    if not (b.cd > 0 and b.tau > 0 and b.tau_v > 0 and b.contact_w > 0):
        bad.append("cd, tau, tau_v and contact_w must be positive")
    if bad:
        raise ValueError(f"ball {b.name!r}: " + "; ".join(bad))


def _override(base: Ball, spec: str, items: str) -> Ball:
    names = {f.name for f in fields(Ball)} - {"name"} | {"draw"}
    out: dict[str, float] = {}
    for item in items.split(","):
        key, sep, val = item.partition("=")
        if not sep or key not in names:
            raise ValueError(f"ball {spec!r}: {item!r} is not field=value of {sorted(names)}")
        try:
            out[key] = float(val)
        except ValueError as e:
            raise ValueError(f"ball {spec!r}: {key} is {val!r}, not a number") from e
    if (seed := out.pop("draw", None)) is not None:
        if seed < 0 or not seed.is_integer():
            raise ValueError(f"ball {spec!r}: draw={seed:g} is not a seed (0, 1, …)")
        base = _drawn(base, int(seed))
    ball = replace(base, name=spec, **out)
    check(ball)
    return ball


def resolve(spec: str) -> Ball:
    """The Ball a spec names (the module's text); ValueError says why not."""
    if spec in BALLS:
        return BALLS[spec]
    head, sep, rest = spec.partition(":")
    if sep and head == RAND:
        try:
            return sample_ball(int(rest))
        except ValueError as e:
            raise ValueError(f"ball {spec!r}: rand:<integer seed> ({e})") from e
    if sep and head in BALLS and rest:
        return _override(BALLS[head], spec, rest)
    raise ValueError(f"ball {spec!r}: one of {list(BALLS)}, rand:<seed>, or <name>:field=value[,..]")


def of_run(truth: str, seed: int) -> str:
    """The spec of the ball on the plate in run `seed` of a study: another unknown ball each run for `rand`, another draw of a ball of which OWN
    knows more than one number for its plain name; any other spec is the same ball in every run."""
    if truth == RAND:
        return f"{RAND}:{seed}"
    return f"{truth}:draw={seed}" if truth in OWN else truth


def is_unknown(spec: str) -> bool:
    """True when the spec is not a plain name of BALLS (a hub's belief is a name; a truth may be any spec)."""
    return spec not in BALLS


__all__ = ["OWN", "RAND", "RANGES", "Range", "check", "is_unknown", "of_run", "resolve", "sample_ball"]
