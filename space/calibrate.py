"""KAPPA (space/nbfall.py rest) from sampled data: along the motion space's
certified paths (and lines toward extra poses and past the tasks' ends,
as far as the IK goes: where a looser bound would reach), the real error ball sampled (space/oracle.py ball) against each
quantity's second-order model from the 27 states and its own sources'
ratio (space/error.py ratios):
  joint  each joint's swing |Δq| (rad; ratio: its own and those upstream)
  reach  each reach residual's change (space/reach.py; its sources')
  body   each body's bounding-box corners' travel (mm; crank … fork: the
         joints between the frame and it; the plate and the mounts rigid)
A quantity whose sampled change exceeds its slope plus curvature's share
and the geometric series past it needs the fitted form, rest's
max(1, 2·KAPPA·r): the least KAPPA that covers it is (need − quad)/(2r·G),
G the geometric series. Poses whose ball leaves the IK somewhere are
skipped (the slack stops them: reach). Sampled, not proven.

    uv run python -m space.calibrate [tasks.json] [--extra balance/carried.json] [--beyond 1.5] [--n 100]
                                     [--step 5] [--workers N]
"""

from __future__ import annotations

import argparse
import json
import math
import multiprocessing as mp
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from . import nbfall, reach
from .collide import Collider
from .error import ERR, curves, ratios, states
from .kin import wrap
from .oracle import STEP, WALK, ball
from .pipeline import TASKS, default_workers
from .platform import Platform
from .scene import ASSETS, load_scene

CLASSES = ("joint", "reach", "body")
_w = None


class _Worker:
    def __init__(self, err):
        scene = load_scene()
        self.C, self.err, self.rig = Collider(scene), err, scene.rig
        slots = sorted({int(s) for s in self.C.slot if 0 < s < 38})  # the plate, the legs' bodies (the frame stays)
        self.slots = np.array(slots)
        self.corners = np.empty((len(slots), 8, 3))
        for n, s in enumerate(slots):
            V = np.concatenate([p["V"] for p, x in zip(self.C.parts, self.C.slot) if x == s])
            lo, hi = V.min(0), V.max(0)
            self.corners[n] = [[(hi if m >> a & 1 else lo)[a] for a in range(3)] for m in range(8)]

    def _places(self, reps) -> np.ndarray:
        """The corners per state -> states×bodies×8×3."""
        out = np.empty((len(reps), len(self.slots), 8, 3))
        for i, r in enumerate(reps):
            st = self.C.placement.pose_state(r)
            R, t = st.R[self.slots], st.t[self.slots]
            out[i] = np.einsum("bij,bcj->bci", R, self.corners) + t[:, None]
        return out

    def sample(self, P, r0, n, seed):
        """At P's pose (r0 its report) -> {class: rows lin, quad, ratio, need, leg, which} or None (the ball leaves the IK)."""
        pose, err = P.last(), self.err
        X = states(pose, P.center, err)
        S = ball(pose, P.center, err, n, seed)[0]
        b27, bs = P.solve_many(X), P.solve_many(S)
        if not all(r.ok for r in b27) or not all(r.ok for r in bs):
            return None
        q0 = P.last_q()
        d27 = wrap(np.stack([r.q for r in b27]) - q0)
        ds = np.abs(wrap(np.stack([r.q for r in bs]) - q0)).max(0)
        c = curves(np.zeros_like(q0), d27)
        k = ratios(c, d27, err)
        legs, which = np.indices((6, 6))
        out = {"joint": (c[..., 0], c[..., 1], k["joint"], ds - c[..., 0], legs, which)}
        x0, x27, xs = reach.residuals(P, pose[None])[0], reach.residuals(P, X), reach.residuals(P, S)
        cr = curves(x0, x27)
        legs, which = np.indices((6, 3))
        out["reach"] = (cr[..., 0], cr[..., 1], k["reach"], np.abs(xs - x0).max(0) - cr[..., 0], legs, which)
        p0, p27, ps = self._places([r0])[0], self._places(b27), self._places(bs)
        f = np.ascontiguousarray(np.concatenate([p0[None], p27]).reshape(nbfall.NS, -1, 3).transpose(1, 0, 2))
        g, h = np.empty((6, 3)), np.empty((6, 3))
        ab = np.array([nbfall.curve3(f[m], g, h) for m in range(len(f))]).reshape(len(self.slots), 8, 3)
        lin, quad = np.maximum(ab[..., 0], ab[..., 1]), ab[..., 2]
        leg, body = (self.slots - 2) // 6, (self.slots - 2) % 6
        rr = np.where(self.slots >= 2, k["body"][np.maximum(leg, 0), body], k["rigid"])
        need = np.linalg.norm(ps - p0, axis=-1).max(0) - lin
        out["body"] = (lin, quad, np.broadcast_to(rr[:, None], lin.shape), need,
                       np.broadcast_to(np.where(self.slots >= 2, leg, -1)[:, None], lin.shape),
                       np.broadcast_to(np.where(self.slots >= 2, body, -1)[:, None], lin.shape))
        return out

    def path(self, label, pts, n, step, walk_out):
        """Walk a polyline from zero (every `step` sampled) -> (label, rows per class, poses, skipped).
        walk_out: a line to an extra pose, sampled as far as the IK walks."""
        P = Platform(self.rig)
        rows, poses, skipped = {c: [] for c in CLASSES}, 0, 0
        pts = [np.asarray(q, float) for q in pts]
        seed = 0
        for s in range(1, len(pts)):
            a, b = pts[s - 1], pts[s]
            span = float(np.abs(b - a).max())
            m = max(1, math.ceil(span / step))
            for j in range(1, m + 1):
                u0, u1 = (j - 1) / m, j / m
                r = None
                for u in np.linspace(u0, u1, max(2, math.ceil((u1 - u0) * span / WALK) + 1))[1:]:
                    r = P.solve(a + u * (b - a))
                    if not r.ok:
                        if walk_out:
                            return label, _stack(rows), poses, skipped
                        raise RuntimeError(f"{label}: the certified path leaves the IK at {np.round(a + u * (b - a), 3)}")
                seed += 1
                got = self.sample(P, r, n, seed)
                poses, skipped = poses + 1, skipped + (got is None)
                for cls, cols in (got or {}).items():
                    lin, quad, rr, need = (np.ravel(np.asarray(x, float)) for x in cols[:4])
                    keep = need > quad  # covered at any KAPPA otherwise
                    rows[cls].append(np.column_stack([lin, quad, rr, need, np.ravel(cols[4]), np.ravel(cols[5]),
                                                      np.full(len(lin), poses)])[keep])
        return label, _stack(rows), poses, skipped


