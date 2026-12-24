"""A path the ball is to follow on the plate: where it is to be, its speed and its acceleration at any time, which is all the law needs of it
(control/balancer.py set_path).

A `Path` is a closed curve gone round once every `lap` s, a sum of turning vectors: z(t) = Σ (x, y)ₖ turned by k·2π·t/lap (a Fourier series: any smooth
closed curve is one), so its speed and acceleration are exact. `path` makes one of the SHAPES, `size` mm at its farthest from the centre:

    circle     (cos θ, sin θ)
    figure8    (sin θ, ½·sin 2θ), the lemniscate of Gerono
    irregular  vectors of up to TURNS turns a lap either way round, drawn from a seed

It starts and ends at rest on the centre: over its first `ramp` s the curve grows from nothing by the septic smoother-step S(x) = 35x⁴ − 84x⁵ + 70x⁶ − 20x⁷,
whose first three derivatives vanish at both ends, and over its last `ramp` s it shrinks so again. The plate's tilt and tilt rate are made of the
path's second and third derivative, so nothing asked of the plate steps.

On the way the ball can be handled. Each is the curve followed so far faded into another by S (`Change`): `back` into the same curve gone the other way,
the two at one place in the middle; `stop` into the point it is at, and from there into the curve again; `change` into any other. The shorter the
fade, the sharper the turn. A `Kick` is a push: a run-up off the path that comes back through it at a speed of its own, and there the path goes on
without it, so the ball leaves the path as if it had been pushed.

`eased` is the path that a plate can lead a ball along where `p` turns sharper than the plate can tilt. `check` holds a path to what the plate can give,
before the ball is sent along it."""

from __future__ import annotations

import cmath
import math
import random
from collections.abc import Iterable
from dataclasses import dataclass, replace
from functools import cached_property, lru_cache
from typing import Any

import numpy as np
from numpy.typing import ArrayLike, NDArray

TURNS = 4
GRID_S = 2e-3  # s between the samples `check` takes (a path's own times are tenths of a second)
EASE = 1.05  # a change is drawn out by this at a time (`eased`)
JOIN_RAMPS = 1.5  # × the ramp that a ball gets to join a path: it may have twice as far to go as from the centre (`join`)
OVER_S = 20 * GRID_S  # s: the shortest ramp, change or kick: `check` sees the most of one to 2 %, of five to 9 %


Terms = tuple[tuple[int, float, float], ...]  # (turns a lap, x, y): the vectors of a curve, mm


class Infeasible(ValueError):
    """A path the plate cannot give the ball (`check`)."""


@dataclass(frozen=True)
class Change:
    """The curve the ball goes over to, half of the way at `at` s and all of it `over` / 2 s later."""

    at: float
    over: float
    terms: Terms
    lap: float


@dataclass(frozen=True)
class Kick:
    """At `at` s the ball leaves the path at (vx, vy) mm/s relative to it, after a run-up of `over` s."""

    at: float
    over: float
    vx: float
    vy: float


