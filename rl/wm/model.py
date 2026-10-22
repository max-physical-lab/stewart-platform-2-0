"""The world model f_ω(s, a, F, ξ) → (s', r, termination): a deterministic MLP (SuperMimic: 3×2048; here 3×256 by
default, the state is 48-D), its inputs and the state's step normalised by the training data's statistics. The action
enters clamped to the shield's ±1 (differentiable almost everywhere: the env clips the same). Sensor noise is not
modelled (it is re-added outside, rl/wm/imagine.py)."""

from __future__ import annotations

import torch as th
from torch import nn


class Norm(nn.Module):
    """Per-dimension mean and std (buffers: saved with the model)."""

    mu: th.Tensor
    sd: th.Tensor

    def __init__(self, x: th.Tensor):
        super().__init__()
        self.register_buffer("mu", x.mean(0))
        self.register_buffer("sd", x.std(0).clamp_min(1e-6))

    def forward(self, x: th.Tensor) -> th.Tensor:
        return (x - self.mu) / self.sd


class WM(nn.Module):
    def __init__(self, s: th.Tensor, ds: th.Tensor, F: th.Tensor, ctx: th.Tensor, hidden=(256, 256, 256)):
        """s, ds, F, ctx: training samples (states, their one-step changes, forcing, context) for the normalisers."""
        super().__init__()
        self.ns, self.nd, self.nF, self.nc = Norm(s), Norm(ds), Norm(F), Norm(ctx)
        d_in, layers = s.shape[1] + 6 + F.shape[1] + ctx.shape[1], []
        for h in hidden:
            layers += [nn.Linear(d_in, h), nn.LayerNorm(h), nn.SiLU()]
            d_in = h
        self.body = nn.Sequential(*layers)
        self.head = nn.Linear(d_in, s.shape[1] + 2)  # Δs (normalised), r, termination logit
        self.S = s.shape[1]

    def forward(self, s: th.Tensor, a: th.Tensor, F: th.Tensor, ctx: th.Tensor):
        """One step: (s', r, logit of termination)."""
        x = th.cat([self.ns(s), a.clamp(-1.0, 1.0), self.nF(F), self.nc(ctx)], -1)
        y = self.head(self.body(x))
        return s + y[..., :self.S] * self.nd.sd + self.nd.mu, y[..., self.S], y[..., self.S + 1]

    def rollout(self, s0: th.Tensor, a: th.Tensor, F: th.Tensor, ctx: th.Tensor):
        """Open loop over the k steps of a (B, k, 6), F (B, k, 3), ctx (B, k, C): (B, k, S) states, (B, k) r, logits."""
        S, R, Z, s = [], [], [], s0
        for t in range(a.shape[1]):
            s, r, z = self(s, a[:, t], F[:, t], ctx[:, t])
            S.append(s)
            R.append(r)
            Z.append(z)
        return th.stack(S, 1), th.stack(R, 1), th.stack(Z, 1)
