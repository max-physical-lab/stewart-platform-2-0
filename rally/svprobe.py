"""The serve strike's incoming estimate at 2 px (docs/rally.md §4.12): first-strike vz error per seed under noise variants.

    sh tools/lane.sh -m 1.4 1 uv run python -m rally.svprobe 2100 40 [--oracle] [k=v …]

`--lead`: the first look, the first plan and the strike per seed (the time to plan against the fall; the drop is
`rally.trial.SERVE` mm, `--set rally.trial.SERVE=400` for a lower one); `--oracle`: the filter's noise learner primed with
the camera's true px and diameter noise (the bound on what knowing the noise early gives).
"""

from __future__ import annotations

import argparse
import importlib
from dataclasses import replace

import numpy as np

from balance.wall import Wall
from host import wallearn
from host.rallier import RSPEC

from . import draw, trial
from .bench import AZ, D, H
from .orbit import Setup


def prime(rally, px: float, d: float) -> None:
    nz = rally.flight.noise
    nz.n_min = 1
    for _ in range(8):
        nz.s_px.extend((px * px * 70 * wallearn.CHI1_MED,) * 2)
        nz.s_d.append(d * d * 70 * wallearn.CHI1_MED)
    nz._refresh()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("seed0", type=int)
    ap.add_argument("n", type=int)
    ap.add_argument("kv", nargs="*")
    ap.add_argument("--oracle", action="store_true")
    ap.add_argument("--hits", type=int, default=1)
    ap.add_argument("--px", type=float, default=2.0)
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--lead", action="store_true", help="per seed: the first look, the first plan, the strike (s) and the est's n at the first plan")
    ap.add_argument("--set", action="append", default=[], metavar="MODULE.ATTR=VALUE", help="a module constant (an experiment)")
    a = ap.parse_args()
    for it in a.set:
        target, value = it.split("=", 1)
        mod, attr = target.rsplit(".", 1)
        setattr(importlib.import_module(mod), attr, float(value))
    spec, over = {}, {"px": a.px}
    for it in a.kv:
        k, v = it.split("=", 1)
        (over if k in draw.OVER else spec)[k] = float(v)
    orig = trial.setup
    rows, times, leads = [], {}, []
    for seed in range(a.seed0, a.seed0 + a.n):
        wall = Wall(distance=D, azimuth=AZ)
        truth, cam, level, tw, serve = draw.ball_camera(seed, {}, wall)
        tw, world = draw.machine(seed, {}, tw, True)
        cam, tw, world = draw.over(seed, over, cam, tw, world, wall)

        def hooked(*args, _c=cam, **kw):
            p, runner, rally = orig(*args, **kw)
            if a.oracle:
                prime(rally, _c.noise_px, _c.noise_px * 5 / 3)
            if a.lead:
                times.clear()
                plan = rally._plan

                def spy(now, _plan=plan, _r=rally):
                    est = _r.flight.at(now)
                    times.setdefault("look", now) if est.get("ok") else None
                    had = _r.strike is not None or _r.pending is not None
                    _plan(now)
                    if not had and (_r.strike is not None or _r.pending is not None):
                        times.setdefault("plan", now)
                        times.setdefault("n", est.get("n"))
                    times["rally"] = _r

                rally._plan = spy
            return p, runner, rally

        trial.setup = hooked
        try:
            out, _ = trial.run(Setup(wall, H), truth=truth, wall=tw, camera=cam, spec=replace(RSPEC, **spec), seed=seed,
                               level=level, serve_xy=serve, max_hits=a.hits, planner="tick", world=world)
        finally:
            trial.setup = orig
        if a.verbose:
            print({k: out.get(k) for k in ("rest", "inflated", "snapped", "unseeded", "phantom", "binding", "fallback", "faults")})
        if a.lead and times.get("look") is not None and times.get("plan") is not None and times["rally"].past:
            tc = times["rally"].past[0].t_c
            leads.append((times["plan"] - times["look"], tc - times["plan"], tc - times["look"], times["n"]))
            print(f"  look->plan {leads[-1][0]:.3f} s  plan->strike {leads[-1][1]:.3f} s  fall {leads[-1][2]:.3f} s  n {leads[-1][3]}")
        e = (out["per_hit"][0].get("est") if out["per_hit"] else None) or {}
        rows.append((seed, e.get("vz", np.nan), out["hits"], out["end"]))
        print(seed, f"{e.get('vz', float('nan')):7.1f}", out["hits"], out["end"], flush=True)
    v = np.array([r[1] for r in rows])
    v = v[np.isfinite(v)]
    fails = sum(r[3] not in ("cap",) for r in rows)
    if not len(v):
        print(f"n 0 (no first strike in {len(rows)} seeds) fails {fails}")
        return
    print(f"n {len(v)} vz rms {np.sqrt((v ** 2).mean()):.1f} |vz| p50/p90/p99/max {np.round(np.percentile(abs(v), [50, 90, 99, 100]))} "
          f">100: {(abs(v) > 100).sum()} fails {sum(r[3] not in ('cap',) for r in rows)}")
    if leads:
        L = np.array(leads, float)
        q = lambda c: " ".join(f"{x:.3f}" for x in np.percentile(L[:, c], [10, 50, 90]))  # noqa: E731
        print(f"lead p10/p50/p90  look->plan {q(0)} | plan->strike {q(1)} | fall {q(2)} | n at plan p50 {np.median(L[:, 3]):.0f} (seeds {len(L)})")


if __name__ == "__main__":
    main()
