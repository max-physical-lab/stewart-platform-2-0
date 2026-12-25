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

`Averaged` is a path with every point averaged over a Gaussian window; `smoothed` finds the shortest window that keeps the tilt rate the path asks
within a bound, never putting a point further from the path than a given distance. `check` holds a path to what the plate can give, before the ball is
sent along it, and stays on the path as asked."""

from __future__ import annotations

import cmath
import math
import random
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from functools import cached_property
from typing import Any

import numpy as np
from numpy.typing import ArrayLike, NDArray

TURNS = 4
GRID_S = 2e-3  # s between the samples `check` takes (a path's own times are tenths of a second)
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
        s, ds, dds = _smooth(np.minimum(np.minimum(t, left) / self.ramp, 1.0))
        ds, dds = np.copysign(ds, left - t) / self.ramp, dds / self.ramp**2
        return _plane(s * p), _plane(ds * p + s * v), _plane(dds * p + 2 * ds * v + s * a)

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

    @property
    def _last(self) -> Path | Change:
        return self.changes[-1] if self.changes else self


def _gauss(sigma: float) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """The offsets (s) and weights of the average over ±5·sigma: 21 taps a half-sigma apart, Gaussian weights summing to 1."""
    k = np.arange(-10, 11) * sigma / 2
    w = np.exp(-k * k / (2 * sigma * sigma))
    return k, w / w.sum()


@dataclass(frozen=True)
class Averaged(Path):
    """`source` with every point averaged over ±5·`sigma` s (`_gauss`): its speed and acceleration are the average of the source's, at the nodes and,
    between them, of the cubic through the nodes' (r, ṙ) — so the three stay the derivatives of one curve. Outside its time it is at rest, like the
    source. `kicked=False` averages the source without its kicks, as `Path.at` reads it (the table is built with them)."""

    sigma: float = 0.0
    source: Path | None = None

    def __post_init__(self) -> None:
        super().__post_init__()
        if not (self.sigma > 0 and self.source is not None):
            raise ValueError(f"averaged path: sigma {self.sigma:g} s and a source path, please")

    @cached_property
    def _table(
        self,
    ) -> tuple[
        NDArray[np.float64],
        NDArray[np.float64],
        NDArray[np.float64],
        list[tuple[float, float]],
        list[tuple[float, float]],
    ]:
        """(times, positions, velocities, positions, velocities) at the nodes: the exact average of the source at every GRID_S."""
        t = np.arange(0.0, self.duration + GRID_S, GRID_S)
        offs, w = _gauss(self.sigma)
        assert self.source is not None
        r, v, _ = tuple(np.einsum("k,...kj->...j", w, x) for x in self.source.at(np.add.outer(t, offs)))
        return t, r, v, [tuple(x) for x in r], [tuple(x) for x in v]

    def at(
        self, tau: ArrayLike, kicked: bool = True
    ) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
        """(r, ṙ, r̈) of the averaged path: the table's cubic, a scalar τ read from the nodes directly."""
        if not kicked:
            offs, w = _gauss(self.sigma)
            assert self.source is not None
            return tuple(np.einsum("k,...kj->...j", w, x) for x in self.source.at(np.add.outer(tau, offs), False))
        t, ra, va, r, v = self._table
        x = np.asarray(tau, float)
        if x.ndim == 0:
            return _one(float(x), self.duration, r, v)
        i = np.clip((x / GRID_S).astype(int), 0, len(t) - 2)
        u = (x - i * GRID_S) / GRID_S
        return _hermite(u, ra[i], ra[i + 1], va[i], va[i + 1], x, self.duration)


