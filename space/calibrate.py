"""rest's fitted form (space/nbfall.py FORM, FORM_REACH) from sampled data: along the motion space's
certified paths (and lines toward extra poses and past the tasks' ends,
as far as the IK goes: where a looser bound would reach), the real error ball sampled (space/oracle.py ball) against each
quantity's second-order model from the 27 states and its own sources'
ratio (space/error.py ratios):
  joint  each joint's swing |Δq| (rad; ratio: its own and those upstream)
  reach  each reach residual's change (space/reach.py; its sources')
  body   each body's bounding-box corners' travel (mm; crank … fork: the
         joints between the frame and it; the plate and the mounts rigid)
  pair   a body's corners held in another's frame, as the probe reads a
         pair (space/drift.py rel; the larger ratio): each leg's bodies in
         the plate's and in the next leg's same body, the fork in the
         crank's, the rod yoke in the crank yoke's
A quantity's excess past its slope and curvature's share is covered by the
geometric series past it, G, or else by the fitted form, rest's
max(1, min(2·kappa·r, lam·(1 − r))): FORM (joints, bodies, pairs) and
FORM_REACH cover three times every sampled excess. Poses whose ball leaves the
IK somewhere are skipped, each checked to be one the slack stops (else a
miss). Exit 1 on a miss or on a row FORM covers less than three times.
Sampled, not proven. The defaults are the documented run (docs/architecture.md:
the current space's paths, evals/carried.json, 1.5× each task's end, 612
samples a pose); give older spaces' <state>/space_tasks.json too. Pairs:
the ones listed above, not every pair the probe reads.

    uv run python -m space.calibrate [tasks JSON …] [--extra evals/carried.json] [--beyond 1.5] [--n 200]
                                     [--step 5] [--workers N]
"""

from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

import numpy as np

from core import procpool
from . import nbfall, reach
from .collide import Collider
from .cores import workers
from .error import ERR, curves, ratios, slack, states
from core.angle import wrap
from .oracle import STEP, WALK, ball
from .pipeline import tasks_path
from .tracked_platform import Platform
from .scene import ASSETS, load_scene

CLASSES = ("joint", "reach", "body", "pair")
_w: _Worker | None = None


