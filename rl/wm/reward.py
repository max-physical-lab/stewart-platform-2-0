"""The task reward in torch from (s_t, a_t, s_{t+1}) (SuperMimic's analytic head): rl/reward.py's terms that are closed
forms of the state and the action, so imagination's reward and its gradient are exact; the world model's r head
learns only the rest (wear: the drives' torque use, not in the state; the plate past the region).

    alive      ALIVE·(½ + ½·exp(−|e|²/2·SCALE_E²))          e: the ball's plate-frame xy at t + 1 (mm)
    precision  −precision·(|e|/R)²
    speed      −speed·|xy_{t+1} − xy_t|·hz / V_REF
    rate       −rate·Σ(held_{t+1} − held_t)²·dt               the delta family's executed action (the setpoint, boxes)
    shield     −SHIELD·(Σ|a − clip(a)| + Σ|want − held|)     want = read_t + clip(a)·DELTA_BOX, held = clip(want)

The residual family (analytic_res): the same alive, precision and speed; rate on the residual itself (the env's
executed action: Σ(clip(a_t) − r_t)²·dt, r_t the last residual in the state, rl/wm/state.py RES_R); shield on the
actor's own cut Σ|a − clip(a)|. The box's cut of u + r·RES_SCALE (per tick) and the region's are the r head's.
"""

from __future__ import annotations

import torch as th

from ..region import DELTA_BOX
from ..reward import V_REF, Reward
from .state import RES_R

R2 = {"precision": 1.0, "speed": 0.1, "rate": 0.25}  # the long arms' task reward (with rl/reward.py's defaults)


def analytic(s0: th.Tensor, a: th.Tensor, s1: th.Tensor, w: Reward, hz: float = 100.0, R: float = 140.0) -> th.Tensor:
    xy0, xy1 = s0[..., 45:47] * 100, s1[..., 45:47] * 100
    e2 = (xy1 ** 2).sum(-1)
    inside = a.clamp(-1.0, 1.0)
    want = s0[..., 39:45] + inside * DELTA_BOX
    held = want.clamp(-1.0, 1.0)
    v = ((xy1 - xy0) ** 2).sum(-1).clamp_min(1e-12).sqrt() * hz
    return (w.alive * (0.5 + 0.5 * th.exp(-e2 / (w.scale_e ** 2) / 2)) - w.precision * e2 / R ** 2 - w.speed * v / V_REF
            - w.rate * ((held - s0[..., 33:39]) ** 2).sum(-1) / hz
            - w.shield * ((a - inside).abs().sum(-1) + (want - held).abs().sum(-1)))


def task(s0: th.Tensor, s1: th.Tensor, w: Reward, hz: float, R: float) -> th.Tensor:
    """alive + precision + speed: the ball's terms."""
    xy0, xy1 = s0[..., 45:47] * 100, s1[..., 45:47] * 100
    e2 = (xy1 ** 2).sum(-1)
    v = ((xy1 - xy0) ** 2).sum(-1).clamp_min(1e-12).sqrt() * hz
    return w.alive * (0.5 + 0.5 * th.exp(-e2 / (w.scale_e ** 2) / 2)) - w.precision * e2 / R ** 2 - w.speed * v / V_REF


def analytic_res(s0: th.Tensor, a: th.Tensor, s1: th.Tensor, w: Reward, hz: float = 100.0, R: float = 140.0) -> th.Tensor:
    inside = a.clamp(-1.0, 1.0)
    return (task(s0, s1, w, hz, R) - w.rate * ((inside - s0[..., RES_R]) ** 2).sum(-1) / hz
            - w.shield * (a - inside).abs().sum(-1))
