"""The trained actor inside the full virtual machine, paired against the LQR: the sim-to-sim gap.

Every trial is balance/montecarlo.py's: its draws (disturbance, camera
latency and noise, the hidden level error) in its order from --seed, run by
balance/scenarios.py (the full host + firmware + clocked CAN + plant +
camera, about home, the ball's certified cap), once with the Balancer and
once with the actor (rl/policy.py RLPose: the RL host mode) on the same draw and seed.
Golf draws only (the actor is trained on the law's ball). Per kind: settled,
lost, settle median and p90; paired: trials one settles and the other not,
the settle difference's median.

    sh tools/lane.sh 8 uv run python -m rl.evaluate --actor design/out/rl/run/actor.json [-n 200] [-j 8]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from balance.montecarlo import KINDS, draw
from balance.scenarios import run
from space.cores import count, workers

from . import law as L
from .policy import Actor, RLPose
from .pool import pool

_actor: dict = {}


def _init(path: str, mach: dict | None = None) -> None:
    _actor["a"], _actor["m"], _actor["law"] = Actor.load(Path(path)), mach or {"servo": None, "j0": None}, L.load()


def _rl(nominal, plant, control):
    from .residual import RLResidual

    del nominal, plant, control  # the actor's world is the law's, checked at load
    from host.rate import RATE
    if _actor["a"].action in RLResidual.FAMILIES:
        return RLResidual(_actor["a"], RATE, _actor["law"])
    return RLPose(_actor["a"], RATE, _actor["law"])


def trial(args, perturb=None) -> dict:
    """One draw, the Balancer then the actor; `perturb`: the truth off the nominal for both (balance/perturb.py)."""
    i, case, ball, cam = args
    out = {"i": i, "case": case, "latency": cam.latency, "noise_px": cam.noise_px}
    for name, pol in (("lqr", None), ("rl", _rl)):
        mach = _actor["m"]
        m, _ = run(case, ball, camera=cam, seed=i, policy=pol, perturb=perturb, servo=mach["servo"], j0=mach["j0"])
        out[name] = {k: m[k] for k in ("settle", "lost", "max_r", "final_rms", "peak_tilt")}
    return out


def _ok(t: dict) -> bool:
    return not t["lost"] and t["settle"] is not None


def summarize(trials: list[dict]) -> dict:
    out = {}
    for kind in (*KINDS, "all"):
        ts = [t for t in trials if kind == "all" or t["case"]["kind"] == kind]
        row: dict = {"n": len(ts)}
        for who in ("lqr", "rl"):
            st = [t[who]["settle"] for t in ts if _ok(t[who])]
            row[who] = {"ok": len(st), "lost": sum(bool(t[who]["lost"]) for t in ts),
                        "settle_median": float(np.median(st)) if st else None,
                        "settle_p90": float(np.percentile(st, 90)) if st else None,
                        "final_rms_median": float(np.median([t[who]["final_rms"] for t in ts])) if ts else None}
        both = [t for t in ts if _ok(t["lqr"]) and _ok(t["rl"])]
        row["paired"] = {"rl_only": sum(_ok(t["rl"]) and not _ok(t["lqr"]) for t in ts),
                         "lqr_only": sum(_ok(t["lqr"]) and not _ok(t["rl"]) for t in ts),
                         "settle_diff_median": float(np.median([t["rl"]["settle"] - t["lqr"]["settle"] for t in both])) if both else None}
        out[kind] = row
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--actor", type=Path, required=True)
    ap.add_argument("-n", type=int, default=200, help="montecarlo draws (golf's kept: about half)")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("-j", type=count, default=None)
    ap.add_argument("-o", type=Path, default=None)
    a = ap.parse_args(argv)
    law = L.load()  # refused when the RL model is stale against the machine
    Actor.load(a.actor).check(law)  # and an actor trained on another law
    mach = law.get("machine")
    rng = np.random.default_rng(a.seed)
    jobs = [(i, *d) for i in range(a.n) if (d := draw(rng))[1] == "golf"]
    with pool(a.j or workers(), _init, (str(a.actor), mach)) as ex:
        trials = list(ex.map(trial, jobs))
    res = {"actor": str(a.actor), "n_draws": a.n, "seed": a.seed, "summary": summarize(trials), "trials": trials}
    out = a.o or a.actor.parent / "vm_eval.json"
    out.write_text(json.dumps(res, indent=1) + "\n")
    print(json.dumps(res["summary"], indent=1))
    print(f"-> {out}")


if __name__ == "__main__":
    main()
