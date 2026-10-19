"""Return's wait pose: would another place to wait strike what home can't? -> design/out/return/wait.json.

The Monte Carlo's runs with no strike (returning/bench.py: they only bounced off the waiting plate) are
either throws outside the achievable set (returning/reach.py: the planner on the true flight at LEAD) or
the camera's late sighting (binding "reach"). Here, per reach cell (ball × incoming × target), the planner
starts from every wait pose of WAITS (tilt components a, b deg toward φ_w by θ_w, stroke s_w mm; on the
sheets, held, as home is) and returns to it:
- `home`: the cells struck from home (reach.json's);
- `oracle`: those struck from the best wait of each cell (the throw known before it is thrown: a bound);
- `rule`: one wait per target (known before the throw: the control page's), the one striking the most
  incoming of both balls.
Only the prep and the way back depend on the wait (strike, edge, tilt: the contact's own) — a cell whose
strike itself does not fit stays out whatever the wait.

    sh tools/lane.sh 16 uv run python -m returning.wait
"""

from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from balance.ball import BALLS
from space.cores import workers

from .reach import INCOMING, LEAD, OUT, TARGET_AZ, TARGET_D, incoming, one, setup

WAITS = [(0.0, 0.0)] + [(th, ph) for th in (4.0, 8.0, 12.0) for ph in range(0, 360, 45)]  # (θ_w, φ_w) deg
S_WAIT = (-20.0, 0.0, 20.0)  # mm


def waits() -> list[tuple[float, float, float]]:
    return [(th * np.cos(np.radians(ph)), th * np.sin(np.radians(ph)), s) for th, ph in WAITS for s in S_WAIT]


def job(args) -> dict:
    from .plan import Planner  # noqa: PLC0415
    from .strike import law  # noqa: PLC0415
    name, inc = args
    ball = BALLS[name]
    cam, z_b = setup()
    top = cam.center + [0, 0, z_b + cam.plate_top]
    _, D, H, T = INCOMING[inc]
    t, p, v = incoming(cam, z_b, ball, D, H, T)
    W = waits()
    ok = np.zeros((len(TARGET_D), int(360 / TARGET_AZ), len(W)), bool)
    sig = np.full(ok.shape, np.nan)
    bind: dict = {}
    pl = Planner(ball, law(ball), top, cam.center, cam.plate_top, 140.0)
    for i, d in enumerate(TARGET_D):
        for j in range(ok.shape[1]):
            a = np.radians(j * TARGET_AZ)
            pl.T = top + [d * 1e3 * np.cos(a), d * 1e3 * np.sin(a), 0]
            for k, w in enumerate(W):
                pl.wait = w
                st, info = one(pl, t, p, v, top[2], LEAD, wait=w)
                ok[i, j, k] = st is not None
                if st is not None:
                    sig[i, j, k] = st["sigma"]
                elif k == 0:
                    bind[info.get("binding")] = bind.get(info.get("binding"), 0) + 1
                if k == 0 and info.get("binding") in ("strike", "edge", "tilt"):
                    break  # the strike itself does not fit: no wait helps
    return {"ball": name, "incoming": INCOMING[inc][0], "ok": ok.tolist(), "sigma": np.round(sig, 1).tolist(),
            "binding_home": bind}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--balls", nargs="*", default=["golf", "pingpong"])
    a = ap.parse_args()
    t0 = time.time()
    jobs = [(b, i) for b in a.balls for i in range(len(INCOMING))]
    with ProcessPoolExecutor(min(workers(), len(jobs)), mp.get_context("spawn")) as ex:
        rows = list(ex.map(job, jobs))
    ok = np.array([r["ok"] for r in rows])  # (ball·incoming, d, az, wait)
    home, oracle = ok[..., 0], ok.any(-1)
    per = ok.sum(0).sum(0).sum(0)  # rule: per target, the wait striking the most (ball, incoming)
    best = ok.sum(0).argmax(-1)  # (d, az)
    rule = np.take_along_axis(ok, np.broadcast_to(best[None, ..., None], ok.shape[:3] + (1,)), -1)[..., 0]
    W = waits()
    res = {"waits": W, "lead": LEAD, "rows": rows, "rule_wait": [[W[k] for k in r] for r in best.tolist()],
           "count": {"cells": int(home.size), "home": int(home.sum()), "rule": int(rule.sum()),
                     "oracle": int(oracle.sum()), "per_wait": per.tolist()}}
    for r, h, ru, o in zip(rows, home, rule, oracle, strict=True):
        r["count"] = {"home": int(h.sum()), "rule": int(ru.sum()), "oracle": int(o.sum())}
        print(f"{r['ball']:9} {r['incoming']:12} home {h.sum():3} rule {ru.sum():3} oracle {o.sum():3}  "
              f"home binding {r['binding_home']}")
    print(res["count"])
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "wait.json").write_text(json.dumps(res, default=float))
    print(f"-> {OUT / 'wait.json'} ({time.time() - t0:.0f} s)")


if __name__ == "__main__":
    main()
