"""PPO (Stable-Baselines3) on the Balance env; the deterministic actor evaluated against hold-level and the LQR law.

    uv run --group rl python -m rl.train [--steps 2e7] [--envs 256] [--threads 8] [-o design/out/rl/run]

Writes <out>/model.zip (SB3), <out>/actor.json (the deployed actor, rl/policy.py), <out>/progress.jsonl
(per evaluation: env-steps, wall, env-steps/s, time in the env vs the learner, the eval) and <out>/summary.json.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
import torch as th
from stable_baselines3.common.callbacks import BaseCallback

from . import law as L
from .baselines import LQR, Hold, evaluate
from .dr import DRSpec
from .env import BalanceEnv
from .overlap import OverlapPPO
from .policy import Actor
from .sb3 import AsymPolicy, Vec, actor_weights


class Every(BaseCallback):
    """Every `every` env-steps: the deterministic actor on held-out seeds (DR on), progress logged."""

    def __init__(self, out: Path, every: int, eval_env: BalanceEnv, episodes: int):
        super().__init__()
        self.out, self.every, self.eval_env, self.episodes = out, every, eval_env, episodes
        self.next, self.t0, self.env_s = every, time.time(), 0.0
        self.best = -np.inf
        self.law = eval_env.law["inputs"]

    def _on_rollout_start(self) -> None:
        self._r0 = time.time()

    def _on_rollout_end(self) -> None:
        self.env_s += time.time() - self._r0

    def _on_step(self) -> bool:
        return self.check(self.model)

    def check(self, model) -> bool:
        """The evaluation, if due (also OverlapPPO's on_iteration)."""
        self.model = model
        if model.num_timesteps < self.next:
            return True
        self.next += self.every
        actor = Actor(*actor_weights(self.model), law=self.law)
        ev = evaluate(self.eval_env, actor, self.episodes, seed=12345)
        wall = time.time() - self.t0
        row = {"steps": model.num_timesteps, "wall_s": round(wall, 1), "env_steps_per_s": round(model.num_timesteps / wall),
               "env_share": round(self.env_s / wall, 3), **{k: (round(v, 4) if isinstance(v, float) else v) for k, v in ev.items()}}
        with open(self.out / "progress.jsonl", "a") as f:
            f.write(json.dumps(row) + "\n")
        print(json.dumps(row), flush=True)
        if ev["return"] > self.best:
            self.best = ev["return"]
            actor.save(self.out / "actor.json")
            self.model.save(self.out / "model.zip")
        return True


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--steps", type=float, default=2e7)
    ap.add_argument("--envs", type=int, default=256)
    ap.add_argument("--threads", type=int, default=8)
    ap.add_argument("--n-steps", type=int, default=64)
    ap.add_argument("--batch", type=int, default=4096)
    ap.add_argument("--epochs", type=int, default=5)
    ap.add_argument("--lr", type=float, default=3e-4)
    ap.add_argument("--gamma", type=float, default=0.99)
    ap.add_argument("--eval-every", type=float, default=1e6)
    ap.add_argument("--eval-episodes", type=int, default=256)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--act", default="tanh", choices=("tanh", "relu"))
    ap.add_argument("--pi", type=int, nargs="+", default=[128, 128])
    ap.add_argument("--vf", type=int, nargs="+", default=[256, 256])
    ap.add_argument("--torch-threads", type=int, default=4)
    ap.add_argument("--overlap", action="store_true", help="collect the next rollout while training on this one (rl/overlap.py)")
    ap.add_argument("-o", type=Path, default=L.LAW.parent / "run")
    a = ap.parse_args(argv)
    a.o.mkdir(parents=True, exist_ok=True)
    (a.o / "progress.jsonl").write_text("")
    th.set_num_threads(a.torch_threads)
    law = L.load()
    env = BalanceEnv(num_envs=a.envs, law=law, seed=a.seed, nthread=a.threads)
    eval_env = BalanceEnv(num_envs=64, law=law, seed=a.seed + 1, nthread=a.threads, dr=DRSpec())
    base = {"hold": evaluate(eval_env, Hold(), a.eval_episodes, seed=12345),
            "lqr": evaluate(eval_env, LQR(eval_env), a.eval_episodes, seed=12345)}
    print(json.dumps(base), flush=True)
    model = OverlapPPO(AsymPolicy, Vec(env), n_steps=a.n_steps, batch_size=a.batch, n_epochs=a.epochs, learning_rate=a.lr,
                gamma=a.gamma, gae_lambda=0.95, clip_range=0.2, ent_coef=0.0, vf_coef=0.5, max_grad_norm=0.5,
                policy_kwargs={"log_std_init": -1.0, "act": a.act, "pi": a.pi, "vf": a.vf}, seed=a.seed, verbose=0, device="cpu")
    cb = Every(a.o, int(a.eval_every), eval_env, a.eval_episodes)
    t0 = time.time()
    if a.overlap:
        cb.init_callback(model)
        model.learn_overlapped(int(a.steps), on_iteration=cb.check)
    else:
        model.learn(total_timesteps=int(a.steps), callback=cb)
    wall = time.time() - t0
    best = Actor.load(a.o / "actor.json") if (a.o / "actor.json").exists() else Actor(*actor_weights(model), law=law["inputs"])
    final = evaluate(eval_env, best, 4 * a.eval_episodes, seed=777)
    summary = {"law": law["inputs"], "args": {k: str(v) for k, v in vars(a).items()}, "wall_s": round(wall, 1),
               "env_steps_per_s": round(a.steps / wall), "env_share": round(cb.env_s / wall, 3), "baselines": base,
               "best_eval_return": cb.best, "final_eval": final}
    (a.o / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
