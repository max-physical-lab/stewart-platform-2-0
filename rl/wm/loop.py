"""G2: the online loop (SuperMimic §3.3): collect with the current actor (+ N(0, 0.1²)), refit the world model on
k-step windows of the replay, update the actor through H imagined steps and the critic on their GAE targets; UTD 0.4
(WM and policy updates per collected batch-step). The replay: rl.wm.collect's data (the WM from G1's) and one stream
per env of the loop's own steps (rl/wm/replay.py). The task reward is the long arms' (r2, rl/wm/reward.py R2): the env
collects under it, the old data's rewards are recomputed from its states, and its closed-form part is analytic in
imagination (the r head learns the rest). Every `eval_every` iterations: the deterministic actor on the SELECT levels
(the best kept), the REPORT levels paired against the LQR as a delta action and a reference PPO actor (rl/wm/judge.py),
and the WM's error on the policy's newest data against held-out LQR data (quiet / hop / kick); when the policy's is
more than 2× the LQR's, the collection per iteration doubles (the data refresh).

`--family res`: the residual family (rl/residual.py: the Balancer at 800 Hz plus the actor's residual; the zero
residual is lqr_native, the start: SuperMimic's recipe on the survey's residual-on-LQR start); the data rl.wm.collect
--action res, the WM's state with the Balancer's side (rl/wm/state.py), its analytic reward analytic_res; paired
against lqr_native and the delta LQR.

    uv run --group rl python -m rl.wm.loop --law L.json --data train.npz --held held.npz --wm g1/wm.pt -o <dir>
"""

from __future__ import annotations

import argparse
import json
import time
from functools import partial
from pathlib import Path

import numpy as np
import torch as th

from .. import law as L
from ..dr import DRSpec
from ..env import PoseEnv
from ..region import DELTA_BOX
from ..residual import RES_SCALE
from ..reward import Reward
from .collect import LQRDelta, Spread, Zero
from .fit import batch, g1_events, load, loss, windows
from .judge import REPORT, SELECT, evaluate, paired
from .model import WM
from .replay import Stream, extra
from .reward import R2, analytic, analytic_res
from .shac import NOISE, Actor, Critic, clip_grads, gae_targets, imagine, obs_of, returns
from .state import context, forcing, state

