"""The oracle's inputs (rl/oracle.py re-exports them): the machine's authority over the plate and the ball."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Authority:
    cap: tuple[float, float]  # deg: the tilt the action box allows about home, per axis (x: pitch, y: roll)
    W: tuple[float, float]  # 1/s: |ṅ| per axis
    Wdot: tuple[float, float]  # 1/s²
    P: tuple[float, float]  # mm: translation per axis (x, y)
    V: tuple[float, float]  # mm/s
    A: tuple[float, float]  # mm/s²
    disk: bool = False  # the region's tilt is a disk (rl/region.py shape): |n| ≤ sin(cap) together, cap[0] == cap[1]

    @classmethod
    def iso(cls, cap: float, W: float, Wdot: float, P: float, V: float, A: float, disk: bool = False) -> Authority:
        """The same bound on both axes."""
        return cls((cap, cap), (W, W), (Wdot, Wdot), (P, P), (V, V), (A, A), disk)


@dataclass(frozen=True)
class Ball:
    k: float = 0.4
    mu: float = 0.4
    R: float = 140.0  # mm: the plate's radius (where the ball leaves it)
    e: float = 0.8  # restitution on the plate (balance/ball.py): a hop is a train of bounces τ0·(1 + e + e² …)
