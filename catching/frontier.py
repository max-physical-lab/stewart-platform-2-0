"""Catch's frontier over the ball's initial position (docs/catching-frontier.md).

Catch's one parameter is where the ball starts: let go at rest at (r, φ)
from the plate's center (plate frame mm, φ from +x) and h mm above the plate
top. Each point runs n trials on the simulated machine (catching/trial.py: the
host alone sees the ball), each a draw of what the host does not choose:
the machine (drive and G474 clocks, USB: the seed), the camera (latency
10–40 ms, noise 0.2–1.0 px), the hidden level error (±1.5° each), the ball's
e ±0.05, μ ±50 %, Cd ±20 % (as catching/gates.py). A point's numbers: the
share caught (a trial past the drives' limits is lost: catching/trial.py limits), and over the caught:
time to rest, peak plate tilt, peak impulse on the ball (catching/trial.py quality), touches, landing
speed; over all, the limits broken and the peak motor speed and following error.

`--variant` swaps what the host is (catching/variants.py: today's planner,
the improved ones, and the ablations that relax one limit each to find what
binds); every variant runs the same draws (the seed is the point's and the
trial's), so their differences are the planner's, not the dice's.

    uv run python -m catching.frontier [--ball golf pingpong] [--h 30 100 …] [--r 0 40 …] [--phi 0 30]
        [-n 8] [--variant default] [-j N] [-o design/out/catching]
"""

from __future__ import annotations

import argparse
import json
import math
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np

from balance.ball import BALLS
from balance.montecarlo import LEVEL
from balance.sensor import CameraSpec
from host.catchspec import CatchSpec
from space.cores import count, workers

from .trial import run
from .variants import VARIANTS
from .worlderr import WorldErr

H = [30.0, 100.0, 300.0, 1000.0, 2000.0, 4000.0]  # mm above the plate top
R = [0.0, 40.0, 80.0, 100.0, 120.0]  # mm from the center
PHI = [0.0, 30.0]  # deg: the legs repeat every 120° and mirror, so 0–60° covers the plate
DURATION = 4.0  # s after the release: an off-center ball rolls home under Balance


def draw(rng: np.random.Generator) -> dict:
    """What the host does not choose (catching/gates.py's ranges)."""
    noise = float(rng.uniform(0.2, 1.0))
    return {"de": float(rng.uniform(-0.05, 0.05)), "mu": float(rng.uniform(0.5, 1.5)),
            "cd": float(rng.uniform(0.8, 1.2)), "latency": float(rng.uniform(0.010, 0.040)),
            "noise_px": noise, "level": rng.uniform(-LEVEL, LEVEL, 2).round(3).tolist()}


def jobs(balls, hs, rs, phis, n: int, seed: int) -> list[dict]:
    out = []
    for ball in balls:
        for h in hs:
            for r in rs:
                for phi in phis if r > 0 else phis[:1]:
                    rng = np.random.default_rng([seed, sorted(BALLS).index(ball), int(h), int(r), int(phi)])
                    for i in range(n):
                        out.append({"ball": ball, "h": h, "r": r, "phi": phi, "i": i,
                                    "seed": int(rng.integers(2 ** 31)), **draw(rng)})
    return out


def release(c: dict) -> dict:
    """The release: dropped at (r, φ), or thrown (c["vh"] mm/s sideways, at c["psi"]° from the outward radial: 180
    inbound, 90 tangential) from where a drag-free flight of the fall's time √(2h/g) lands it at (r, φ)."""
    a = math.radians(c["phi"])
    land = np.array([c["r"] * math.cos(a), c["r"] * math.sin(a)])
    vh = c.get("vh", 0.0)
    if not vh:
        return {"xy": land.tolist(), "height": c["h"], "v": [0.0, 0.0, 0.0]}
    d = a + math.radians(c.get("psi", 180.0))
    v = vh * np.array([math.cos(d), math.sin(d)])
    return {"xy": (land - v * math.sqrt(2 * c["h"] / 9810.0)).tolist(), "height": c["h"], "v": [*v.tolist(), 0.0]}


def trial(job, on_step=None) -> dict:
    """One draw `c` of a point under `variant` (c["hold"]: s the ball is held in view before it is let go; on_step:
    catching/trial.py run's, the one builder catching/trace.py shares)."""
    variant, c = job
    t_wall = time.perf_counter()
    watch = None
    if c.get("ceiling"):  # catching/ceiling.py: the tilt caps lifted for this process, the plant's contacts and joint limits counted
        from .ceiling import Watch, apply

        apply(c["ceiling"])
        watch = Watch(on_step)
        on_step = watch
    v = VARIANTS[variant]()
    b = BALLS[c["ball"]]
    truth = replace(b, restitution=b.restitution + c["de"], mu=b.mu * c["mu"], cd=b.cd * c["cd"])
    cam = CameraSpec(latency=c["latency"], noise_px=c["noise_px"], noise_d_px=c["noise_px"])
    case = release(c)
    try:
        m, _ = run(case, c["ball"], truth, cam, spec=replace(CatchSpec(), **c.get("spec", {})), seed=c["seed"],
                   level=tuple(c["level"]), duration=DURATION, catch=v.catch, hold=c.get("hold", 0.0), ext=v.ext,
                   told=v.told, on_step=on_step, planner=c.get("planner", "tick"),
                   world=WorldErr(**c.get("world", {})))
    except (ValueError, RuntimeError) as e:  # a failed trial is a lost ball, not a dead run
        m = {"lost": True, "error": f"{type(e).__name__}: {e}"}
    return {**c, **m, "wall_s": round(time.perf_counter() - t_wall, 2), **(watch.result() if watch else {})}


