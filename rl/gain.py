"""The gain-K arm: the Balancer's own gains tuned on the true sim by ARS on the linear law (Mania et al. 2018; policy
gradient on K converges globally for the LQR, Fazel et al. 2018). K = K_LQR·exp(θ), θ (4,) over z = [∫e, e, v, a + b]
(both axes alike, as balance/control.py's law); everything else is the Balancer's (pivot, caps, slew, guard, the
integral's band). K_LQR is optimal for the linearised integrator chain under its Bryson cost; the sim adds the drives'
limits and ceiling, the latency, the filter, hops and the shield, and the task scores regret / return, so K tuned on
it can beat K_LQR. Played as the residual family with a zero residual (rl/residual.py: the Balancer at the host's
800 Hz, the lqr_native yardstick; θ = 0 is lqr_native exactly); deployed as new gains (Balancer.K), no network.

  directions   antithetic θ ± ν·δ (δ ~ N(0, I₄)), N per iteration; ν fixed (--noise) or calibrated so the Balancer's
               command w = −K·z moves --action-rms of its cap w_cap RMS on the LQR's own states (calibrate)
  objective, update, selection   rl/ars.py's: return or −regret on TRAIN levels (common random numbers), ARS-t's top
               b, the best held-out regret kept, paired against lqr_native and the 100 Hz LQR

`--caps` adds the Balancer's tilt cap and slew (ControlSpec tilt_max, slew) as θ[4:6], log-ratios (the cap at 12° at
most: the Balancer's own default; tilt authority is the lever where the box clips, docs/rl.md): K, tilt_max, slew deploy
as a ControlSpec and gains (gains.json). Every iterate is paired against lqr_native and lqr_cone (the host's Balance today).

    uv run --group rl python -m rl.gain --run design/out/rl/runs/gain [--iters 30] [--action-rms 0.1] [--caps]
    uv run --group rl python -m rl.frontier --gains gain=design/out/rl/runs/gain/gains.json --lqr
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path

import numpy as np

from . import law as L
from .ars import HELD_SEED, KEEP, RESUMABLE, SEED, TRAIN_SEED, Tasks, objective, sets, update
from .bank import load as load_bank
from .frontier import BINS, CONE_LQR, RES_LQR, run
from .regret import paired, scores
from .residual import balancer, ctl_row

TILT_MAX = 12.0  # deg: the tilt cap's upper bound (ControlSpec's default)


class Knobs:
    """θ → each candidate's Balancer: K = K_LQR·exp(θ[:4]); with caps, tilt_max = min(TILT_MAX, tilt·exp(θ[4])) and
    slew·exp(θ[5]) (balance/control.py derives a_cap, w_cap from them). deploy(θ) is the host's Balancer."""

    def __init__(self, law: dict, caps: bool):
        self.bal = balancer(law)
        self.K0, self.dim = np.asarray(self.bal.K, float), 6 if caps else 4

    def spec(self, th) -> dict:
        th, s = np.asarray(th, float), self.bal.spec
        tilt = min(TILT_MAX, s.tilt_max * float(np.exp(th[4]))) if len(th) > 4 else s.tilt_max
        slew = s.slew * float(np.exp(th[5])) if len(th) > 4 else s.slew
        return {"K": (self.K0 * np.exp(th[:4])).tolist(), "tilt_max": tilt, "slew": slew}

    def deploy(self, th):
        from dataclasses import replace

        from balance.control import Balancer

        sp = self.spec(th)
        bal = Balancer(self.bal.k, self.bal.c, replace(self.bal.spec, tilt_max=sp["tilt_max"], slew=sp["slew"]))
        bal.K = np.array(sp["K"])
        return bal

    def rows(self, thetas) -> tuple[np.ndarray, np.ndarray]:
        """(A, 4) gains and (A, CTL) caps rows (rl/residual.py ctl_row) of the candidates."""
        bals = [self.deploy(th) for th in thetas]
        return np.array([b.K for b in bals]), np.array([ctl_row(b) for b in bals])


