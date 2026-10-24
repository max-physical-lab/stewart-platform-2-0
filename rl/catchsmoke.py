"""G1 gate 4, smoke: a few minutes of PPO (SB3 on rl/sb3.py's asymmetric policy) on a curriculum stage where doing nothing does not
already catch (stage 1: the zero action catches ~27 %), against zero, uniform-random, and the PPO policy before training. It
shows the env is learnable, nothing more (G2 is the real training).

    sh tools/lane.sh -m 1.5 1 uv run --group rl python -m rl.catchsmoke [--stage 1] [--minutes 5] [--envs 32] [--seed 0]

Success is the env's: the ball at rest on the plate (the episode ends there: rl/catchenv.py), no limit broken. PPO: head zeroed
(the mean starts at a = 0, the wait pose held), log_std_init −3.5 (σ 0.03 of a rate action), lr 1e-4. Ablations (stage 1, 5 min,
penalty 0; success of the trained policy, deterministic / sampled; the zero policy 24–31 %, untrained sampled 4–7 %): the pure
integrator 25/17, 25/21, 0/0 (seeds 0, 1, 2); `--leak 3` 0/0 in both seeds; `--alive 1` 0/0; a per-step cost at 2e-3 (the old
SMOOTH/CLIP) −0.5 return, 0 %: with a cost per step and +1 only at the end, ending the episode pays (termination bias; the rewards
here are ≥ 0); even at 2e-5 (`--penalty 1`) seed 0 ended at 0 % (episodes of 31 steps: limits broken). Neither the leak, the alive
reward nor the step costs earn their place: all off (the terminal reward alone).
"""

from __future__ import annotations

import argparse
import json
import time

import numpy as np

from .catchenv import CatchEnv
from .catchobs import ACTOR
from .catchthrow import Throws


def rate(env: CatchEnv, act, episodes: int, seed: int = 123) -> dict:
    """Success share, mean length (steps) and mean return over `episodes` finished episodes of `act(obs) -> actions`."""
    obs, _ = env.reset(seed=seed)
    got: dict[str, list] = {"success": [], "len": [], "ret": []}
    while len(got["len"]) < episodes:
        obs, _, _, _, info = env.step(act(obs))
        if "episode" in info:
            for k in got:
                got[k] += info["episode"][k].tolist()
    return {"success": round(float(np.mean(got["success"])), 3), "len": round(float(np.mean(got["len"])), 1),
            "ret": round(float(np.mean(got["ret"])), 3)}


def main(argv=None) -> None:
    import torch as th
    from stable_baselines3 import PPO

    from .sb3 import AsymPolicy, Vec, zero_head

    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--stage", type=int, default=1)
    ap.add_argument("--minutes", type=float, default=3.0)
    ap.add_argument("--envs", type=int, default=64)
    ap.add_argument("--threads", type=int, default=2)
    ap.add_argument("--episodes", type=int, default=256)
    ap.add_argument("--log-std", type=float, default=-3.5)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--penalty", type=float, default=0.0, help="CatchEnv penalty: × the smoothness and clip costs (0: the terminal reward alone)")
    ap.add_argument("--leak", type=float, default=0.0, help="CatchEnv leak (1/s; 0: a pure integrator)")
    ap.add_argument("--alive", type=float, default=0.0, help="CatchEnv alive: the per-step in-play reward (0 = the bare terminal reward)")
    a = ap.parse_args(argv)
    th.set_num_threads(2)
    mk = lambda seed: CatchEnv(num_envs=a.envs, nthread=a.threads, seed=seed + 10 * a.seed, throws=Throws(stage=a.stage, auto=False), alive=a.alive, leak=a.leak, penalty=a.penalty)  # noqa: E731
    env = mk(0)
    rng = np.random.default_rng(0)
    res = {"stage": a.stage, "alive": a.alive, "leak": a.leak, "penalty": a.penalty, "seed": a.seed, "zero": rate(env, lambda o: np.zeros((a.envs, 6)), a.episodes),
           "random": rate(env, lambda o: rng.uniform(-1, 1, (a.envs, 6)), a.episodes)}
    vec = Vec(mk(1))
    model = PPO(AsymPolicy, vec, n_steps=64, batch_size=2048, n_epochs=4, learning_rate=a.lr, gamma=0.99, gae_lambda=0.95,
                seed=a.seed, verbose=0, device="cpu",
                policy_kwargs={"log_std_init": a.log_std, "act": "tanh", "pi": [128, 128], "vf": [256, 256], "n_actor": ACTOR})
    zero_head(model.policy)  # the mean starts at a = 0 (the wait pose held), not at the random head's constant drift
    pol = lambda det: (lambda o: model.predict(o, deterministic=det)[0])  # noqa: E731
    res["init_sampled"] = rate(env, pol(False), a.episodes)
    t0, steps = time.time(), 0
    while time.time() - t0 < a.minutes * 60:
        model.learn(a.envs * 64 * 8, reset_num_timesteps=False)
        steps = model.num_timesteps
        print(json.dumps({"steps": steps, "min": round((time.time() - t0) / 60, 2), "ppo_det": rate(env, pol(True), 64)}), flush=True)
    res.update({"ppo_steps": steps, "ppo_det": rate(env, pol(True), a.episodes), "ppo_sampled": rate(env, pol(False), a.episodes)})
    print(json.dumps(res))


if __name__ == "__main__":
    main()