def summary(trials: list[dict]) -> list[dict]:
    """Per point: the share caught; over the caught, the median and worst of the quality numbers."""
    points: dict = {}
    for t in trials:
        points.setdefault((t["ball"], t["h"], t["r"], t["phi"]), []).append(t)
    out = []
    for (ball, h, r, phi), ts in sorted(points.items()):
        ok = [t for t in ts if not t["lost"]]
        row = {"ball": ball, "h": h, "r": r, "phi": phi, "n": len(ts), "caught": len(ok),
               "errors": sum("error" in t for t in ts), "violated": sum(bool(t.get("violated")) for t in ts),
               "rpm_max": max((t.get("rpm_max", 0.0) for t in ts), default=0.0),
               "follow_max": max((t.get("follow_err_deg", 0.0) for t in ts), default=0.0)}
        for key in ("rest", "tilt_max", "impulse_max", "touches", "land_v_rel", "hop", "follow_err_deg"):
            vals = [t.get(key) for t in ok]
            got = [float(x) for x in vals if x is not None]
            row[key] = None if not got else {"med": float(np.median(got)), "max": max(got),
                                              "missing": len(vals) - len(got)}
        out.append(row)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--ball", nargs="+", default=["golf", "pingpong"], choices=sorted(BALLS))
    ap.add_argument("--h", type=float, nargs="+", default=H)
    ap.add_argument("--r", type=float, nargs="+", default=R)
    ap.add_argument("--phi", type=float, nargs="+", default=PHI)
    ap.add_argument("-n", type=int, default=8)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--variant", default="default", choices=sorted(VARIANTS))
    ap.add_argument("--hold", type=float, default=0.0, help="s the ball is held in view where it starts first")
    ap.add_argument("--level-scale", type=float, default=1.0,
                    help="the hidden level error drawn × this (the world's, not the host's: 0 = a level machine)")
    ap.add_argument("--planner", default="tick", choices=("tick", "proc", "model"),
                    help="where the plans are made (catching/offtick.py; not tick: each worker process starts a planner "
                         "process too, ~0.1 GB peak (no plant): a lane's per-process GB covers it, count -j as before)")
    ap.add_argument("--vh", type=float, default=0.0, help="mm/s: thrown sideways (release)")
    ap.add_argument("--psi", type=float, default=180.0, help="deg from the outward radial at (r, φ): 180 inbound, 90 tangential")
    ap.add_argument("--world", type=WorldErr.parse, default=WorldErr(),
                    help="the real machine's calibration errors, e.g. j0=2,zero=0.5,z=1,cam_mm=2,cam_deg=0.5 (catching/worlderr.py)")
    ap.add_argument("--spec", type=lambda s: {k: float(v) for k, v in (p.split("=") for p in s.split(",") if p)},
                    default={}, help="Catch's parameters off their defaults, e.g. glide_tilt=12 (host/catchspec.py)")
    ap.add_argument("--latency", type=float, default=None, help="s: every trial's camera latency (not drawn 10–40 ms)")
    ap.add_argument("--de-scale", type=float, default=1.0, help="the ball's drawn e error (±0.05) × this")
    ap.add_argument("--ceiling", default=None, help="the tilt caps lifted (a screen, not certified: catching/ceiling.py), e.g. t18m4h18")
    ap.add_argument("--shard", default="0/1", help="i/k: this run's every k-th trial from the i-th (outputs merge in compare)")
    ap.add_argument("-j", "--workers", dest="j", type=count, default=None, help="worker processes (default: space/cores.py)")
    ap.add_argument("-o", "--out", type=Path, default=Path("design/out/catching"))
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    i, k = map(int, a.shard.split("/"))
    over = {"hold": a.hold, "planner": a.planner, **({"vh": a.vh, "psi": a.psi} if a.vh else {}),
            **({"world": asdict(a.world)} if a.world != WorldErr() else {}),
            **({"latency": a.latency} if a.latency is not None else {}), **({"spec": a.spec} if a.spec else {}),
            **({"ceiling": a.ceiling} if a.ceiling else {})}
    todo = [{**c, "level": [a.level_scale * x for x in c["level"]], "de": a.de_scale * c["de"], **over}
            for c in jobs(a.ball, a.h, a.r, a.phi, a.n, a.seed)[i::k]]
    with ProcessPoolExecutor(a.j or workers()) as ex:
        trials = list(ex.map(trial, [(a.variant, c) for c in todo], chunksize=1))
    rows = summary(trials)
    for row in rows:
        rest = row["rest"]["med"] if row["rest"] else float("nan")
        print(f"{row['ball']:8} h {row['h']:6.0f} r {row['r']:5.0f} φ {row['phi']:3.0f}: "
              f"{row['caught']}/{row['n']} rest {rest:.2f} s", flush=True)
    name = a.variant + (f"-vh{a.vh:g}p{a.psi:g}" if a.vh else "") + (f"-{a.planner}" if a.planner != "tick" else "") + (f"-hold{a.hold:g}" if a.hold else "") + (f"-lv{a.level_scale:g}" if a.level_scale != 1 else "") + a.world.tag()
    name += "".join(f"-{k}{v:g}" for k, v in a.spec.items()) + (f"-ceil{a.ceiling}" if a.ceiling else "")
    name += (f"-lat{a.latency * 1e3:g}" if a.latency is not None else "") + (f"-de{a.de_scale:g}" if a.de_scale != 1 else "")
    path = a.out / f"frontier-{name}{f'.{i}of{k}' if k > 1 else ''}.json"
    path.write_text(json.dumps({"variant": a.variant, "seed": a.seed, "hold": a.hold, "level_scale": a.level_scale,
                                "shard": [i, k], "points": rows,
                                "trials": trials}, indent=1))
    print(f"-> {path}")


if __name__ == "__main__":
    main()
