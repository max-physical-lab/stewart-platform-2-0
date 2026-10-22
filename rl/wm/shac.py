"""First-order policy learning through the world model (SuperMimic §3; SHAC, Xu et al. 2022): a deterministic actor,
imagined H steps from replay states under the recorded forcing, maximising Σ γᵗ·Ĉ_t·r̂_t + γᴴ·Ĉ_H·V(ŝ_H) by
backpropagation through f_ω (Ĉ: the predicted survival, Π (1 − p_term)); a critic fitted to GAE(λ) targets on the
imagined steps. Gradients: global-norm clip 1, then element-wise 0.1 (the paper's).

G2's actor sees `obs_of(state)`: the ball's plate-frame xy and velocity (with sensor-like noise added outside the
gradient), the encoders' read pose, the last setpoint, the plate's rates and its previous action: not yet the KF's
view (rl/obs.py): the gate asks first whether the optimisation through the model works at all. The residual family's
actor also sees the LQR's command u and its w / w_cap (rl/residual.py aux's), and imagination writes the residual it
took into the next state (RES_R: known, not predicted)."""

from __future__ import annotations

import torch as th
from torch import nn

from .model import WM
from .state import RES_R, RES_U, RES_W

O_DIM = 2 + 2 + 6 + 6 + 6 + 6
O_RES = O_DIM + 6 + 2
NOISE = th.tensor([0.005, 0.005, 0.02, 0.02])  # ball xy (0.5 mm), velocity (10 mm/s) in the obs's units


def obs_of(s: th.Tensor, prev: th.Tensor, noise: th.Tensor | None = None, res: bool = False) -> th.Tensor:
    """(B, O_DIM): xy (mm/100), ball velocity xy (m/s·2), read (boxes), setpoint (boxes), plate rates (×10), prev a;
    res: + u (boxes), w / w_cap (O_RES)."""
    o = th.cat([s[..., 45:47], s[..., 15:17] * 2, s[..., 39:45], s[..., 33:39], s[..., 6:12] * 10, prev]
               + ([s[..., RES_U], s[..., RES_W]] if res else []), -1)
    if noise is not None:
        o = th.cat([o[..., :4] + noise, o[..., 4:]], -1)
    return o


def mlp(d_in: int, hidden, d_out: int) -> nn.Sequential:
    layers = []
    for h in hidden:
        layers += [nn.Linear(d_in, h), nn.LayerNorm(h), nn.SiLU()]
        d_in = h
    return nn.Sequential(*layers, nn.Linear(d_in, d_out))


class Actor(nn.Module):
    def __init__(self, hidden=(128, 128), res: bool = False):
        super().__init__()
        self.res = res
        self.net = mlp(O_RES if res else O_DIM, hidden, 6)
        head = self.net[-1]
        assert isinstance(head, nn.Linear)
        nn.init.zeros_(head.weight)  # zero head: a = 0 (delta: hold the read pose; res: the LQR) at the start
        nn.init.zeros_(head.bias)

    def forward(self, o: th.Tensor) -> th.Tensor:
        return self.net(o).clamp(-1.0, 1.0)


class Critic(nn.Module):
    def __init__(self, s_dim: int, c_dim: int, hidden=(256, 256)):
        super().__init__()
        self.net = mlp(s_dim + c_dim, hidden, 1)

    def forward(self, s: th.Tensor, ctx: th.Tensor) -> th.Tensor:
        return self.net(th.cat([s, ctx], -1)).squeeze(-1)


def imagine(wm: WM, actor: Actor, s0, prev0, F, ctx, sensor: bool = True, keep: list | None = None, ra=None):
    """H = F.shape[1] steps from s0 (B, S): states (B, H + 1, S), rewards (B, H), termination probabilities (B, H);
    `keep` (a list) gets each step's action with its gradient kept (∂J/∂a_t: the gradient through the horizon)."""
    S, R, P, s, prev = [s0], [], [], s0, prev0
    for t in range(F.shape[1]):
        noise = NOISE.to(s.device) * th.randn(s.shape[0], 4, device=s.device) if sensor else None
        a = actor(obs_of(s, prev, noise, actor.res))
        if keep is not None:
            a.retain_grad()
            keep.append(a)
        s_prev = s
        s, r, z = wm(s, a, F[:, t], ctx[:, t])
        if actor.res:  # the residual taken is the next state's last residual
            s = th.cat([s[..., :RES_R.start], a.clamp(-1.0, 1.0), s[..., RES_R.stop:]], -1)
        if ra is not None:  # the analytic reward on the predicted step: exact form, exact gradient
            r = r + ra(s_prev, a, s)
        S.append(s)
        R.append(r)
        P.append(th.sigmoid(z))
        prev = a
    return th.stack(S, 1), th.stack(R, 1), th.stack(P, 1)


def returns(R, P, V, gamma: float):
    """Σ_t γᵗ·C_t·r_t + γᴴ·C_H·V_H with C_t the survival to step t (C_0 = 1): (B,)."""
    H = R.shape[1]
    C = th.cumprod(th.cat([th.ones_like(P[:, :1]), 1 - P], 1), 1)  # (B, H + 1)
    g = gamma ** th.arange(H + 1, device=R.device, dtype=R.dtype)
    return (g[:H] * C[:, :H] * R).sum(1) + g[H] * C[:, H] * V


def gae_targets(R, P, V, gamma: float, lam: float):
    """GAE(λ) value targets on an imagined trajectory: V (B, H + 1), continuation 1 − p: (B, H)."""
    H, adv = R.shape[1], th.zeros_like(V[:, 0])
    out = []
    for t in reversed(range(H)):
        c = 1 - P[:, t]
        delta = R[:, t] + gamma * c * V[:, t + 1] - V[:, t]
        adv = delta + gamma * lam * c * adv
        out.append(adv + V[:, t])
    return th.stack(out[::-1], 1)


def clip_grads(params, norm: float = 1.0, value: float = 0.1) -> None:
    params = [p for p in params if p.grad is not None]
    th.nn.utils.clip_grad_norm_(params, norm)
    th.nn.utils.clip_grad_value_(params, value)
