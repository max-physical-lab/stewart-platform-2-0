"""The benchmark: paired regret against the oracle (rl/regret.py, the primary score) and survival against its causal
margin, binned (the readable picture), policy against policy on the same levels and DR draws.

A level's causal margin mc (rl/bank.py) is the event-causal oracle's margin (rl/oracle.py causal: the continuous forcing known ahead, every event
only from its onset, no latency, the authority optimistic): an upper bound on a reactive controller's room, not a controller's; the frontier
curve is a policy's survival rate per mc bin (BINS, mm), its area the mean over the bins (each bin equally: a
policy that only survives the easy levels scores low). Levels with mc < 0 (no reactive controller survives
them) score damage only: the mean of how far past the rim the ball got (the closest-approach shortfall). The
evaluation set is stratified, PER_CELL levels per (bin, family) where the bank has them, and the held-out family
(HELD_OUT) never trains (rl/train.py filters it from the teacher's bank): its curve says what generalizes.

    uv run --group rl python -m rl.frontier --actor design/out/rl/run/actor.json [--lqr] [--per-cell 8]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from . import law as L
from .bank import load as load_bank
from .disturb import FAMILIES, Levels
from .regret import paired, scores

BINS = (0.0, 5.0, 10.0, 20.0, 40.0, np.inf)
RES_LQR = {"action": "res", "enc": False, "hold": "foh"}  # the LQR at its native rate (800 Hz): a zero residual (rl/residual.py)
CONE_LQR = {"action": "cone", "enc": False, "hold": "foh"}  # the host's Balance mode today: its certified cone, no box
HELD_OUT = "sine"
EVAL_PER_CELL = 8  # the benchmark's levels per cell: never trained on (rl/train.py, rl/ars.py); a smaller per_cell (a
# profile's in-training evaluation) takes a subset of them (evalset is nested)


class Serve:
    """A teacher that plays a fixed list of levels in order (each once), recording how each ended."""

    def __init__(self, levels: Levels, seed: int = 999):
        self.levels, self.next, self.seed = levels, 0, seed
        self.result = np.full((len(levels), 3), np.nan)  # survived, margin (mm), RMS distance from the centre (mm)

    def sample(self, k: int, rng=None):
        del rng
        idx = (self.next + np.arange(k)) % len(self.levels)
        self.next += k
        return self.levels.take(idx), np.where(self.next - k + np.arange(k) < len(self.levels), idx, -1)

    def dr_rng(self, i: int) -> np.random.Generator:
        """Level i's DR draws: the same for every policy, however long the earlier episodes ran."""
        return np.random.default_rng((self.seed, max(i, -1) + 1))

    def report(self, ids, survived, margin, ret) -> None:
        del ret
        for i, s, m in zip(np.asarray(ids).tolist(), np.asarray(survived).tolist(), np.asarray(margin).tolist()):
            if i >= 0 and np.isnan(self.result[i, 0]):
                self.result[i, :2] = s, m


def evalset(lv: Levels, mc: np.ndarray, per_cell: int, rng: np.random.Generator) -> np.ndarray:
    """Bank indices: per_cell per (mc bin, family bitmask) where present, plus as many infeasible (mc < 0). Nested:
    with the same rng seed, per_cell k's set is inside per_cell K's for k ≤ K (each cell's order is drawn whole)."""
    out = []
    bins = np.digitize(mc, BINS) - 1
    for b in range(len(BINS) - 1):
        for f in np.unique(lv.family):
            out += rng.permutation(np.flatnonzero((bins == b) & (lv.family == f)))[:per_cell].tolist()
    bad = np.flatnonzero(mc < 0)
    out += rng.permutation(bad)[:per_cell * len(np.unique(lv.family))].tolist()
    return np.array(out, np.int64)


