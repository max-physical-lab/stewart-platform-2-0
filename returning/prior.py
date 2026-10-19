"""Return's early commitment: plan on the pitcher's launch prior, refine once the camera sees the ball ->
design/out/return/prior.json.

The under-plate camera sees a throw coming in below ~50° too late to plan from (docs/return.md §5: binding
"reach"). Here, within the same camera, per reach cell (ball × incoming × target, returning/reach.py) and
per sampled throw (the pitcher's command with its launch dispersion, PRIORS):
- `camera`: the planner from rest when the host's flight estimate is ready (`ready`: host/flight.py's
  filter on the throw's frames, geometric field of view, 120 fps, the camera's latency, n_min frames and
  σ_vz as host/returner.py gates them, + plan_delay), on the true flight from there: what Return does now;
- `prior`: the planner from rest LEAD_PRIOR s before the arrival on the command's own flight (the prior's
  mean), then at `ready` replanned from that plan's state on the true flight (`refined`); where it cannot
  be (no estimate in time, or no plan), the prior's strike runs blind: the true ball against the planned
  plate (its contact with the plate's plane in the cruise, within R − EDGE of the center, the law, the
  flight to the target's height), its miss combined with the plan's own σ_L (the machine's errors; it
  counts the estimate's twice: conservative): `blind`.
A sample counts as struck when the camera's or the refined plan exists (its σ_L the accuracy) or the blind
strike lands within TOL. Reported per cell: the fractions and accuracies; overall the cells struck in
≥ HIT of samples by each strategy (the achievable set's gain): camera, prior (always committed), policy
(committed per POLICY: what a host would do), either (the better of the two per cell: an oracle's bound).

    sh tools/lane.sh 12 uv run python -m returning.prior [-n 8]
"""

from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import time
from concurrent.futures import ProcessPoolExecutor
from types import SimpleNamespace

import numpy as np

from balance.ball import BALLS
from space.cores import workers

from .bench import TOL
from .plan import EDGE
from .reach import INCOMING, OUT, TARGET_AZ, TARGET_D, setup

PRIORS = {  # σ of the release: speed (relative), direction (deg, each of two axes), position (mm per axis)
    "launcher": (0.01, 0.5, 5.0),
    "hand": (0.03, 2.0, 20.0)}
LEAD_PRIOR = 0.3  # s before the arrival (or the release, if later)
POLICY = 0.1  # s: commit on the prior only when the command's own flight would be seen later than this before
# the arrival (`ready` on it, as the host would predict it at the throw); else the camera alone
HIT = 0.8  # of samples: a cell in the set
FPS, LATENCY = 120.0, 0.02


def throws(cam, z_b, ball, D, H, T, prior, n, rng) -> list[tuple]:
    """[(t, p mm, v mm/s)]: the command's own flight first, then n drawn from the prior."""
    from catching.flight import fly  # noqa: PLC0415
    from host import launch  # noqa: PLC0415
    top = cam.center + [0, 0, z_b + cam.plate_top]
    aim = top + [0, 0, ball.radius * 1e3]
    hand = aim + [D * 1e3, 0, H * 1e3]
    v0 = np.zeros(3) if T is None else launch.solve(hand * 1e-3, aim * 1e-3, "time", T, ball)[0]
    out = []
    for k in range(n + 1):
        h, v = hand.copy(), np.array(v0, float)
        if k:
            sv, sa, sp = PRIORS[prior]
            h = h + rng.normal(0, sp, 3)
            sp_ = np.linalg.norm(v)
            if sp_ > 1e-9:
                u = v / sp_
                e1 = np.cross(u, [0, 0, 1.0])
                e1 = e1 / np.linalg.norm(e1) if np.linalg.norm(e1) > 1e-9 else np.array([1.0, 0, 0])
                e2 = np.cross(u, e1)
                d = u + np.radians(sa) * (rng.normal() * e1 + rng.normal() * e2)
                v = d / np.linalg.norm(d) * sp_ * (1 + sv * rng.normal())
            else:  # a drop: the hand's release speed is its only error
                v = rng.normal(0, sv * 1e3, 3) * 1e-3
        t, p, vv = fly(h * 1e-3, v, ball, dt=1e-3, t_max=3.0, z_stop=(top[2] - 200) * 1e-3)
        out.append((t, p[:, 0] * 1e3, vv[:, 0] * 1e3))
    return out


