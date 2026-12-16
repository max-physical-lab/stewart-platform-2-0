"""The Balance reference: a path r(t) the ball should follow on the plate (mm), with the feedforward the law needs (control/balancer.py
set_reference).

A path starts at rest on the plate's centre and grows to its full size over `ramp` s by the septic smoother-step S(x) (below): S and its first
two derivatives vanish at both ends of the ramp, so r⃛ (the feedforward w) is continuous from the start to the steady path: no jump in
speed, accel or jerk a ball at rest is asked for.
After the ramp it is periodic with period `period` s, θ = 2π·τ/period:
    circle:  R·(cos θ, sin θ)
    figure8: R·(sin θ, ½·sin 2θ)            (the lemniscate of Gerono)
`at(τ)` gives (r, ṙ, r̈, r⃛) (mm, mm/s, mm/s², mm/s³): the law's feedforward (the path's acceleration through the tilt model, its jerk for `check`). `check` holds the path to the plate's own limits: |r| within reach, |r̈| within the tilt cap a_cap
(the plate cannot give a ball more: control/balancer.py a_cap), |r⃛| within the tilt-rate cap w_cap, and |r⁗| within the law's bound on the
tilt's acceleration (control/balancer.py Balancer.dw), so the reference is one the plate can follow, not one the law's limits would have to cut."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

SHAPES = ("circle", "figure8")
GRID = (
    1e-3  # s: the step the limits are sampled at (the path is smooth: its derivatives vary over a period, not a step)
)


class Infeasible(ValueError):
    """A path the plate cannot follow (`check`): the reference is refused, nothing is run."""


@dataclass(frozen=True)
class Path:
    shape: str  # SHAPES
    radius: float  # mm: the full size R
    period: float  # s: one turn of the shape
    ramp: float  # s: the min-jerk growth from the centre to the full size

    def __post_init__(self) -> None:
        if self.shape not in SHAPES:
            raise ValueError(f"shape {self.shape!r}: one of {', '.join(SHAPES)}")
        for name in ("radius", "period", "ramp"):
            v = getattr(self, name)
            if not (math.isfinite(v) and v > 0):
                raise ValueError(f"{name} {v!r}: a positive number")

    def at(self, tau: float) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """(r, ṙ, r̈, r⃛) at τ s from the path's start (τ ≤ 0: at rest on the centre). Arrays of two, mm, mm/s, mm/s², mm/s³."""
        w = 2 * math.pi / self.period
        s, s1, s2, s3 = _envelope(tau, self.ramp)
        g0, g1, g2, g3 = _SHAPE[self.shape](w * tau)  # unit-radius derivatives in θ; p^(k) = R·ωᵏ·gₖ
        R = self.radius
        p0, p1, p2, p3 = R * g0, R * w * g1, R * w * w * g2, R * w**3 * g3
        return s * p0, s1 * p0 + s * p1, s2 * p0 + 2 * s1 * p1 + s * p2, s3 * p0 + 3 * s2 * p1 + 3 * s1 * p2 + s * p3


def _envelope(tau: float, ramp: float) -> tuple[float, float, float, float]:
    """The growth s(τ) = S(x), x = τ/ramp, S = 35x⁴ − 84x⁵ + 70x⁶ − 20x⁷ (S(0)=0, S(1)=1; S′ = 140x³(1−x)³, S″ = 420x²(1−x)²(1−2x),
    S‴ = 840x(1−x)(1−5x+5x²): all three zero at both ends), and its first three τ-derivatives; 0 before, 1 after the ramp. (The
    5th-order min-jerk u = 10x³−15x⁴+6x⁵ is not enough: u‴(1) = 60, a step in r⃛ where the ramp ends.)"""
    x = tau / ramp
    if x <= 0.0:
        return 0.0, 0.0, 0.0, 0.0
    if x >= 1.0:
        return 1.0, 0.0, 0.0, 0.0
    x2 = x * x
    return (
        x2 * x2 * (35 - 84 * x + 70 * x2 - 20 * x * x2),
        140 * x**3 * (1 - x) ** 3 / ramp,
        420 * x2 * (1 - x) ** 2 * (1 - 2 * x) / ramp**2,
        840 * x * (1 - x) * (1 - 5 * x + 5 * x2) / ramp**3,
    )


def _circle(th: float):
    c, s = math.cos(th), math.sin(th)
    return np.array([c, s]), np.array([-s, c]), np.array([-c, -s]), np.array([s, -c])


def _figure8(th: float):
    s, c, s2, c2 = math.sin(th), math.cos(th), math.sin(2 * th), math.cos(2 * th)
    return np.array([s, 0.5 * s2]), np.array([c, c2]), np.array([-s, -2 * s2]), np.array([-c, -4 * c2])


_SHAPE = {"circle": _circle, "figure8": _figure8}


def sample(path: Path, horizon: float | None = None) -> dict[str, np.ndarray]:
    """The path sampled every GRID s from its start to `horizon` s (default: the ramp and one period, which is all of its shape: periodic after
    the ramp): t, r, ṙ, r̈, r⃛ and r⁗ (the rate of r⃛, by differences), (n, 2) and (n,) arrays."""
    T = path.ramp + path.period if horizon is None else horizon
    t = np.arange(0.0, T + GRID / 2, GRID)
    out = [path.at(float(x)) for x in t]
    r, v, a, j = (np.array([o[i] for o in out]) for i in range(4))
    return {"t": t, "r": r, "v": v, "a": a, "j": j, "jd": np.gradient(j, GRID, axis=0)}


def peaks(path: Path) -> dict[str, float]:
    """The largest |r|, |ṙ|, |r̈|, |r⃛| and |r⁗| over the whole path (mm, mm/s, mm/s², mm/s³, mm/s⁴)."""
    s = sample(path)
    return {
        key: _peak(s[name])
        for key, name in (("reach", "r"), ("speed", "v"), ("accel", "a"), ("jerk", "j"), ("jerk_rate", "jd"))
    }


def _peak(x: np.ndarray) -> float:
    """The largest norm of the (n, 2) rows of x (mm, mm/s, …)."""
    return float(np.hypot(x[:, 0], x[:, 1]).max())


def check(path: Path, a_cap: float, w_cap: float, dw: float = math.inf, reach: float | None = None) -> dict[str, float]:
    """`peaks` held to the plate's limits: |r̈| ≤ a_cap (mm/s²), |r⃛| ≤ w_cap (mm/s³), |r⁗| ≤ dw (mm/s⁴, inf: unbound), |r| ≤ reach (mm, None:
    unbound). Infeasible naming the first limit it breaks, with its numbers; the peaks otherwise."""
    p = peaks(path)
    for key, cap, unit, what in (
        ("accel", a_cap, "mm/s²", "the tilt cap a_cap"),
        ("jerk", w_cap, "mm/s³", "the tilt-rate cap w_cap"),
        ("jerk_rate", dw, "mm/s⁴", "the law's tilt-acceleration bound dw"),
        ("reach", math.inf if reach is None else reach, "mm", "the reach"),
    ):
        if p[key] > cap:
            raise Infeasible(
                f"{path.shape} R {path.radius:g} mm, period {path.period:g} s: peak {key} {p[key]:.4g} {unit} > {cap:.4g} ({what})"
            )
    return p