def _hermite(
    u: NDArray[np.float64],
    r0: NDArray[np.float64],
    r1: NDArray[np.float64],
    v0: NDArray[np.float64],
    v1: NDArray[np.float64],
    tau: NDArray[np.float64],
    duration: float,
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    """(r, ṙ, r̈) of the cubic through (r0, v0) and (r1, v1) at u of the way from the first to the second (GRID_S apart); 0 outside [0, duration]."""
    u2, u3 = u * u, u * u * u

    def mix(
        a: NDArray[np.float64], b: NDArray[np.float64], c: NDArray[np.float64], d: NDArray[np.float64]
    ) -> NDArray[np.float64]:
        return a[..., None] * r0 + b[..., None] * (GRID_S * v0) + c[..., None] * r1 + d[..., None] * (GRID_S * v1)

    r = mix(2 * u3 - 3 * u2 + 1, u3 - 2 * u2 + u, -2 * u3 + 3 * u2, u3 - u2)
    v = mix(6 * u2 - 6 * u, 3 * u2 - 4 * u + 1, -6 * u2 + 6 * u, 3 * u2 - 2 * u) / GRID_S
    a = mix(12 * u - 6, 6 * u - 4, -12 * u + 6, 6 * u - 2) / GRID_S**2
    m = ((tau >= 0) & (tau <= duration))[..., None]
    return np.where(m, r, 0.0), np.where(m, v, 0.0), np.where(m, a, 0.0)


def _one(
    tau: float, duration: float, pos: list[tuple[float, float]], vel: list[tuple[float, float]]
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    """`_hermite` at one τ, from the nodes as python floats (the control tick reads a way a few times a tick, one τ at a time)."""
    if not (0 <= tau <= duration):
        z = np.zeros(2)
        return z, z, z
    i = min(int(tau / GRID_S), len(pos) - 2)
    u = (tau - i * GRID_S) / GRID_S
    u2, u3 = u * u, u * u * u

    def mix(a: float, b: float, c: float, d: float, j: int) -> float:
        return a * pos[i][j] + b * GRID_S * vel[i][j] + c * pos[i + 1][j] + d * GRID_S * vel[i + 1][j]

    cs = (
        (2 * u3 - 3 * u2 + 1, u3 - 2 * u2 + u, -2 * u3 + 3 * u2, u3 - u2),
        (6 * u2 - 6 * u, 3 * u2 - 4 * u + 1, -6 * u2 + 6 * u, 3 * u2 - 2 * u),
        (12 * u - 6, 6 * u - 4, -12 * u + 6, 6 * u - 2),
    )
    at = np.array([mix(*cs[0], j) for j in (0, 1)])
    vt = np.array([mix(*cs[1], j) for j in (0, 1)]) / GRID_S
    acc = np.array([mix(*cs[2], j) for j in (0, 1)]) / GRID_S**2
    return at, vt, acc


def _later(terms: Iterable[tuple[int, float, float]], lap: float, by: float) -> Terms:
    """The vectors of the curve that is at t where this one is at t + `by`."""
    turned = ((k, complex(x, y) * cmath.exp(2j * math.pi * k * by / lap)) for k, x, y in terms)
    return tuple((k, round(z.real, 4), round(z.imag, 4)) for k, z in turned)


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


def _shifted(vals: NDArray[np.float64], t: NDArray[np.float64], offs: NDArray[np.float64]) -> NDArray[np.float64]:
    """`vals` (on `t`, from 0 every GRID_S, 0 at both ends) at t + offs, 0 outside: the average of a sampled curve, to the sample's own accuracy."""
    pos = (t[:, None] + offs[None, :]) / GRID_S
    idx = np.floor(pos).astype(int)
    frac = pos - idx
    ok = (idx >= 0) & (idx < len(t) - 1)
    i = np.clip(idx, 0, len(t) - 2)
    return ((1 - frac)[..., None] * vals[i] + frac[..., None] * vals[i + 1]) * ok[..., None]


def smoothed(p: Path, rate: Callable[[NDArray[np.float64]], float | NDArray[np.float64]], off_mm: float) -> Path:
    """`p` itself, the path object, where the jerk it asks stays within `rate` (|a| mm/s² → the bound on |ȧ| mm/s³ there) over its whole time; else
    `p` averaged (`Averaged`) with the shortest window that keeps it within the bound, the window never putting a point more than `off_mm` from `p`'s
    (where that bound cannot be met inside `off_mm`, the longest window inside it: the rate then stays as low as the distance allows). The search
    reads the path on the GRID_S grid and is checked on the averaged path itself at half that step; it runs once, where it is asked for."""
    t = np.arange(0.0, p.duration + GRID_S, GRID_S)
    r, _, a = p.at(t)

    def probe(sigma: float, dev: bool = True) -> tuple[float, float]:
        """(the most of the jerk asked over the bound, the most mm off `p`) of `p` averaged over sigma, on the grid."""
        if sigma <= 0:
            sa, sr = a, r
        else:
            offs, w = _gauss(sigma)
            sa = np.einsum("k,nkj->nj", w, _shifted(a, t, offs))
            sr = np.einsum("k,nkj->nj", w, _shifted(r, t, offs)) if dev else r
        am = np.hypot(sa[:, 0], sa[:, 1])
        rates = np.asarray(rate(am), float)
        rates = np.full(am.shape, float(rates)) if rates.ndim == 0 else rates
        jerk = np.gradient(sa, GRID_S, axis=0)
        return float((np.hypot(jerk[:, 0], jerk[:, 1]) / rates).max()), float(
            np.hypot(*(sr - r).T).max()
        ) if dev and sigma > 0 else 0.0

    if probe(0.0)[0] <= 1.0 or off_mm <= 0:
        return p
    amax = float(np.hypot(a[:, 0], a[:, 1]).max())
    lo, hi = (
        0.0,
        math.sqrt(2 * off_mm / amax),
    )  # (averaging over ±5·hi puts a point at most hi²·amax/2 off: inside off_mm)
    rhi, dhi = probe(hi)
    while rhi > 1.0 and dhi <= off_mm and hi <= p.duration:
        lo, hi, rhi, dhi = hi, hi * 2, *probe(hi * 2)
    if rhi > 1.0:  # (the distance bound binds: the longest window inside it)
        for _ in range(10):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if probe(mid)[1] <= off_mm else (lo, mid)
        sigma = lo
    else:
        for _ in range(10):
            mid = (lo + hi) / 2
            lo, hi = (lo, mid) if probe(mid, dev=False)[0] <= 1.0 else (mid, hi)
        sigma = hi
    if sigma <= 0:
        return p
    return _checked(p, rate, off_mm, sigma)


def _checked(
    p: Path, rate: Callable[[NDArray[np.float64]], float | NDArray[np.float64]], off_mm: float, sigma: float
) -> Path:
    """`p` averaged over `sigma`, checked on the table itself at GRID_S/2: sigma walked by 2 % until the jerk it asks stays within `rate` and no point
    is more than `off_mm` from `p`'s (the last way inside `off_mm` kept, where the walk does not settle)."""
    way = Averaged(p.terms, p.lap, p.ramp, p.duration, p.changes, p.kicks, sigma, p)
    fine = np.arange(0.0, p.duration + GRID_S / 2, GRID_S / 2)
    asked_fine = p.at(fine)[0]
    best: Path | None = None
    for _ in range(10):
        fr, _, fa = way.at(fine)
        fam = np.hypot(fa[:, 0], fa[:, 1])
        frates = np.asarray(rate(fam), float)
        frates = np.full(fam.shape, float(frates)) if frates.ndim == 0 else frates
        fjerk = np.gradient(fa, GRID_S / 2, axis=0)
        ratio = float((np.hypot(fjerk[:, 0], fjerk[:, 1]) / frates).max())
        dev = float(np.hypot(*(fr - asked_fine).T).max())
        if dev <= off_mm:
            best = way
        if ratio <= 1.0 and dev <= off_mm:
            return way
        sigma *= 0.98 if dev > off_mm else 1.02
        way = Averaged(p.terms, p.lap, p.ramp, p.duration, p.changes, p.kicks, sigma, p)
    return best if best is not None else way
