"""G2: the online loop (SuperMimic §3.3): collect with the current actor (+ N(0, 0.1²)), refit the world model on
k-step windows of the replay, update the actor through H imagined steps and the critic on their GAE targets; UTD 0.4
(WM and policy updates per collected batch-step). The replay starts from rl.wm.collect's data and the WM from G1's.
Every `eval_every` iterations the deterministic actor plays fixed levels in the env against the LQR as a delta action
(same draws): survival and RMS of the ball off center.

    uv run --group rl python -m rl.wm.loop --law L.json --data train.npz --wm g1/wm.pt -o <dir> [--iters 1000]
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
import torch as th

from .. import law as L
from ..dr import DRSpec
from ..env import PoseEnv
from ..teacher import Fixed
from .collect import LQRDelta, Spread
from .fit import batch, g1, load, loss, windows
from .model import WM
from .replay import Stream, extra
from .shac import NOISE, Actor, Critic, clip_grads, gae_targets, imagine, obs_of, returns
from .state import context, forcing, state


class Play:
    """The actor in the env: obs from the env's true state (+ the sensor noise), its previous action per env."""

    def __init__(self, actor: Actor, env: PoseEnv, sigma: float, rng: np.random.Generator):
        self.actor, self.env, self.sigma, self.rng = actor, env, sigma, rng
        self.prev = np.zeros((env.num_envs, 6), np.float32)

    def __call__(self, obs) -> np.ndarray:
        del obs
        s = th.as_tensor(state(self.env))
        noise = NOISE * th.randn(len(s), 4)
        with th.no_grad():
            a = self.actor(obs_of(s, th.as_tensor(self.prev), noise)).numpy()
        a = a + self.sigma * self.rng.standard_normal(a.shape).astype(np.float32)
        self.prev = np.clip(a, -1, 1).astype(np.float32)
        return a

    def reset(self, idx) -> None:
        self.prev[idx] = 0.0


def rollout(env: PoseEnv, pol, steps: int) -> dict:
    """steps of env with pol, recorded in rl.wm.collect's format."""
    B = env.num_envs
    s = np.empty((steps + 1, B, state(env).shape[1]), np.float32)
    d = {k: np.empty((steps, B, n), np.float32) for k, n in (("a", 6), ("F", 3), ("ctx", context(env).shape[1]))}
    r, term, trunc = np.empty((steps, B), np.float32), np.empty((steps, B), bool), np.empty((steps, B), bool)
    s[0] = state(env)
    for t in range(steps):
        d["ctx"][t] = context(env)
        d["a"][t] = pol(None)
        _, r[t], term[t], trunc[t], info = env.step(d["a"][t])
        d["F"][t] = forcing(env)
        s[t + 1] = state(env)
        if "final_idx" in info:
            pol.reset(info["final_idx"])
    return {"s": s, **d, "r": r, "term": term, "trunc": trunc}


