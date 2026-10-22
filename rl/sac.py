"""SAC (Stable-Baselines3), the off-policy comparison to PPO, with the same asymmetric split: the actor reads the
observation's first ACTOR entries (what the host has), the twin Q critics all of it.

The vector env's batch is SAC's: every step adds num_envs transitions; `gradient_steps` per step set the update-to-
data ratio (UTD = gradient_steps·batch / num_envs). The deployed actor is SAC's deterministic action, tanh(μ) of its
MLP (rl/policy.py Actor with out="tanh").
"""

from __future__ import annotations

import gymnasium as gym
import numpy as np
import torch as th
from stable_baselines3 import SAC
from stable_baselines3.common.callbacks import BaseCallback
from stable_baselines3.common.torch_layers import BaseFeaturesExtractor
from stable_baselines3.sac.policies import SACPolicy
from torch import nn

from .obs import ACTOR


class Slice(BaseFeaturesExtractor):
    """The actor's view: the observation's first ACTOR entries."""

    def __init__(self, observation_space: gym.spaces.Box):
        super().__init__(observation_space, ACTOR)

    def forward(self, observations: th.Tensor) -> th.Tensor:
        return observations[:, :ACTOR]


class AsymSAC(SACPolicy):
    def make_actor(self, features_extractor=None):
        del features_extractor  # the actor always slices; the critics keep the full observation
        return super().make_actor(Slice(self.observation_space).to(self.device))  # pyright: ignore[reportArgumentType]


def make(cfg: dict, vec) -> SAC:
    return SAC(AsymSAC, vec, learning_rate=cfg["lr"], buffer_size=int(cfg.get("buffer", 2_000_000)), batch_size=cfg.get("sac_batch", 4096),
               gamma=cfg["gamma"], tau=0.005, train_freq=1, gradient_steps=cfg.get("gradient_steps", 32), learning_starts=10_000, target_entropy=cfg.get("target_entropy", "auto"),
               use_sde=cfg.get("use_sde", False), sde_sample_freq=cfg.get("sde_freq", -1), seed=cfg["seed"], device=cfg["device"],
               policy_kwargs={"net_arch": {"pi": cfg["pi"], "qf": cfg["vf"]}, "share_features_extractor": False,
                              "activation_fn": {"relu": nn.ReLU, "tanh": nn.Tanh}[cfg["act"]], "log_std_init": cfg["log_std_init"]},
               verbose=0)


def actor_weights(model: SAC) -> tuple[list[tuple[np.ndarray, np.ndarray]], str]:
    a = model.policy.actor
    mu = a.mu
    assert isinstance(mu, nn.Linear)  # the Gaussian head without gSDE's
    layers: list[nn.Linear] = [m for m in a.latent_pi if isinstance(m, nn.Linear)] + [mu]
    act = "relu" if any(isinstance(m, nn.ReLU) for m in a.latent_pi) else "tanh"
    return [(m.weight.detach().cpu().numpy().astype(np.float64), m.bias.detach().cpu().numpy().astype(np.float64)) for m in layers], act


class Every(BaseCallback):
    """rl/train.py's per-iteration loop, every `every` vector steps."""

    def __init__(self, loop, every: int = 64):
        super().__init__()
        self.loop, self.every = loop, every

    def _on_step(self) -> bool:
        if self.n_calls % self.every == 0:
            self.loop(self.model)
        return True