class Gains:
    """A zero residual; env i's Balancer plays Ks[task // n] (env.ids, as rl/ars.py Batch); `keep`: a list that gathers
    the LQR's z at each step's last tick (up to KEEP rows) for the noise's calibration."""

    def __init__(self, env, Ks, n: int = 1, keep: list | None = None, ctl=None):
        assert env.res is not None, "gains play the residual family (RES_LQR)"
        self.env, self.Ks, self.n, self.keep = env, np.asarray(Ks, float).reshape(-1, 4), n, keep
        self.ctl = np.tile(env.res.ctl[0], (len(self.Ks), 1)) if ctl is None else np.asarray(ctl, float)

    def __call__(self, obs: np.ndarray) -> np.ndarray:
        res = self.env.res
        k = np.maximum(self.env.ids, 0) // self.n % len(self.Ks)
        res.K[:], res.ctl[:] = self.Ks[k], self.ctl[k]
        if self.keep is not None and sum(map(len, self.keep)) < KEEP:
            self.keep.append(z_of(res))
        return np.zeros((len(obs), 6))


def z_of(res) -> np.ndarray:
    """(k, 4) rows z = [∫e, e, v, a + b] per axis of the envs with an estimate (rl/residual.py's state and log)."""
    lg, st = res.log[:, -1], res.st
    z = np.stack([st[:, 2:4], lg[:, 1:3] - res.ref, lg[:, 3:5], st[:, 0:2] + lg[:, 5:7]], -1)
    return z[lg[:, 0] > 0].reshape(-1, 4)


def calibrate(K0: np.ndarray, z: np.ndarray, w_cap: float, target: float, k: int = 8) -> float:
    """ν whose θ ± ν·δ move the command w = −K·z by target·w_cap RMS on z (the Balancer's own action, before its caps:
    rl/ars.py calibrate's rule in the action this law acts in). Secant steps on the RMS's near-linear growth in ν."""
    d = np.random.default_rng(SEED).standard_normal((k, len(K0)))
    nu = 0.1
    for _ in range(3):
        dw = np.stack([z @ (K0 * np.expm1(nu * di)) for di in d])
        nu *= target / max(float(np.sqrt(np.mean(dw ** 2))) / w_cap, 1e-12)
    return nu


def play(knobs: Knobs, thetas, lv, law, threads: int, envs: int, seed: int, keep: list | None = None) -> Tasks:
    K, C = knobs.rows(thetas)
    srv = Tasks(lv, len(K), seed)
    run(lambda env: Gains(env, K, srv.n, keep, C), lv, law, threads, min(envs, len(srv.levels)), seed, srv=srv, **RES_LQR)
    return srv