def _stack(rows):
    return {c: np.concatenate(v) if v else np.empty((0, 7)) for c, v in rows.items()}


def _init(err):
    global _w
    _w = _Worker(err)


def _job(label, pts, n, step, walk_out):
    return _w.path(label, pts, n, step, walk_out)


def kappa_needed(lin, quad, r, need) -> np.ndarray:
    """The least KAPPA covering each row (0: the geometric series does; inf:
    nothing does, r = 0 with a sampled change past the curvature's share)."""
    G = (lin * r / 2 + quad) * r / np.where(r < 1, 1 - r, np.nan)
    over = need - quad - G
    with np.errstate(divide="ignore", invalid="ignore"):
        k = np.where(over <= 0, 0.0, np.where(2 * r * G > 0, (need - quad) / (2 * r * G), math.inf))
    return np.where(r >= 1, 0.0, k)  # r ≥ 1: rest is inf, the pose stops singular


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("tasks", nargs="?", default=str(TASKS))
    ap.add_argument("--extra", default=None, help="a JSON with poses: each walked toward from zero (else through home)")
    ap.add_argument("--beyond", type=float, default=0.0,
                    help="also each task's end pose times this, walked toward from zero as far as the IK goes")
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--step", type=float, default=STEP)
    ap.add_argument("--workers", type=int, default=default_workers())
    a = ap.parse_args()
    tasks = json.loads(open(a.tasks).read())
    doc = json.loads((ASSETS / "motion_space.json").read_text())
    jobs = [(t["task"], t["path"], False) for t in tasks["tasks"]]
    home = doc["home"]["pose"]
    extra = json.loads(open(a.extra).read())["poses"] if a.extra else []
    if a.beyond:
        extra += [(np.asarray(t["pose"], float) * a.beyond).round(3).tolist() for t in tasks["tasks"]]
    for q in extra:
        jobs += [(f"extra {q} (straight)", [[0] * 6, q], True), (f"extra {q} (via home)", [[0] * 6, home, q], True)]
    t0, got = time.perf_counter(), {c: [] for c in CLASSES}
    poses = skipped = 0
    with ProcessPoolExecutor(a.workers, mp.get_context("spawn"), initializer=_init, initargs=(dict(ERR),)) as pool:
        futs = [pool.submit(_job, lab, pts, a.n, a.step, out) for lab, pts, out in jobs]
        for n, f in enumerate(futs):
            lab, rows, m, sk = f.result()
            poses, skipped = poses + m, skipped + sk
            for c in CLASSES:
                got[c].append(np.column_stack([rows[c], np.full(len(rows[c]), n)]))
    print(f"{len(jobs)} paths, {poses} poses ({skipped} whose ball leaves the IK), {3 * a.n + 12} samples each, "
          f"{time.perf_counter() - t0:.0f} s; KAPPA now {nbfall.KAPPA}")
    worst = 0.0
    for c in CLASSES:
        R = np.concatenate(got[c])
        k = kappa_needed(R[:, 0], R[:, 1], R[:, 2], R[:, 3])
        fin = k[np.isfinite(k)]
        bad = np.flatnonzero(~np.isfinite(k))
        top = np.argsort(np.where(np.isfinite(k), k, -1))[::-1][:3]
        G = (R[:, 0] * R[:, 2] / 2 + R[:, 1]) * R[:, 2] / np.where(R[:, 2] < 1, 1 - R[:, 2], np.nan)
        x = R[:, 3] - R[:, 1]
        with np.errstate(divide="ignore", invalid="ignore"):
            use = np.where((G > 0) & (R[:, 2] < 1), x / G, 0.0)
            k3 = np.where((3 * x > G) & (R[:, 2] < 1), 3 * x / (2 * R[:, 2] * G), 0.0)
        print(f"{c:<6} the geometric series' share used: max {np.nanmax(use, initial=0):.3f}; "
              f"KAPPA covering 3× every excess: {np.nanmax(k3, initial=0):.3f}")
        print(f"{c:<6} {len(R)} rows past the curvature's share; KAPPA needed: max {fin.max(initial=0):.3f}, "
              f"{(fin > 0).sum()} need the fitted form, {(k > nbfall.KAPPA).sum()} past KAPPA now; "
              f"{len(bad)} uncovered (r 0, worst {(R[bad, 3] - R[bad, 1]).max(initial=0):.2e})")
        for i in top:
            lin, quad, r, need, leg, which, pose, job = R[i]
            print(f"       {k[i]:.3f}: {jobs[int(job)][0][:48]} pose {int(pose)} L{int(leg)} #{int(which)} "
                  f"lin {lin:.4g} quad {quad:.4g} r {r:.3f} need {need:.4g}")
        worst = max(worst, fin.max(initial=0))
    print(f"least KAPPA covering every sample: {worst:.3f} (3×: {3 * worst:.3f})")


if __name__ == "__main__":
    main()