def ready(cam, ball, t, p, rng, spec) -> float | None:
    """When the host's estimate passes its gates (host/flight.py on the camera's frames), + plan_delay."""
    from host.flight import Flight  # noqa: PLC0415
    f = Flight(cam, ball, lambda _t: (-np.inf, 0.0))
    R = np.eye(3)
    for te in np.arange(0.0, t[-1], 1 / FPS):
        q = np.array([np.interp(te, t, p[:, i]) for i in range(3)])
        if q[2] < cam.center[2] + 30 + cam.plate_top + ball.radius * 1e3:
            return None  # at the plate
        px = cam.project(q, R)
        if not cam.in_image(px):
            continue
        d = cam.diameter(q, R, ball.radius * 1e3, px)
        f.frame(SimpleNamespace(t=te, px=px + rng.normal(0, 0.6, 2), d_px=d + rng.normal(0, 1.0)), R)
        est = f.at(te)
        if est["ok"] and est["n"] >= spec.n_min and est["sigma_vz"] <= spec.sigma_vz:
            return te + LATENCY + spec.plan_delay
    return None


def plan_at(pl, t, p, v, t_in, start=None):
    from catching.traj import Path  # noqa: PLC0415
    e = max(0, int(np.searchsorted(t, t_in)) - 1)
    if start is None:
        start = tuple(Path(0.0, t[e]).cruise(t_in) for _ in range(3))
    return pl.plan(t_in, start, t[e], p[e], v[e])


def blind(pl, st, t, p, v, target) -> float | None:
    """The landing error (mm) of the strike `st` met by the true flight (t, p, v), or None (no contact)."""
    from . import nbfly  # noqa: PLC0415
    from .limits import geometry  # noqa: PLC0415
    from .strike import strike  # noqa: PLC0415
    from catching.oracle import WINDOW  # noqa: PLC0415
    ts = np.arange(st.t_c - WINDOW / 2, st.t_c + WINDOW / 2, 2e-4)
    a, b, s = (np.array([q.at(x) for x in ts]) for q in (st.a, st.b, st.s))
    n, O = geometry(pl.center, pl.z_b, a, b, s, pl.top)
    P = np.stack([np.interp(ts, t, p[:, i]) for i in range(3)], -1)
    gap = ((P - O) * n).sum(-1) - pl.r
    k = np.flatnonzero(gap <= 0)
    if not k.size or k[0] == 0:
        return None  # no contact in the cruise (or already through the plate at its start)
    i = k[0]
    off = P[i] - pl.r * n[i] - O[i]
    if np.linalg.norm(off) > pl.radius - 25.0:
        return None
    vi = np.array([np.interp(ts[i], t, v[:, j]) for j in range(3)])
    u = st.s.at(ts[i], 1)
    out = strike(vi[None] * 1e-3, np.zeros((1, 3)), n[i][None], np.array([u * 1e-3]), pl.law, pl.ball)
    x = nbfly.track(P[i] * 1e-3, out["v"][0], out["w"][0], pl.cd, pl.cl, 2e-3, 1500) * 1e3
    z = x[:, 2]
    j = np.flatnonzero((z[1:] < target[2]) & (z[:-1] >= target[2]) & (x[1:, 5] < 0))
    if not j.size:
        return None
    j = j[0]
    w = (z[j] - target[2]) / (z[j] - z[j + 1])
    land = x[j, :2] + w * (x[j + 1, :2] - x[j, :2])
    return float(np.hypot(*(land - target[:2])))


