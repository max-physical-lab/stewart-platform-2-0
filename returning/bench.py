"""Return's Monte Carlo benchmark on the simulated machine -> design/out/return/bench.json.

Incoming (returning/reach.py INCOMING, the pitcher's throws) × targets (TARGETS: distance m × azimuth
deg at the plate top's height) × machine samples, one returning/trial.py run each. Per sample (seeded):
the machine's drive and G474 clocks and USB (catching/stroke.py live_machine: its seed), the camera's
latency U(10, 40) ms and pixel noise U(0.2, 1.0) px (diameter noise ×5/3), the hidden level error
U(±1.5°) per axis, the true ball's e ×U(0.95, 1.05) and μ ×U(0.5, 1.5) (the host plans with the nominal
ball and the fitted law, as Catch's gates do).

`--throws 2`: each sample throws twice on the same machine and ball (returning/trial.py); the host learns
the ball's restitution from the first throw's contact (returning/restitution.py) -> bench2.json, the first
throw's metrics in `before` (the pair isolates what κ buys: same truth, same seed). `--no-learn` the control
(κ kept at the law's), `--mismatch` the truth's contact time ×U(0.6, 1.6) (e(v_n)'s shape off the law's, not
only its scale; its own draw: the other draws stay paired); returning/pairs.py compares the arms.
`--launch launcher|hand` draws each release around the command (returning/early.py), `--told` tells the host
the command (Return.expect: early commitment); the same seeds draw the same releases told or not.
`--level` the host learns the plate's level error from each flight's first contact (host/level.py; its trim
ramped while waiting: a second throw's gain, `--throws 2`) -> …_lvl.json.
`--fix KEY=VALUE` holds one draw (FIX) for the sensitivity sweep, every other as drawn (same seeds, paired).
`--sensor` the sensing ladder on the same seeds: today (the under-plate camera), a rim preset (ext3, ext3_best,
ext3_listed…: balance/extcam.py, the external cameras feeding the flight filter, docs/hardware/extcam.md) or
oracle (told the exact release: the ceiling) -> bench_<sensor>.json.

Reported per (ball, incoming, target distance): `summary` (a ball with no strike planned still bounces off
the waiting plate: struck is not a hit); overall the frontier (target distance -> error, returning/plots.py)
and what binds.

    sh tools/lane.sh 16 uv run python -m returning.bench [-n 4] [--balls golf pingpong]
"""

from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace

import numpy as np

from balance.ball import BALLS
from balance.sensor import CameraSpec
from space.cores import workers

from . import shard
from .reach import INCOMING, OUT, setup

TARGETS = [(d, az) for d in (0.5, 1.0, 1.5, 2.0, 3.0) for az in (180.0, 135.0, 90.0)]
ZONE = 300.0  # mm: Return's success, the landing within this of the target (the user's, 2026-10-20: docs/return.md §0)
TOL = 100.0  # mm: a precise hit (secondary)
FIX = {"latency": "s, the camera's", "px": "px rms, the ball center's noise (its diameter's ×5/3)",
       "level": "deg per axis, the hidden level error's magnitude (each axis its drawn sign)",
       "e": "× the ball's restitution", "mu": "× its friction", "tau": "× its contact time",
       "j0": "× the drives' rotor inertia (balance/whatif.py)", "kp": "× the servo's position gain",
       "kv": "× its speed gain", "td": "× its delay", "zero": "deg rms, each crank's homing residual"}


def fixes(items: list[str]) -> dict:
    out = {}
    for it in items:
        k, v = it.split("=", 1)
        if k not in FIX:
            raise SystemExit(f"--fix {k}: one of {', '.join(FIX)}")
        out[k] = float(v)
    return out


def case_of(D: float, H: float, T: float | None) -> dict:
    """The pitcher's command (host/pitch.py) for an INCOMING row: from D m out at azimuth 0, H m up."""
    if T is None:
        return {"aim": [0, 0], "height": H * 1e3}
    return {"aim": [0, 0], "height": H * 1e3, "azimuth": 0.0, "distance": D * 1e3, "time": T}


