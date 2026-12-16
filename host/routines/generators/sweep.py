"""Swept sines per axis, superposed: a table of components, each one axis swept from `f0` to `f1` Hz at `amp` (mm or deg) with a start `phase`;
components on one axis add, different axes are independent. `f0` = `f1` is a plain sine (the same frequency at both ends), so a fixed-frequency
excitation and a sweep are one generator. The whole thing fades in and out over `ramp` s, so it starts at rest on home and ends there.

The phase of a component is the integral of its frequency, in closed form (never an accumulated sum): linear `f = f0 + (f1 − f0)·t/T` gives
2π(f0·t + (f1 − f0)·t²/2T); logarithmic `f = f0·(f1/f0)^(t/T)` gives 2π·f0·T·expm1(L·t/T)/L with L = ln(f1/f0) (expm1 and log1p keep it exact as
f1 → f0, where the formula is 0/0: below a relative difference of 1e-9 the component is the plain sine at f0)."""

from __future__ import annotations

import numpy as np

from host.routines.generators.shape import check_ramp, fade
from host.routines.model import AXES
from host.routines.schema import Param
from host.rules.scriptmath import Script

NAME, VERSION = "sweep", 1
DOC = "Swept (or fixed-frequency) sines per axis; components on one axis add"
SAME = 1e-9  # relative |f1 − f0| below which a component is a plain sine
COLUMNS = (
    Param("axis", "enum", "z", doc="which axis", choices=AXES),
    Param("amp", "num", 5.0, "mm, deg", 0.0, 100.0, "peak of this component"),
    Param("f0", "num", 0.1, "Hz", 0.001, 100.0, "frequency at the start"),
    Param("f1", "num", 2.0, "Hz", 0.001, 100.0, "frequency at the end (= f0: a fixed frequency)"),
    Param("law", "enum", "linear", doc="how the frequency moves from f0 to f1", choices=("linear", "log")),
    Param("phase", "num", 0.0, "deg", -360.0, 360.0, "phase at the start"),
)
SCHEMA = (
    Param(
        "components",
        "table",
        [{c.key: c.default for c in COLUMNS}],
        doc="one row per swept sine",
        columns=COLUMNS,
        max_rows=32,
    ),
    Param("secs", "num", 20.0, "s", 1.0, 600.0, "length of every sweep (they share it)"),
    Param("ramp", "num", 2.0, "s", 0.1, 300.0, "fade in and out (at most half the length)"),
)


def phase_fn(rows: list[dict], secs: float):
    """phase(t) for t an array: (len(t), rows) radians, each row's own integral of its frequency."""
    f0, f1 = (np.array([r[k] for r in rows], float) for k in ("f0", "f1"))
    log = np.array([r["law"] == "log" for r in rows])
    same = np.abs(f1 - f0) < SAME * np.maximum(f0, f1)
    ln = np.where(log & ~same, np.log1p((f1 - f0) / f0), 1.0)  # (1.0 where unused: the divisions below stay finite)
    ph0 = np.radians([r["phase"] for r in rows])

    def phase(t: np.ndarray) -> np.ndarray:
        t = np.asarray(t, float)[:, None]
        u = t / secs
        linear = f0 * t + (f1 - f0) * t * u / 2
        logarithmic = f0 * secs * np.expm1(ln * u) / ln
        return 2 * np.pi * np.where(same, f0 * t, np.where(log, logarithmic, linear)) + ph0

    return phase


def build(p: dict) -> Script:
    rows, secs, ramp = p["components"], p["secs"], p["ramp"]
    check_ramp(secs, ramp)
    phase = phase_fn(rows, secs)
    amp = np.array([r["amp"] for r in rows], float)
    onehot = np.zeros((len(rows), 6))
    onehot[np.arange(len(rows)), [AXES.index(r["axis"]) for r in rows]] = 1.0

    def trajectory(t: float) -> np.ndarray:
        return (amp * np.sin(phase(np.array([t]))[0])) @ onehot * fade(t, secs, ramp)

    return Script(f"sweep, {len(rows)} component{'s' if len(rows) != 1 else ''}, {secs:g} s", trajectory, secs)


def f_max(p: dict) -> float:
    return max(max(r["f0"], r["f1"]) for r in p["components"])
