"""PPO whose collection overlaps its update: SB3's PPO, with the next rollout gathered while it trains on this one.

SB3 alternates: collect n_steps (the env busy, the learner idle), then train
(the learner busy, the env idle). Here a background thread collects rollout
k + 1 with a frozen copy of the policy as it was when rollout k's update
began, while the main thread trains on rollout k. Each rollout keeps the
log-probabilities and values of the policy that collected it, so PPO's ratio
is taken against the behavior policy, one update stale (the policy lag of
APPO / IMPALA-style learners, here exactly one). The env side runs in
nogil code (mujoco.rollout's thread pool, the numba kernels), torch's ops
release the GIL, so the two threads overlap on separate cores.

The collector's copy lives on the CPU (one small batch per env step), the learner on its own device (MPS on
oscar: rl/bench.py --learner). Same hyperparameters and buffer as PPO; per-step callbacks are not called
(only `on_iteration(model)` between iterations: rl/train.py's evaluation).
"""

from __future__ import annotations

import copy
import threading

import numpy as np
import torch as th
from stable_baselines3 import PPO
from stable_baselines3.common.buffers import RolloutBuffer
from stable_baselines3.common.utils import obs_as_tensor

from .colored import Colored


class AdaptiveLR:
    """The learning rate PPO's KL steers (Schulman et al. 2017 §4's adaptive rule as rsl_rl applies it to the step
    size, Rudin et al. 2022): after an update, KL > 2·target → lr / 1.5, KL < target / 2 → lr × 1.5, within
    [lo, hi]. SB3 reads it as lr_schedule(progress); a picklable object, so a checkpoint resumes its lr."""

    def __init__(self, lr: float, target: float, lo: float = 1e-5, hi: float = 1e-2):
        self.lr, self.target, self.lo, self.hi = lr, target, lo, hi

    def __call__(self, progress: float) -> float:
        del progress  # the KL steers it, not the clock
        return self.lr

    def update(self, kl: float | None) -> None:
        if kl is None:
            return
        if kl > 2 * self.target:
            self.lr = max(self.lo, self.lr / 1.5)
        elif kl < self.target / 2:
            self.lr = min(self.hi, self.lr * 1.5)


class LinearLR:
    """The learning rate falling linearly from lr to 0 over `steps` env-steps (then 0), set from the step count before
    each update (`at`): a resumed run gets the same lr at the same step."""

    def __init__(self, lr: float, steps: float):
        self.lr0, self.steps, self.lr = lr, float(steps), lr

    def __call__(self, progress: float) -> float:
        del progress  # the step count sets it (SB3's progress restarts with a resume)
        return self.lr

    def at(self, t: int) -> None:
        self.lr = self.lr0 * max(0.0, 1.0 - t / self.steps)


def actor_params(policy) -> list:
    """The actor's parameters (rl/sb3.py AsymPolicy: its MLP, the action head, σ or σ's head)."""
    out = [*policy.mlp_extractor.pi.parameters(), *policy.action_net.parameters()]
    if isinstance(getattr(policy, "log_std", None), th.nn.Parameter):
        out.append(policy.log_std)
    return out + ([*policy.log_std_net.parameters()] if hasattr(policy, "log_std_net") else [])


def anneal_std(policy, sched, t: int) -> None:
    """σ on a schedule (σ0, σ1, steps[, "log"]): from σ0 to σ1 over `steps` env-steps, then held, linear in σ (default)
    or in log σ ("log"); the learned log σ overwritten after each update (Eschmann et al. 2024's decayed exploration
    noise for precise control)."""
    if sched and isinstance(getattr(policy, "log_std", None), th.nn.Parameter):
        s0, s1, n, *mode = sched
        u = min(1.0, t / n)
        log = mode == ["log"]
        with th.no_grad():
            policy.log_std.fill_(float(np.log(s0) + (np.log(s1) - np.log(s0)) * u if log else np.log(s0 + (s1 - s0) * u)))


def floor_std(policy, floor: float | None) -> None:
    """Clamp a state-independent Gaussian head's log σ to log(floor) (boxes) in place; gSDE / no floor: no-op."""
    if floor and isinstance(getattr(policy, "log_std", None), th.nn.Parameter) and not getattr(policy, "use_sde", False):
        with th.no_grad():
            policy.log_std.clamp_(min=float(np.log(floor)))


