"""The hybrid's gradient gate: the surrogate's ∂(state at t + k)/∂a_t (re-aligned to the real env every step) against
central differences of the real env, on quiet probes (no hop: gap ≤ 0.5 mm, no episode end in the window), per block
(cranks q, q̇; the MuJoCo plate; the ball's plate-frame xy, world velocity, spin; the host's estimate) and horizon k. Pass: median cosine > 0.95 and the norm ratio within 10 % at
k = 1; the trace ‖∂xy_{t+k}/∂a_t‖ over k bounded (no blow-up, no 10⁴ collapse).

Probes: `groups` envs at once (13 rows each: the base and ± eps on each action axis, rl/hybrid/fd.py), every `gap`
steps of a zero-residual (lqr_native) run, the residual held at 0 after the probed step.

    uv run --group rl python -m rl.hybrid.gate --law tests/rl_law.json -o gate.json [--groups 16 --rounds 4 --k 16]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import torch as th

from .. import law as L
from ..dr import DRSpec
from ..env import PoseEnv
from ..wm.collect import Spread
from .fd import Tiled, replicate
from .surrogate import Surrogate, align, start

G = 13
BLOCKS = ("q", "qd", "pmj", "xy", "V", "w", "est")


def probe(env, sur: Surrogate, P: int, eps: float, K: int, rng) -> dict:
    """One round: per group the real trajectory and its FD Jacobians, and the surrogate's along the base rows."""
    B = env.num_envs
    A = np.zeros((B, 6))
    for i in range(6):
        A[1 + 2 * i::G, i], A[2 + 2 * i::G, i] = eps, -eps
    real, exos, bad = [sur.capture(env)], [], np.zeros(B, bool)
    env.rng = Tiled(rng, G)
    for t in range(K):
        pre = real[-1]
        _, _, term, trunc, _ = env.step(A if t == 0 else np.zeros((B, 6)))
        exos.append(sur.exo(env, pre))
        real.append(sur.capture(env))
        bad |= term | trunc | (env._truth(np.arange(B))[1] > 0.5)
    env.rng = rng
    fd = {b: np.stack([(np.stack([r[b][1 + 2 * i::G] - r[b][2 + 2 * i::G] for i in range(6)], -1)) / (2 * eps)
                       for r in real[1:]]) for b in BLOCKS}  # (K, P, dim, 6)
    a = th.as_tensor(A, dtype=th.float64).requires_grad_(True)
    s, out, dev = start(real[0]), [], {b: 0.0 for b in (*BLOCKS, "st", "expd")}
    zero = th.zeros(B, 6, dtype=th.float64)
    for t in range(K):
        nx = sur.step(s, a if t == 0 else zero, exos[t])
        for b in (*BLOCKS, "st", "expd"):  # the surrogate's own one-step prediction off the real state (drive, Balancer: ports)
            dev[b] = max(dev[b], float(np.abs(nx[b].detach().numpy() - real[t + 1][b])[::G][~bad[::G]].max(initial=0)))
        s = align(nx, real[t + 1])
        out.append({b: s[b] for b in BLOCKS})
    js = {b: np.zeros((K, P, out[0][b].shape[1], 6)) for b in BLOCKS}
    for t in range(K):
        for b in BLOCKS:
            for j in range(out[t][b].shape[1]):
                g, = th.autograd.grad(out[t][b][:, j].sum(), a, retain_graph=True, allow_unused=True)
                if g is not None:
                    js[b][t, :, j] = g.numpy()[::G]
    return {"fd": fd, "sur": js, "ok": ~bad[::G], "dev": dev}


def stats(fd: np.ndarray, sur: np.ndarray, ok: np.ndarray) -> dict:
    f, s = fd[ok].reshape(ok.sum(), -1), sur[ok].reshape(ok.sum(), -1)
    nf, ns = np.linalg.norm(f, axis=1), np.linalg.norm(s, axis=1)
    cos = (f * s).sum(1) / np.maximum(nf * ns, 1e-300)
    ratio = ns / np.maximum(nf, 1e-300)
    return {"n": int(ok.sum()), "cos_median": float(np.median(cos)), "cos_p10": float(np.percentile(cos, 10)),
            "ratio_median": float(np.median(ratio)), "ratio_p10": float(np.percentile(ratio, 10)),
            "ratio_p90": float(np.percentile(ratio, 90)), "norm_fd": float(np.median(nf)), "norm_sur": float(np.median(ns))}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--law", type=Path)
    ap.add_argument("--groups", type=int, default=16)
    ap.add_argument("--rounds", type=int, default=4)
    ap.add_argument("--gap", type=int, default=40, help="zero-residual steps between rounds")
    ap.add_argument("--k", type=int, default=16)
    ap.add_argument("--eps", type=float, default=1e-3)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("-o", type=Path, required=True)
    a = ap.parse_args(argv)
    th.set_num_threads(1)
    law = L.load(a.law, check=False) if a.law else L.load()
    P = a.groups
    env = PoseEnv(G * P, law, dr=DRSpec(), seed=a.seed, teacher=Spread(0.2, 1.0), action="res", hold="foh", enc=False)
    env.reset(seed=a.seed)
    rng = env.rng
    acc = {b: {"fd": [], "sur": [], "ok": []} for b in BLOCKS}
    for rd in range(a.rounds):
        for _ in range(a.gap):
            env.step(np.zeros((G * P, 6)))
        replicate(env, np.arange(P) * G + rd % G, G)
        r = probe(env, Surrogate(env), P, a.eps, a.k, rng)
        for b in BLOCKS:
            acc[b]["fd"].append(r["fd"][b])
            acc[b]["sur"].append(r["sur"][b])
            acc[b]["ok"].append(r["ok"])
        print(json.dumps({"round": rd, "quiet": int(r["ok"].sum()), "one_step_dev": r["dev"]}), flush=True)
    rep: dict = {"k": a.k, "eps": a.eps, "groups": P, "rounds": a.rounds}
    for b in BLOCKS:
        fd, sur, ok = (np.concatenate(acc[b][x], 1 if x != "ok" else 0) for x in ("fd", "sur", "ok"))
        rep[b] = {str(t + 1): stats(fd[t], sur[t], ok) for t in range(a.k)}
    a.o.write_text(json.dumps(rep, indent=1))
    for b in BLOCKS:
        print(b, " ".join(f"k{t}: cos {rep[b][t]['cos_median']:.3f} ratio {rep[b][t]['ratio_median']:.3f} |fd| {rep[b][t]['norm_fd']:.3g}"
                          for t in ("1", "2", "4", "8", str(a.k)) if t in rep[b]))


if __name__ == "__main__":
    main()
