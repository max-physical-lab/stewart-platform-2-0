"""A path the ball is to follow on the plate: where it is to be, its speed and its acceleration at any time, which is all the law needs of it
(control/balancer.py follow).

A `Path` is a closed curve gone round once every `lap` s, a sum of turning vectors: z(t) = Σ (x, y)ₖ turned by k·2π·t/lap (a Fourier series: any smooth
closed curve is one), so its speed and acceleration are exact. `path` makes one of the SHAPES, `size` mm at its farthest from the centre:

    circle     (cos θ, sin θ)
    figure8    (sin θ, ½·sin 2θ), the lemniscate of Gerono
    irregular  vectors of up to TURNS turns a lap either way round, drawn from a seed

It starts and ends at rest on the centre: over its first `ramp` s the curve grows from nothing by the septic smoother-step S(x) = 35x⁴ − 84x⁵ + 70x⁶ − 20x⁷,
whose first three derivatives vanish at both ends, and over its last `ramp` s it shrinks so again. The plate's tilt and tilt rate are made of the
path's second and third derivative, so nothing asked of the plate steps.

`check` holds a path to what the plate can give, before the ball is sent along it."""

from __future__ import annotations

import cmath
import math
import random
from dataclasses import dataclass
from functools import cached_property

import numpy as np
from numpy.typing import ArrayLike, NDArray

TURNS = 4
GRID_S = 2e-3  # s between the samples `check` takes (a path's own times are tenths of a second)


class Infeasible(ValueError):
    """A path the plate cannot give the ball (`check`)."""


@dataclass(frozen=True)
class Path:
    terms: tuple[tuple[int, float, float], ...]  # (turns a lap, x, y): the vectors, mm
    lap: float  # s
    ramp: float  # s it takes to grow, and to shrink
    duration: float  # s
    target, thrown = (
        None,
        False,
    )  # (what a way to a point has, control/pointplan.py: the end of a path is not what it is for)

    def __post_init__(self) -> None:
        if not (self.terms and all(map(math.isfinite, (*sum(self.terms, ()), self.lap, self.ramp, self.duration)))):
            raise ValueError(f"path {self}: finite numbers")
        if not (self.lap > 0 and 0 < 2 * self.ramp <= self.duration):
            raise ValueError(
                f"lap {self.lap:g} s, ramp {self.ramp:g} s of {self.duration:g} s: want lap > 0, 0 < ramp <= half of it all"
            )

    @cached_property
    def _turning(self) -> tuple[NDArray[np.complex128], NDArray[np.complex128]]:
        """(n,) i·ω of each vector, and (n, 3) the vector and its first two derivatives where it starts."""
        k, x, y = np.array(self.terms, float).T
        iw = 2j * math.pi * k / self.lap
        return iw, (x + 1j * y)[:, None] * iw[:, None] ** (0, 1, 2)

    def at(self, tau: ArrayLike) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
        """(r, ṙ, r̈) at τ s from the path's start: mm, mm/s, mm/s², (…, 2) for τ of any shape; at rest on the centre before the start and after the end."""
        t = np.minimum(np.maximum(tau, 0.0), self.duration)
        iw, d = self._turning
        z = np.exp(np.multiply.outer(t, iw)) @ d
        p, v, a = z[..., 0], z[..., 1], z[..., 2]
        left = self.duration - t
        x = np.minimum(np.minimum(t, left) / self.ramp, 1.0)
        x3, y = x * x * x, 1 - x
        s = x3 * x * (35 - 84 * x + 70 * x * x - 20 * x3)
        ds = np.copysign(140.0, left - t) * x3 * y * y * y / self.ramp
        dds = 420 * x * x * y * y * (1 - 2 * x) / self.ramp**2
        return _plane(s * p), _plane(ds * p + s * v), _plane(dds * p + 2 * ds * v + s * a)


def _plane(z: NDArray[np.complex128]) -> NDArray[np.float64]:
    """x + iy as (…, 2)."""
    return np.asarray(z)[..., None].view(np.float64)


def _circle(seed: int) -> dict[int, complex]:
    return {1: 1.0}


def _figure8(seed: int) -> dict[int, complex]:
    return {1: -0.5j, -1: 0.5j, 2: 0.25, -2: -0.25}


def _irregular(seed: int) -> dict[int, complex]:
    rng = random.Random(seed)
    turns = [k for n in range(1, TURNS + 1) for k in (n, -n)]
    out = {k: complex(rng.gauss(0, 1), rng.gauss(0, 1)) / math.sqrt(abs(k)) for k in turns}
    laps = np.arange(2000) / 2000
    far = float(np.abs(sum(c * np.exp(2j * math.pi * k * laps) for k, c in out.items())).max())
    return {k: c / far for k, c in out.items()}


SHAPES = {"circle": _circle, "figure8": _figure8, "irregular": _irregular}


def path(shape: str, size: float, lap: float, ramp: float, duration: float, seed: int = 0, turn: float = 0.0) -> Path:
    """The `shape` (SHAPES; `irregular`: the one `seed` draws), `size` mm at its farthest from the centre, the whole of it turned by `turn` rad. ValueError:
    no such shape, or times that make no path."""
    if shape not in SHAPES:
        raise ValueError(f"shape {shape!r}: one of {', '.join(SHAPES)}")
    by = cmath.rect(size, turn)
    # (to 0.1 µm: the libraries of two machines differ in the last bit, and a path is the same on both)
    terms = tuple((k, round((by * c).real, 4), round((by * c).imag, 4)) for k, c in SHAPES[shape](seed).items())
    return Path(terms, lap, ramp, duration)


def check(p: Path, a_cap: float, w_cap: float, dw: float = math.inf, reach: float = math.inf) -> dict[str, float]:
    """The most the path asks: `reach` mm from the centre, `speed` mm/s, `accel` mm/s² (the tilt), `jerk` mm/s³ (its rate), `jerk_rate` mm/s⁴. Infeasible,
    with the numbers, where that is more than the plate gives: `reach`, `a_cap`, `w_cap` and `dw` in turn."""
    t = np.arange(0.0, p.duration + GRID_S, GRID_S)
    r, v, a = p.at(t)
    j = np.gradient(a, GRID_S, axis=0)
    asks = {"reach": r, "speed": v, "accel": a, "jerk": j, "jerk_rate": np.gradient(j, GRID_S, axis=0)}
    most = {name: float(np.hypot(*x.T).max()) for name, x in asks.items()}
    for name, cap, unit, what in (
        ("reach", reach, "mm", "from the centre, past the reach"),
        ("accel", a_cap, "mm/s²", "of acceleration, more than the tilt cap gives"),
        ("jerk", w_cap, "mm/s³", "of jerk, more than the plate's tilt rate gives"),
        ("jerk_rate", dw, "mm/s⁴", "of jerk rate, more than the plate's tilt acceleration gives"),
    ):
        if most[name] > cap:
            raise Infeasible(f"the path asks {most[name]:.4g} {unit} {what} ({cap:.4g})")
    return most