def load(path: Path, law: dict) -> tuple[np.ndarray, np.ndarray]:
    """A run's gains.json as (K, caps row), refused under another law (its gains are tuned to that sim)."""
    g = json.loads(path.read_text())
    if g["law"] != law["inputs"]:
        raise SystemExit(f"{path}: tuned under law {g['law']}, this is {law['inputs']}")
    K, C = Knobs(law, len(g["theta"]) > 4).rows([g["theta"]])
    return K[0], C[0]


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--run", type=Path, required=True)
    ap.add_argument("--bank", type=Path)
    ap.add_argument("--iters", type=int, default=30)
    ap.add_argument("--dirs", type=int, default=16)
    ap.add_argument("--top", type=int, default=8)
    ap.add_argument("--alpha", type=float, help="the step (default ν)")
    ap.add_argument("--noise", type=float, default=0.05, help="ν in log-gain units (when --action-rms is not given)")
    ap.add_argument("--action-rms", type=float, help="calibrate ν to move w this fraction of w_cap RMS instead")
    ap.add_argument("--train", type=int, default=128)
    ap.add_argument("--held", type=int, default=128)
    ap.add_argument("--objective", choices=("regret", "return"), default="return")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--envs", type=int, default=512)
    ap.add_argument("--caps", action="store_true", help="tune the tilt cap and slew too (θ[4:6])")
    a = ap.parse_args(argv)
    law = L.load()
    lv, m, h = load_bank(a.bank, law) if a.bank else load_bank(law=law)
    tr, ho = sets(lv, m[:, 1], a.train, a.held, np.random.default_rng(SEED))
    lt, lh, mt, mh = lv.take(tr), lv.take(ho), m[tr, 1], m[ho, 1]
    knobs = Knobs(law, a.caps)
    bal, K0 = knobs.bal, knobs.K0
    a.run.mkdir(parents=True, exist_ok=True)
    cfg = {**vars(a), "run": str(a.run), "bank": h, "bank_path": str(a.bank) if a.bank else None, "law": law["inputs"],
           "K_lqr": K0.tolist(), "train": tr.tolist(), "held": ho.tolist(),
           "code": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:16]}
    cpath = a.run / "config.json"
    if cpath.exists():  # a resume continues this run only
        old = json.loads(cpath.read_text())
        off = sorted(k for k in {*old, *cfg} if k not in RESUMABLE and old.get(k) != cfg.get(k))
        if off:
            raise SystemExit(f"{a.run} is another run ({', '.join(off)} differ): a new --run")
    else:
        cpath.write_text(json.dumps(cfg))
    state = a.run / "state.json"
    if state.exists():  # exact resume: each iteration's directions are from (SEED, it)
        st = json.loads(state.read_text())
        it0, theta, best = st["it"], np.array(st["theta"]), st["best"]
    else:
        it0, theta, best = 0, np.zeros(knobs.dim), None
    ref = a.run / "ref.json"
    if not ref.exists():  # the LQR (θ = 0: lqr_native) and the 100 Hz LQR on the held-out set, paired with every iterate
        from .baselines import LQR
        lqr = run(LQR, lh, law, a.threads, min(a.envs, len(ho)), HELD_SEED, srv=Tasks(lh, 1, HELD_SEED))
        keep: list = []
        nat = play(knobs, [np.zeros(knobs.dim)], lh, law, a.threads, a.envs, HELD_SEED, keep).result
        from .baselines import Hold
        cone = run(lambda env: Hold(), lh, law, a.threads, min(a.envs, len(ho)), HELD_SEED, srv=Tasks(lh, 1, HELD_SEED), **CONE_LQR)
        nu = calibrate(K0, np.concatenate(keep)[:KEEP], bal.w_cap, a.action_rms) if a.action_rms else a.noise
        ref.write_text(json.dumps({"lqr_native": nat.tolist(), "lqr": lqr.result.tolist(), "lqr_cone": cone.result.tolist(), "noise": nu}))
    R = {k: np.array(v) for k, v in json.loads(ref.read_text()).items() if k != "noise"}
    nu = float(json.loads(ref.read_text())["noise"])

    def lev(r):
        return {"survived": r[:, 0], "margin": r[:, 1]}

    def save(th, row) -> None:
        (a.run / "gains.json").write_text(json.dumps({**knobs.spec(th), "K_lqr": K0.tolist(), "theta": th.tolist(), "it": row["it"],
                                                      "held_regret": row["held_regret"], "law": law["inputs"], "bank": h}))

    if best is None:  # the LQR is the iterate to beat
        R0 = R["lqr_native"]
        best = {"it": 0, "held_regret": scores(mh, R0[:, 0], R0[:, 1], R0[:, 2], BINS)["regret"]["mean"]}
        save(theta, best)
    for it in range(it0, a.iters):
        t0 = time.perf_counter()
        d = np.random.default_rng((SEED, it)).standard_normal((a.dirs, len(theta)))
        cands = [theta + sg * nu * di for di in d for sg in (1.0, -1.0)]
        srv = play(knobs, cands, lt, law, a.threads, a.envs, TRAIN_SEED)
        r = objective(mt, srv, a.objective).reshape(len(cands), len(tr)).mean(1)
        theta = update(theta, np.ones(len(theta)), d, r[0::2], r[1::2], a.top, a.alpha or nu)
        held = play(knobs, [theta], lh, law, a.threads, a.envs, HELD_SEED).result
        sc = scores(mh, held[:, 0], held[:, 1], held[:, 2], BINS)
        vs = {k: paired(mh, lev(held), lev(R[k])) for k in ("lqr_cone", "lqr_native", "lqr") if k in R}
        row = {"it": it + 1, "train_mean": float(r.mean()), "train_best": float(r.max()), "held_regret": sc["regret"]["mean"],
               "held_rms_benign": sc["rms_classes"]["benign"], "survival": float(held[:, 0].mean()),
               **{f"vs_{k}": [v["mean"], *v["ci"]] for k, v in vs.items()}, "ratio": np.exp(theta).round(4).tolist(),
               "noise": nu, "wall_s": round(time.perf_counter() - t0, 1)}
        if row["held_regret"] < best["held_regret"]:
            best = row
            save(theta, row)
        with open(a.run / "progress.jsonl", "a") as f:
            f.write(json.dumps(row) + "\n")
        state.write_text(json.dumps({"it": it + 1, "theta": theta.tolist(), "best": best}))
        print(json.dumps(row), flush=True)


if __name__ == "__main__":
    main()