class _Worker:
    def __init__(self, err):
        scene = load_scene()
        self.C, self.err, self.rig = Collider(scene), err, scene.rig
        slots = sorted({int(s) for s in self.C.slot if 0 < s < 38})  # the plate, the legs' bodies (the frame stays)
        self.slots = np.array(slots)
        self.corners = np.empty((len(slots), 8, 3))
        for n, s in enumerate(slots):
            V = np.concatenate([p["V"] for p, x in zip(self.C.parts, self.C.slot, strict=True) if x == s])
            lo, hi = V.min(0), V.max(0)
            self.corners[n] = [[(hi if m >> a & 1 else lo)[a] for a in range(3)] for m in range(8)]
        at = {s: n for n, s in enumerate(slots)}
        b = lambda leg, k: at[2 + 6 * leg + k]
        self.pairs = np.array(
            [(at[1], b(leg, k)) for leg in range(6) for k in range(5)]
            + [(b(leg, k), b((leg + 1) % 6, k)) for leg in range(6) for k in range(5)]
            + [(b(leg, 0), b(leg, 4)) for leg in range(6)]
            + [(b(leg, 1), b(leg, 3)) for leg in range(6)]
        )

    def _places(self, reps) -> tuple:
        """The bodies' frames and corners per state -> (R, t, corners states×bodies×8×3)."""
        R, t = np.empty((len(reps), len(self.slots), 3, 3)), np.empty((len(reps), len(self.slots), 3))
        for i, r in enumerate(reps):
            st = self.C.placement.pose_state(r)
            R[i], t[i] = st.R[self.slots], st.t[self.slots]
        return R, t, np.einsum("sbij,bcj->sbci", R, self.corners) + t[:, :, None]

    def _pairs(self, R, t, x) -> np.ndarray:
        """Each pair's second body's corners in the first's frame -> states×pairs×8×3."""
        i, k = self.pairs[:, 0], self.pairs[:, 1]
        return np.einsum("spji,spcj->spci", R[:, i], x[:, k] - t[:, i, None])

    @staticmethod
    def _curve3(f0, f27):
        """curve3 per point (f0 m×3, f27 27×m×3) -> (slope m, curvature's share m)."""
        f = np.ascontiguousarray(np.concatenate([f0[None], f27]).transpose(1, 0, 2))
        g, h = np.empty((6, 3)), np.empty((6, 3))
        ab = np.array([nbfall.curve3(f[m], g, h) for m in range(len(f))])
        return np.maximum(ab[:, 0], ab[:, 1]), ab[:, 2]

    def sample(self, P, r0, n, seed):
        """At P's pose (r0 its report) -> {class: rows lin, quad, ratio, need, leg, which},
        or None where the ball leaves the IK: 'missed' where the slack does not stop it."""
        pose, err = P.last(), self.err
        X = states(pose, P.center, err)
        S = ball(pose, P.center, err, n, seed)[0]
        b27, bs = P.solve_many(X), P.solve_many(S)
        if not all(r.ok for r in b27) or not all(r.ok for r in bs):
            return None if "stop" in slack(P, err) else "missed"
        q0 = P.last_q()
        d27 = wrap(np.stack([r.q for r in b27]) - q0)
        ds = np.abs(wrap(np.stack([r.q for r in bs]) - q0)).max(0)
        c = curves(np.zeros_like(q0), d27)
        k = ratios(c, d27, err)
        legs, which = np.indices((6, 6))
        out: dict[str, tuple] = {"joint": (c[..., 0], c[..., 1], k["joint"], ds - c[..., 0], legs, which)}
        x0, x27, xs = reach.residuals(P, pose[None])[0], reach.residuals(P, X), reach.residuals(P, S)
        cr = curves(x0, x27)
        legs, which = np.indices((6, 3))
        out["reach"] = (cr[..., 0], cr[..., 1], k["reach"], np.abs(xs - x0).max(0) - cr[..., 0], legs, which)
        (R, t, x), (Rs, ts, xs) = self._places([r0, *b27]), self._places(bs)
        leg, body = (self.slots - 2) // 6, (self.slots - 2) % 6
        rr = np.where(self.slots >= 2, k["body"][np.maximum(leg, 0), body], k["rigid"])
        tag = np.where(self.slots >= 2, 10 * leg + body, -1)
        for cls, y, ys, rp, tp in (
            ("body", x, xs, rr, tag),
            ("pair", self._pairs(R, t, x), self._pairs(Rs, ts, xs), None, None),
        ):
            m = ys.shape[1]
            lin, quad = self._curve3(y[0].reshape(-1, 3), y[1:].reshape(nbfall.NS - 1, -1, 3))
            need = np.linalg.norm(ys - y[0], axis=-1).max(0).ravel() - lin
            if rp is None or tp is None:  # a pair: the larger ratio, tagged first body · second
                i, j = self.pairs[:, 0], self.pairs[:, 1]
                rp, tp = np.maximum(rr[i], rr[j]), 1000 * tag[i] + tag[j]
            out[cls] = (lin, quad, np.repeat(rp, 8), need, np.repeat(tp, 8), np.zeros(8 * m))
        return out

    def path(self, label, pts, n, step, walk_out):
        """Walk a polyline from zero (every `step` sampled) -> (label, rows per class, poses, skipped, missed).
        walk_out: a line to an extra pose, sampled as far as the IK walks."""
        P = Platform(self.rig)
        rows, poses, skipped, missed = {c: [] for c in CLASSES}, 0, 0, []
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
                            return label, _stack(rows), poses, skipped, missed
                        raise RuntimeError(
                            f"{label}: the certified path leaves the IK at {np.round(a + u * (b - a), 3)}"
                        )
                seed += 1
                got = self.sample(P, r, n, seed)
                poses, skipped = poses + 1, skipped + (not isinstance(got, dict))
                if got == "missed":
                    missed.append(np.round(P.last(), 3).tolist())
                for cls, cols in (got if isinstance(got, dict) else {}).items():
                    lin, quad, rr, need = (np.ravel(np.asarray(x, float)) for x in cols[:4])
                    keep = need > quad  # covered by any form otherwise
                    rows[cls].append(
                        np.column_stack(
                            [lin, quad, rr, need, np.ravel(cols[4]), np.ravel(cols[5]), np.full(len(lin), poses)]
                        )[keep]
                    )
        return label, _stack(rows), poses, skipped, missed


def _stack(rows):
    return {c: np.concatenate(v) if v else np.empty((0, 7)) for c, v in rows.items()}


def _init(err):
    global _w
    _w = _Worker(err)


def _job(label, pts, n, step, walk_out):
    assert _w is not None
    return _w.path(label, pts, n, step, walk_out)


