"""What the hidden level error does to cameras on the plate against cameras fixed in the world.

    sh tools/lane.sh 16 uv run python -m design.extcam_level [--trials 16]   -> design/out/extcam/level.{json,md,png}

The plate is really tilted by (δx, δy) ~ U(±1.5°) (balance/montecarlo.py's, the trials' `level`), the host believes it level.
1. Touch: the plate-frame point and time where the filter says the ball will touch the plate, from what had reached the
   host `commit` s before the touch, against where the ball really touches the real, tilted plate (in the plate's own
   coordinates: where it lands on it). Rim cameras see the ball relative to the real plate (the tilt cancels out of
   what they measure) but the host files the rays under the plate it believes, so the world it filters in is the true
   one rotated by the error: gravity is off by δ in it (a lateral g·sin δ the model lacks, ½·g·sin δ·τ² over a lead τ).
   Fixed cameras see the true world and the plate only through the host's belief.
2. Observability: the Cramér–Rao bound of the gravity direction in the plate's frame (a lateral acceleration a⊥,
   δ = a⊥/g) from the rim cameras' rays of a drop (position and velocity free): the level error is in the fall.
"""

from __future__ import annotations

import argparse
import json
import math
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path as FPath

import numpy as np

from balance.ball import BALLS
from balance.extcam import ExtRig, preset, ring
from balance.extvis import PLATE_TOP
from balance.exttrack import ExtTracker
from catching.flight import drag_c

from .extcam_sim import Path, Source, jsonable, run
from .extcam_throws import drops

OUT = FPath(__file__).resolve().parent / "out" / "extcam"
LEVEL = 1.5  # deg, per axis (balance/montecarlo.py)
G = 9810.0
HEIGHTS = (0.5, 1.0, 2.0, 4.0)


def tilted(dx: float, dy: float) -> np.ndarray:
    ax, ay = math.radians(dx), math.radians(dy)
    Rx = np.array([[1, 0, 0], [0, math.cos(ax), -math.sin(ax)], [0, math.sin(ax), math.cos(ax)]])
    Ry = np.array([[math.cos(ay), 0, math.sin(ay)], [0, 1, 0], [-math.sin(ay), 0, math.cos(ay)]])
    return Ry @ Rx


def true_touch(path: Path, Rt: np.ndarray, x: np.ndarray, r: float) -> tuple[float, np.ndarray]:
    """(t, plate-frame point) where the ball's center comes within r of the real plate's top face."""
    gap = (path.p - x) @ Rt[:, 2] - PLATE_TOP - r
    k = int(np.argmax(gap <= 0))
    w = gap[k - 1] / (gap[k - 1] - gap[k])
    t = path.t[k - 1] + w * (path.t[k] - path.t[k - 1])
    return float(t), (Rt.T @ (path.p[k - 1] + w * (path.p[k] - path.p[k - 1]) - x))


def cell(args) -> dict:
    h, sensor, commit, seed = args
    ball = BALLS["golf"]
    path, (R, x, top) = drops(grid=[(h, 0.0)])[0]
    rng = np.random.default_rng([seed, 31])
    dx, dy = rng.uniform(-LEVEL, LEVEL, 2)
    Rt = tilted(dx, dy)
    t_true, q = true_touch(path, Rt, x, ball.radius * 1e3)
    rig = preset("ext3") if sensor == "rim" else ring(x + [0, 0, PLATE_TOP], preset("ext3").cams[0].spec)
    out = run(path, rig, ball, (Rt, x, top), seed=seed, believed=(np.eye(3), x), commit=commit, noise=True)
    if out["pred"] is None:
        return {"h": h, "sensor": sensor, "commit": commit, "level": math.hypot(dx, dy), "err_xy": math.nan, "err_t": math.nan}
    t_hat, p_hat, v_hat = out["pred"]
    return {"h": h, "sensor": sensor, "commit": commit, "level": math.hypot(dx, dy), "err_xy": float(np.hypot(*(p_hat[:2] - x[:2] - q[:2]))),
            "err_t": 1e3 * (t_hat - t_true), "lead": out["lead"]}


