"""The wall rally's Monte Carlo on the simulated machine -> design/out/rally/bench{tag}.json (returning/bench.py style).

`-n` rallies, each a machine sample (seeded: rally/draw.py): the drives' and G474 clocks and USB (catching/stroke.py
live_machine), the camera's latency U(10, 40) ms and pixel noise U(0.2, 1.0) px (diameter ×5/3), the plate's level error
N(0, LEVEL) per axis (calibrated: Catch's σ, docs/catching.md; the host learns it from the serve, RallySpec.level), the
true ball's e ×U(0.95, 1.05), μ ×U(0.5, 1.5), the true wall's e ×U(0.95, 1.05) (the host learns it) and μ ×U(0.7, 1.3),
the serve's offset N(0, 15 mm); the wall's place (±5 mm, ±1°) and the machine's calibration errors (encoder zeros,
pose 0's height, the camera's mount, J0: rally/draw.py machine; `--exact-machine`: none, the benches before them).
The host plans with the nominal ball, the fitted law and the setup's wall. Each rally to its end or MAX_HITS
(rally/trial.py); a hit past the drives' limits ends it (`--no-gate`: counted only).

`--fix KEY=VALUE` (any): every quantity at its nominal (the camera's default latency and noise, a level plate, the
nominal ball and wall, an exact machine), the one named held at the value, the clocks as drawn: the sensitivity sweep
(rally/sensitivity.py; its nominal arm `--fix level=0`).
`--spec KEY=VALUE` sets a RallySpec field (an arm: level=0, ew_learn=0, fallback=0 …).

Summary: hits per rally (median, mean; P(≥ 10), P(≥ 50), P(≥ 100) — a rally at the cap counts for all; the failure
rate per hit λ and the mean rally length 1/λ, censored at the cap: rally/sensitivity.py score), the per-hit
wall point (lateral, height off the aim: rms) and the next contact's offset from the plate's center (rms, p95) against
the plan's σ_L, the ends (failure taxonomy), the dribbles (recovery strikes executed) per hit, the plans' binding
limits when they failed, the drives' saturation, the run's speed (simulated s per wall s per worker).

    sh tools/lane.sh -m 1.2 8 uv run python -m rally.bench -n 40 [-j 8] [--tag _x] [--fix px=1.0] [--spec level=1]
"""

from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, fields, replace
from pathlib import Path
from typing import Any

import numpy as np

from balance.wall import Wall
from space.cores import workers

from .orbit import Setup
from . import draw, drives
from .sensitivity import CENSORED, score

OUT = Path("design/out/rally")
D, H, AZ = 0.30, 0.80, 270.0  # the setup (stage 1: rally/screen.py, docs/rally.md)
FIX = {"latency": "s, the camera's", "px": "px rms (diameter ×5/3)", "level": "deg per axis (its drawn sign)",
       "e": "× the ball's restitution", "mu": "× its friction", "tau": "× its contact time", "ew": "× the wall's e",
       "muw": "× the wall's μ", "cd": "× the ball's drag", "cl": "× the ball's Magnus lift", "wall_mm": "mm, the wall's distance off",
       "wall_deg": "deg, its azimuth off", "zero": "σ deg, the encoders' zeros", "z": "mm, pose 0's height",
       "cam_mm": "σ mm, the camera's mount", "cam_deg": "σ deg, its turn", "j0": "× the rotor inertia"}


def kv(items: list[str]) -> dict:
    out = {}
    for it in items:
        k, v = it.split("=", 1)
        out[k] = float(v)
    return out


def job(args) -> list[dict]:
    """One machine sample -> a row per serve (one without `session`)."""
    from host.rallier import RSPEC

    from . import session
    from .trial import run
    seed, fix, spec, max_hits, setup, planner, gate, err, over, hold, sess = args
    wall = Wall(distance=setup[0], azimuth=setup[2])
    truth, cam, level, tw, serve = draw.ball_camera(seed, fix, wall)
    tw, world = draw.machine(seed, fix, tw, err)
    cam, tw, world = draw.over(seed, over, cam, tw, world, wall)
    t0 = time.time()
    kw: dict[str, Any] = dict(truth=truth, wall=tw, camera=cam, spec=replace(RSPEC, **spec), seed=seed, level=level, max_hits=max_hits,
              planner=planner, gate=gate, world=world, lift=fix.get("cl", 1.0), hold=hold)
    su = Setup(wall, setup[1])
    try:
        ms = session.run(su, sess, first=serve, **kw) if sess else [{**run(su, serve_xy=serve, **kw)[0], "serve_n": 0}]
    except Exception as e:  # a crash is a result
        ms = [{"error": f"{type(e).__name__}: {e}", "hits": 0, "end": "error", "serve_n": 0}]
    wall_s = time.time() - t0
    return [{"seed": seed, "fix": fix, "spec": spec, "latency": cam.latency, "px": cam.noise_px, "level": list(level),
             "e": truth.restitution, "mu": truth.mu, "ew": tw.e, "muw": tw.mu, "serve": list(serve),
             "wall": [tw.distance, tw.azimuth], "world": asdict(world), "wall_s": wall_s / len(ms), **m} for m in ms]