@dataclass(frozen=True)
class Path:
    terms: Terms
    lap: float  # s
    ramp: float  # s it takes to grow, and to shrink
    duration: float  # s
    changes: tuple[Change, ...] = ()  # in the order of their times
    kicks: tuple[Kick, ...] = ()
    joined: tuple[float, float, float] | None = None  # (s, mm, mm): from there and then on, as from the centre at its start
    target = None  # (a way to a point has one, control/pointplan.py: a path's end is not what it is for)
    thrown = False

    def __post_init__(self) -> None:
        if not (self.lap > 0 and 2 * OVER_S <= 2 * self.ramp <= self.duration < math.inf):
            raise ValueError(
                f"lap {self.lap:g} s, ramp {self.ramp:g} s of {self.duration:g} s: want lap > 0, {OVER_S:g} <= ramp <= half of a finite whole"
            )
        for c in (self, *self.changes):
            if not (c.terms and all(map(math.isfinite, (*sum(c.terms, ()), c.lap)))):
                raise ValueError(f"path {c}: finite numbers")
        for h in (*self.changes, *self.kicks):
            if not (0 <= h.at <= self.duration and h.over >= OVER_S):
                raise ValueError(
                    f"path {h}: want it on the path, over at least {OVER_S:g} s (`check` may miss a shorter one)"
                )

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Path:
        """What `dataclasses.asdict` made of one, through json and back; without changes or kicks from a tape made before there were any."""

        def curve(c: dict[str, Any]) -> dict[str, Any]:
            return {**c, "terms": tuple((int(k), x, y) for k, x, y in c["terms"])}

        whole = curve(d)
        whole["changes"] = tuple(Change(**curve(c)) for c in d.get("changes", ()))
        whole["kicks"] = tuple(Kick(**k) for k in d.get("kicks", ()))
        return cls(**whole)

    @cached_property
    def _turning(self) -> list[tuple[NDArray[np.complex128], NDArray[np.complex128]]]:
        """Of each curve (n,) i·ω of its vectors, and (n, 3) the vectors and their first two derivatives where they start."""
        out: list[tuple[NDArray[np.complex128], NDArray[np.complex128]]] = []
        for c in (self, *self.changes):
            k, x, y = np.array(c.terms, float).T
            iw = 2j * math.pi * k / c.lap
            out.append((iw, (x + 1j * y)[:, None] * iw[:, None] ** (0, 1, 2)))
        return out

    def _curve(self, t: NDArray[np.float64], kicked: bool) -> tuple[Any, Any, Any]:
        """(z, ż, z̈) of the path at full size, before it grows and shrinks."""
        p = v = a = np.zeros(np.shape(t))
        for (iw, d), c in zip(self._turning, (None, *self.changes), strict=True):
            z = np.exp(np.multiply.outer(t, iw)) @ d
            q, qv, qa = z[..., 0], z[..., 1], z[..., 2]
            if c is None:
                p, v, a = q, qv, qa
                continue
            s, ds, dds = _smooth(np.minimum(np.maximum((t - c.at) / c.over + 0.5, 0.0), 1.0))
            q, qv, qa, ds, dds = q - p, qv - v, qa - a, ds / c.over, dds / c.over**2
            p, v, a = p + s * q, v + ds * q + s * qv, a + dds * q + 2 * ds * qv + s * qa
        for k in self.kicks if kicked else ():
            x = (t - k.at) / k.over + 1
            by = np.where((x > 0) & (x < 1), k.vx + 1j * k.vy, 0.0)
            p = p + by * k.over * x**4 * (-5 + 9 * x - 4 * x * x)
            v = v + by * x**3 * (-20 + 45 * x - 24 * x * x)
            a = a + by / k.over * x * x * (-60 + 180 * x - 120 * x * x)
        return p, v, a

    def at(
        self, tau: ArrayLike, kicked: bool = True
    ) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
        """(r, ṙ, r̈) at τ s from the path's start: mm, mm/s, mm/s², (…, 2) for τ of any shape; at rest on the centre before the start and after the end.
        `kicked` False: the path without its kicks."""
        t = np.minimum(np.maximum(tau, 0.0), self.duration)
        p, v, a = self._curve(t, kicked)
        left = self.duration - t
        p, v, a = _grown(t, left, self.ramp, p, v, a)
        if self.joined is not None:
            at, x, y = self.joined
            p, v, a = _grown(np.maximum(t - at, 0.0), math.inf, JOIN_RAMPS * self.ramp, p - complex(x, y), v, a)
            p = p + complex(x, y)
        return _plane(p), _plane(v), _plane(a)

    def change(self, at: float, over: float, terms: Terms, lap: float) -> Path:
        """This path, and from `at` s on another curve."""
        return replace(self, changes=(*self.changes, Change(at, over, terms, lap)))

    def back(self, at: float, over: float) -> Path:
        """This path, and at `at` s back the way it came."""
        now = self._last
        return self.change(at, over, _later(((-k, x, y) for k, x, y in now.terms), now.lap, -2 * at), now.lap)

    def stop(self, at: float, until: float, over: float) -> Path:
        """This path, at rest where it is at `at` s, and on from there at `until` s."""
        now = self._last
        z = sum(complex(x, y) * cmath.exp(2j * math.pi * k * at / now.lap) for k, x, y in now.terms)
        rest = ((0, round(z.real, 4), round(z.imag, 4)),)
        return self.change(at, over, rest, now.lap).change(until, over, _later(now.terms, now.lap, at - until), now.lap)

    def kick(self, at: float, over: float, vx: float, vy: float) -> Path:
        """This path, and at `at` s a push."""
        return replace(self, kicks=(*self.kicks, Kick(at, over, vx, vy)))

    def join(self, at: float, x: float, y: float) -> Path:
        """This path for a ball that is at rest at (x, y) mm at `at` s: led onto it from there over JOIN_RAMPS · `ramp` s, never farther out than the two."""
        return replace(self, joined=(at, x, y))

    @property
    def _last(self) -> Path | Change:
        return self.changes[-1] if self.changes else self