SIGMA_BOX = 0.025  # boxes: the collection noise (G2's 0.1 × DELTA_BOX), per family's action scale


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
            a = self.actor(obs_of(s, th.as_tensor(self.prev), noise, self.actor.res)).numpy()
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


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--law", type=Path, required=True)
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--held", type=Path, required=True, help="held-out LQR data (the WM error's yardstick)")
    ap.add_argument("--wm", type=Path, required=True)
    ap.add_argument("--iters", type=int, default=1000)
    ap.add_argument("--H", type=int, default=32)
    ap.add_argument("--collect", type=int, default=10, help="env batch-steps per iteration (64 envs each)")
    ap.add_argument("--collect-max", type=int, default=80)
    ap.add_argument("--utd", type=float, default=0.4)
    ap.add_argument("--gamma", type=float, default=0.99)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--eval-every", type=int, default=100)
    ap.add_argument("--eval-steps", type=int, default=1000)
    ap.add_argument("--cap", type=int, default=8000, help="the stream's steps (× 64 envs)")
    ap.add_argument("--ref-actor", type=Path, help="a PPO actor of the family (rl/policy.py) paired on the REPORT levels")
    ap.add_argument("--family", choices=("delta", "res"), default="delta")
    ap.add_argument("--device", default="mps" if th.backends.mps.is_available() else "cpu")
    ap.add_argument("-o", type=Path, required=True)
    a = ap.parse_args(argv)
    th.set_num_threads(1)
    th.manual_seed(0)
    dev, rng = th.device(a.device), np.random.default_rng(0)
    law, task = L.load(a.law, check=False), Reward(**R2)
    res = a.family == "res"
    ra = partial(analytic_res if res else analytic, w=task)
    d0, held = load(a.data), load(a.held)
    for d in (d0, held):  # collected under the default reward: r2's added terms from the states (exact)
        d["r"] = d["r"] + extra(d, R2, res=res)
    live = ~(d0["term"] | d0["trunc"])
    s, s1 = d0["s"][:-1][live], d0["s"][1:][live]
    f = lambda x: th.as_tensor(x)  # noqa: E731
    wm = WM(f(s), f(s1 - s), f(d0["F"][live]), f(d0["ctx"][live])).to(dev)
    wm.load_state_dict(th.load(a.wm, map_location=dev))
    actor, critic = Actor(res=res).to(dev), Critic(s.shape[1], d0["ctx"].shape[2]).to(dev)
    o_wm, o_pi, o_v = (th.optim.Adam(m.parameters(), lr=a.lr) for m in (wm, actor, critic))
    env = PoseEnv(64, law, dr=DRSpec(), seed=11, teacher=Spread(0.1, 2.0), action=a.family, hold="foh", enc=False, reward=R2)
    env.reset(seed=11)
    cpu = Actor(res=res).eval()
    play = Play(cpu, env, SIGMA_BOX / (RES_SCALE if res else DELTA_BOX), rng)  # the same exploration in boxes either family
    stream, w0, best = Stream(a.cap), {k: windows(d0, k) for k in (8, a.H)}, -np.inf
    a.o.mkdir(parents=True, exist_ok=True)
    ev = partial(evaluate, law, steps=a.eval_steps, reward=R2, action=a.family)
    base = {"lqr_delta": evaluate(law, LQRDelta, steps=a.eval_steps, reward=R2, **REPORT)}
    if res:
        base["lqr_native"] = ev(Zero, **REPORT)
    if a.ref_actor:
        from ..policy import Actor as PPOActor
        ref = PPOActor.load(a.ref_actor)
        base["ref_actor"] = ev(lambda env: ref, **REPORT, obs_bias=ref.obs_bias)
    print(json.dumps({k: {x: v[x] for x in ("rms_mm", "falls", "return")} for k, v in base.items()}), flush=True)
    log, t0, n_upd = [{k: {x: v[x] for x in ("rms_mm", "falls", "return")} for k, v in base.items()}], time.time(), 0.0
    for it in range(a.iters):
        cpu.load_state_dict({k: v.cpu() for k, v in actor.state_dict().items()})
        stream.append(rollout(env, play, a.collect))
        assert stream.d is not None
        sw = {k: windows(stream.d, k) for k in (8, a.H)}
        n_upd += a.utd * a.collect
        while n_upd >= 1:
            n_upd -= 1
            d, st = (d0, w0[8]) if rng.random() < 0.3 or not len(sw[8]) else (stream.d, sw[8])
            Lw = loss(wm, batch(d, st[rng.integers(len(st), size=512)], 8, dev), ra)
            o_wm.zero_grad()
            Lw.backward()
            th.nn.utils.clip_grad_norm_(wm.parameters(), 1.0)
            o_wm.step()
            d, st = (d0, w0[a.H]) if rng.random() < 0.2 or not len(sw[a.H]) else (stream.d, sw[a.H])
            pick = st[rng.integers(len(st), size=256)]
            t, e = pick[:, 0][:, None] + np.arange(a.H), pick[:, 1][:, None]
            s0 = f(d["s"][pick[:, 0], pick[:, 1]]).to(dev)
            prev = f(np.where((pick[:, 0] > 0)[:, None], np.clip(d["a"][np.maximum(pick[:, 0] - 1, 0), pick[:, 1]], -1, 1), 0)).to(dev)
            ctx, acts = f(d["ctx"][t, e]).to(dev), []
            S, R, P = imagine(wm, actor, s0, prev, f(d["F"][t, e]).to(dev), ctx, keep=acts, ra=ra)
            J = returns(R, P, critic(S[:, -1], ctx[:, -1]), a.gamma).mean()
            o_pi.zero_grad()
            (-J).backward()
            grad_a = [float(x.grad.norm(dim=-1).mean()) if x.grad is not None else 0.0 for x in acts]
            clip_grads(actor.parameters())
            o_pi.step()
            with th.no_grad():
                tgt = gae_targets(R.detach(), P.detach(), critic(S.detach(), th.cat([ctx, ctx[:, -1:]], 1)), a.gamma, 0.95)
            Lv = ((critic(S[:, :-1].detach(), ctx) - tgt) ** 2).mean()
            o_v.zero_grad()
            Lv.backward()
            clip_grads(critic.parameters())
            o_v.step()
        if (it + 1) % a.eval_every == 0 or it + 1 == a.iters:
            cpu.load_state_dict({k: v.cpu() for k, v in actor.state_dict().items()})
            mine = partial(lambda env, r: Play(cpu, env, 0.0, r), r=np.random.default_rng(1))
            sel, rep = ev(mine, **SELECT), ev(mine, **REPORT)
            pol_err, lqr_err = g1_events(wm, stream.tail(2000), dev, 8, 1024), g1_events(wm, held, dev, 8, 1024)
            ratio = pol_err.get("quiet", {}).get("median_mm", 0) / max(lqr_err.get("quiet", {}).get("median_mm", 1e-9), 1e-9)
            row = {"iter": it + 1, "wall_s": round(time.time() - t0), "J": float(J.detach()), "wm_loss": float(Lw.detach()),
                   "v_loss": float(Lv.detach()), "collect": a.collect, "env_transitions": int(stream.d["r"].size),
                   "grad_a": [round(grad_a[i], 6) for i in sorted({0, a.H // 4, a.H // 2, 3 * a.H // 4, a.H - 1})],
                   "select": {x: sel[x] for x in ("rms_mm", "falls", "return")}, "report": {x: rep[x] for x in ("rms_mm", "falls", "return")},
                   **{f"vs_{k}": {"rms": paired(rep, v), "ret": paired(rep, v, "ret")} for k, v in base.items()},
                   "wm_err_policy": pol_err, "wm_err_lqr": lqr_err, "wm_err_ratio_quiet": round(ratio, 2)}
            if ratio > 2 and a.collect < a.collect_max:  # the WM lags the policy: refresh faster
                a.collect = min(2 * a.collect, a.collect_max)
            log.append(row)
            print(json.dumps(row), flush=True)
            th.save({"actor": actor.state_dict(), "critic": critic.state_dict(), "wm": wm.state_dict()}, a.o / "state.pt")
            if sel["return"] > best:  # the best by the task's return on the SELECT levels (never the reported ones)
                best = sel["return"]
                th.save({"actor": actor.state_dict(), "iter": it + 1, "select": row["select"], "report": row["report"]}, a.o / "best.pt")
            (a.o / "log.json").write_text(json.dumps(log, indent=1))


if __name__ == "__main__":
    main()