def est_summary(per: list[dict]) -> dict:
    """The strikes' incoming estimate against the truth (rally/trial.py `est`): rms and mean of each component."""
    es = [x["est"] for x in per if x.get("est")]
    if not es:
        return {}
    return {k: {"rms": float(np.sqrt(np.mean([e[k] ** 2 for e in es]))), "mean": float(np.mean([e[k] for e in es]))}
            for k in ("vn", "vl", "vz", "cn", "cl", "cz") if all(k in e for e in es)}


def by_serve(rows: list[dict]) -> dict:
    """A session's (bench --session) first serves against its later ones: rallies, failed (not at the cap), dead before the
    first wall hit, the next contact's rms, the learned pixel noise at the serve's end (median)."""
    out = {}
    for name, sel in (("first", lambda k: k == 0), ("later", lambda k: k > 0)):
        rs = [r for r in rows if sel(r.get("serve_n", 0))]
        nx = np.concatenate([[np.hypot(*x["next"]) for x in r.get("per_hit", []) if x.get("next") is not None] for r in rs] or [[]])
        out[name] = {"n": len(rs), "failed": sum(r["end"] not in CENSORED for r in rs),
                     "dead_first": sum(r["end"] not in CENSORED and r["hits"] == 0 for r in rs),
                     "next_rms": float(np.sqrt(np.mean(nx ** 2))) if nx.size else None,
                     "noise_px": float(np.median([r["noise"][0] for r in rs if r.get("noise")])) if any(r.get("noise") for r in rs) else None}
    return out