def wilson(k: float, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return float("nan"), float("nan")
    p = k / n
    c = (p + z * z / (2 * n)) / (1 + z * z / n)
    h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return float(c - h), float(c + h)


def curve(mc: np.ndarray, survived: np.ndarray, margin: np.ndarray, family: np.ndarray) -> dict:
    """Per bin: n, survival, its 95 % interval; the area; infeasible damage; per family (held out marked)."""
    rows = []
    for lo, hi in zip(BINS[:-1], BINS[1:]):
        sel = (mc >= lo) & (mc < hi)
        n, k = int(sel.sum()), float(survived[sel].sum())
        rows.append({"bin": [lo, hi], "n": n, "survival": k / n if n else None, "ci": wilson(k, n)})
    vals = [r["survival"] for r in rows if r["survival"] is not None]
    bad = mc < 0
    fam = {}
    for i, name in enumerate(FAMILIES):
        sel = ((family >> i) & 1).astype(bool) & ~bad
        fam[name] = {"n": int(sel.sum()), "survival": float(survived[sel].mean()) if sel.any() else None,
                     "held_out": name == HELD_OUT}
    return {"bins": rows, "area": float(np.mean(vals)) if vals else None,
            "infeasible_damage_mm": float(np.mean(np.minimum(margin[bad], 0))) if bad.any() else None, "family": fam}


def run(policy_of, levels: Levels, law: dict, threads: int = 4, envs: int = 128, seed: int = 999, srv: Serve | None = None,
        **env_kw) -> Serve:
    """Play every level once with the policy policy_of(env) builds (full-width DR; each level's draws from (seed,
    level): the same for any policy, so a comparison is paired on levels and draws; the camera's per-frame noise is
    the env stream's; srv: another Serve over these levels, e.g. rl/ars.py Tasks)."""
    from .env import PoseEnv

    srv = srv or Serve(levels, seed)
    env = PoseEnv(envs, law, seed=seed, nthread=threads, teacher=srv, **env_kw)
    pol = policy_of(env)
    obs, _ = env.reset(seed=seed)
    if hasattr(pol, "reset"):
        pol.reset(np.arange(envs))
    while np.isnan(srv.result[:, 0]).any() or np.isnan(srv.result[:, 2]).any():
        obs, _, _, _, info = env.step(pol(obs))
        if "final_idx" in info and hasattr(pol, "reset"):
            pol.reset(info["final_idx"])
        if "episode" in info:
            for i, r in zip(info["episode"]["id"].tolist(), info["episode"]["rms"].tolist()):
                if i >= 0 and np.isnan(srv.result[i, 2]):
                    srv.result[i, 2] = r
    return srv


def report(mc: np.ndarray, result: np.ndarray, family: np.ndarray) -> dict:
    """The survival curve (readable), the regret scores (primary, rl/regret.py) and the per-level results (for
    pairing)."""
    return {**curve(mc, result[:, 0], result[:, 1], family), **scores(mc, result[:, 0], result[:, 1], result[:, 2], BINS),
            "levels": {"survived": result[:, 0].tolist(), "margin": result[:, 1].tolist(), "rms": result[:, 2].tolist()}}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--actor", action="append", default=[], metavar="[NAME=]PATH",
                    help="repeatable; each plays in the env it was trained in (Actor.env_kw); the first is the base")
    ap.add_argument("--gains", action="append", default=[], metavar="[NAME=]PATH",
                    help="repeatable: an rl/gain.py run's gains.json, the Balancer at 800 Hz with those gains")
    ap.add_argument("--lqr", action="store_true")
    ap.add_argument("--belief", action="append", default=[], choices=("encoder", "encoder_x"),
                    help="repeatable, with --lqr: lqr_cone with the camera read through this belief (rl/belief.py)")
    ap.add_argument("--bank", type=Path, help="the level bank (default rl/bank.py OUT)")
    ap.add_argument("--per-cell", type=int, default=EVAL_PER_CELL, help=f"at most {EVAL_PER_CELL} (more would be trained-on levels)")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("-o", type=Path)
    a = ap.parse_args(argv)
    if a.per_cell > EVAL_PER_CELL:
        raise SystemExit(f"--per-cell {a.per_cell}: the training pool excludes only {EVAL_PER_CELL} per cell")
    from .baselines import Hold
    from .policy import Actor

    law = L.load()
    lv, m, h = load_bank(a.bank, law) if a.bank else load_bank(law=law)
    idx = evalset(lv, m[:, 1], a.per_cell, np.random.default_rng(7))
    ev, mc = lv.take(idx), m[idx, 1]
    out: dict = {"bank": h, "levels": len(idx)}
    pols: dict = {}
    for spec in a.actor:
        name, _, path = spec.rpartition("=")
        act = Actor.load(Path(path)).check(law)
        key = name or ("rl" if len(a.actor) == 1 else Path(path).parent.name)
        if key in pols or key in ("lqr", "lqr_native", "lqr_cone", "hold"):
            raise SystemExit(f"actor name {key!r} is taken: name it (--actor NAME=PATH)")
        pols[key] = (lambda env, act=act: act, act.env_kw())
    for spec in a.gains:
        from .gain import Gains, load as load_gains
        name, _, path = spec.rpartition("=")
        key = name or "gain"
        if key in pols or key in ("lqr", "lqr_native", "lqr_cone", "hold"):
            raise SystemExit(f"gains name {key!r} is taken: name it (--gains NAME=PATH)")
        K, C = load_gains(Path(path), law)
        pols[key] = (lambda env, K=K, C=C: Gains(env, [K], ctl=[C]), RES_LQR)
    if a.lqr:
        from .baselines import LQR
        pols["lqr"] = (LQR, {})
        pols["lqr_native"] = (lambda env: Hold(), RES_LQR)  # the LQR at its native rate (the host's): the headline's
        pols["lqr_cone"] = (lambda env: Hold(), CONE_LQR)  # and as the host runs it (no box): the real machine's number
        for b in a.belief:
            pols[f"lqr_cone_{b}"] = (lambda env: Hold(), {**CONE_LQR, "belief": b})
    pols["hold"] = (lambda env: Hold(), {})
    for name, (mk, kw) in pols.items():
        out[name] = report(mc, run(mk, ev, law, a.threads, **kw).result, lv.family[idx])
    names = list(pols)[:len(a.actor) + len(a.gains)]
    out["paired"] = {**({f"{n}-lqr": paired(mc, out[n]["levels"], out["lqr"]["levels"]) for n in names} if a.lqr else {}),
                     **({f"{n}-lqr_native": paired(mc, out[n]["levels"], out["lqr_native"]["levels"]) for n in names}
                        if "lqr_native" in out else {}),
                     **{f"{n}-{names[0]}": paired(mc, out[n]["levels"], out[names[0]]["levels"]) for n in names[1:]},
                     **{f"lqr_cone_{b}-lqr_cone": paired(mc, out[f"lqr_cone_{b}"]["levels"], out["lqr_cone"]["levels"])
                        for b in a.belief if a.lqr}}
    first = (a.actor or a.gains or [None])[0]
    path = a.o or (Path(first.rpartition("=")[2]).parent / "frontier.json" if first else L.LAW.parent / "frontier.json")
    path.write_text(json.dumps(out, indent=1))
    print(json.dumps({k: (v["regret"] if isinstance(v, dict) and "regret" in v else v) for k, v in out.items() if k != "paired"}))
    print(json.dumps({k: {s: v[s] for s in ("mean", "ci", "iqm", "better")} for k, v in out["paired"].items()}))


if __name__ == "__main__":
    main()