def needed(lin, quad, r, need, times: float = 1.0) -> tuple:
    """The least (kappa, lam) of rest's tent covering `times` each row's
    sampled excess past the curvature's share: the factor f = times·excess/G
    the tent must reach where it is > 1 (G alone covers the rest; r ≥ 1:
    rest is inf, the pose stops singular), f/(2r) and f/(1 − r) -> (kappa,
    lam, f per row; inf: nothing covers it, r = 0 with an excess)."""
    G = (lin * r / 2 + quad) * r / np.where(r < 1, 1 - r, np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        f = np.where(r >= 1, 0.0, np.where(G > 0, times * (need - quad) / G, np.where(need > quad, math.inf, 0.0)))
        over = f > 1
        return (float(np.max(f[over] / (2 * r[over]), initial=0)), float(np.max(f[over] / (1 - r[over]), initial=0)), f)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "tasks", nargs="*", default=[str(tasks_path())], help="space_tasks.json files (default: the current space's)"
    )
    ap.add_argument(
        "--extra",
        default="evals/carried.json",
        help="a JSON with poses: each walked toward from zero, straight and through home ('' for none)",
    )
    ap.add_argument(
        "--beyond",
        type=float,
        default=1.5,
        help="also each task's end pose times this, walked toward from zero as far as the IK goes (0: none)",
    )
    ap.add_argument("--n", type=int, default=200, help="samples per family (3·n + 12 a pose)")
    ap.add_argument("--step", type=float, default=STEP)
    ap.add_argument("--workers", type=int, default=None, help="default: space/cores.py")
    a = ap.parse_args()
    if a.workers is not None and a.workers < 1:
        ap.error("--workers: at least 1")
    tasks = [t for f in a.tasks for t in json.loads(Path(f).read_text())["tasks"]]
    doc = json.loads((ASSETS / "motion_space.json").read_text())
    jobs = [(t["task"], t["path"], False) for t in tasks]
    home = doc["home"]["pose"]
    extra = json.loads(Path(a.extra).read_text())["poses"] if a.extra else []
    if a.beyond:
        extra += [(np.asarray(t["pose"], float) * a.beyond).round(3).tolist() for t in tasks]
    for q in extra:
        jobs += [(f"extra {q} (straight)", [[0] * 6, q], True), (f"extra {q} (via home)", [[0] * 6, home, q], True)]
    t0, got = time.perf_counter(), {c: [] for c in CLASSES}
    poses = skipped = short = 0
    missed = []
    with procpool.pool(a.workers or workers(), initializer=_init, initargs=(dict(ERR),)) as pool:
        futs = [pool.submit(_job, lab, pts, a.n, a.step, out) for lab, pts, out in jobs]
        for n, f in enumerate(futs):
            lab, rows, m, sk, miss = f.result()
            poses, skipped, missed = poses + m, skipped + sk, missed + [(lab, q) for q in miss]
            for c in CLASSES:
                got[c].append(np.column_stack([rows[c], np.full(len(rows[c]), n)]))
    print(
        f"{len(jobs)} paths, {poses} poses ({skipped} whose ball leaves the IK), {3 * a.n + 12} samples each, {time.perf_counter() - t0:.0f} s"
    )
    for c in CLASSES:
        R = np.concatenate(got[c])
        now = nbfall.FORM_REACH if c == "reach" else nbfall.FORM
        k1, l1, _ = needed(*R[:, :4].T)
        k3, l3, f = needed(*R[:, :4].T, times=3)
        past = f > np.maximum(1, np.minimum(2 * now[0] * R[:, 2], now[1] * (1 - R[:, 2])))
        short += int(past.sum())
        b = np.minimum((R[:, 2] * 10).astype(int), 10)
        print(
            f"{c:<6} {len(R)} rows past the curvature's share; (kappa, lam) covering every excess ({k1:.3f}, {l1:.3f}), "
            f"3× every excess ({k3:.3f}, {l3:.3f}) (now {now}: {past.sum()} past it)"
        )
        print(
            f"{c:<6} the geometric series' largest share used per ratio tenth: "
            + "  ".join(
                f"{t / 10:.1f}:{f[b == t].max() / 3:.2f}({(b == t).sum()})" for t in range(11) if (b == t).any()
            )
        )
        for i in np.argsort(f)[::-1][:3]:
            lin, quad, r, need, leg, which, pose, job = R[i]
            what = (
                f"L{int(leg)} #{int(which)}"
                if c in ("joint", "reach")
                else f"body {int(leg)} (10·leg + body; a pair 1000×)"
            )
            print(
                f"       3×share {f[i]:.3f}: {jobs[int(job)][0][:48]} pose {int(pose)} {what} lin {lin:.4g} quad {quad:.4g} r {r:.3f} need {need:.4g}"
            )
    for lab, q in missed[:5]:
        print(f"MISSED {lab[:48]} at {q}: the ball leaves the IK, the slack passes")
    if missed or short:
        raise SystemExit(
            f"{len(missed)} poses whose ball leaves the IK pass the slack; {short} rows FORM covers less than three times"
        )


if __name__ == "__main__":
    main()
