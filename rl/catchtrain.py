"""G2 training: PPO (SB3, rl/overlap.py OverlapPPO; rl/sb3.py's asymmetric actor-critic: the critic reads the privileged state) on Catch.

Arms (docs/rl.md G2):
  R  the residual on the planner (rl/catchres.py ResEnv in worker processes, rl/catchpool.py): head zeroed, so it starts at the planner;
  S  the pure policy from scratch (rl/catchenv.py, rate action): head zeroed (the wait pose held);
  B  the pure policy warm-started from behaviour cloning of the planner (rl/catchbc.py weights, `--bc`).
Throws: rl/catchthrow.py Throws at `--stage` (default vh1000: half the episodes from it, the rest rehearsing the easier stages), held
fixed (the planner itself catches < ADVANCE there: the automatic curriculum would never move). Reward: the env's terminal +1.

    sh tools/lane.sh -m 1.2 8 uv run python -m rl.catchtrain --arm R --steps 300000 --workers 8 --envs 16 -o design/out/rl/g2/R-s0
    sh tools/lane.sh -m 1.5 1 uv run python -m rl.catchtrain --arm S --steps 3000000 --envs 256 --threads 2 -o design/out/rl/g2/S-s0

Out: curve.jsonl (per update: env-steps, the stochastic policy's success overall and per vh bucket, the end reasons, length, KL, σ,
value loss, clip fraction; the learning curve), actor.json (rl/sb3.py actor_weights: what the host runs, rl/catchmode.py) and
model.zip at every checkpoint (`--save-every`) and at the end.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

from .catchthrow import FAST_IN, STAGES, Throws

VH = (0.0, 250.0, 750.0, 1e9)  # vh buckets (mm/s) of the curve
SEAT_R = 120.0  # mm: a pure arm's episode ends with the ball at rest anywhere Balance takes it over (Catch's own hand-off is "on the
# plate, slow", not "centred": Balance centres it after). Under trial.py's 5 mm rest the pure arm must also balance: the planner's BC
# student caught the drop-low throws (93 % still on the plate at the end) but centred 7 %


def throws(stage: int, focus: bool = False) -> Throws:
    return Throws(stage=0, auto=False, stages=(FAST_IN,)) if focus else Throws(stage=stage, auto=False)


def make_res(seed: int = 0, n: int = 16, stage: int = 3, focus: bool = False, **kw):
    from .catchres import ResEnv

    return ResEnv(num_envs=n, seed=seed, throws=throws(stage, focus), **kw)


def make_env(a):
    """The arm's vector env: R a process pool of ResEnv batches, S/B one CatchEnv."""
    if a.arm == "R":
        from .catchpool import Pool

        return Pool(make_res, a.workers, {"n": a.envs, "stage": a.stage, "res": a.res, "focus": a.focus}, seed=a.seed)
    from .catchenv import CatchEnv
    from .catchobs import ACTOR

    env = CatchEnv(num_envs=a.envs, nthread=a.threads, seed=a.seed, throws=throws(a.stage, a.focus), capture_r=a.capture_r)
    env.n_actor = ACTOR  # pyright: ignore[reportAttributeAccessIssue]  # (ResEnv sets its own: ACTOR + AUX)
    return env


def summary(eps: list[dict]) -> dict:
    if not eps:
        return {}
    e = {k: np.concatenate([x[k] for x in eps]) for k in eps[0]}
    ok, vh, why = e["success"].astype(float), e["vh"], e["why"]
    out = {"episodes": int(len(ok)), "success": round(float(ok.mean()), 4), "len": round(float(e["len"].mean()), 1)}
    for lo, hi in zip(VH[:-1], VH[1:]):
        m = (vh >= lo) & (vh < hi)
        out[f"succ_vh{int(lo)}"] = round(float(ok[m].mean()), 4) if m.any() else None
    out["why"] = {k: int((why == i).sum()) for i, k in enumerate(("caught", "lost", "ended_off", "limit"))}
    return out


def load_bc(policy, path: Path) -> None:
    """The actor's MLP and head from rl/catchbc.py's weights (the same layer sizes)."""
    import torch as th
    from torch import nn

    d = json.loads(Path(path).read_text())
    lin = [m for m in policy.mlp_extractor.pi if isinstance(m, nn.Linear)] + [policy.action_net]
    if len(lin) != len(d["layers"]):
        raise ValueError(f"BC weights have {len(d['layers'])} layers, the policy {len(lin)}")
    with th.no_grad():
        for m, (W, b) in zip(lin, d["layers"]):
            m.weight.copy_(th.tensor(np.array(W), dtype=m.weight.dtype))
            m.bias.copy_(th.tensor(np.array(b), dtype=m.bias.dtype))


def save(model, out: Path, a, tag: str = "") -> None:
    from .sb3 import actor_weights

    layers, act = actor_weights(model)
    meta = {"arm": a.arm, "res": a.res, "act": act, "n_actor": int(model.policy.mlp_extractor.n_actor), "steps": int(model.num_timesteps),
            "layers": [[W.tolist(), b.tolist()] for W, b in layers]}
    (out / f"actor{tag}.json").write_text(json.dumps(meta))
    model.save(out / f"model{tag}.zip")


