"""How wrong are the external cameras' rays, against the σ the host believes? (balance/extfish.py, host/extfeed.py)

Return benchmark runs (returning/bench.py `job`, the same draws) with two hooks on every view that reaches the host:
- e_meas: the angle (rad) between the view's ray in the plate's frame (the pixel through the lens model) and the true
  direction to the ball's center: the pixel noise and blur only, no plate pose in it;
- e_world: the host's world ray (the believed plate pose at pose_t × the mount) against the ball's true center: the
  distance from the ball to the ray over the distance to it (rad). It adds the host's error about the plate (level,
  tracking, the sync of the timestamp) and the ball's motion during the latency compensation, which no σ carries.
Binned by the angle off the optical axis (the field angle) and by the range; sigma = the σ the filter was given (median).

    sh tools/lane.sh 12 uv run python -m returning.rayerr --sensor ext3_fish180 ext3_best --level-scale 0 -n 2 -o design/out/return/rayerr
"""

from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from space.cores import workers

from .bench import TARGETS, job
from .reach import INCOMING, OUT

FIELD = (0, 20, 40, 60, 75, 90)  # deg off the optical axis
RANGE = (0, 300, 600, 1200, 1e9)  # mm from the camera
_log: list = []
_truth: dict = {}


def _install() -> None:
    """Wrap ExtTracker._expose (the true camera at the exposure) and ExtFeed.ext (the host's ray); idempotent."""
    from balance import exttrack  # noqa: PLC0415
    from host.extfeed import ExtFeed  # noqa: PLC0415
    if getattr(exttrack.ExtTracker._expose, "wrapped", False):
        return
    expose, ext = exttrack.ExtTracker._expose, ExtFeed.ext

    def _expose(self, k, te):
        v = expose(self, k, te)
        if v.px is not None and self.rig.mounted:
            s = self.src
            p, vel = s.ball()
            dt = s.t - te
            p = p - vel * dt
            R, x = s.plate()
            vl, w = s.plate_vel()
            R, x = exttrack.rotate(w, R, -dt), x - vl * dt
            cam = self.rig.cams[k]
            q = (p - x) @ R
            c = (q - cam.pos) @ cam.rot.T  # the ball in the camera's frame
            _truth[id(v)] = (x + R @ cam.pos, p, q, cam, c, R, x, float(np.linalg.norm(w)))
        return v

    def _ext(self, v, host):
        if v.px is not None and id(v) in _truth:
            o_w, p, q, cam, c, Rt, xt, wn = _truth.pop(id(v))
            u = (q - cam.pos) / np.linalg.norm(q - cam.pos)
            e_meas = float(np.arccos(np.clip(v.direction @ u, -1, 1)))
            R, x = host.belief(v.pose_t, self.ext_belief)
            o, d = x + R @ v.origin, R @ v.direction
            r = p - o
            miss = float(np.linalg.norm(r - (r @ d) * d))
            dist = float(np.linalg.norm(p - o_w))
            def miss_of(o_, d_):  # the ball's distance from the ray, over its range (rad)
                r_ = p - o_
                return float(np.linalg.norm(r_ - (r_ @ d_) * d_)) / dist

            tr = float(np.arccos(np.clip((np.trace(R @ Rt.T) - 1) / 2, -1, 1)))  # the believed plate's rotation off the true
            _log.append((float(np.degrees(np.arctan2(np.hypot(c[0], c[1]), c[2]))), dist, e_meas, miss / dist, v.sigma, v.blur,
                         v.cam, tr, float(np.linalg.norm(x - xt)), wn, miss_of(xt + R @ v.origin, R @ v.direction),
                         miss_of(x + Rt @ v.origin, Rt @ v.direction)))
        return ext(self, v, host)

    _expose.wrapped = True  # pyright: ignore[reportFunctionMemberAccess]
    exttrack.ExtTracker._expose, ExtFeed.ext = _expose, _ext


def diag(args) -> dict:
    _install()
    _log.clear()
    row = job(args)
    return {"sensor": args[10], "row": {k: row.get(k) for k in ("ball", "incoming", "d", "az", "seed", "err", "planned", "error")},
            "views": [list(x) for x in _log]}


