"""G1 gate 2, throughput: the Catch env's µs per env-step and env-steps/s (per core with --threads 1), per stage, beside
rl/bench.py's Balance env (same hygiene: SP2_LOCAL=1 sh tools/rtf.sh, a quiet machine, no nice).

    SP2_LOCAL=1 sh tools/rtf.sh uv run python -m rl.catchbench [--envs 256 1024] [--threads 1 4 8] [--steps 100]

Stages (rl/catchenv.py step): host (frames in, the setpoint through the shield), drive (the cascade + the limit meters),
physics (the plant's ball laws on the RL model: rl/catchphys.py), camera, reward_obs, reset. Actions: uniform in ±0.3, redrawn
every step; episodes from the curriculum's stage `--stage` (the throws' fall and flight cost what the contact does not).
An env-step is one 100 Hz policy step: 8 host ticks, 16 MuJoCo steps (the contact's sub-steps extra).
"""

from __future__ import annotations

import argparse
import json
import time

import numpy as np

from .catchenv import CatchEnv
from .catchthrow import Throws


def run(envs: int, threads: int, steps: int, stage: int = 3, warm: int = 20) -> dict:
    env = CatchEnv(num_envs=envs, nthread=threads, seed=0, throws=Throws(stage=stage, auto=False))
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
    return {"envs": envs, "threads": threads, "stage": stage, "us_per_env_step": wall / n * 1e6, "env_steps_per_s": n / wall,
            "stages_us_per_env_step": {k: v / n * 1e6 for k, v in env.prof.items()}}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--envs", type=int, nargs="+", default=[256, 1024])
    ap.add_argument("--threads", type=int, nargs="+", default=[1, 4, 8])
    ap.add_argument("--steps", type=int, default=100)
    ap.add_argument("--stage", type=int, default=3)
    a = ap.parse_args(argv)
    for e in a.envs:
        for th in a.threads:
            d = run(e, th, a.steps, a.stage)
            print(json.dumps({k: (round(v, 2) if isinstance(v, float) else v) for k, v in d.items()},
                             default=lambda s: {k: round(x, 2) for k, x in s.items()}), flush=True)


if __name__ == "__main__":
    main()