def _later(terms: Iterable[tuple[int, float, float]], lap: float, by: float) -> Terms:
    """The vectors of the curve that is at t where this one is at t + `by`."""
    turned = ((k, complex(x, y) * cmath.exp(2j * math.pi * k * by / lap)) for k, x, y in terms)
    return tuple((k, round(z.real, 4), round(z.imag, 4)) for k, z in turned)


def _grown(t: Any, left: Any, ramp: float, p: Any, v: Any, a: Any) -> tuple[Any, Any, Any]:
    """(z, ż, z̈) grown from nothing over the first `ramp` s of t, and shrunk again over the last of what is `left`."""
    s, ds, dds = _smooth(np.minimum(np.minimum(t, left) / ramp, 1.0))
    ds, dds = np.copysign(ds, left - t) / ramp, dds / ramp**2
    return s * p, ds * p + s * v, dds * p + 2 * ds * v + s * a


def _smooth(x: NDArray[np.float64]) -> tuple[Any, Any, Any]:
    """S (the module docstring) and its first two derivatives at x in [0, 1]."""
    x3, y = x * x * x, 1 - x
    return x3 * x * (35 - 84 * x + 70 * x * x - 20 * x3), 140.0 * x3 * y * y * y, 420 * x * x * y * y * (1 - 2 * x)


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


def asks(p: Path) -> dict[str, float]:
    """The most the path asks: `reach` mm from the centre, `speed` mm/s, `accel` mm/s² (the plate's tilt), `jerk` mm/s³ (its rate)."""
    t = np.arange(0.0, p.duration + GRID_S, GRID_S)
    r, v, a = p.at(t)
    of = {"reach": r, "speed": v, "accel": a, "jerk": np.gradient(a, GRID_S, axis=0)}
    return {name: float(np.hypot(x[:, 0], x[:, 1]).max()) for name, x in of.items()}


def eased(p: Path, rate: float) -> Path:
    """`p`, each change drawn out about its middle until it asks for no more than `rate` mm/s³ of tilt, or meets the next one. A ball led along a change
    the plate is too slow for falls behind and then goes past; led along this, it is off `p` by what the plate cannot give alone. Some 10 ms the first
    time, kept after."""
    return _eased(p, rate) if p.changes else p


@lru_cache(maxsize=16)
def _eased(p: Path, rate: float) -> Path:
    ats = [0.0, *(c.at for c in p.changes), p.duration]
    for i, c in enumerate(p.changes):
        room = min(ats[i + 1] - ats[i], ats[i + 2] - ats[i + 1])
        while _turns(p, c) > rate and c.over * EASE <= room:
            c = replace(c, over=c.over * EASE)
            p = replace(p, changes=(*p.changes[:i], c, *p.changes[i + 1 :]))
    return p


def _turns(p: Path, c: Change) -> float:
    """mm/s³: the fastest the tilt has to change over the change `c` of `p`."""
    a = p.at(np.arange(max(c.at - c.over / 2, 0.0), min(c.at + c.over / 2, p.duration), GRID_S), kicked=False)[2]
    j = np.gradient(a, GRID_S, axis=0)
    return float(np.hypot(j[:, 0], j[:, 1]).max())


def check(p: Path, a_cap: float, reach: float) -> None:
    """Infeasible, with the numbers, where the path goes past `reach` mm or needs more than `a_cap` mm/s². A tilt faster than the law may turn the plate is
    let pass: the law keeps to its own rate, and the ball falls behind."""
    most = asks(p)
    for name, cap, unit, what in (
        ("reach", reach, "mm", "from the centre, past the reach"),
        ("accel", a_cap, "mm/s²", "of acceleration, more than the tilt cap gives"),
    ):
        # (its vectors are rounded: a path of `reach` may come out a hair past it; one that is no number is past every cap)
        if not round(most[name], 2) <= cap:
            raise Infeasible(f"the path asks {most[name]:.4g} {unit} {what} ({cap:.4g})")
