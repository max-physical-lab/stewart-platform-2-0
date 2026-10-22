"""Per-iteration training diagnostics: what the learner did and what the actions did to the machine.

From the rollout just trained on (rl/overlap.py hands the buffer back as `model.rollout_buffer`):
- noise: the sampled action minus the policy's mean, per DOF, in box units (gSDE's effective σ is its σ matrix
  times the latent's norm, so the nominal log_std says little: at log σ −2 and a 256-ReLU latent it was 0.67 box,
  run o2), and in mm / deg;
- clamp: the fraction of action entries outside [−1, 1] (what the shield clips), and of the mean outside;
- jump: |Δa| between consecutive executed actions within an episode, box units;
SB3's own train/ scalars (value loss, explained variance, approx KL, clip fraction, entropy, std) as PPO.train
recorded them; the env's reward terms per env-step (alive, wear, shield: rl/env.py `terms`); survival per teacher
source (anchor, frontier, replay, infeasible: the ids' low bits, rl/teacher.py).
"""

from __future__ import annotations

import numpy as np
import torch as th

from .reward import TERMS

SOURCES = ("frontier", "replay", "infeasible")
TRAIN = ("learning_rate", "value_loss", "explained_variance", "approx_kl", "clip_fraction", "entropy_loss", "std", "policy_gradient_loss")
SAMPLE = 4096


def rollout(model, box: np.ndarray, rng: np.random.Generator) -> dict:
    buf = model.rollout_buffer
    starts = np.asarray(buf.episode_starts)  # (n_steps, n_envs)
    n, k = starts.shape
    flat = buf.observations.ndim == 2  # PPO.train's get() leaves the buffer flattened env-major
    a = np.asarray(buf.actions)  # as sampled (before any clip)
    flat_o = buf.observations if flat else buf.observations.swapaxes(0, 1).reshape(n * k, -1)
    flat_a = a if flat else a.swapaxes(0, 1).reshape(n * k, -1)
    a = flat_a.reshape(k, n, -1).swapaxes(0, 1)  # (n_steps, n_envs, dim)
    pick = rng.choice(len(flat_o), min(SAMPLE, len(flat_o)), replace=False)
    with th.no_grad():
        mu = model.policy.get_distribution(th.as_tensor(flat_o[pick], device=model.policy.device)).distribution.mean
    mu = mu.cpu().numpy()
    noise = (flat_a[pick] - mu).std(0)
    ex = np.clip(a, -1.0, 1.0)
    same = starts[1:] == 0  # step t and t − 1 in one episode
    jump = np.abs(ex[1:] - ex[:-1])[same]
    row = {"noise": float(noise.mean()), "clamp": float((np.abs(flat_a) > 1).mean()), "mu_out": float((np.abs(mu) > 1).mean()),
           "jump": float(jump.mean()) if len(jump) else 0.0}
    if len(noise) == len(box):
        row.update({f"noise_{k}": float(v) for k, v in zip(("x_mm", "y_mm", "z_mm", "roll_deg", "pitch_deg", "yaw_deg"), noise * box)})
    return row


def train_scalars(model) -> dict:
    v = getattr(model.logger, "name_to_value", {})
    return {k: float(v[f"train/{k}"]) for k in TRAIN if f"train/{k}" in v}


def terms(env) -> dict:
    n = max(env.nterm, 1)
    out = {f"r_{k}": float(s / n) for k, s in zip(TERMS, env.terms)}
    env.terms[:], env.nterm = 0.0, 0
    return out


def sources(cat: dict) -> dict:
    ids, ok = cat["id"], cat["survived"]
    out = {}
    for name, sel in (("anchor", ids < 0), *((s, (ids >= 0) & (ids % 4 == i)) for i, s in enumerate(SOURCES))):
        if sel.any():
            out[f"surv_{name}"] = float(ok[sel].mean())
    return out