class OverlapPPO(PPO):
    colored: Colored | None = None  # the exploration's temporal color (None: SB3's i.i.d. Gaussian)
    std_floor: float | None = None  # the learned state-independent σ never below it (boxes)
    caps: dict | None = None  # CAPS smoothness terms (rl/caps.py; None: SB3's PPO update)
    std_anneal: tuple | None = None  # (σ0, σ1, steps): σ on a schedule (anneal_std)
    critic_warmup: float = 0.0  # env-steps of value-only updates (the actor and σ frozen): a good start (rl/residual.py's
    #   zero head = the LQR) kept while a random critic learns its values, then PPO as usual

    def train(self) -> None:
        frozen = [p for p in actor_params(self.policy) if p.requires_grad] if self.num_timesteps < self.critic_warmup else []
        for p in frozen:  # no gradient: Adam leaves them (and its moments) as they are
            p.requires_grad_(False)
        try:
            if self.caps is None:
                return super().train()
            from .caps import train
            train(self, self.caps)
        finally:
            for p in frozen:
                p.requires_grad_(True)

    def _collect(self, policy, buffer: RolloutBuffer) -> None:
        """SB3's collect_rollouts with `policy` (a frozen copy) instead of self.policy, no callbacks."""
        env = self.env
        assert env is not None and isinstance(self._last_obs, np.ndarray)
        obs: np.ndarray = self._last_obs
        starts = self._last_episode_starts
        buffer.reset()
        if self.use_sde:
            policy.reset_noise(env.num_envs)
        for i in range(self.n_steps):
            if self.use_sde and self.sde_sample_freq > 0 and i > 0 and i % self.sde_sample_freq == 0:
                policy.reset_noise(env.num_envs)  # SB3's collect_rollouts' schedule
            with th.no_grad():
                ot = obs_as_tensor(obs, policy.device)
                if self.colored is None:
                    actions, values, log_probs = policy(ot)
                else:  # mean + σ·colored noise: the same marginal, so log_prob is the policy's own (rl/colored.py)
                    dist = policy.get_distribution(ot)
                    mu, sd = dist.distribution.mean, dist.distribution.stddev
                    actions = mu + sd * th.as_tensor(self.colored.next(), dtype=mu.dtype, device=mu.device)
                    values, log_probs = policy.predict_values(ot), dist.log_prob(actions)
            actions = actions.cpu().numpy()
            new_obs, rewards, dones, infos = env.step(actions)  # unclipped: the env is the shield, it clips and charges the clip
            if self.colored is not None:
                self.colored.reset(np.flatnonzero(dones))
            self.num_timesteps += env.num_envs
            for idx in np.flatnonzero(dones):  # a time limit: bootstrap with the value of the last observation
                info = infos[idx]
                if info.get("terminal_observation") is not None and info.get("TimeLimit.truncated", False):
                    with th.no_grad():
                        v = policy.predict_values(policy.obs_to_tensor(info["terminal_observation"])[0])[0]
                    rewards[idx] += self.gamma * float(v)
            buffer.add(obs, actions, rewards, starts, values, log_probs)  # pyright: ignore[reportArgumentType]
            obs, starts = new_obs, dones  # pyright: ignore[reportAssignmentType]  # Vec returns arrays
        self._last_obs, self._last_episode_starts = obs, starts
        with th.no_grad():
            last = policy.predict_values(obs_as_tensor(obs, policy.device))
        buffer.compute_returns_and_advantage(last_values=last, dones=starts)  # pyright: ignore[reportArgumentType]

    def _collect_into(self, policy, buffer: RolloutBuffer, err: list) -> None:
        """_collect on the collector thread; its exception is kept for the main thread to re-raise after join."""
        try:
            self._collect(policy, buffer)
        except BaseException as e:
            err.append(e)

    def learn_overlapped(self, total_timesteps: int, on_iteration=None, reset: bool = True) -> OverlapPPO:
        """Until num_timesteps reaches total_timesteps (a resumed model counts from its checkpoint: reset False)."""
        total_timesteps = self._setup_learn(total_timesteps - (0 if reset else self.num_timesteps), reset_num_timesteps=reset)[0]
        bufs = [self.rollout_buffer, copy.deepcopy(self.rollout_buffer)]
        snap = self.policy_class(self.observation_space, self.action_space, self.lr_schedule, use_sde=self.use_sde,
                                 **self.policy_kwargs).to("cpu")
        snap.set_training_mode(False)  # the collector's copy on the CPU (small-batch inference each step) whatever the learner's device

        def freeze():  # θ as it is now, into the collector's copy (a module of non-leaf tensors does not deepcopy)
            snap.load_state_dict({k: v.to("cpu") for k, v in self.policy.state_dict().items()})
            return snap

        self._collect(freeze(), bufs[0])
        k = 0
        while self.num_timesteps < total_timesteps:
            nxt = bufs[(k + 1) % 2]
            err: list[BaseException] = []
            now = self.num_timesteps  # the steps this update has: read before the collector counts on (schedules resume exactly)
            t = threading.Thread(target=self._collect_into, args=(freeze(), nxt, err))  # θ as this update begins
            t.start()
            self.rollout_buffer = bufs[k % 2]
            self._update_current_progress_remaining(now, total_timesteps)
            if isinstance(self.lr_schedule, LinearLR):
                self.lr_schedule.at(now)
            self.train()
            floor_std(self.policy, self.std_floor)
            anneal_std(self.policy, self.std_anneal, now)
            if isinstance(self.lr_schedule, AdaptiveLR):
                self.lr_schedule.update(self.logger.name_to_value.get("train/approx_kl"))
            t.join()
            if err:
                raise err[0]
            k += 1
            if on_iteration is not None:
                on_iteration(self)
        return self