def table(views: np.ndarray) -> list[dict]:
    """Per (field-angle bin, range bin): n, rms e_meas, rms e_world, the pose-belief part, median stated σ (rad)."""
    out = []
    for f0, f1 in zip(FIELD[:-1], FIELD[1:]):
        for r0, r1 in zip(RANGE[:-1], RANGE[1:]):
            m = (views[:, 0] >= f0) & (views[:, 0] < f1) & (views[:, 1] >= r0) & (views[:, 1] < r1)
            if m.sum() < 20:
                continue
            v = views[m]
            em, ew = float(np.sqrt(np.mean(v[:, 2] ** 2))), float(np.sqrt(np.mean(v[:, 3] ** 2)))
            out.append({"field": [f0, f1], "range": [r0, min(r1, 9999)], "n": int(m.sum()), "e_meas": em, "e_world": ew,
                        "pose_part": float(np.sqrt(max(ew * ew - em * em, 0.0))), "sigma": float(np.median(v[:, 4])),
                        "z_world": ew / float(np.median(v[:, 4]))})
    return out


SPEED = (0, 0.1, 0.5, 2.0, 1e9)  # rad/s of the plate


def by_speed(views: np.ndarray) -> list[dict]:
    """Within 600 mm of the camera, per plate angular speed: the believed plate's rotation and position errors, and the ray's
    miss (rad) with only the rotation / only the position believed (the rest true)."""
    out = []
    near = views[views[:, 1] < 600]
    for a, b in zip(SPEED[:-1], SPEED[1:]):
        v = near[(near[:, 9] >= a) & (near[:, 9] < b)]
        if len(v) < 20:
            continue
        rms = np.sqrt(np.mean(v ** 2, axis=0))
        out.append({"speed": [a, min(b, 99)], "n": len(v), "rot_deg": float(np.degrees(rms[7])), "pos_mm": float(rms[8]),
                    "e_world": float(rms[3]), "miss_rot": float(rms[10]), "miss_pos": float(rms[11]), "sigma": float(np.median(v[:, 4]))})
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--sensor", nargs="+", default=["ext3_fish180", "ext3_best"])
    ap.add_argument("--level-scale", type=float, default=0.0)
    ap.add_argument("-n", type=int, default=2, help="seeds per (incoming, target)")
    ap.add_argument("--targets", type=int, nargs="*", default=[0, 3, 6, 9], help="indices into returning/bench.py TARGETS")
    ap.add_argument("--incoming", nargs="*", type=int, default=list(range(len(INCOMING))))
    ap.add_argument("--ball", default="golf")
    ap.add_argument("--ext-belief", default=None, choices=["command", "lagged", "encoders"])
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("-o", "--out", type=Path, default=OUT / "rayerr")
    a = ap.parse_args()
    jobs = [(a.ball, i, TARGETS[t], s, 1, True, False, None, False, {}, sen, a.level_scale, a.ext_belief)
            for sen in a.sensor for i in a.incoming for t in a.targets for s in range(a.n)]
    t0 = time.time()
    res: dict = {sen: [] for sen in a.sensor}
    with ProcessPoolExecutor(a.workers or workers(), mp.get_context("spawn")) as ex:
        for r in ex.map(diag, jobs, chunksize=1):
            res[r["sensor"]] += r["views"]
            if r["row"].get("error"):
                print("job failed:", r["row"]["error"], flush=True)
    a.out.mkdir(parents=True, exist_ok=True)
    rep = {"level_scale": a.level_scale, "n": a.n, "wall_s": time.time() - t0, "sensors": {}}
    for sen, vs in res.items():
        arr = np.array(vs, float).reshape(-1, 12)
        rep["sensors"][sen] = {"views": len(arr), "table": table(arr), "speed": by_speed(arr)}
        print(f"== {sen}: {len(arr)} views (level scale {a.level_scale})")
        print(f"{'field°':>8} {'range mm':>10} {'n':>6} {'e_meas':>8} {'e_world':>8} {'pose':>8} {'σ stated':>9} {'e_world/σ':>9}")
        for t in rep["sensors"][sen]["table"]:
            print(f"{t['field'][0]:>3}-{t['field'][1]:<4} {t['range'][0]:>4.0f}-{t['range'][1]:<5.0f} {t['n']:>6} "
                  f"{t['e_meas']:8.4f} {t['e_world']:8.4f} {t['pose_part']:8.4f} {t['sigma']:9.4f} {t['z_world']:9.2f}")
    for sen, r in rep["sensors"].items():
        print(f"== {sen}, within 600 mm, by the plate's angular speed")
        for t in r["speed"]:
            print(f"{t['speed'][0]:>4}-{t['speed'][1]:<5} n {t['n']:>6}  plate off by {t['rot_deg']:.3f}° {t['pos_mm']:.2f} mm  "
                  f"ray miss {t['e_world']:.4f} (rotation alone {t['miss_rot']:.4f}, position alone {t['miss_pos']:.4f}) σ {t['sigma']:.4f}")
    (a.out / "rayerr.json").write_text(json.dumps(rep))
    print(f"-> {a.out} ({rep['wall_s']:.0f} s)")


if __name__ == "__main__":
    main()
