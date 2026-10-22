"""Stable-Baselines3 glue: the vector env as an SB3 VecEnv, and an asymmetric actor-critic policy.

`Vec` forwards the vector env's batched step (rl/env.py PoseEnv) (no subprocesses, no per-env env
objects): SB3's own contract on top (dones = terminated | truncated, the
ended envs' last observation in info["terminal_observation"], truncation in
info["TimeLimit.truncated"], so PPO bootstraps a time limit).
`AsymPolicy`: the actor's MLP reads only the observation's first ACTOR
entries (what the real host has), the critic's reads all of them
(privileged truth and the domain draws; Pinto et al. 2018). Deployed, only
the actor runs (rl/policy.py).
"""

from __future__ import annotations

import numpy as np
import torch as th
from stable_baselines3.common.policies import ActorCriticPolicy
from stable_baselines3.common.preprocessing import get_action_dim
from stable_baselines3.common.vec_env import VecEnv
from torch import nn

from .obs import ACTOR


class Vec(VecEnv):
    def __init__(self, env):
        self.env = env
        super().__init__(env.num_envs, env.single_observation_space, env.single_action_space)
        self._actions = None
        self._empty = [{} for _ in range(env.num_envs)]
        self.episodes: list[dict] = []  # the env's info["episode"] batches since the trainer last drained them

    def reset(self):
        obs, _ = self.env.reset(seed=self._seeds[0] if getattr(self, "_seeds", None) else None)
        self._reset_seeds()
        return obs

    def step_async(self, actions):
        self._actions = actions

    def step_wait(self):
        obs, rew, te, tr, info = self.env.step(self._actions)
        dones = te | tr
        infos = self._empty
        if "final_idx" in info:
            infos = [{} for _ in range(self.num_envs)]
            for j, i in enumerate(info["final_idx"].tolist()):
                infos[i] = {"terminal_observation": info["final_obs"][j], "TimeLimit.truncated": bool(tr[i] and not te[i])}
        if "episode" in info:
            self.episodes.append(info["episode"])
        return obs, rew, dones, infos

    def close(self):
        pass

    def get_attr(self, attr_name, indices=None):
        return [getattr(self.env, attr_name)] * len(self._idx(indices))

    def set_attr(self, attr_name, value, indices=None):
        setattr(self.env, attr_name, value)

    def env_method(self, method_name, *args, indices=None, **kwargs):
        return [getattr(self.env, method_name)(*args, **kwargs)]

    def env_is_wrapped(self, wrapper_class, indices=None):
        del wrapper_class  # SB3's signature: nothing here is wrapped
        return [False] * len(self._idx(indices))

    def _idx(self, indices):
        return range(self.num_envs) if indices is None else ([indices] if isinstance(indices, int) else indices)


class AsymMlp(nn.Module):
    def __init__(self, n_obs: int, pi=(128, 128), vf=(256, 256), act: str = "tanh"):
        super().__init__()
        Act = {"tanh": nn.Tanh, "relu": nn.ReLU}[act]

        def mlp(n_in, sizes):
            layers, d = [], n_in
            for s in sizes:
                layers += [nn.Linear(d, s), Act()]
                d = s
            return nn.Sequential(*layers), d

        self.pi, self.latent_dim_pi = mlp(ACTOR, pi)
        self.vf, self.latent_dim_vf = mlp(n_obs, vf)

    def forward(self, x: th.Tensor):
        return self.forward_actor(x), self.forward_critic(x)

    def forward_actor(self, x: th.Tensor) -> th.Tensor:
        return self.pi(x[:, :ACTOR])

    def forward_critic(self, x: th.Tensor) -> th.Tensor:
        return self.vf(x)


STD_HEAD = (0.02, 0.5)  # σ(s) clamp (boxes): a floor against collapse, a cap against blow-up


class AsymPolicy(ActorCriticPolicy):
    def __init__(self, *args, pi=(128, 128), vf=(256, 256), act: str = "tanh", std_head: bool = False, **kwargs):
        """std_head: σ(s) from a linear head on the actor's latent (state-dependent exploration: quiet when calm,
        bold in a crisis; not gSDE), clamped to STD_HEAD, its bias starting at log_std_init."""
        self._sizes, self._act, self._std_head = (tuple(pi), tuple(vf)), act, std_head
        super().__init__(*args, **kwargs)

    def _build_mlp_extractor(self) -> None:
        self.mlp_extractor = AsymMlp(self.features_dim, *self._sizes, act=self._act)
        if self._std_head:  # here, so _build's optimizer takes it
            self.log_std_net = nn.Linear(self.mlp_extractor.latent_dim_pi, get_action_dim(self.action_space))
            nn.init.zeros_(self.log_std_net.weight)
            nn.init.constant_(self.log_std_net.bias, self.log_std_init)

    def _get_action_dist_from_latent(self, latent_pi):
        if not self._std_head:
            return super()._get_action_dist_from_latent(latent_pi)
        lo, hi = np.log(STD_HEAD[0]), np.log(STD_HEAD[1])
        return self.action_dist.proba_distribution(self.action_net(latent_pi), self.log_std_net(latent_pi).clamp(lo, hi))


def zero_head(policy) -> None:
    """The action head's weights and bias to zero: the mean action 0 everywhere (rl/residual.py: the LQR exactly at
    step 0; the head's gradient is not zero, so it learns from there: Silver et al. 2018)."""
    with th.no_grad():
        policy.action_net.weight.zero_()
        policy.action_net.bias.zero_()


def actor_weights(model) -> tuple[list[tuple[np.ndarray, np.ndarray]], str]:
    """The deployed actor: (W, b) per layer, the activation between them, the action head last (its mean: deterministic)."""
    p = model.policy
    layers = [m for m in p.mlp_extractor.pi if isinstance(m, nn.Linear)] + [p.action_net]
    act = "relu" if any(isinstance(m, nn.ReLU) for m in p.mlp_extractor.pi) else "tanh"
    return [(m.weight.detach().cpu().numpy().astype(np.float64), m.bias.detach().cpu().numpy().astype(np.float64)) for m in layers], act
