"""The balancer over random disturbances, sensors and level errors.

Each trial draws (uniform unless noted; evals/scenarios.py runs it):
- the disturbance: offset (let go at rest, r ≤ 90 mm), flick (a 200–600 mm/s
  kick; it rolls on at 1/(1+k) of that),
  push (300–800 mm/s² for 0.2–0.8 s), drop (scenarios.py DROP: r ≤ 60 mm,
  10–40 mm high, each sideways component within ±141 mm/s), any direction;
- the ball: golf or ping-pong;
- the camera: latency 10–40 ms, noise 0.2–1.0 px (both ASSUMED today; --latency / --noise move the ranges, the
  draws stay the same, so a shifted range is a paired comparison);
- the hidden level error: roll and pitch each within ±LEVEL deg.
A trial succeeds when the ball stays on the plate and settles (scenarios.py). A trial whose machine does not boot is `refused`: the Enable
gate (the real machine's, host/machine/machine.py check_enable) held the boot, on a whole turn between the G474's reads and where the
machine stood; it is an outcome of the trial beside success and lost, never flown, never an exception that ends the sweep (#343).

    uv run python -m evals.montecarlo [-n 200] [--seed 0] [-j N] [--ctl k=v,…] [--kf k=v,…] [--belief lagged|command] [--perturb k=v,…] [--level deg] [--latency lo:hi] [--noise lo:hi] [--shard i/k] [-o DIR]  (default: core/paths.out_dir("balance"))
"""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path

import numpy as np

from core import procpool
from core import paths
from host.session.host import BELIEFS
from space import shard
from space.cores import count, workers

from control.balancer import ControlSpec, overrides
from control.estimator import KFSpec
from host.machine.machine import EnableHeld
from evals.perturb import Perturb, parse
from evals.scenarios import drop_case, run
from hw.camera import CameraSpec

LEVEL = 1.5  # deg
KINDS = ("offset", "flick", "push", "drop")
_laws: dict = {
    "control": ControlSpec(),
    "kf": KFSpec(),
    "belief": "lagged",
    "perturb": Perturb(),
}  # the workers' balancer, set by _init


LATENCY_MS, NOISE_PX = (10.0, 40.0), (0.2, 1.0)


def span(text: str) -> tuple[float, float]:
    """'lo:hi' -> (lo, hi)."""
    lo, hi = (float(x) for x in text.split(":"))
    if not 0 <= lo <= hi:
        raise argparse.ArgumentTypeError(f"{text!r}: want 0 <= lo <= hi")
    return lo, hi


def draw(
    rng: np.random.Generator, latency_ms=LATENCY_MS, noise_px=NOISE_PX, level=LEVEL
) -> tuple[dict, str, CameraSpec]:
    kind = KINDS[rng.integers(len(KINDS))]
    angle = float(rng.uniform(0, 360))
    case = {"kind": kind, "angle": angle, "level": rng.uniform(-level, level, 2).round(3).tolist()}
    u = np.array([np.cos(np.radians(angle)), np.sin(np.radians(angle))])
    if kind == "offset":
        case["xy"] = (u * 90 * np.sqrt(rng.uniform())).round(2).tolist()
    elif kind == "flick":
        case["speed"] = float(rng.uniform(200, 600))
    elif kind == "push":
        case["accel"], case["hold"] = float(rng.uniform(300, 800)), float(rng.uniform(0.2, 0.8))
    else:
        d = drop_case(rng, u)
        case["xy"], case["height"], case["v"] = d["xy"].round(2).tolist(), d["height"], d["v"].round(1).tolist()
    ball = ("golf", "pingpong")[rng.integers(2)]
    cam = CameraSpec(latency=float(rng.uniform(*latency_ms)) / 1000, noise_px=float(rng.uniform(*noise_px)))
    return case, ball, cam


def _f(x) -> str:
    return "  —  " if x is None else f"{x:.2f}"


def _init(ctl: str, kf: str, belief: str = "lagged", perturb: str = "") -> None:
    _laws["belief"], _laws["perturb"] = belief, parse(perturb)
    _laws["control"] = replace(ControlSpec(), **overrides(ctl))
    _laws["kf"] = replace(KFSpec(), **overrides(kf))


REFUSED = {  # a trial that never flew
    "settle": None,
    "max_r": None,
    "final_rms": None,
    "peak_tilt": None,
    "hop": None,
    "lost": False,
    "crank_v_peak": None,
    "crank_a_peak": None,
    "crank_a_over": 0,
}


