"""RL's tilt disk certified as a region: certify_disk(sp, home, c, half, cap, own) -> {ok, theta, worst, nodes,
cells}. balance/cone.py certifies the balancer's cone (pure tilt about the ball's pivot c); a box (space/box.py) is a
product, so its corners hold the full tilt on two axes at once (box P: ~10° composite where each face is 6.9–8.8°).
Here the family is the cone with a small translation and yaw about it:
    x(θ, φ, d) = home + [d_xyz + c − R·c, roll, pitch, d_yaw],  (roll, pitch) = envelope.tilt(θ, φ),
    R = R(roll, pitch, d_yaw) (balance/kin.py pose_rotation),  0 ≤ θ ≤ Θ, φ any, |d_i| ≤ half_i,
the region's coordinates u = [x′, y′, z, roll, pitch, yaw] = [d_xyz, roll, pitch, d_yaw] (rl/coords.py, the pivot
frame), its tilt bound on the plate normal's lean θ = acos(cos roll·cos pitch) (envelope.lean; R's yaw is applied
last, so it does not lean the normal): every pose of it inside the error ball of a pose the fast wall certified.

The cover. On a cell (half-widths hθ, hφ rad, h_xyz mm, hψ rad), from the corner nearest a pose y (each corner owns
its orthant), pose(y) − pose(k) = [Δd + (R_k − R_y)·c, Δroll, Δpitch, Δψ], R a product of axis rotations, so
‖R_k − R_y‖ ≤ |Δroll| + |Δpitch| + |Δψ| (box.py's argument) and |Δroll| + |Δpitch| ≤ La·hθ + Lb·hφ (cone.py's rates
on the straight path; La, Lb grow with θ: the cell's top bounds them):
    m(pose(y) − pose(k)) ≤ |h_xyz| + (|c| + ρ)·(La·hθ + Lb·hφ + hψ)
(m: space/project.py ball_measure; cone.py's bound with the translation and yaw terms; tests/test_space_disk.py
samples it). A cell closes when its corners pass with a ball at least that (+ e, own), else it splits the side of
the largest term (DEPTH at most); a corner failing at the least ball a cell asks fails it. Θ: cone.py's search
(the lowest failing corner's θ bounds it, then certified again below, to 0.01°). half all 0 is cone.py's own run,
cell for cell (the same first grid TH0 × PH0 and splits).

The first grid's cells go out to processes (each with its own corner memo: a corner shared by two workers' cells is
checked twice, `nodes` counts it twice); the verdict does not depend on the split.

    uv run python -m space.disk [--half 1,1,1,2] [--cap 12] [--cover] [--workers n] [--out design/disk_D.json]
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import multiprocessing as mp
import os
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from balance.cone import ASSUMED, DEPTH, PH0, TH0, _rate
from balance.envelope import floor2, tilt
from balance.kin import pose_rotation

from .cores import die_with_parent, workers
from .kinematic import stop_text
from .project import LADDER, ladder
from .space import FAST

EXTRA = ("x", "y", "z", "yaw")  # the disk's other axes, in half (mm, mm, mm, deg)
OUT = Path(__file__).resolve().parent.parent / "design" / "disk_D.json"


def disk_pose(home, c, th: float, ph: float, d) -> np.ndarray:
    """The pose at θ, φ (rad) and d = (x, y, z mm, yaw deg) about pivot c (mm)."""
    roll, pitch = tilt(math.degrees(th), math.degrees(ph))
    x = np.asarray(home, float) + np.array([d[0], d[1], d[2], roll, pitch, d[3]])
    x[:3] += c - pose_rotation(roll, pitch, d[3]) @ c
    return x


def reach(h, t1: float, c, rho: float) -> float:
    """The cover's reach (mm) in a cell of half-widths h = (θ, φ rad, x, y, z mm, ψ rad) whose θ ≤ t1 (rad)."""
    la, lb = _rate(c, rho, t1)
    return la * h[0] + lb * h[1] + math.hypot(h[2], h[3], h[4]) + (float(np.linalg.norm(c)) + rho) * h[5]


