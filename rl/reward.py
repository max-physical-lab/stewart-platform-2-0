"""The env's reward: task, wear and safety terms only (docs/rl.md: no controller-shaped terms), each weighted by
the run's config (`reward`), every term logged per live env-step (rl/diag.py).

    alive      ALIVE·(½ + ½·exp(−|e|²/2·SCALE_E²))     staying on, more near the centre
    precision  −precision·(|e|/R)²                     a gradient across the whole plate (the alive bump is flat past
                                                       ~2·SCALE_E: Eschmann 2024 and Kaufmann 2023 penalize squared
                                                       distance and speed)
    speed      −speed·|v|/V_REF                        the ball's speed on the plate (mm/s)
    wear       −WEAR·(the drives' torque use)
    rate       −rate·Σ (a_t − a_{t−1})²·dt             the action's rate (Rudin et al. 2022: 0.25·dt per unit²)
    shield     −SHIELD·(Σ|clip| + the plate past the region, in boxes)
The ball off the plate ends the episode (no reward after; the lost future is the penalty).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

TERMS = ("alive", "precision", "speed", "wear", "rate", "shield")
V_REF = 1000.0  # mm/s


@dataclass(frozen=True)
class Reward:
    alive: float = 1.0
    scale_e: float = 20.0  # mm
    precision: float = 0.0
    speed: float = 0.0
    wear: float = 0.2
    rate: float = 0.0
    shield: float = 0.5

    def __call__(self, e, v, load, clip, da, R: float, dt: float) -> np.ndarray:
        """(len(TERMS), B): each term's signed contribution; the reward is their sum."""
        return np.stack([self.alive * (0.5 + 0.5 * np.exp(-(e / self.scale_e) ** 2 / 2)),
                         -self.precision * (e / R) ** 2,
                         -self.speed * np.hypot(v[:, 0], v[:, 1]) / V_REF,
                         -self.wear * load,
                         -self.rate * (da * da).sum(1) * dt,
                         -self.shield * clip])
