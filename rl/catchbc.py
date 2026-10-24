"""Arm B's warm start: behaviour cloning of the hand-coded Catch into the pure policy's actor (then PPO, rl/catchtrain.py --arm B --bc).

`collect`: the planner drives ResEnv in `imitate` mode (rl/catchres.py: the plate follows it through the pure arm's own rate action,
a* = its next pose's step, clipped), DR on, the training throws; kept per policy step: the actor's observation (rl/catchobs.py, the
pure arm's: no planner in it) and a*. Its episodes are the BC ceiling: how well the rate action at 100 Hz can follow the planner.
`fit`: the actor's MLP (rl/sb3.py AsymPolicy's sizes, tanh, the head linear) on mean squared error to a*, Adam, a held-out tenth;
out: the layers as rl/catchtrain.py load_bc reads them, and the fit's numbers.

    sh tools/lane.sh -m 1.2 8 uv run python -m rl.catchbc collect --steps 300000 --workers 8 -o design/out/rl/g2/bc.npz
    sh tools/lane.sh -m 2 1 uv run python -m rl.catchbc fit design/out/rl/g2/bc.npz -o design/out/rl/g2/bc.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np


def mlp(layers: list):
    """The student as numpy: obs (n, ACTOR…) -> actions (n, 6)."""
    from .catchobs import ACTOR

    L = [(np.array(W), np.array(b)) for W, b in layers]

    def act(o: np.ndarray) -> np.ndarray:
        x = o[:, :ACTOR].astype(np.float64)
        for i, (W, b) in enumerate(L):
            x = x @ W.T + b
            if i < len(L) - 1:
                x = np.tanh(x)
        return np.clip(x, -1.0, 1.0)

    return act


def collect(steps: int, workers: int, envs: int, stage: int, seed: int, student=None, beta: float = 1.0) -> tuple[np.ndarray, np.ndarray, dict]:
    """(obs, labels, the episodes' summary: the expert-driven ones, then `student` the student-driven ones). Each episode the planner
    drives with probability beta, else the student (DAgger's mixture, Ross et al. 2011); the planner labels every step."""
    from .catchobs import ACTOR
    from .catchpool import Pool
    from .catchtrain import make_res, summary

    pool = Pool(make_res, workers, {"n": envs, "stage": stage, "imitate": True}, seed=seed)
    rng = np.random.default_rng(seed)
    try:
        obs, _ = pool.reset(seed=seed)
        drv = rng.uniform(size=pool.num_envs) < beta if student is not None else np.ones(pool.num_envs, bool)
        X, Y, eps, seps = [], [], [], []
        while sum(len(x) for x in X) < steps:
            a = np.full((pool.num_envs, 6), np.nan)
            if student is not None and (~drv).any():
                a[~drv] = student(obs[~drv])
            o2, _, _, _, info = pool.step(a)
            X.append(obs[:, :ACTOR].copy())
            Y.append(info["label"])
            if "episode" in info:
                e, idx = info["episode"], info["final_idx"]
                for out, m in ((eps, drv[idx]), (seps, ~drv[idx])):
                    if m.any():
                        out.append({k: v[m] for k, v in e.items()})
                drv[idx] = rng.uniform(size=len(idx)) < beta if student is not None else True
            obs = o2
    finally:
        pool.close()
    return np.concatenate(X).astype(np.float32), np.concatenate(Y).astype(np.float32), {**summary(eps), "student": summary(seps)}


def fit(X: np.ndarray, Y: np.ndarray, pi=(256, 256), epochs: int = 30, lr: float = 1e-3, batch: int = 4096, seed: int = 0) -> tuple[list, dict]:
    import torch as th
    from torch import nn

    th.manual_seed(seed)
    rng = np.random.default_rng(seed)
    idx = rng.permutation(len(X))
    nv = len(X) // 10
    va, tr = idx[:nv], idx[nv:]
    layers, d = [], X.shape[1]
    for s in pi:
        layers += [nn.Linear(d, s), nn.Tanh()]
        d = s
    net = nn.Sequential(*layers, nn.Linear(d, Y.shape[1]))
    opt = th.optim.Adam(net.parameters(), lr=lr)
    Xt, Yt = th.tensor(X), th.tensor(Y)
    hist = []
    for ep in range(epochs):
        perm = tr[rng.permutation(len(tr))]
        for k in range(0, len(perm), batch):
            b = perm[k:k + batch]
            loss = ((net(Xt[b]) - Yt[b]) ** 2).mean()
            opt.zero_grad()
            loss.backward()
            opt.step()
        with th.no_grad():
            mse_tr = float(((net(Xt[tr[:nv]]) - Yt[tr[:nv]]) ** 2).mean())
            mse_va = float(((net(Xt[va]) - Yt[va]) ** 2).mean())
        hist.append((ep, round(mse_tr, 5), round(mse_va, 5)))
        print(json.dumps({"epoch": ep, "mse_train": mse_tr, "mse_val": mse_va}), flush=True)
    lin = [m for m in net if isinstance(m, nn.Linear)]
    out = [[m.weight.detach().numpy().astype(np.float64).tolist(), m.bias.detach().numpy().astype(np.float64).tolist()] for m in lin]
    var = float(Y[va].var(0).mean())
    return out, {"n": int(len(X)), "mse_val": hist[-1][2], "label_var": round(var, 5), "r2_val": round(1 - hist[-1][2] / var, 4), "hist": hist}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect")
    c.add_argument("--steps", type=int, default=300000)
    c.add_argument("--workers", type=int, default=8)
    c.add_argument("--envs", type=int, default=16)
    c.add_argument("--stage", type=int, default=3)
    c.add_argument("--seed", type=int, default=0)
    c.add_argument("-o", type=Path, required=True)
    g = sub.add_parser("dagger", help="student-driven rounds labelled by the planner, aggregated and refitted")
    g.add_argument("data", type=Path, help="collect's demonstrations")
    g.add_argument("init", type=Path, help="fit's weights (the first student)")
    g.add_argument("--rounds", type=int, default=3)
    g.add_argument("--steps", type=int, default=100000)
    g.add_argument("--workers", type=int, default=2)
    g.add_argument("--envs", type=int, default=24)
    g.add_argument("--epochs", type=int, default=30)
    g.add_argument("-o", type=Path, required=True)
    f = sub.add_parser("fit")
    f.add_argument("data", type=Path)
    f.add_argument("--epochs", type=int, default=30)
    f.add_argument("--pi", type=int, nargs="+", default=[256, 256])
    f.add_argument("-o", type=Path, required=True)
    a = ap.parse_args(argv)
    a.o.parent.mkdir(parents=True, exist_ok=True)
    if a.cmd == "collect":
        X, Y, ceil = collect(a.steps, a.workers, a.envs, a.stage, a.seed)
        np.savez_compressed(a.o, X=X, Y=Y)
        a.o.with_suffix(".json").write_text(json.dumps({"ceiling": ceil, "n": int(len(X)), "clipped": float((np.abs(Y) >= 1 - 1e-6).mean())}))
        print(json.dumps({"ceiling": ceil, "n": int(len(X)), "clipped_share": float((np.abs(Y) >= 1 - 1e-6).mean())}))
    elif a.cmd == "dagger":
        import torch as th

        th.set_num_threads(2)
        d = np.load(a.data)
        X, Y = d["X"], d["Y"]
        layers = json.loads(a.init.read_text())["layers"]
        log = []
        for r in range(a.rounds):
            beta = 0.5 * (1 - r / max(1, a.rounds - 1)) if a.rounds > 1 else 0.0
            Xn, Yn, rep = collect(a.steps, a.workers, a.envs, 3, 100 + r, mlp(layers), beta)
            X, Y = np.concatenate([X, Xn]), np.concatenate([Y, Yn])
            layers, fr = fit(X, Y, epochs=a.epochs, seed=r)
            log.append({"round": r, "beta": beta, "student_success": rep["student"].get("success"), "student_episodes": rep["student"].get("episodes"),
                        "student_vh750": rep["student"].get("succ_vh750"), "r2_val": fr["r2_val"], "n": fr["n"]})
            print(json.dumps(log[-1]), flush=True)
            a.o.write_text(json.dumps({"layers": layers, "act": "tanh", "dagger": log}))
        np.savez_compressed(a.o.with_suffix(".npz"), X=X, Y=Y)
    else:
        d = np.load(a.data)
        import torch as th

        th.set_num_threads(2)
        layers, rep = fit(d["X"], d["Y"], tuple(a.pi), a.epochs)
        a.o.write_text(json.dumps({"layers": layers, "act": "tanh", **{k: v for k, v in rep.items() if k != "hist"}}))
        print(json.dumps({k: v for k, v in rep.items() if k != "hist"}))


if __name__ == "__main__":
    main()