class Corners:
    """Each node's (passed level ≥, failed level ≤) and its stop at a failure, checked once per level from home."""

    def __init__(self, sp, home, c):
        self.L, self.home, self.c, self.P = ladder(sp), np.asarray(home, float), np.asarray(c, float), sp.platform()
        if sp.check(self.P, self.home, FAST)["stop"]:
            raise ValueError("certify_disk: home is not on the fast wall")
        self.s0, self.got, self.stop, self.checks = self.P.save(), {}, {}, 0

    def passes(self, key, k: int) -> bool:
        ok, bad = self.got.get(key, (-1, LADDER + 1))
        if k <= ok:
            return True
        if k >= bad:
            return False
        self.P.restore(self.s0)
        self.checks += 1
        th, ph, *d = key
        stop = self.L[k].check(self.P, disk_pose(self.home, self.c, th, ph, [d[0], d[1], d[2], math.degrees(d[3])]), FAST)["stop"]
        self.got[key] = (k, bad) if stop is None else (ok, k)
        if stop is not None:
            self.stop[key] = stop_text(stop)
        return stop is None


def corners_of(lo, hi) -> list:
    return list(itertools.product(*[(a,) if a == b else (a, b) for a, b in zip(lo, hi)]))


def cells(corners: Corners, root, e: float, rho: float, own: bool, pad: float = 0.0) -> tuple[list, int]:
    """One first-grid cell (lo, hi: θ, φ rad, x, y, z mm, ψ rad) closed or split -> (failed [(lo, hi)], closed);
    cone.py _cells's loop with the extra axes; pad (mm): reach every cell adds (absorbed translation)."""
    todo, failed, closed, least = [(*root, 0)], [], 0, 1 if own else 0
    arm = float(np.linalg.norm(corners.c)) + rho
    while todo:
        lo, hi, depth = todo.pop()
        h = [(b - a) / 2 for a, b in zip(lo, hi)]
        need = (reach(h, hi[0], corners.c, rho) + pad + (e if own else 0.0)) * (1 + 1e-9)  # project.py's COVER margin
        k = max(0, math.ceil(math.log2(need / e))) if need > e else 0
        cs = corners_of(lo, hi)
        if k <= LADDER and all(corners.passes(q, k) for q in cs):
            closed += 1
        elif k > least and depth < DEPTH and all(corners.passes(q, least) for q in cs):
            la, lb = _rate(corners.c, rho, hi[0])
            terms = [la * h[0], lb * h[1], h[2], h[3], h[4], arm * h[5]]
            s = int(np.argmax(terms))
            m = (lo[s] + hi[s]) / 2
            a, b = list(hi), list(lo)
            a[s], b[s] = m, m
            todo += [(lo, tuple(a), depth + 1), (tuple(b), hi, depth + 1)]
        else:
            failed.append((lo, hi))
    return failed, closed


def first_grid(top: float, half, absorb: bool = False) -> list:
    """cone.py's first grid (θ in TH0, φ in PH0) times one cell of the extra axes (rad for yaw); absorb: the
    translation held at 0 (its half-widths are the cells' pad instead, pad())."""
    d = [*(0.0 if absorb else v for v in half[:3]), math.radians(half[3])]
    return [((top * i / TH0, 2 * math.pi * j / PH0, *(-v for v in d)), (top * (i + 1) / TH0, 2 * math.pi * (j + 1) / PH0, *d))
            for i in range(TH0) for j in range(PH0)]


def pad(half, absorb: bool) -> float:
    """--absorb's reach (mm): d enters the pose additively (x = home + [d_xyz + c − R·c, …]), so a pose of
    translation d is within |d_xyz| ≤ |half_xyz| of the d = 0 pose at its angles (m's position term); no split on it."""
    return math.hypot(*half[:3]) if absorb else 0.0


_corners: Corners | None = None  # a worker's own (coal holds the GIL: processes)
_job: tuple = ()


def _start(signature, home, c, e, rho, own, padding=0.0) -> None:
    global _corners, _job
    from twin.space import server

    die_with_parent()
    srv = server()
    if srv.signature != signature:
        raise SystemExit(f"disk: the workers' motion space is another ({srv.signature} vs {signature}): `npm run space`")
    _corners, _job = Corners(srv.space, home, c), (e, rho, own, padding)


def _run(root):
    """A first-grid cell -> (failed cells, closed, corners failing at the least ball [(key, stop)], checks)."""
    assert _corners is not None
    e, rho, own, padding = _job
    before = _corners.checks
    failed, closed = cells(_corners, root, e, rho, own, padding)
    least, bad = 1 if own else 0, {}
    for lo, hi in failed:
        for q in corners_of(lo, hi):
            if _corners.got.get(q, (0, LADDER + 1))[1] <= least:
                bad[q] = _corners.stop.get(q)
    return failed, closed, sorted(bad.items()), _corners.checks - before