def evaluate(law: dict, pol_of, seed: int, envs: int = 64, steps: int = 1000, d: float = 0.5, obs_bias: bool = True) -> dict:
    """Fixed levels at difficulty d, the same draws for every policy (seed): survival, RMS (mm) over alive steps."""
    env = PoseEnv(envs, law, dr=DRSpec(), seed=seed, teacher=Fixed(d), action="delta", hold="foh", enc=False, obs_bias=obs_bias)
    obs, _ = env.reset(seed=seed)
    pol = pol_of(env)
    e2, n, ends, falls = 0.0, 0, 0, 0
    for _ in range(steps):
        obs, _, term, trunc, info = env.step(pol(obs))
        xy = state(env)[:, 45:47] * 100
        live = ~(term | trunc)
        e2, n = e2 + float((xy[live] ** 2).sum()), n + int(live.sum())
        ends, falls = ends + int((term | trunc).sum()), falls + int(term.sum())
        if "final_idx" in info and hasattr(pol, "reset"):
            pol.reset(info["final_idx"])
    return {"rms_mm": (e2 / max(n, 1)) ** 0.5, "falls": falls, "episodes_ended": ends}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--law", type=Path, required=True)
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--wm", type=Path, required=True)
    ap.add_argument("--iters", type=int, default=1000)
    ap.add_argument("--H", type=int, default=32)
    ap.add_argument("--collect", type=int, default=10, help="env batch-steps per iteration (64 envs each)")
    ap.add_argument("--utd", type=float, default=0.4)
    ap.add_argument("--gamma", type=float, default=0.99)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--eval-every", type=int, default=100)
    ap.add_argument("--eval-steps", type=int, default=1000)
    ap.add_argument("--ref-actor", type=Path, help="a delta PPO actor (rl/policy.py) to score on the same levels")
    ap.add_argument("--reward", default="", help="extra terms, recomputed from the states: 'precision=1,speed=0.1,rate=0.25'")
    ap.add_argument("--cap", type=int, default=8000, help="the stream's steps (× 64 envs)")
    ap.add_argument("--device", default="mps" if th.backends.mps.is_available() else "cpu")
    ap.add_argument("-o", type=Path, required=True)
    a = ap.parse_args(argv)
    th.set_num_threads(1)
    th.manual_seed(0)
    dev, rng = th.device(a.device), np.random.default_rng(0)
    law = L.load(a.law, check=False)
    d0 = load(a.data)
    w = {k: float(v) for k, v in (x.split("=") for x in a.reward.split(",") if x)}
    d0["r"] = d0["r"] + extra(d0, w)
    live = ~(d0["term"] | d0["trunc"])
    s, s1 = d0["s"][:-1][live], d0["s"][1:][live]
    f = lambda x: th.as_tensor(x)  # noqa: E731
    wm = WM(f(s), f(s1 - s), f(d0["F"][live]), f(d0["ctx"][live])).to(dev)
    wm.load_state_dict(th.load(a.wm, map_location=dev))
    actor, critic = Actor().to(dev), Critic(s.shape[1], d0["ctx"].shape[2]).to(dev)
    o_wm, o_pi, o_v = (th.optim.Adam(m.parameters(), lr=a.lr) for m in (wm, actor, critic))
    env = PoseEnv(64, law, dr=DRSpec(), seed=11, teacher=Spread(0.1, 2.0), action="delta", hold="foh", enc=False)
    env.reset(seed=11)
    cpu = Actor().eval()
    play = Play(cpu, env, 0.1, rng)
    stream, w0 = Stream(a.cap), {k: windows(d0, k) for k in (8, a.H)}
    best = np.inf
    a.o.mkdir(parents=True, exist_ok=True)
    lqr = evaluate(law, LQRDelta, seed=99, steps=a.eval_steps)
    ref = {}
    if a.ref_actor:
        from ..policy import Actor as PPOActor
        ra = PPOActor.load(a.ref_actor)
        ref = {"ref_actor": evaluate(law, lambda env: ra, seed=99, steps=a.eval_steps, obs_bias=ra.obs_bias)}
    print(json.dumps({"lqr_delta": lqr, **ref}), flush=True)
    log, t0, n_upd = [{"lqr_delta": lqr, **ref}], time.time(), 0
    for it in range(a.iters):
        cpu.load_state_dict({k: v.cpu() for k, v in actor.state_dict().items()})
        ch = rollout(env, play, a.collect)
        ch["r"] = ch["r"] + extra(ch, w)
        stream.append(ch)
        assert stream.d is not None
        sw = {k: windows(stream.d, k) for k in (8, a.H)}
        n_upd += a.utd * a.collect
        while n_upd >= 1:
            n_upd -= 1
            d, st = (d0, w0[8]) if rng.random() < 0.3 or not len(sw[8]) else (stream.d, sw[8])
            if len(st):
                Lw = loss(wm, batch(d, st[rng.integers(len(st), size=512)], 8, dev))
                o_wm.zero_grad()
                Lw.backward()
                th.nn.utils.clip_grad_norm_(wm.parameters(), 1.0)
                o_wm.step()
            d, st = (d0, w0[a.H]) if rng.random() < 0.2 or not len(sw[a.H]) else (stream.d, sw[a.H])
            pick = st[rng.integers(len(st), size=256)]
            t, e = pick[:, 0][:, None] + np.arange(a.H), pick[:, 1][:, None]
            s0 = f(d["s"][pick[:, 0], pick[:, 1]]).to(dev)
            prev = f(np.where((pick[:, 0] > 0)[:, None], np.clip(d["a"][np.maximum(pick[:, 0] - 1, 0), pick[:, 1]], -1, 1), 0)).to(dev)
            acts: list = []
            S, R, P = imagine(wm, actor, s0, prev, f(d["F"][t, e]).to(dev), f(d["ctx"][t, e]).to(dev), keep=acts)
            ctx = f(d["ctx"][t, e]).to(dev)
            V_H = critic(S[:, -1], ctx[:, -1])
            J = returns(R, P, V_H, a.gamma).mean()
            o_pi.zero_grad()
            (-J).backward()
            grad_a = [float(x.grad.norm(dim=-1).mean()) if x.grad is not None else 0.0 for x in acts]
            clip_grads(actor.parameters())
            o_pi.step()
            with th.no_grad():
                V = critic(S.detach(), th.cat([ctx, ctx[:, -1:]], 1))
                tgt = gae_targets(R.detach(), P.detach(), V, a.gamma, 0.95)
            Lv = ((critic(S[:, :-1].detach(), ctx) - tgt) ** 2).mean()
            o_v.zero_grad()
            Lv.backward()
            clip_grads(critic.parameters())
            o_v.step()
        if (it + 1) % a.eval_every == 0 or it + 1 == a.iters:
            cpu.load_state_dict({k: v.cpu() for k, v in actor.state_dict().items()})
            ev = evaluate(law, lambda env: Play(cpu, env, 0.0, np.random.default_rng(1)), seed=99, steps=a.eval_steps)
            row = {"iter": it + 1, "wall_s": round(time.time() - t0), "J": float(J.detach()), "wm_loss": float(Lw.detach()), "v_loss": float(Lv.detach()),
                   "env_transitions": (it + 1) * a.collect * env.num_envs,
                   "wm_onpolicy": g1(wm, stream.tail(1000), dev, 512) if len(windows(stream.tail(1000), 33)) else None,
                   "grad_a": [round(grad_a[i], 6) for i in sorted({0, a.H // 4, a.H // 2, 3 * a.H // 4, a.H - 1})], **ev}
            log.append(row)
            print(json.dumps(row), flush=True)
            th.save({"actor": actor.state_dict(), "critic": critic.state_dict(), "wm": wm.state_dict()}, a.o / "state.pt")
            if ev["falls"] <= 2 and ev["rms_mm"] < best:  # the best deterministic actor on the eval levels
                best = ev["rms_mm"]
                th.save({"actor": actor.state_dict(), "iter": it + 1, **ev}, a.o / "best.pt")
            (a.o / "log.json").write_text(json.dumps(log, indent=1))


if __name__ == "__main__":
    main()
