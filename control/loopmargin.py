"""How late the balance law's command may reach the plate before the loop it closes stops being stable, and how long one turn of that loop is.

The law (control/balancer.py) feeds back the ball's e and v and the shaper's own two stages x1 and a. Broken at the plate, with the gains K and the
shaper's corner ω, the loop is

    L(s) = ω²·(K0 + K1·s) / (s²·(s² + b·s + c)),   b = ω·(2 + K2),  c = ω²·(1 + K2 + K3)

A command T s late turns L by −T·ω_c at the crossover ω_c (|L| = 1), so the loop stands T up to its phase margin over ω_c, less the lag the drives
already have. Past that the ball's swing about its target, 2π/ω_c from one end back to it, grows with each swing."""

from __future__ import annotations

import functools
import math
from collections.abc import Iterable
from typing import NamedTuple

import numpy as np


class LoopMargin(NamedTuple):
    max_command_age_s: float  # how old the command the plate follows may be
    period_s: float  # one turn of the loop at its crossover


def loop_margin(gains: Iterable[float], omega: float, lag: float) -> LoopMargin:
    """The margin of the law with `gains` K (control/balancer.py gains) at the shaper's corner `omega` (rad/s), on drives that lag by `lag` s."""
    delay, turn = _without_lag(*(float(k) for k in gains), float(omega))
    return LoopMargin(delay - lag, turn)


@functools.lru_cache(maxsize=8)
def _without_lag(k0: float, k1: float, k2: float, k3: float, w: float) -> tuple[float, float]:
    """(the delay the loop stands, one turn of it), s, of the crossover that stands the least."""
    b, c, g = w * (2 + k2), w * w * (1 + k2 + k3), w * w
    # |L|² = 1 in x = ω²: x²·((c − x)² + b²·x) = g²·(k0² + k1²·x)
    roots = np.roots([1.0, b * b - 2 * c, c * c, -((g * k1) ** 2), -((g * k0) ** 2)])
    crossings = [math.sqrt(r.real) for r in roots if abs(r.imag) <= 1e-9 * abs(r) and r.real > 0]
    margins = [((math.atan2(k1 * x, k0) - math.atan2(b * x, c - x * x)) / x, 2 * math.pi / x) for x in crossings]
    return min(margins)