def summary(rows: list[dict], max_hits: int) -> dict:
    h = np.array([r["hits"] for r in rows])
    per = [x for r in rows for x in r.get("per_hit", [])]
    nxt = np.array([np.hypot(*x["next"]) for x in per if x.get("next") is not None])
    sig = np.array([x["sigma_L"] for x in per if x.get("sigma_L") is not None])
    ends: dict = {}
    for r in rows:
        ends[r["end"]] = ends.get(r["end"], 0) + 1
    bind: dict = {}
    for r in rows:
        for b, n in (r.get("binding") or {}).items():
            bind[b] = bind.get(b, 0) + n
    sim = sum(r.get("t", 0.0) for r in rows)
    sc = score(rows, np.random.default_rng(0))
    return {"n": len(rows), "max_hits": max_hits, "median": float(np.median(h)), "mean": float(h.mean()),
            "lambda": sc["lambda"], "lambda_ci": sc.get("lambda_ci"), "mean_len_mle": sc["mean_len"],
            "p10": float((h >= 10).mean()), "p50": float((h >= 50).mean()), "p100": float((h >= 100).mean()),
            "hits": int(h.sum()), "wall_lat_rms": float(np.sqrt(np.mean([x["lat"] ** 2 for x in per]))) if per else None,
            "wall_dz_rms": float(np.sqrt(np.mean([x["dz"] ** 2 for x in per]))) if per else None,
            "wall_dz_mean": float(np.mean([x["dz"] for x in per])) if per else None,
            "next_rms": float(np.sqrt(np.mean(nxt ** 2))) if nxt.size else None,
            "next_p95": float(np.percentile(nxt, 95)) if nxt.size else None,
            "sigma_L_med": float(np.median(sig)) if sig.size else None, "ends": ends,
            "dribbles_per_hit": sum(r.get("dribbles", 0) for r in rows) / max(1, int(h.sum())), "binding": bind,
            "load_sat": float(np.mean([(r.get("load_max") or 0) >= 0.999 for r in rows])),
            "follow_err_deg_max": float(max((r.get("follow_err_deg") or 0) for r in rows)),
            "sim_per_wall": sim / max(1e-9, sum(r.get("wall_s", 0.0) for r in rows)),
            "by_serve": by_serve(rows) if any(r.get("serve_n") for r in rows) else None,
            "errors": sum("error" in r for r in rows), "phantom": sum(r.get("phantom", 0) for r in rows),
            "unseeded": sum(r.get("unseeded", 0) for r in rows),
            "rallies_failed": (k := sum(r["end"] not in CENSORED for r in rows)),
            "p_fail_ub95": drives.rally_bound(k, len(rows)),  # P(a rally fails before the cap): one-sided 95 %
            "drives": drives.summary(rows), "est": est_summary(per),
            "tick_us_p99": drives.quantiles([r["step_us_p99"] for r in rows if "step_us_p99" in r])}  # (per rally's p99)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=40, help="rallies (machine samples)")
    ap.add_argument("--seed0", type=int, default=0)
    ap.add_argument("-j", "--workers", type=int, default=None)
    ap.add_argument("--max-hits", type=int, default=100)
    ap.add_argument("--setup", type=float, nargs=3, default=[D, H, AZ], metavar=("D", "H", "AZ"))
    ap.add_argument("--fix", action="append", default=[], metavar="KEY=VALUE", help=f"one of {', '.join(FIX)}")
    ap.add_argument("--spec", action="append", default=[], metavar="KEY=VALUE", help="a RallySpec field")
    ap.add_argument("--over", action="append", default=[], metavar="KEY=VALUE",
                    help="the machine as drawn, one quantity overridden (a stress arm): rally/draw.py OVER")
    ap.add_argument("--planner", default="tick", help="tick, or off the tick: proc | model (rally/trial.py setup)")
    ap.add_argument("--no-gate", action="store_true", help="hits past the drives' limits counted, not ended on")
    ap.add_argument("--exact-machine", action="store_true", help="no wall-place or calibration errors (the old benches)")
    ap.add_argument("--hold", type=float, default=0.0, help="s the serve's ball is held still before it is let go")
    ap.add_argument("--session", type=int, default=0, metavar="N",
                    help="N serves back to back per machine sample on one host, its learners carried (rally/session.py); "
                         "a row per serve, `serve_n` its index; --max-hits is each serve's cap")
    ap.add_argument("--tag", default="")
    a = ap.parse_args()
    fix = kv(a.fix)
    if bad := set(fix) - set(FIX):
        raise SystemExit(f"--fix {bad}: one of {', '.join(FIX)}")
    from host.rallier import RSPEC, RallySpec
    types = {f.name: f.type for f in fields(RallySpec)}
    spec = {k: (bool(v) if types[k] in (bool, "bool") else int(v) if types[k] in (int, "int") else v)
            for k, v in kv(a.spec).items()}
    over = kv(a.over)
    if bad := set(over) - set(draw.OVER):
        raise SystemExit(f"--over {bad}: one of {', '.join(draw.OVER)}")
    jobs = [(a.seed0 + s, fix, spec, a.max_hits, tuple(a.setup), a.planner, not a.no_gate, not a.exact_machine, over, a.hold, a.session)
            for s in range(a.n)]
    t0 = time.time()
    rows = []
    with ProcessPoolExecutor(a.workers or workers(), mp.get_context("spawn")) as ex:
        for done, rs in enumerate(ex.map(job, jobs, chunksize=1), 1):
            rows.extend(rs)
            print(f"{done}/{len(jobs)} seed {rs[0]['seed']}: " + ", ".join(f"{r['hits']} {r['end']}" for r in rs)
                  + f" ({time.time() - t0:.0f} s)", flush=True)
    s = summary(rows, a.max_hits)
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / f"bench{a.tag}.json"
    out.write_text(json.dumps({"setup": a.setup, "fix": fix, "over": over, "spec": spec, "planner": a.planner,
                               "gate": not a.no_gate, "hold": a.hold, "session": a.session,
                               "machine_err": not a.exact_machine,
                               "seeds": [a.seed0, a.seed0 + a.n - 1],
                               "rspec": asdict(replace(RSPEC, **spec)), "rows": rows, "summary": s}, default=float))
    print(json.dumps(s, default=float, indent=1))
    print(f"-> {out} ({len(rows)} rallies, {time.time() - t0:.0f} s)")


if __name__ == "__main__":
    main()
