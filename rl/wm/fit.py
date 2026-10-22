"""Fit the world model (SuperMimic: k = 8-step autoregressive windows, state + reward MSE + termination BCE, Adam 2e-4,
global grad-norm clip 1) and gate G1: on held-out episodes, the open-loop error of the ball's plate-frame xy (mm) at
8 and 32 steps (median, p90, against holding the last velocity), and imagined steps/s on the device.

    uv run --group rl python -m rl.wm.fit --train design/out/rl/wm/train.npz --held design/out/rl/wm/held.npz -o <dir>
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
import torch as th
import torch.nn.functional as Fn

from .model import WM
from .state import BALL_XY, GAP


def load(path: Path) -> dict:
    z = np.load(path)
    return {k: z[k] for k in ("s", "a", "F", "ctx", "r", "term", "trunc")}


def windows(d: dict, k: int) -> np.ndarray:
    """(n, 2) [t, env] starts of k-step windows inside one episode (an episode may end on the window's last step)."""
    done = d["term"] | d["trunc"]
    T = done.shape[0]
    cum = np.r_[np.zeros((1, done.shape[1]), int), np.cumsum(done, 0)]
    t = np.arange(T - k + 1)
    ok = (cum[t + k - 1] - cum[t]) == 0  # no end among the first k − 1 steps
    return np.argwhere(ok)


def batch(d: dict, st: np.ndarray, k: int, dev) -> tuple:
    t, e = st[:, 0][:, None] + np.arange(k), st[:, 1][:, None]
    f = lambda x: th.as_tensor(x, device=dev)  # noqa: E731
    live = ~(d["term"][t, e] | d["trunc"][t, e])  # s[t + 1] is this episode's
    return (f(d["s"][st[:, 0], st[:, 1]]), f(d["a"][t, e]), f(d["F"][t, e]), f(d["ctx"][t, e]), f(d["s"][t + 1, e]),
            f(d["r"][t, e]), f(d["term"][t, e].astype(np.float32)), f(live.astype(np.float32)))


def loss(wm: WM, b: tuple, ra=None) -> th.Tensor:
    """ra(s_t, a_t, s_{t+1}): the reward's analytic part (rl/wm/reward.py); the r head then fits the rest."""
    s0, a, F, ctx, s1, r, term, live = b
    S, R, Z = wm.rollout(s0, a, F, ctx)
    if ra is not None:
        r = r - ra(th.cat([s0[:, None], s1[:, :-1]], 1), a, s1).detach()
    ds = ((wm.ns(S) - wm.ns(s1)) ** 2).mean(-1)
    return (ds * live).sum() / live.sum().clamp_min(1) + Fn.mse_loss(R, r) + Fn.binary_cross_entropy_with_logits(Z, term)


@th.no_grad()
def g1(wm: WM, d: dict, dev, n: int = 2048, seed: int = 0) -> dict:
    out = {}
    for k in (8, 32):
        st = windows(d, k + 1)
        st = st[np.random.default_rng(seed).choice(len(st), min(n, len(st)), replace=False)]
        s0, a, F, ctx, s1, *_ = batch(d, st, k, dev)
        S, _, _ = wm.rollout(s0, a, F, ctx)
        err = (S[:, -1, BALL_XY] - s1[:, -1, BALL_XY]).norm(dim=-1).cpu().numpy() * 100
        xy = d["s"][:, :, BALL_XY]  # the naive model: the ball keeps its last step's velocity
        t, e = st[:, 0], st[:, 1]
        v = xy[t, e] - xy[np.maximum(t - 1, 0), e]
        naive = np.linalg.norm(xy[t, e] + k * v - xy[t + k, e], axis=-1) * 100
        out[f"k{k}"] = {"median_mm": float(np.median(err)), "p90_mm": float(np.percentile(err, 90)),
                        "naive_median_mm": float(np.median(naive)), "windows": len(st)}
    return out


@th.no_grad()
def g1_events(wm: WM, d: dict, dev, k: int = 8, n: int = 4096, seed: int = 0) -> dict:
    """The k-step error split by what the window holds: the ball off the plate (a hop: gap > 0.5 mm), a kick (|F| in
    the top 1 % of steps), or neither."""
    st = windows(d, k + 1)
    st = st[np.random.default_rng(seed).choice(len(st), min(n, len(st)), replace=False)]
    s0, a, F, ctx, s1, *_ = batch(d, st, k, dev)
    S, _, _ = wm.rollout(s0, a, F, ctx)
    err = (S[:, -1, BALL_XY] - s1[:, -1, BALL_XY]).norm(dim=-1).cpu().numpy() * 100
    t, e = st[:, 0][:, None] + np.arange(k), st[:, 1][:, None]
    hop = (d["s"][t + 1, e, GAP] * 10 > 0.5).any(1)
    fn = np.linalg.norm(d["F"], axis=-1)
    kick = (fn[t, e] > np.percentile(fn, 99)).any(1)
    out = {}
    for name, m in (("hop", hop), ("kick", kick & ~hop), ("quiet", ~hop & ~kick)):
        if m.any():
            out[name] = {"windows": int(m.sum()), "median_mm": float(np.median(err[m])), "p90_mm": float(np.percentile(err[m], 90))}
    return out


def speed(wm: WM, d: dict, dev, B: int = 4096, H: int = 32) -> float:
    s = th.as_tensor(d["s"][0, :1], device=dev).repeat(B, 1)
    a, F = th.zeros(B, 6, device=dev), th.zeros(B, 3, device=dev)
    c = th.as_tensor(d["ctx"][0, :1], device=dev).repeat(B, 1)
    with th.no_grad():
        for _ in range(2):
            wm(s, a, F, c)
        sync = th.mps.synchronize if dev.type == "mps" else (lambda: None)
        sync()
        t0 = time.time()
        x = s
        for _ in range(H):
            x, _, _ = wm(x, a, F, c)
        sync()
    return B * H / (time.time() - t0)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--train", type=Path, required=True)
    ap.add_argument("--held", type=Path, required=True)
    ap.add_argument("--iters", type=int, default=20000)
    ap.add_argument("--k", type=int, default=8)
    ap.add_argument("--batch", type=int, default=512)
    ap.add_argument("--hidden", type=int, nargs="+", default=[256, 256, 256])
    ap.add_argument("--device", default="mps" if th.backends.mps.is_available() else "cpu")
    ap.add_argument("-o", type=Path, required=True)
    a = ap.parse_args(argv)
    th.set_num_threads(1)
    th.manual_seed(0)
    dev = th.device(a.device)
    d, h = load(a.train), load(a.held)
    st = windows(d, a.k)
    live = ~(d["term"] | d["trunc"])
    s, s1 = d["s"][:-1][live], d["s"][1:][live]
    f = lambda x: th.as_tensor(x)  # noqa: E731
    wm = WM(f(s), f(s1 - s), f(d["F"][live]), f(d["ctx"][live]), tuple(a.hidden)).to(dev)
    opt = th.optim.Adam(wm.parameters(), lr=2e-4)
    a.o.mkdir(parents=True, exist_ok=True)
    rng, t0, log = np.random.default_rng(0), time.time(), []
    for it in range(a.iters):
        b = batch(d, st[rng.integers(len(st), size=a.batch)], a.k, dev)
        L = loss(wm, b)
        opt.zero_grad()
        L.backward()
        th.nn.utils.clip_grad_norm_(wm.parameters(), 1.0)
        opt.step()
        if (it + 1) % 2000 == 0 or it + 1 == a.iters:
            row = {"iter": it + 1, "loss": float(L), "wall_s": round(time.time() - t0, 1), **g1(wm, h, dev, 1024)}
            log.append(row)
            print(json.dumps(row), flush=True)
    th.save(wm.state_dict(), a.o / "wm.pt")
    res = {"g1": g1(wm, h, dev), "events_k8": g1_events(wm, h, dev), "imagined_steps_per_s": round(speed(wm, d, dev)), "device": a.device,
           "hidden": a.hidden, "k": a.k, "iters": a.iters, "train_windows": int(len(st))}
    (a.o / "g1.json").write_text(json.dumps({**res, "log": log}, indent=1))
    print(json.dumps(res))


if __name__ == "__main__":
    main()
