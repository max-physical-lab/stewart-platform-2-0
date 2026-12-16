"""A sum of `mix` sines per axis at hz, hz·φ, hz·φ², … (φ the golden ratio: the lines are never in step), each axis with its own seeded phases, the
lines weighted φ⁻ⁱ, faded in and out over `ramp` s. `amp` is each axis's peak bound (x y z mm, roll pitch yaw deg); one number is every axis."""

from __future__ import annotations

import numpy as np

from host.routines.generators.shape import check_ramp, fade, six
from host.routines.schema import Param
from host.rules.scriptmath import Script

NAME, VERSION = "wave", 1
DOC = "A golden-ratio sum of sines per axis, seeded phases, faded in and out"
PHI = (1 + 5**0.5) / 2
SCHEMA = (
    Param(
        "amp",
        "vec6",
        [5.0] * 6,
        "mm, deg",
        0.0,
        100.0,
        "each axis's peak (x y z mm, roll pitch yaw deg); one number is every axis",
    ),
    Param("hz", "num", 0.3, "Hz", 0.001, 20.0, "the lowest line; the others are hz·φⁱ"),
    Param("secs", "num", 20.0, "s", 1.0, 600.0, "length"),
    Param("mix", "int", 3, "", 1, 6, "how many lines per axis"),
    Param("seed", "int", 0, "", 0, 2**31 - 1, "the same seed is the same phases"),
    Param("ramp", "num", 2.0, "s", 0.1, 300.0, "fade in and out (at most half the length)"),
)


def wave(amp, hz: float, secs: float, mix: int = 1, seed: int = 0, ramp: float = 2.0) -> Script:
    check_ramp(secs, ramp)
    if not hz > 0 or not 1 <= mix <= 6:
        raise ValueError(f"wave hz {hz!r}, mix {mix!r}: want hz > 0, 1 ≤ mix ≤ 6")
    a, ph = six(amp), np.random.default_rng(seed).uniform(0, 2 * np.pi, (int(mix), 6))
    f, w = hz * PHI ** np.arange(mix), PHI ** -np.arange(mix)
    norm = w.sum()

    def trajectory(t: float) -> np.ndarray:
        s = (w[:, None] * np.sin(2 * np.pi * f[:, None] * t + ph)).sum(0) / norm
        return a * s * fade(t, secs, ramp)

    return Script(f"wave {hz:g} Hz ×{mix}, {secs:g} s", trajectory, secs)


def build(p: dict) -> Script:
    return wave(p["amp"], p["hz"], p["secs"], p["mix"], p["seed"], p["ramp"])


def f_max(p: dict) -> float:
    return p["hz"] * PHI ** (p["mix"] - 1)
