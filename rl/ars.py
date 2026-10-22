"""Stage 2: parameter-space polish of a trained actor. ARS (Mania et al. 2018, V1-t: no observation whitening; the
actor's input scaling is already trained) on the deterministic actor's weights, with deterministic rollouts.

PPO explores in the action space: the Gaussian σ is what the precision of calm levels cannot afford (the bisect:
sampled actions +17.9 mm over the mean). We deploy the deterministic mean and the benchmark scores it, so this
optimises the deterministic policy directly by zero-order search on its weights. The objective is the task's own
(−regret against the oracle, or the episode return); no controller enters it.

  directions   antithetic θ ± ν·s_l·δ (δ ~ N(0, I)), N per iteration, only the last `--layers` layers; s_l is layer
               l's weight std at the start (the bias shares it); ν fixed (--noise) or calibrated so the action moves
               --action-rms (boxes) RMS on the start's own states (calibrate)
  objective    the mean over a fixed training set (TRAIN levels, mc ≥ 0, not the benchmark's evalset, not the held-out
               family), each level with its own DR draws for every direction and iteration (Tasks: common random numbers; the
               held-out set's draws its own)
  update       the top b directions by max(r+, r−): θ += α·s_l/(b·σ_R)·Σ (r+ − r−)·δ, σ_R the std of their 2b scores
  selection    θ is scored each iteration on a held-out set (HELD levels, disjoint): the best held-out iterate is the
               output (early stopping against overfit to the training draws); paired against the start actor and the LQR
               (a yardstick only: it is not in the objective)

    uv run --group rl python -m rl.ars --actor design/out/rl/run/actor.json --run design/out/rl/runs/ars [--iters 30]
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import time
from pathlib import Path

import numpy as np

from . import law as L
from .bank import load as load_bank
from .disturb import FAMILIES, Levels
from .frontier import BINS, EVAL_PER_CELL, HELD_OUT, Serve, evalset, run
from .policy import Actor
from .regret import paired, realized, scores

SEED = 2026
KEEP = 4096  # observations kept for the noise's calibration
TRAIN_SEED, HELD_SEED = 1000, 1001  # the sets' DR draws: each its own, neither the benchmark's (rl/frontier.py 999)
RESUMABLE = ("iters", "threads", "envs")  # what a resume may change


class Tasks(Serve):
    """Every (direction, level) pair once: task t plays level t % n with that level's own DR draws (as rl/frontier.py
    Serve's, so a pair's two directions and every iteration see the same draws); records the return too."""

    def __init__(self, levels: Levels, k: int, seed: int = 999):
        self.n = len(levels)
        super().__init__(levels.take(np.tile(np.arange(self.n), k)), seed)
        self.ret = np.full(len(self.levels), np.nan)

    def dr_rng(self, i: int) -> np.random.Generator:
        return super().dr_rng(i % self.n if i >= 0 else i)

    def report(self, ids, survived, margin, ret) -> None:
        super().report(ids, survived, margin, ret)
        for i, r in zip(np.asarray(ids).tolist(), np.asarray(ret).tolist()):
            if i >= 0 and np.isnan(self.ret[i]):
                self.ret[i] = r


class Batch:
    """Many actors in one env: env i plays actors[task // n] (its task: env.ids, rl/env.py); `keep`: a list that
    gathers a sample of the observations (every 8th row, up to KEEP) for the noise's calibration."""

    def __init__(self, env, actors: list[Actor], n: int, keep: list | None = None):
        self.env, self.actors, self.n, self.keep = env, actors, n, keep

    def __call__(self, obs: np.ndarray) -> np.ndarray:
        if self.keep is not None and sum(map(len, self.keep)) < KEEP:
            self.keep.append(obs[::8].copy())
        k = np.maximum(self.env.ids, 0) // self.n % len(self.actors)
        out = np.zeros((len(obs), 6))
        for j in np.unique(k):
            sel = k == j
            out[sel] = self.actors[j](obs[sel])
        return out


def flat(layers, last: int) -> np.ndarray:
    return np.concatenate([np.concatenate([W.ravel(), b]) for W, b in layers[-last:]])


def unflat(layers, last: int, theta: np.ndarray) -> list:
    out, o = list(layers[:-last]), 0
    for W, b in layers[-last:]:
        nw = W.size
        out.append((theta[o:o + nw].reshape(W.shape), theta[o + nw:o + nw + b.size].copy()))
        o += nw + b.size
    return out


def scale(layers, last: int) -> np.ndarray:
    """s_l per parameter: the layer's weight std (its bias shares it)."""
    return np.concatenate([np.full(W.size + b.size, W.std()) for W, b in layers[-last:]])


def calibrate(actor, theta, s, obs: np.ndarray, target: float, nu0: float = 0.02, k: int = 8) -> float:
    """ν whose perturbations θ ± ν·s·δ move the actor's action by `target` RMS (boxes) on the observed states (the
    noise in the action space it acts in, not in weight units: Gillen 2021's calibration of ES on a trained actor).
    Two secant steps on the RMS's near-linear growth in ν."""
    base = actor(theta)(obs)
    rng = np.random.default_rng(SEED)
    d = rng.standard_normal((k, len(theta)))
    nu = nu0
    for _ in range(2):
        rms = float(np.sqrt(np.mean([(actor(theta + nu * s * di)(obs) - base) ** 2 for di in d])))
        nu *= target / max(rms, 1e-12)
    return nu


def update(theta, s, deltas, rp, rm, b: int, alpha: float) -> np.ndarray:
    """ARS-t: the top b of N directions by max(r+, r−), normalized by their scores' std."""
    top = np.argsort(-np.maximum(rp, rm))[:b]
    sd = np.concatenate([rp[top], rm[top]]).std()
    g = ((rp[top] - rm[top])[:, None] * deltas[top]).sum(0) / (b * (sd if sd > 0 else 1.0))
    return theta + alpha * s * g


def objective(mc: np.ndarray, srv: Tasks, kind: str) -> np.ndarray:
    """Per task: −regret (mm, mc − realized margin) or the episode return."""
    r = srv.result
    m = np.tile(mc, len(r) // len(mc))
    return -(m - realized(r[:, 0], r[:, 1])) if kind == "regret" else srv.ret


def play(actors, lv: Levels, law, kw, threads: int, envs: int, seed: int, keep: list | None = None) -> Tasks:
    srv = Tasks(lv, len(actors), seed)
    run(lambda env: Batch(env, actors, srv.n, keep), lv, law, threads, min(envs, len(srv.levels)), seed, srv=srv, **kw)
    return srv


def sets(lv: Levels, mc: np.ndarray, n_train: int, n_held: int, rng) -> tuple[np.ndarray, np.ndarray]:
    """Disjoint training and held-out sets: feasible (mc ≥ 0), round robin over the mc bins, off the benchmark's evalset (rl/frontier.py,
    as rl/train.py draws it) and the held-out family."""
    ok = (mc >= 0) & ((lv.family >> FAMILIES.index(HELD_OUT)) & 1 == 0)
    ok[evalset(lv, mc, EVAL_PER_CELL, np.random.default_rng(7))] = False
    bins = np.digitize(mc, BINS) - 1
    picks = [rng.permutation(np.flatnonzero(ok & (bins == j))) for j in range(len(BINS) - 1)]
    order = [p[k] for k in range(max(map(len, picks))) for p in picks if k < len(p)]  # round robin: a short bin's share
    chosen = np.array(order[:n_train + n_held])  # goes to the others
    rng.shuffle(chosen)
    return np.sort(chosen[:n_train]), np.sort(chosen[n_train:n_train + n_held])


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--actor", type=Path, required=True)
    ap.add_argument("--run", type=Path, required=True)
    ap.add_argument("--bank", type=Path)
    ap.add_argument("--iters", type=int, default=30)
    ap.add_argument("--dirs", type=int, default=32)
    ap.add_argument("--top", type=int, default=16)
    ap.add_argument("--alpha", type=float, help="the step (default ν: ARS's α ≈ ν, both in s_l units)")
    ap.add_argument("--noise", type=float, default=0.02, help="ν in weight-std units (when --action-rms is not given)")
    ap.add_argument("--action-rms", type=float, help="calibrate ν to move the action this RMS (boxes) instead")
    ap.add_argument("--layers", type=int, default=2)
    ap.add_argument("--train", type=int, default=128)
    ap.add_argument("--held", type=int, default=128)
    ap.add_argument("--objective", choices=("regret", "return"), default="regret")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--envs", type=int, default=512)
    a = ap.parse_args(argv)
    law = L.load()
    lv, m, h = load_bank(a.bank, law) if a.bank else load_bank(law=law)
    tr, ho = sets(lv, m[:, 1], a.train, a.held, np.random.default_rng(SEED))
    lt, lh, mt, mh = lv.take(tr), lv.take(ho), m[tr, 1], m[ho, 1]
    start = Actor.load(a.actor).check(law)
    kw = start.env_kw()
    a.run.mkdir(parents=True, exist_ok=True)
    s, base = scale(start.layers, a.layers), flat(start.layers, a.layers)
    cfg = {**vars(a), "actor": str(a.actor), "run": str(a.run), "bank": h, "bank_path": str(a.bank) if a.bank else None,
           "actor_sha": hashlib.sha256(a.actor.read_bytes()).hexdigest()[:16], "law": law["inputs"], "train": tr.tolist(),
           "held": ho.tolist()}
    cpath = a.run / "config.json"
    if cpath.exists():  # a resume continues this polish only: same start, bank, sets and steps
        old = json.loads(cpath.read_text())
        off = sorted(k for k in {*old, *cfg} if k not in RESUMABLE and old.get(k) != cfg.get(k))
        if off:
            raise SystemExit(f"{a.run} is another polish ({', '.join(off)} differ): a new --run")
    else:
        cpath.write_text(json.dumps(cfg))
    state = a.run / "state.json"
    if state.exists():  # exact resume: θ and the iteration (each iteration's directions are from (SEED, it))
        st = json.loads(state.read_text())
        it0, theta, best = st["it"], np.array(st["theta"]), st["best"]
    else:
        it0, theta, best = 0, base.copy(), None

    def actor(th):
        out = copy.copy(start)
        out.layers = unflat(start.layers, a.layers, th)
        return out

    ref = a.run / "ref.json"
    if not ref.exists():  # the start actor and the LQR on the held-out set (fixed draws: paired with every iterate)
        from .baselines import LQR, Hold
        from .frontier import RES_LQR
        lqr = run(LQR, lh, law, a.threads, min(a.envs, len(ho)), HELD_SEED, srv=Tasks(lh, 1, HELD_SEED))
        nat = play([Hold()], lh, law, RES_LQR, a.threads, a.envs, HELD_SEED).result  # the LQR at the host's rate
        keep: list = []
        st0 = play([start], lh, law, kw, a.threads, a.envs, HELD_SEED, keep).result
        nu = calibrate(actor, base, s, np.concatenate(keep)[:KEEP], a.action_rms) if a.action_rms else a.noise
        ref.write_text(json.dumps({"start": st0.tolist(), "lqr": lqr.result.tolist(), "lqr_native": nat.tolist(), "noise": nu}))
    R = {k: np.array(v) for k, v in json.loads(ref.read_text()).items() if k != "noise"}
    if "lqr_native" not in R:
        print(f"warning: {ref} predates lqr_native: no pairing against it", flush=True)
    nu = float(json.loads(ref.read_text())["noise"])
    if best is None:  # the start is the iterate to beat
        best = {"it": 0, "held_regret": scores(mh, R["start"][:, 0], R["start"][:, 1], R["start"][:, 2], BINS)["regret"]["mean"]}
        start.save(a.run / "actor.json")

    def lev(r):
        return {"survived": r[:, 0], "margin": r[:, 1]}

    for it in range(it0, a.iters):
        t0 = time.perf_counter()
        d = np.random.default_rng((SEED, it)).standard_normal((a.dirs, len(theta)))
        pert = [actor(theta + sg * nu * s * di) for di in d for sg in (1.0, -1.0)]
        srv = play(pert, lt, law, kw, a.threads, a.envs, TRAIN_SEED)
        r = objective(mt, srv, a.objective).reshape(len(pert), len(tr)).mean(1)
        theta = update(theta, s, d, r[0::2], r[1::2], a.top, a.alpha or nu)
        held = play([actor(theta)], lh, law, kw, a.threads, a.envs, HELD_SEED).result
        sc = scores(mh, held[:, 0], held[:, 1], held[:, 2], BINS)
        vs = {k: paired(mh, lev(held), lev(R[k])) for k in ("start", "lqr", "lqr_native") if k in R}
        row = {"it": it + 1, "train_mean": float(r.mean()), "train_best": float(r.max()), "held_regret": sc["regret"]["mean"],
               "held_rms_benign": sc["rms_classes"]["benign"], "survival": float(held[:, 0].mean()),
               **{f"vs_{k}": [v["mean"], *v["ci"]] for k, v in vs.items()},
               "step_norm": float(np.linalg.norm((theta - base) / s)), "noise": nu, "wall_s": round(time.perf_counter() - t0, 1)}
        if row["held_regret"] < best["held_regret"]:
            best = row
            actor(theta).save(a.run / "actor.json")
        with open(a.run / "progress.jsonl", "a") as f:
            f.write(json.dumps(row) + "\n")
        state.write_text(json.dumps({"it": it + 1, "theta": theta.tolist(), "best": best}))
        print(json.dumps(row), flush=True)


if __name__ == "__main__":
    main()