def level_crb(h: float, rig: ExtRig, spec_cut: float = 0.1, ball=BALLS["golf"], seed: int = 0) -> dict:
    """σ (deg) of the plate's level from a drop of h m seen by `rig` (views up to the touch − spec_cut): Fisher of the rays' lateral
    offsets in (p0, v0, a_x, a_y), the lateral acceleration standing for gravity off the plate's normal by a/g."""
    path, (R, x, top) = drops(grid=[(h, 0.0)])[0]
    src = Source(path, ball, R, x)
    tr = ExtTracker(src, rig, seed=seed)
    views = []
    while src.t < path.t_hit - spec_cut:
        src.t += 1e-3
        views += [v for v in tr.update() if v.px is not None and v.ready <= path.t_hit - spec_cut]
    if len(views) < 4:
        return {"h": h, "views": len(views), "sigma_deg": math.nan}
    th0 = np.concatenate([path.p[0], path.v[0], [0.0, 0.0]])
    c = drag_c(ball) * 1e-3
    ts = np.array([v.t for v in views])

    def positions(th):  # RK4 with drag and a constant lateral acceleration (th[6:8]) at the views' times
        p, v, a_x = th[:3].copy(), th[3:6].copy(), np.array([th[6], th[7], 0.0])
        grid = np.arange(0, ts.max() + 2e-3, 1e-3)
        P = np.empty((len(grid), 3))
        f = lambda v: np.array([0, 0, -G]) + a_x - c * np.linalg.norm(v) * v  # noqa: E731
        for i in range(len(grid)):
            P[i] = p
            k1 = f(v)
            k2 = f(v + 5e-4 * k1)
            k3 = f(v + 5e-4 * k2)
            k4 = f(v + 1e-3 * k3)
            p, v = p + 1e-3 * v + 1e-3 ** 2 / 6 * (k1 + k2 + k3), v + 1e-3 / 6 * (k1 + 2 * k2 + 2 * k3 + k4)
        return np.array([np.array([np.interp(t, grid, P[:, j]) for j in range(3)]) for t in ts])

    cams = [rig.cams[v.cam] for v in views]
    Cw = [x + R @ c_.pos for c_ in cams]

    def lateral(P):  # the two lateral coordinates of the ball across each view's ray, in the plate frame
        out = []
        for v, cw, p in zip(views, Cw, P):
            d = R @ v.direction
            e1 = np.cross(d, [1.0, 0, 0] if abs(d[0]) < 0.9 else [0.0, 1, 0])
            e1 /= np.linalg.norm(e1)
            out.append(np.concatenate([[e1 @ (p - cw)], [np.cross(d, e1) @ (p - cw)]]))
        return np.array(out)

    steps = [1e-2, 1e-2, 1e-2, 1.0, 1.0, 1.0, 1.0, 1.0]
    J = []
    for j, hs in enumerate(steps):
        d_ = np.zeros(8)
        d_[j] = hs
        J.append(((lateral(positions(th0 + d_)) - lateral(positions(th0 - d_))) / (2 * hs)).ravel())
    J = np.array(J).T  # (2·views, 8)
    D = np.repeat([np.linalg.norm(v.truth - cw) for v, cw in zip(views, Cw)], 2)
    sig = np.repeat([v.sigma for v in views], 2) * D
    F = J.T @ (J / sig[:, None] ** 2) + np.diag([1e-6] * 3 + [1e-8] * 3 + [1e-12] * 2)  # (vague priors)
    cov = np.linalg.inv(F)
    return {"h": h, "views": len(views), "sigma_deg": float(math.degrees(math.sqrt((cov[6, 6] + cov[7, 7]) / 2) / G))}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", type=int, default=16)
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    jobs = [(h, s, c, sd) for h in HEIGHTS for s in ("rim", "ring") for c in (0.1, 0.3) for sd in range(a.trials)]
    with ProcessPoolExecutor(int(os.environ.get("SP2_WORKERS", 4))) as ex:
        rows = list(ex.map(cell, jobs))
    crb = [level_crb(h, preset(n)) | {"preset": n} for h in HEIGHTS for n in ("ext3", "ext3_fast", "ext3_ideal")]
    (OUT / "level.json").write_text(json.dumps({"rows": rows, "crb": crb}, indent=1, default=jsonable))
    md = ["| drop (m) | cameras | commit lead (s) | touch point err (mm) rms | touch time err (ms) rms |", "|---|---|---|---|---|"]
    for h in HEIGHTS:
        for s in ("rim", "ring"):
            for c in (0.1, 0.3):
                r = [q for q in rows if q["h"] == h and q["sensor"] == s and q["commit"] == c and not math.isnan(q["err_xy"])]
                md.append(f"| {h} | {s} | {c} | " + (f"{np.sqrt(np.mean([q['err_xy'] ** 2 for q in r])):.1f} | {np.sqrt(np.mean([q['err_t'] ** 2 for q in r])):.1f}" if r else "- | -") + " |")
    md += ["", "| drop (m) | rim preset | views | σ of the level from the fall (deg) |", "|---|---|---|---|"]
    md += [f"| {c['h']} | {c['preset']} | {c['views']} | {c['sigma_deg']:.3f} |" for c in crb]
    (OUT / "level.md").write_text("\n".join(md))
    print("\n".join(md))


if __name__ == "__main__":
    main()