def job(args) -> dict:
    from host.returner import SPEC, target_of  # noqa: PLC0415 (in the worker: spawn)

    from .trial import run  # noqa: PLC0415
    from balance.exttrack import ExtOpt  # noqa: PLC0415
    name, inc, (d, az), seed, throws, learn, mismatch, launch, told, gates, sensor, lscale, belief = args
    gates = dict(gates)
    lvl = gates.pop("_level", False)
    fix = gates.pop("_fix", {})
    ext = None if sensor in ("today", "oracle") else ExtOpt(rig=sensor, belief=belief)
    label, D, H, T = INCOMING[inc]
    rng = np.random.default_rng([seed, inc, int(d * 10), int(az)])
    nom = BALLS[name]
    truth = replace(nom, restitution=float(nom.restitution * rng.uniform(0.95, 1.05)), mu=float(nom.mu * rng.uniform(0.5, 1.5)))
    if mismatch:  # the truth's contact time off the nominal: e(v_n)'s shape changes, not only its scale
        tau = float(np.random.default_rng([seed, inc, int(d * 10), int(az), 7]).uniform(0.6, 1.6))
        truth = replace(truth, tau=truth.tau * tau)
    cam = CameraSpec(latency=float(rng.uniform(0.01, 0.04)), noise_px=(px := float(rng.uniform(0.2, 1.0))),
                     noise_d_px=px * 5 / 3)
    level = tuple(lscale * rng.uniform(-1.5, 1.5, 2))  # drawn either way: the other draws stay paired
    zero = None
    if fix:  # the sensitivity sweep (FIX): these held, every other draw as it was
        truth = replace(truth, restitution=nom.restitution * fix.get("e", 1.0), mu=nom.mu * fix.get("mu", 1.0),
                        tau=nom.tau * fix.get("tau", 1.0))
        px = fix.get("px", CameraSpec().noise_px)
        cam = CameraSpec(latency=fix.get("latency", CameraSpec().latency), noise_px=px, noise_d_px=px * 5 / 3)
        level = tuple(np.sign(np.asarray(level)) * fix.get("level", 0.0))
        zero = np.radians(fix.get("zero", 0.0)) * np.random.default_rng([seed, inc, int(d * 10), int(az), 9]).standard_normal(6)
    c, z_b = setup()
    target = target_of(c, z_b, d * 1e3, az)
    t0 = time.time()
    try:
        m, _ = run(case_of(D, H, T), target, name, truth=truth, camera=cam, seed=seed, level=level, throws=throws, launch=launch,
                   told=told or sensor == "oracle", spec=replace(SPEC, learn=learn, level=lvl, **gates), ext=ext,
                   j0=fix.get("j0"), zero=zero, servo={k: fix[k] for k in ("kp", "kv", "td") if k in fix})
    except Exception as e:  # noqa: BLE001 — a crash is a result of the benchmark
        m = {"error": f"{type(e).__name__}: {e}"}
    return {"ball": name, "incoming": label, "d": d, "az": az, "seed": seed, "sensor": sensor, "level_true": list(level), "fix": fix, "latency": cam.latency, "px": px,
            "e": truth.restitution, "tau": truth.tau, "mu": truth.mu, "wall_s": time.time() - t0, **m}


