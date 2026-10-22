"""CAPS (Mysore et al. 2021, ICRA, "Regularizing Action Policies for Smooth Control with Reinforcement Learning"):
PPO's update with two terms on the deterministic mean μ added to the loss,

    λ_T · E ‖μ(s_t) − μ(s_{t+1})‖     temporal: consecutive states of one episode (the rollout's own pairs)
    λ_S · E ‖μ(s) − μ(s + ε)‖         spatial: ε ~ N(0, σ²) on the actor's inputs (rl/obs.py ACTOR, O(1) scaled)

the smoothness asked of the policy itself rather than of the drives after it (no post-hoc filter). `train` is
stable-baselines3 2.9.0's PPO.train (pinned: checked at import) with the two terms; config `caps`:
{"lt": λ_T, "ls": λ_S, "sigma": σ}.
"""

from __future__ import annotations

import numpy as np
import stable_baselines3
import torch as th
from stable_baselines3.common.utils import explained_variance
from torch.nn import functional as F

from .obs import ACTOR

assert stable_baselines3.__version__ == "2.9.0", "rl/caps.py train is SB3 2.9.0's PPO.train: re-port it"
DEFAULT = {"lt": 0.002, "ls": 0.002, "sigma": 0.05}


def mean_action(policy, obs: th.Tensor) -> th.Tensor:
    """The Gaussian head's mean (the deployed action before the clip)."""
    return policy.action_net(policy.mlp_extractor.forward_actor(policy.extract_features(obs, policy.pi_features_extractor)))


def pairs(buf, device) -> tuple[th.Tensor, th.Tensor]:
    """(s_t, s_{t+1}) of the rollout within one episode, as tensors."""
    T, E = buf.buffer_size, buf.n_envs
    obs, starts = buf.observations, buf.episode_starts
    if buf.generator_ready:  # already flattened env-major (SB3 swap_and_flatten)
        obs, starts = obs.reshape(E, T, -1).swapaxes(0, 1), starts.reshape(E, T).swapaxes(0, 1)
    ok = starts[1:] == 0
    return th.as_tensor(obs[:-1][ok], device=device), th.as_tensor(obs[1:][ok], device=device)


def train(model, caps: dict) -> None:
    """SB3 2.9.0 PPO.train (Box actions, no gSDE resample: the loop's own) plus the CAPS terms."""
    c = {**DEFAULT, **caps}
    model.policy.set_training_mode(True)
    model._update_learning_rate(model.policy.optimizer)
    clip_range = model.clip_range(model._current_progress_remaining)
    clip_range_vf = model.clip_range_vf(model._current_progress_remaining) if model.clip_range_vf is not None else None
    s0, s1 = pairs(model.rollout_buffer, model.device)
    gen = th.Generator(device="cpu").manual_seed(int(model.num_timesteps))
    entropy_losses, pg_losses, value_losses, clip_fractions, approx_kl_divs, lts, lss = [], [], [], [], [], [], []
    continue_training, loss = True, th.zeros(())
    for _ in range(model.n_epochs):
        approx_kl_divs = []
        for rd in model.rollout_buffer.get(model.batch_size):
            values, log_prob, entropy = model.policy.evaluate_actions(rd.observations, rd.actions)
            values = values.flatten()
            adv = rd.advantages
            if model.normalize_advantage and len(adv) > 1:
                adv = (adv - adv.mean()) / (adv.std() + 1e-8)
            ratio = th.exp(log_prob - rd.old_log_prob)
            policy_loss = -th.min(adv * ratio, adv * th.clamp(ratio, 1 - clip_range, 1 + clip_range)).mean()
            pg_losses.append(policy_loss.item())
            clip_fractions.append(th.mean((th.abs(ratio - 1) > clip_range).float()).item())
            values_pred = values if clip_range_vf is None else \
                rd.old_values + th.clamp(values - rd.old_values, -clip_range_vf, clip_range_vf)
            value_loss = F.mse_loss(rd.returns, values_pred)
            value_losses.append(value_loss.item())
            entropy_loss = -th.mean(-log_prob) if entropy is None else -th.mean(entropy)
            entropy_losses.append(entropy_loss.item())
            # CAPS
            k = th.randint(len(s0), (len(rd.observations),), generator=gen).to(model.device)
            lt = (mean_action(model.policy, s0[k]) - mean_action(model.policy, s1[k])).norm(dim=1).mean()
            noisy = rd.observations.clone()
            noisy[:, :ACTOR] += c["sigma"] * th.randn_like(noisy[:, :ACTOR])
            ls = (mean_action(model.policy, rd.observations) - mean_action(model.policy, noisy)).norm(dim=1).mean()
            lts.append(lt.item())
            lss.append(ls.item())
            loss = policy_loss + model.ent_coef * entropy_loss + model.vf_coef * value_loss + c["lt"] * lt + c["ls"] * ls
            with th.no_grad():
                log_ratio = log_prob - rd.old_log_prob
                approx_kl_div = th.mean((th.exp(log_ratio) - 1) - log_ratio).cpu().numpy()
                approx_kl_divs.append(approx_kl_div)
            if model.target_kl is not None and approx_kl_div > 1.5 * model.target_kl:
                continue_training = False
                break
            model.policy.optimizer.zero_grad()
            loss.backward()
            th.nn.utils.clip_grad_norm_(model.policy.parameters(), model.max_grad_norm)
            model.policy.optimizer.step()
        model._n_updates += 1
        if not continue_training:
            break
    rb = model.rollout_buffer
    lg = model.logger
    for key, v in (("entropy_loss", entropy_losses), ("policy_gradient_loss", pg_losses), ("value_loss", value_losses),
                   ("approx_kl", approx_kl_divs), ("clip_fraction", clip_fractions), ("caps_t", lts), ("caps_s", lss)):
        lg.record(f"train/{key}", np.mean(v))
    lg.record("train/loss", loss.item())
    lg.record("train/explained_variance", explained_variance(rb.values.flatten(), rb.returns.flatten()))
    if hasattr(model.policy, "log_std"):
        lg.record("train/std", th.exp(model.policy.log_std).mean().item())
    lg.record("train/n_updates", model._n_updates, exclude="tensorboard")
    lg.record("train/clip_range", clip_range)
    if clip_range_vf is not None:
        lg.record("train/clip_range_vf", clip_range_vf)