def main(argv=None) -> None:
    import torch as th

    from .overlap import OverlapPPO
    from .sb3 import AsymPolicy, Vec, zero_head

    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--arm", choices=("R", "S", "B"), required=True)
    ap.add_argument("--steps", type=float, default=3e5)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--workers", type=int, default=8, help="R: worker processes")
    ap.add_argument("--envs", type=int, default=16, help="R: envs per worker; S/B: envs")
    ap.add_argument("--threads", type=int, default=2, help="S/B: numba threads; torch's too")
    ap.add_argument("--stage", type=int, default=3, help=f"Throws stage ({', '.join(f'{i} {s.name}' for i, s in enumerate(STAGES))})")
    ap.add_argument("--focus", action="store_true", help="throws from rl/catchthrow.py FAST_IN only (vh 750–1000 inbound)")
    ap.add_argument("--log-std", type=float, default=-3.5)
    ap.add_argument("--noise-beta", type=float, default=None, help="correlated exploration (rl/colored.py): 1 pink, 0 white; none: SB3's")
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--n-steps", type=int, default=64)
    ap.add_argument("--batch", type=int, default=2048)
    ap.add_argument("--epochs", type=int, default=5)
    ap.add_argument("--clip", type=float, default=0.2)
    ap.add_argument("--ent", type=float, default=0.0)
    ap.add_argument("--target-kl", type=float, default=None)
    ap.add_argument("--warmup", type=float, default=0.0, help="env-steps of critic-only updates (the actor frozen)")
    ap.add_argument("--gamma", type=float, default=0.995)
    ap.add_argument("--lam", type=float, default=0.95)
    ap.add_argument("--pi", type=int, nargs="+", default=[256, 256])
    ap.add_argument("--vf", type=int, nargs="+", default=[256, 256])
    ap.add_argument("--bc", type=Path, default=None, help="B: rl/catchbc.py weights")
    ap.add_argument("--res", choices=("rate", "ema"), default="rate", help="R: the residual's family (rl/catchres.py next_d)")
    ap.add_argument("--capture-r", type=float, default=SEAT_R, help="S/B: the capture's radius about the target (mm; rl/catchenv.py)")
    ap.add_argument("--save-every", type=float, default=1e5)
    ap.add_argument("-o", "--out", type=Path, required=True)
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    th.set_num_threads(a.threads)
    env = make_env(a)
    vec = Vec(env)
    model = OverlapPPO(AsymPolicy, vec, n_steps=a.n_steps, batch_size=a.batch, n_epochs=a.epochs, learning_rate=a.lr, gamma=a.gamma,
                       gae_lambda=a.lam, clip_range=a.clip, ent_coef=a.ent, target_kl=a.target_kl, max_grad_norm=0.5, seed=a.seed,
                       verbose=0, device="cpu", policy_kwargs={"log_std_init": a.log_std, "act": "tanh", "pi": a.pi, "vf": a.vf,
                                                               "n_actor": env.n_actor})  # pyright: ignore[reportAttributeAccessIssue]
    if a.arm == "B":
        if a.bc is None:
            raise SystemExit("arm B needs --bc (rl/catchbc.py)")
        load_bc(model.policy, a.bc)
    else:
        zero_head(model.policy)  # R: the planner exactly; S: the wait pose held
    model.critic_warmup = a.warmup
    if a.noise_beta is not None:
        from .colored import Colored

        model.noise = Colored(env.num_envs, 6, a.noise_beta, seed=a.seed)
    (a.out / "config.json").write_text(json.dumps({k: str(v) if isinstance(v, Path) else v for k, v in vars(a).items()}))
    t0, nxt = time.time(), a.save_every

    def on_iteration(m) -> None:
        nonlocal nxt
        eps, vec.episodes = vec.episodes, []
        lg = m.logger.name_to_value
        f = lambda k: None if lg.get(k) is None else float(lg[k])  # noqa: E731
        row = {"steps": int(m.num_timesteps), "wall": round(time.time() - t0, 1), **summary(eps), "kl": f("train/approx_kl"),
               "clip_frac": f("train/clip_fraction"), "v_loss": f("train/value_loss"), "ev": f("train/explained_variance"),
               "std": float(th.exp(m.policy.log_std.detach()).mean())}
        with (a.out / "curve.jsonl").open("a") as fh:
            fh.write(json.dumps(row) + "\n")
        print(json.dumps({k: row.get(k) for k in ("steps", "wall", "success", "succ_vh750", "len", "kl", "std")}), flush=True)
        if m.num_timesteps >= nxt:
            save(m, a.out, a, f"-{int(m.num_timesteps)}")
            nxt += a.save_every

    model.learn_overlapped(int(a.steps), on_iteration=on_iteration)
    save(model, a.out, a)
    if hasattr(env, "close"):
        env.close()


if __name__ == "__main__":
    main()