def certify_disk(run, half, cap: float, absorb: bool = False) -> dict:
    """Θ: the largest lean (deg, to 0.01°) whose disk × half certifies (cone.py certify_cone's search); run(roots) ->
    [_run's result per root] in order."""
    lo, hi, top, worst, nodes, closed = 0.0, float(cap), float(cap), None, 0, 0
    while True:
        res = run(first_grid(math.radians(top), half, absorb))
        nodes += sum(r[3] for r in res)
        failed, n = [f for r in res for f in r[0]], sum(r[1] for r in res)
        if not failed:
            lo, closed = top, n
            if top == cap or hi - lo <= 0.01:
                return {"ok": top == cap, "theta": top, "worst": worst, "nodes": nodes, "cells": n}
        else:
            bad = sorted(q for r in res for q in r[2])
            if bad and (worst is None or math.degrees(bad[0][0][0]) < worst["theta"]):
                (th, ph, *d), stop = bad[0]
                worst = {"theta": math.degrees(th), "push": math.degrees(ph) % 360, "d": [*d[:3], math.degrees(d[3])],
                         "stop": stop}
            hi = min(top, math.degrees(bad[0][0][0])) if bad else top
            if hi - lo <= 0.01:
                return {"ok": False, "theta": lo, "worst": worst, "nodes": nodes, "cells": closed}
        top = floor2((lo + hi) / 2) if hi - lo > 0.02 else lo + 0.01 if lo + 0.01 < hi else lo


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--half", default="0,0,0,0", help="x′, y′, z (mm), yaw (deg) half-widths about home")
    ap.add_argument("--cap", type=float, default=12.0, help="the largest lean tried (deg)")
    ap.add_argument("--ball", default="golf", help="the pivot: this ball's (motion_space.json home.balance)")
    ap.add_argument("--cover", action="store_true", help="every pose inside a certified ball (default: its own ball)")
    ap.add_argument("--absorb", action="store_true", help="the translation as a pad on every cell's ball (pad()), not split")
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("--out", type=Path, default=OUT)
    a = ap.parse_args(argv)
    half = [float(v) for v in a.half.split(",")]
    if len(half) != 4 or min(half) < 0:
        ap.error(f"--half {a.half}: four half-widths ≥ 0 (x, y, z mm, yaw deg)")
    from .scene import ASSETS
    from twin.space import server

    srv, t0 = server(), time.time()
    ms = json.loads((ASSETS / "motion_space.json").read_text())
    if ms["signature"] != srv.signature or srv.space.err is None:
        raise SystemExit("motion_space.json is of another motion space, or has no error ball: `npm run space`")
    home, own, err = ms["home"]["pose"], not a.cover, dict(srv.space.err)
    if np.any(np.asarray(home[3:]) != 0):
        raise SystemExit(f"disk: the pivot frame turns from a level home, not {home}")
    c = [0.0, 0.0, float(ms["home"]["balance"]["balls"][a.ball]["pivot"])]
    n = workers() if a.workers is None else a.workers
    with ProcessPoolExecutor(n, mp.get_context("spawn"), initializer=_start,
                             initargs=(srv.signature, home, c, err["e"], err["rho"], own, pad(half, a.absorb))) as ex:
        r = certify_disk(lambda roots: list(ex.map(_run, roots)), half, a.cap, a.absorb)
    out = {"signature": srv.signature, "kind": "disk", "home": home, "err": err, "wall": "fast", "ladder": LADDER,
           "own": own, "frame": "pivot", "pivot": c, "ball": a.ball, "cap": a.cap,
           "half": dict(zip(EXTRA, half)), "absorb": a.absorb, **r, "seconds": round(time.time() - t0), "workers": n, "assumed": ASSUMED}
    fd, tmp = tempfile.mkstemp(dir=a.out.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(out, indent=1, ensure_ascii=False))
        os.chmod(tmp, 0o644)
        os.replace(tmp, a.out)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    print(f"Θ {r['theta']:.2f}° (ok {r['ok']}) with half {half}: worst {r['worst']} -> {a.out} ({r['nodes']} checks, "
          f"{r['cells']} cells, {out['seconds']} s, {n} workers)")
    return out


if __name__ == "__main__":
    main()