def job(args) -> dict:
    from catching.oracle import path_until  # noqa: PLC0415
    from host.returner import SPEC  # noqa: PLC0415

    from .plan import Planner  # noqa: PLC0415
    from .strike import law  # noqa: PLC0415
    name, inc, prior, n = args
    ball = BALLS[name]
    cam, z_b = setup()
    top = cam.center + [0, 0, z_b + cam.plate_top]
    label, D, H, T = INCOMING[inc]
    rng = np.random.default_rng([inc, len(name), len(prior)])
    fl = throws(cam, z_b, ball, D, H, T, prior, n, rng)
    t_arr, on = [], []
    for t, p, v in fl:
        k = int(np.argmax((p[:, 2] - ball.radius * 1e3 <= top[2]) & (v[:, 2] < 0)))
        t_arr.append(t[k])
        on.append(bool(np.hypot(*(p[k, :2] - cam.center[:2])) < 140.0 - EDGE))
    rd = [ready(cam, ball, t, p, rng, SPEC) for t, p, _ in fl[1:]]
    r0 = ready(cam, ball, fl[0][0], fl[0][1], np.random.default_rng(0), SPEC)  # the command's own: the policy's
    t0 = max(0.0, t_arr[0] - LEAD_PRIOR)
    cells = []
    for d in TARGET_D:
        row = []
        for az in np.arange(0, 360, TARGET_AZ):
            tg = top + [d * 1e3 * np.cos(np.radians(az)), d * 1e3 * np.sin(np.radians(az)), 0]
            pl = Planner(ball, law(ball), tg, cam.center, cam.plate_top, 140.0)
            P0, info0 = plan_at(pl, fl[0][0], fl[0][1], fl[0][2], t0)
            c = {"cam": [], "ref": [], "blind": [], "prior_ok": P0 is not None,
                 "prior_sigma": None if P0 is None else P0.sigma_L, "binding": info0.get("binding")}
            for (t, p, v), r in zip(fl[1:], rd, strict=True):
                cs = None if r is None else plan_at(pl, t, p, v, r)[0]
                c["cam"].append(None if cs is None else cs.sigma_L)
                rs = bl = None
                if P0 is not None:
                    if r is not None and r <= t0:
                        rs = cs  # seen before the prior's commitment: the camera's plan
                    elif r is not None and r < P0.t_c - 0.03:
                        rs = plan_at(pl, t, p, v, r, tuple(path_until(q, r) for q in (P0.a, P0.b, P0.s)))[0]
                    if rs is None and (bl := blind(pl, P0, t, p, v, tg)) is not None:
                        bl = float(np.hypot(bl, P0.sigma_L))  # + the machine's own errors (σ_L: conservative)
                c["ref"].append(None if rs is None else rs.sigma_L)
                c["blind"].append(bl)
            row.append(c)
        cells.append(row)
    return {"ball": name, "incoming": label, "prior": prior, "lead_prior": float(t_arr[0] - t0),
            "commit": bool(r0 is None or t_arr[0] - r0 < POLICY),
            "on_plate": on[1:], "ready_lead": [None if r is None else float(ta - r) for r, ta in zip(rd, t_arr[1:], strict=True)],
            "cells": cells}


def score(c, on) -> tuple[float, float]:
    """Of the throws coming down on the plate (`on`: the pitcher's own misses are not Return's): (fraction
    struck by the camera alone, fraction struck by prior + refine / blind)."""
    if not any(on):
        return 0.0, 0.0
    cam = np.mean([x is not None for x, o in zip(c["cam"], on, strict=True) if o])
    pri = np.mean([(r is not None) or (b is not None and b <= TOL)
                   for r, b, o in zip(c["ref"], c["blind"], on, strict=True) if o])
    return float(cam), float(pri)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--balls", nargs="*", default=["golf", "pingpong"])
    ap.add_argument("--priors", nargs="*", default=list(PRIORS))
    ap.add_argument("-n", type=int, default=8, help="throws drawn per incoming")
    a = ap.parse_args()
    t0 = time.time()
    jobs = [(b, i, pr, a.n) for b in a.balls for i in range(len(INCOMING)) for pr in a.priors]
    with ProcessPoolExecutor(min(workers(), len(jobs)), mp.get_context("spawn")) as ex:
        rows = list(ex.map(job, jobs))
    tot = {}
    for r in rows:
        sc = np.array([score(c, r["on_plate"]) for row in r["cells"] for c in row])
        r["count"] = {"cells": len(sc), "camera": int((sc[:, 0] >= HIT).sum()), "prior": int((sc[:, 1] >= HIT).sum()),
                      "either": int((sc.max(1) >= HIT).sum()),
                      "policy": int((sc[:, 1 if r["commit"] else 0] >= HIT).sum())}
        r["mean"] = {"camera": float(sc[:, 0].mean()), "prior": float(sc[:, 1].mean())}  # struck, over cells
        k = tot.setdefault(r["prior"], {"cells": 0, "camera": 0, "prior": 0, "either": 0, "policy": 0})
        for x in k:
            k[x] += r["count"][x]
        rl = [x for x in r["ready_lead"] if x is not None]
        print(f"{r['ball']:9} {r['incoming']:12} {r['prior']:8} ready lead {np.median(rl) if rl else float('nan'):.3f} s "
              f"({len(rl)}/{len(r['ready_lead'])}): camera {r['count']['camera']:3} prior {r['count']['prior']:3} "
              f"either {r['count']['either']:3} policy {r['count']['policy']:3} (commit {r['commit']}); on plate {sum(r['on_plate'])}/{len(r['on_plate'])}, struck "
              f"{r['mean']['camera']:.2f} -> {r['mean']['prior']:.2f}", flush=True)
    print(tot)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "prior.json").write_text(json.dumps({"priors": PRIORS, "lead_prior": LEAD_PRIOR, "hit": HIT, "tol": TOL,
                                                "rows": rows, "total": tot}, default=float))
    print(f"-> {OUT / 'prior.json'} ({time.time() - t0:.0f} s)")


if __name__ == "__main__":
    main()
