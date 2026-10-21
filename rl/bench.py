"""Throughput: the env (µs per env-step, env-steps/s, per stage) against threads and batch, and the learner (PPO
updates/s and samples/s per device) for the profiles' net sizes.

    SP2_LOCAL=1 sh tools/rtf.sh uv run --group rl python -m rl.bench [--envs 256 1024] [--threads 1 4 6 8] [--steps 200]
    SP2_LOCAL=1 sh tools/rtf.sh uv run --group rl python -m rl.bench --learner [--devices cpu mps] [--torch-threads 2 4]

Env stages (rl/env.py step): host (ticks, filter), drive (the cascade + the level's force), physics
(mujoco.rollout), camera, reward_obs, reset. Actions: uniform in ±0.3 of the box, redrawn every step (a young
policy's kind). Learner: one PPO epoch pass over a rollout of n_steps·envs samples in minibatches of `batch`,
timed after a warm-up pass.
"""

from __future__ import annotations

import argparse
import json
import time

import numpy as np

from .env import PoseEnv
from .teacher import Fixed


def run(envs: int, threads: int, steps: int, warm: int = 20) -> dict:
    env = PoseEnv(num_envs=envs, nthread=threads, seed=0, teacher=Fixed(0.5))
    env.reset(seed=0)
    rng = np.random.default_rng(0)
    for _ in range(warm):
        env.step(rng.uniform(-0.3, 0.3, (envs, 6)))
    env.prof = {}
    acts = rng.uniform(-0.3, 0.3, (steps, envs, 6))
    t = time.perf_counter()
    for a in acts:
        env.step(a)
    wall = time.perf_counter() - t
    n = envs * steps
    return {"envs": envs, "threads": threads, "us_per_env_step": wall / n * 1e6, "env_steps_per_s": n / wall,
            "stages_us_per_env_step": {k: v / n * 1e6 for k, v in env.prof.items()}}


def learner(device: str, torch_threads: int, samples: int = 32768, batch: int = 8192) -> dict:
    """One PPO epoch's forward/backward/step over `samples` (the profiles' default nets), samples/s."""
    import torch as th

    from .obs import ACTOR, CRITIC
    from .profiles import PPO
    from .sb3 import AsymMlp

    th.set_num_threads(torch_threads)
    net = AsymMlp(ACTOR + CRITIC, PPO["pi"], PPO["vf"], PPO["act"]).to(device)
    head_pi, head_v = th.nn.Linear(net.latent_dim_pi, 6).to(device), th.nn.Linear(net.latent_dim_vf, 1).to(device)
    params = [*net.parameters(), *head_pi.parameters(), *head_v.parameters()]
    opt = th.optim.Adam(params, lr=3e-4)
    x = th.randn(samples, ACTOR + CRITIC, device=device)
    y, v = th.randn(samples, 6, device=device), th.randn(samples, 1, device=device)

    def epoch():
        for i in range(0, samples, batch):
            pi, vf = net(x[i:i + batch])
            loss = ((head_pi(pi) - y[i:i + batch]) ** 2).mean() + ((head_v(vf) - v[i:i + batch]) ** 2).mean()
            opt.zero_grad()
            loss.backward()
            opt.step()
        if device == "mps":
            th.mps.synchronize()

    epoch()
    t = time.perf_counter()
    for _ in range(3):
        epoch()
    wall = (time.perf_counter() - t) / 3
    return {"device": device, "torch_threads": torch_threads, "samples_per_s": samples / wall,
            "updates_per_s": (samples // batch) / wall}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--envs", type=int, nargs="+", default=[256, 1024])
    ap.add_argument("--threads", type=int, nargs="+", default=[1, 4, 8])
    ap.add_argument("--steps", type=int, default=200)
    ap.add_argument("--learner", action="store_true")
    ap.add_argument("--devices", nargs="+", default=["cpu", "mps"])
    ap.add_argument("--torch-threads", type=int, nargs="+", default=[2, 4])
    a = ap.parse_args(argv)

    def show(d):
        print(json.dumps({k: (round(v, 2) if isinstance(v, float) else v) for k, v in d.items()},
                         default=lambda s: {k: round(x, 2) for k, x in s.items()}), flush=True)

    if a.learner:
        for dev in a.devices:
            for tt in a.torch_threads:
                show(learner(dev, tt))
        return
    for e in a.envs:
        for th in a.threads:
            show(run(e, th, a.steps))


if __name__ == "__main__":
    main()