def summary(rows: list[dict]) -> dict:
    """Per (ball, incoming, target distance): zone (planned, one contact, down within ZONE: the headline),
    planned (a strike was in force: the rest only bounced off the waiting plate), hit (within TOL), the landing error of the planned ones
    (p50, p90) against their own σ_L, what stopped the unplanned ones' plans (binding, per plan tried), the
    drives' saturation (peak load 1) and largest following error."""
    out = {}
    for key in sorted({(r["ball"], r["incoming"], r["d"]) for r in rows}):
        rs = [r for r in rows if (r["ball"], r["incoming"], r["d"]) == key]
        pl = [r for r in rs if r.get("planned") and r.get("contacts") == 1 and r.get("err") is not None]
        err = np.array([r["err"] for r in pl])
        bind: dict = {}
        for r in rs:
            if not r.get("planned"):
                for b, n in (r.get("binding") or {}).items():
                    bind[b] = bind.get(b, 0) + n
        out["|".join(map(str, key))] = {
            "n": len(rs), "zone": float(np.mean([r in pl and r["err"] <= ZONE for r in rs])),
            "planned": float(np.mean([bool(r.get("planned")) for r in rs])),
            "hit": float(np.mean([r in pl and r["err"] <= TOL for r in rs])),
            "err_p50": float(np.median(err)) if err.size else None,
            "err_p90": float(np.percentile(err, 90)) if err.size else None,
            "sigma_L": float(np.median([r["sigma_L"] for r in pl])) if pl else None,
            "binding_unplanned": bind, "load_sat": float(np.mean([(r.get("load_max") or 0) >= 0.999 for r in pl])) if pl else None,
            "follow_err_deg_max": float(max((r.get("follow_err_deg") or 0) for r in rs)),
            "errors": sum("error" in r for r in rs)}
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=4, help="machine samples per (incoming, target)")
    shard.add(ap)
    ap.add_argument("--balls", nargs="*", default=["golf", "pingpong"])
    ap.add_argument("--incoming", nargs="*", type=int, default=list(range(len(INCOMING))))
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("--throws", type=int, default=1)
    ap.add_argument("--mismatch", action="store_true", help="the truth's contact time ×U(0.6, 1.6): a model-mismatch arm")
    ap.add_argument("--launch", default=None, help="the release drawn around the command (returning/early.py PRIORS)")
    ap.add_argument("--sigma-vz", type=float, default=None, help="the plan's σ_vz gate (ReturnSpec.sigma_vz)")
    ap.add_argument("--told", action="store_true", help="the host is told the command's release (Return.expect)")
    ap.add_argument("--sensor", default="today", help="today | oracle | a balance/extcam.py preset (ext3, ext3_best, ext3_listed)")
    ap.add_argument("--zone", type=float, default=None, help="mm: aim within this of the target when it does not plan (host/retzone.py)")
    ap.add_argument("--fix", action="append", default=[], metavar="KEY=VALUE",
                    help=f"hold one draw for the sensitivity sweep: {', '.join(FIX)} (the rest at their nominal)")
    ap.add_argument("--level", action="store_true", help="the host learns the plate's level error from contacts (host/level.py)")
    ap.add_argument("--level-scale", type=float, default=1.0, help="× the hidden level error (0: a level plate; a diagnostic arm)")
    ap.add_argument("--ext-belief", default=None, choices=["command", "lagged", "encoders"], help="the plate pose the external views are read against (default: the host's own, command)")
    ap.add_argument("--no-learn", action="store_true", help="the host keeps the law's κ (the pair's control)")
    ap.add_argument("--tag", default="", help="suffix of the output's name (a run split over several lanes)")
    ap.add_argument("--summary", action="store_true", help="re-summarize bench.json (no runs)")
    a = ap.parse_args()
    if a.summary:
        b = json.loads((OUT / "bench.json").read_text())
        b["summary"] = summary(b["rows"])
        (OUT / "bench.json").write_text(json.dumps(b, default=float))
        for k, v in b["summary"].items():
            print(f"{k:32} zone {v['zone']:.2f} planned {v['planned']:.2f} hit {v['hit']:.2f} err p50 {v['err_p50']} "
                  f"p90 {v['err_p90']} σ_L {v['sigma_L']}")
        return
    out = OUT / (("bench" if a.throws == 1 else f"bench{a.throws}") + ("" if a.sensor == "today" else f"_{a.sensor}")
                 + ("" if a.level_scale == 1 else f"_lv{a.level_scale:g}") + ("_lvl" if a.level else "") + ("" if a.zone is None else f"_z{a.zone:g}") + a.tag + shard.suffix(a.shard) + ".json")
    jobs = shard.take([(b, i, tg, s, a.throws, not a.no_learn, a.mismatch, a.launch, a.told,
                        {**({} if a.sigma_vz is None else {"sigma_vz": a.sigma_vz}), **({"_level": True} if a.level else {}),
                         **({} if a.zone is None else {"zone": a.zone}),
                         **({"_fix": fixes(a.fix)} if a.fix else {})}, a.sensor,
                        a.level_scale, a.ext_belief)
                       for b in a.balls for i in a.incoming for tg in TARGETS for s in range(a.n)], a.shard)
    t0 = time.time()
    with ProcessPoolExecutor(a.workers or workers(), mp.get_context("spawn")) as ex:
        rows = []
        for r in ex.map(job, jobs, chunksize=1):
            rows.append(r)
            if len(rows) % 20 == 0:
                print(f"{len(rows)}/{len(jobs)} ({time.time() - t0:.0f} s)", flush=True)
    s = summary(rows)
    OUT.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"zone": ZONE, "tol": TOL, "throws": a.throws, "rows": rows, "summary": s}, default=float))
    for k, v in s.items():
        print(f"{k:32} zone {v['zone']:.2f} planned {v['planned']:.2f} hit {v['hit']:.2f} err p50 {v['err_p50']} "
              f"p90 {v['err_p90']} σ_L {v['sigma_L']} bind {v['binding_unplanned']}")
    print(f"-> {out} ({len(rows)} runs, {time.time() - t0:.0f} s)")


if __name__ == "__main__":
    main()
