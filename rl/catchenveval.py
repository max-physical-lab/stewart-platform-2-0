"""The env side of G2's score: an actor (rl/catchtrain.py actor.json) or the bare planner in ResEnv (rl/catchres.py) on rl/catcheval.py's
draws, each env replaying one draw's world (its ball's e, μ, Cd, the camera's latency and noise, the hidden level; DR off), first episode
only, the actor deterministic (its mean). Cheap against the plant (rl/catcheval.py run), so the learning curves' checkpoints are scored
here and only the chosen ones go to the plant. `--zero`: a zero residual (the planner through the shield).

    sh tools/lane.sh -m 0.7 5 uv run python -m rl.catchenveval [ACTOR.json | --zero] -n 2 --workers 4 -o OUT.json
"""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path

import numpy as np


def batch_actor(path: Path):
    d = json.loads(Path(path).read_text())
    layers = [(np.array(W), np.array(b)) for W, b in d["layers"]]
    n = int(d["n_actor"])

    def act(obs: np.ndarray) -> np.ndarray:
        x = obs[:, :n].astype(np.float64)
        for i, (W, b) in enumerate(layers):
            x = x @ W.T + b
            if i < len(layers) - 1:
                x = np.tanh(x) if d["act"] == "tanh" else np.maximum(x, 0.0)
        return np.clip(x, -1.0, 1.0)

    return act


def worlds(cs: list[dict]) -> tuple[list, list, dict]:
    from balance.ball import BALLS
    from catching.frontier import release

    cases = [{"ball": c["ball"], "xy": release(c)["xy"], "h": release(c)["height"], "v": release(c)["v"]} for c in cs]
    truths = [replace(BALLS[c["ball"]], restitution=BALLS[c["ball"]].restitution + c["de"], mu=BALLS[c["ball"]].mu * c["mu"],
                      cd=BALLS[c["ball"]].cd * c["cd"]) for c in cs]
    draws = {"latency": np.array([c["latency"] for c in cs]), "noise_px": np.array([c["noise_px"] for c in cs]),
             "level": np.array([c["level"] for c in cs], float)}
    return cases, truths, draws


def make_eval(seed: int = 0, n: int = 16, res: str = "rate", slew: bool = True):
    from .catchres import ResEnv
    from .dr import DRSpec

    return ResEnv(num_envs=n, dr=DRSpec(on=False), seed=seed, episode_s=4.0, res=res, slew=slew)


def play(cs: list[dict], act, workers: int, res: str = "rate", slew: bool = True) -> list[dict]:
    """res: the actor's residual family (its actor.json "res"; the env must integrate its actions as training did)."""
    from .catchpool import Pool

    k = -(-len(cs) // workers)
    parts = [cs[i:i + k] for i in range(0, len(cs), k)]
    pool = Pool(make_eval, len(parts), {"n": k, "res": res, "slew": slew})
    try:
        obs = []
        for c, part in zip(pool.conns, parts):
            cases, truths, draws = worlds(part)
            c.send(("call", ("reset_cases", (cases, truths, draws))))
        for c, part in zip(pool.conns, parts):
            o = c.recv()
            obs.append(np.vstack([o, np.zeros((k - len(part), o.shape[1]), o.dtype)]))
        for c in pool.conns:  # (the camera exposes at the release, as the plant's)
            c.send(("call", ("__setattr__", ("nexp", np.zeros(k)))))
            c.recv()
        o = np.concatenate(obs)
        valid = np.concatenate([np.arange(k) < len(p) for p in parts])
        out: list = [None] * pool.num_envs
        for _ in range(400):
            o, _, _, _, info = pool.step(act(o))
            if "episode" in info:
                e = info["episode"]
                for j, i in enumerate(info["final_idx"].tolist()):
                    if out[i] is None:
                        out[i] = {"success": bool(e["success"][j]), "why": int(e["why"][j]), "len": int(e["len"][j])}
            if all(out[i] is not None for i in np.flatnonzero(valid)):
                break
    finally:
        pool.close()
    got = [x for x, v in zip(out, valid) if v]
    return [{"c": c, **(r or {"success": False, "why": -1, "len": 400})} for c, r in zip(cs, got)]


def main(argv=None) -> None:
    from .catcheval import draws

    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("actor", type=Path, nargs="?")
    ap.add_argument("--zero", action="store_true")
    ap.add_argument("--no-slew", action="store_true", help="without the drives' feasibility filter (catching/slew.py): its tax on the planner")
    ap.add_argument("-n", type=int, default=2)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("-o", type=Path, required=True)
    a = ap.parse_args(argv)
    cs = draws(a.n, a.seed)
    if a.zero:
        act, fam = (lambda o: np.zeros((len(o), 6))), "rate"
    else:
        act, fam = batch_actor(a.actor), json.loads(a.actor.read_text()).get("res", "rate")
    res = play(cs, act, a.workers, fam, not a.no_slew)
    a.o.parent.mkdir(parents=True, exist_ok=True)
    a.o.write_text(json.dumps(res))
    for vh, psi in ((500.0, 180.0), (1000.0, 180.0), (500.0, 90.0)):
        s = [r["success"] for r in res if r["c"]["vh"] == vh and r["c"]["psi"] == psi]
        print(f"vh {vh:g} ψ {psi:g}: {100 * np.mean(s):.1f} % of {len(s)}")


if __name__ == "__main__":
    main()
