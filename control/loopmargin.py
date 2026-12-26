"""The measured exposure budget for balancing and the linear margin for a freely rolling ball.

With instantaneous sensing and no hollows, the law (control/balancer.py) feeds back the ball's e and v and its own three stages x0 (corner c), x1 and a (corner ω). Broken at the plate, with the
gains K, the loop is

    L(s) = c·ω²·(K0 + K1·s) / (s²·N(s)),   N(s) = (s + c·(1 + K2))·(s + ω)² + c·ω·K3·(s + ω) + c·ω²·K4

A command T s late turns L by −T·ω_c at the crossover ω_c (|L| = 1), so the loop stands T up to its phase margin over ω_c, less the lag the drives
already have. Past that the ball's swing about its target, 2π/ω_c from one end back to it, grows with each swing."""

from __future__ import annotations

import cmath
import functools
import math
from collections.abc import Iterable
from typing import NamedTuple

import numpy as np


class LoopMargin(NamedTuple):
    max_command_age_s: float  # how old the command the plate follows may be
    period_s: float  # one turn of the loop at its crossover


def balance_margin(gains: Iterable[float], omega: float, calm: float) -> LoopMargin:
    """The exposure budget and crossover period. The free ball's phase margin excludes sensing and intermittent renewals."""
    # #2020: the mean age over 2 s stays under 80 ms on every healthy and REAL-like run measured (300 runs, timing
    # experiment), and is over it from 60 ms of sustained lateness on, in every run. The bound is that round number.
    _, period = _without_lag(tuple(float(k) for k in gains), float(omega), float(calm))
    return LoopMargin(0.080, period)


def loop_margin(gains: Iterable[float], omega: float, calm: float, lag: float) -> LoopMargin:
    """The free-ball margin of the law with `gains` K (control/balancer.py gains) at the shaper's corner `omega` and the feedback's `calm` (rad/s), on drives that
    lag by `lag` s."""
    delay, turn = _without_lag(tuple(float(k) for k in gains), float(omega), float(calm))
    return LoopMargin(float(delay - lag), float(turn))


@functools.lru_cache(maxsize=8)
def _without_lag(k: tuple[float, ...], w: float, c: float) -> tuple[float, float]:
    """(the delay the loop stands, one turn of it), s, of the crossover that stands the least."""
    stage = np.array([1.0, w])
    low = np.polyadd(np.polymul([1.0, c * (1 + k[2])], np.polymul(stage, stage)), c * w * k[3] * stage)
    low[-1] += c * w * w * k[4]
    top = c * w * w * np.array([k[1], k[0]])

    def square(p: np.ndarray) -> np.ndarray:
        """|p(jx)|² as a polynomial in x."""
        turned = p * 1j ** np.arange(len(p) - 1, -1, -1)
        return np.polymul(turned, turned.conj()).real

    def at(p: np.ndarray, x: float) -> complex:
        """p(jx)"""
        return complex(np.dot(p, (1j * x) ** np.arange(len(p) - 1, -1, -1)))

    roots = np.roots(np.polysub(np.polymul(square(low), [1.0, 0, 0, 0, 0]), square(top)))
    crossings = [float(r.real) for r in roots if abs(r.imag) <= 1e-7 * abs(r) and r.real > 0]
    margins = [(cmath.phase(at(top, x) / at(low, x)) / x, 2 * math.pi / x) for x in crossings]
    return min(margins)
