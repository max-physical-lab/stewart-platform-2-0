"""Compiling: a generator and its parameters -> a Routine. The parameters are validated against the generator's schema (host/routines/schema.py), the
generator builds its ideal Script, that is sampled at a spacing the generator's fastest frequency decides, quantized to whole micro-units
(model.from_offsets), and the result is checked against the ideal: the spline through the rows, read halfway between them, must stay within
ROUNDTRIP_REL of each axis's peak plus ROUNDTRIP_ABS of the ideal path. A routine that does not is refused with the spacing that would hold; the
spacing is never halved quietly (it is part of the routine's id).

This is the part that needs nothing but numbers. What needs the machine (how fast a crank must turn, whether the platform stays in its
motion space) is checked by the served layer on the compiled routine (host/served/realroutines.py)."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from host.routines import generators, model
from host.routines.model import MAX_DURATION_S, MAX_N, Routine, RoutineError
from host.routines.schema import validate

SAMPLES_PER_PERIOD = 20  # at the generator's fastest frequency
DT_FLOOR_US = 2_500  # two host ticks (1.25 ms each): finer is not played
ROUNDTRIP_REL, ROUNDTRIP_ABS = 2e-3, 2e-3  # of the axis's peak, plus mm or deg


@dataclass(frozen=True)
class Compiled:
    routine: Routine
    recipe: dict  # {gen, gen_ver, params}: how it was made (kept beside the routine, never used to run it)
    roundtrip: float  # the largest spline-vs-ideal error found, mm or deg


def dt_for(f_max: float | None) -> int:
    """The spacing (µs) for a generator whose fastest component is `f_max` Hz: SAMPLES_PER_PERIOD rows per period, between DT_FLOOR_US and
    the longest a routine may have by default (10 ms); None (no frequency: a path of moves) is the longest."""
    if f_max is None:
        return 10_000
    return min(10_000, max(DT_FLOOR_US, round(1e6 / (SAMPLES_PER_PERIOD * f_max))))


def compile_routine(gen: str, params: dict) -> Compiled:
    """The Routine of generator `gen` with `params`. RoutineError (a ValueError): an unknown generator, bad parameters, a path the table cannot hold
    (too long, too many rows, out of range) or one the spacing cannot follow."""
    g = generators.GENERATORS.get(gen)
    if g is None:
        raise RoutineError(f"generator {gen!r}: the generators are {sorted(generators.GENERATORS)}")
    try:
        p = validate(g.SCHEMA, params)
        script = g.build(p)
        dt_us = dt_for(g.f_max(p))
    except RoutineError:
        raise
    except ValueError as e:
        raise RoutineError(str(e)) from None
    if not script.duration > 0 or script.duration > MAX_DURATION_S:
        raise RoutineError(f"{script.label}: {script.duration:g} s long, want 0 < duration ≤ {MAX_DURATION_S:g} s")
    dur_us = round(script.duration * 1e6)
    n = -(-dur_us // dt_us) + 1
    if n > MAX_N:
        raise RoutineError(f"{script.label}: {n} rows, the most is {MAX_N}")
    t = np.minimum(np.arange(n) * (dt_us / 1e6), script.duration)  # (the last row lands on the end, held)
    r = model.from_offsets(np.array([script.trajectory(float(x)) for x in t]), dt_us)
    worst = _roundtrip(r, script, dt_us, n)
    return Compiled(r, {"gen": gen, "gen_ver": g.VERSION, "params": p}, worst)


def _roundtrip(r: Routine, script, dt_us: int, n: int) -> float:
    """The spline's largest error against the ideal path, read halfway between rows; RoutineError when it exceeds the tolerance."""
    mid = (np.arange(n - 1) + 0.5) * (
        dt_us / 1e6
    )  # (the routine's time; the script is held at its end when the last row lies past it)
    ideal = np.array([script.trajectory(float(min(x, script.duration))) for x in mid])
    err = np.abs(r.at(mid) - ideal)
    tol = ROUNDTRIP_REL * np.abs(r.offsets).max(axis=0) + ROUNDTRIP_ABS
    over = (err / tol).max(axis=0)
    if over.max() > 1.0:
        a = int(over.argmax())
        row = int((err[:, a] / tol[a]).argmax())
        # a cubic spline's error goes as dt⁴: the spacing that would hold
        need = math.floor(dt_us / over.max() ** 0.25)
        hold = (
            f"about {need} µs would hold"
            if need >= DT_FLOOR_US
            else f"even {DT_FLOOR_US} µs, the finest a routine is compiled at, would not hold"
        )
        raise RoutineError(
            f"{script.label}: the table at {dt_us} µs does not follow it: {err[row, a]:.4g} mm or deg off on {model.AXES[a]} at {mid[row]:.3f} s (tolerance {tol[a]:.4g}); {hold}"
        )
    return float(err.max())
