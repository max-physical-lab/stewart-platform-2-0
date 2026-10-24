"""G1 gate 4, smoke: a few minutes of PPO (SB3 on rl/sb3.py's asymmetric policy) on a curriculum stage must beat a random
policy there. It shows the env is learnable, nothing more (G2 is the real training).

    sh tools/lane.sh -m 2 2 uv run --group rl python -m rl.catchsmoke [--stage 0] [--minutes 3] [--envs 64]

Compared on the stage's own throws (the curriculum held there): `zero` (the wait pose held: the rate action's a = 0), `random`
(a ~ U[−1, 1]: what an unprepared explorer sends), `init` (the untrained PPO policy: head zeroed, sampling its own exploration), `ppo`
(trained; deterministic mean, and sampled). Success is the env's: the ball on the plate at the end, no limit broken.
PPO: log_std_init −4 (σ 0.018 of a rate action; zero-mean white σ 0.01 / 0.03 / 0.1 keeps 73 / 11 / 0 % of stage 0: the ball rolls off a
plate that drifts 1°) and `alive` 1: the bare terminal reward (--alive 0) gives no gradient there, because its own noise already drops the ball.
"""

from __future__ import annotations

import argparse
import json
import time

import numpy as np

from .catchenv import CatchEnv
from .catchobs import ACTOR
from .catchthrow import Throws


def rate(env: CatchEnv, act, episodes: int, seed: int = 123) -> float:
    """The success share over `episodes` finished episodes of `act(obs) -> actions`."""
    obs, _ = env.reset(seed=seed)
    done_n, won = 0, 0
    while done_n < episodes:
        obs, _, _, _, info = env.step(act(obs))
        if "episode" in info:
            done_n += len(info["episode"]["success"])
            won += int(info["episode"]["success"].sum())
    return won / done_n


def main(argv=None) -> None:
    import torch as th
    from stable_baselines3 import PPO

    from .sb3 import AsymPolicy, Vec, zero_head

    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--stage", type=int, default=0)
    ap.add_argument("--minutes", type=float, default=3.0)
    ap.add_argument("--envs", type=int, default=64)
    ap.add_argument("--threads", type=int, default=2)
    ap.add_argument("--episodes", type=int, default=256)
    ap.add_argument("--log-std", type=float, default=-4.0)
    ap.add_argument("--alive", type=float, default=1.0, help="CatchEnv alive: the per-step in-play reward (0 = the bare terminal reward)")
    a = ap.parse_args(argv)
    th.set_num_threads(2)
    mk = lambda seed: CatchEnv(num_envs=a.envs, nthread=a.threads, seed=seed, throws=Throws(stage=a.stage, auto=False), alive=a.alive)  # noqa: E731
    env = mk(0)
    rng = np.random.default_rng(0)
    res = {"stage": a.stage, "zero": rate(env, lambda o: np.zeros((a.envs, 6)), a.episodes),
           "random": rate(env, lambda o: rng.uniform(-1, 1, (a.envs, 6)), a.episodes)}
    vec = Vec(mk(1))
    model = PPO(AsymPolicy, vec, n_steps=64, batch_size=2048, n_epochs=4, learning_rate=3e-4, gamma=0.99, gae_lambda=0.95,
                seed=0, verbose=0, device="cpu",
                policy_kwargs={"log_std_init": a.log_std, "act": "tanh", "pi": [128, 128], "vf": [256, 256], "n_actor": ACTOR})
    zero_head(model.policy)  # the mean starts at a = 0 (the wait pose held), not at the random head's constant drift
    pol = lambda det: (lambda o: model.predict(o, deterministic=det)[0])  # noqa: E731
    res["init_sampled"] = rate(env, pol(False), a.episodes)
    t0, steps = time.time(), 0
    while time.time() - t0 < a.minutes * 60:
        model.learn(a.envs * 64 * 8, reset_num_timesteps=False)
        steps = model.num_timesteps
        print(json.dumps({"steps": steps, "min": round((time.time() - t0) / 60, 2), "ppo_det": round(rate(env, pol(True), 64), 3)}), flush=True)
    res.update({"ppo_steps": steps, "ppo_det": rate(env, pol(True), a.episodes), "ppo_sampled": rate(env, pol(False), a.episodes)})
    print(json.dumps(res))


if __name__ == "__main__":
    main()
