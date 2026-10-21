"""Env throughput: µs per env-step and env-steps/s against threads and batch, per stage.

    SP2_LOCAL=1 sh tools/rtf.sh uv run python -m rl.bench [--envs 256 1024] [--threads 1 4 8] [--steps 200]

Stages (rl/env.py step): host (ticks, filter, tilt), controls, physics (mujoco.rollout), camera, reward_obs, reset.
Hold-level actions (zeros): episodes end as often as they do untrained.
"""

from __future__ import annotations

import argparse
import json
import time

import numpy as np

from .env import BalanceEnv


def run(envs: int, threads: int, steps: int, warm: int = 20) -> dict:
    env = BalanceEnv(num_envs=envs, nthread=threads, seed=0)
    env.reset(seed=0)
    z = np.zeros((envs, 2))
    for _ in range(warm):
        env.step(z)
    env.prof = {}
    t = time.perf_counter()
    for _ in range(steps):
        env.step(z)
    wall = time.perf_counter() - t
    n = envs * steps
    return {"envs": envs, "threads": threads, "us_per_env_step": wall / n * 1e6, "env_steps_per_s": n / wall,
            "stages_us_per_env_step": {k: v / n * 1e6 for k, v in env.prof.items()}}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--envs", type=int, nargs="+", default=[256, 1024])
    ap.add_argument("--threads", type=int, nargs="+", default=[1, 4, 8])
    ap.add_argument("--steps", type=int, default=200)
    a = ap.parse_args(argv)
    for e in a.envs:
        for th in a.threads:
            print(json.dumps({k: (round(v, 2) if isinstance(v, float) else v) for k, v in run(e, th, a.steps).items()}, default=lambda d: {k: round(x, 2) for k, x in d.items()}))


if __name__ == "__main__":
    main()