def trial(args) -> dict:
    i, case, ball, cam = args
    try:
        m = {
            **run(
                case,
                ball,
                camera=cam,
                kf=_laws["kf"],
                control=_laws["control"],
                seed=i,
                belief=_laws["belief"],
                perturb=_laws["perturb"],
            )[0],
            "refused": None,
        }
    except EnableHeld as e:  # (the boot's Enable, held: the trial's outcome)
        m = {**REFUSED, "refused": str(e)}
    return {"i": i, "case": case, "ball": ball, "latency": cam.latency, "noise_px": cam.noise_px, **m}


def _crank(ts: list[dict]) -> dict:
    """The kind's commanded crank as the guard reads it (evals/scenarios.py metrics; a trial recorded before them, or refused, has none): the peak
    (deg/s²) and the trials with a tick over A_PLAN."""
    peaks = [t["crank_a_peak"] for t in ts if t.get("crank_a_peak") is not None]
    return {
        "crank_a_peak": max(peaks) if peaks else None,
        "crank_a_over": sum(t.get("crank_a_over", 0) > 0 for t in ts),
    }


def result(
    n: int, seed: int, ctl: str, kf: str, trials: list[dict], belief: str = "lagged", opts: dict | None = None
) -> dict:
    """The run's report from its trials (all of them): the settling per kind, printed."""
    ok = [t for t in trials if not t["lost"] and t["settle"] is not None]
    summary = {}
    for kind in KINDS:
        ts = [t for t in trials if t["case"]["kind"] == kind]
        st = [t["settle"] for t in ok if t["case"]["kind"] == kind]
        summary[kind] = {
            "n": len(ts),
            "ok": len(st),
            "lost": sum(t["lost"] for t in ts),
            "refused": sum(t["refused"] is not None for t in ts),
            "settle_median": float(np.median(st)) if st else None,
            "settle_p90": float(np.percentile(st, 90)) if st else None,
            **_crank(ts),
        }
        s = summary[kind]
        print(
            f"{kind:7} {s['ok']:3}/{s['n']:3} settle  lost {s['lost']}  refused {s['refused']}  median {_f(s['settle_median'])} s  p90 {_f(s['settle_p90'])} s  "
            f"crank ≤ {_f(s['crank_a_peak'])} deg/s², {s['crank_a_over']} over A_PLAN"
        )
    return {
        "n": n,
        "seed": seed,
        "ctl": ctl,
        "kf": kf,
        "belief": belief,
        "opts": opts or {},
        "summary": summary,
        "trials": trials,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("-n", type=int, default=200)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("-j", "--workers", dest="j", type=count, default=None, help="worker processes")
    ap.add_argument("--ctl", default="", help="ControlSpec overrides, k=v,k=v")
    ap.add_argument("--kf", default="", help="KFSpec overrides, k=v,k=v")
    ap.add_argument(
        "--belief",
        default="lagged",
        choices=BELIEFS,
        help="the host's plate pose for reading frames (host/session/host.py)",
    )
    ap.add_argument("--perturb", default="", help="the truth off the host's nominal, k=v,k=v (evals/perturb.py)")
    ap.add_argument("--level", type=float, default=LEVEL, help="the hidden level error range, ±deg")
    ap.add_argument("--latency", type=span, default=LATENCY_MS, help="camera latency range lo:hi, ms")
    ap.add_argument("--noise", type=span, default=NOISE_PX, help="camera noise range lo:hi, px")
    ap.add_argument("-o", "--out", type=Path, default=paths.out_dir("balance"))
    shard.add(ap)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(args.seed)
    jobs = shard.take(
        [(i, *draw(rng, args.latency, args.noise, args.level)) for i in range(args.n)], args.shard
    )  # all drawn first: k shards = the whole run
    with procpool.pool(
        args.j or workers(), initializer=_init, initargs=(args.ctl, args.kf, args.belief, args.perturb)
    ) as ex:  # space/cores.py
        trials = list(ex.map(trial, jobs))
    res = result(
        args.n,
        args.seed,
        args.ctl,
        args.kf,
        trials,
        args.belief,
        {"perturb": args.perturb, "level": args.level, "latency": args.latency, "noise": args.noise},
    )
    if args.shard:  # shard: trials only
        (args.out / shard.name("montecarlo", args.shard)).write_text(json.dumps({**res, "shard": list(args.shard)}))
        print(f"shard {args.shard[0]}/{args.shard[1]}: {len(trials)} trials -> {args.out}")
        return
    (args.out / "montecarlo.json").write_text(json.dumps(res))
    from evals.plots import montecarlo_figure  # lazy: defers matplotlib

    montecarlo_figure(res, args.out)
    print(f"{sum(s['ok'] for s in res['summary'].values())}/{args.n} succeed -> {args.out}")


if __name__ == "__main__":
    main()
