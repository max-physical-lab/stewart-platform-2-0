"""The ball detector on backgrounds it has never seen: real ball patches pasted over random scenes, and the scenes alone.

    PYTHONPATH=. uv run python bench/results/2026-12-12-detect/bgswap.py CALIB CUTOUTS.npz [--det MODULE] [--n 900] [--seed 1]

CUTOUTS.npz: p0.. (gray patches), a0.. (alpha), d (px) — cut from the rig's own video (not committed: they are camera frames).
Every scene is random: flat, gradient, a light/dark split (a window's edge), stripes, polygons, texture, circles of other
sizes, a checkerboard; the ball's brightness (0.45–2.0×, so darker or brighter than what is behind it), shading, size,
blur and noise too. The patch is laid as a sphere at that place images: a circle stretched 1/cos θ along the radius
from the principal point (θ off the axis); a patch carried as it is would be a shape no ball has there. A hit: the center within 6 px and the diameter within 5 %. --det: another detector module to judge.
"""

from __future__ import annotations

import argparse
import importlib.util
import sys
import time

import cv2
import numpy as np

from bench import ballrun
from core.rig import rig_of
from host.rules.applied import Applied
from hw.camera import Camera
from vision import cli, detect

W, H = 1280, 960
KINDS = ("flat", "gradient", "split", "stripes", "polys", "texture", "circles", "checker")


def background(rng: np.random.Generator, kind: str) -> np.ndarray:
    lo, hi = (float(v) for v in np.sort(rng.uniform(0, 255, 2)))
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    th = rng.uniform(0, 2 * np.pi)
    along = (xx - W / 2) * np.cos(th) + (yy - H / 2) * np.sin(th)
    if kind == "flat":
        img = np.full((H, W), rng.uniform(0, 255), np.float32)
    elif kind == "gradient":
        img = lo + (hi - lo) * (along - along.min()) / np.ptp(along)
    elif kind == "split":
        img = np.where(along > rng.uniform(-150, 150), hi + 60, lo).astype(np.float32)
    elif kind == "stripes":
        img = np.where(np.sin(along * 2 * np.pi / rng.uniform(30, 250)) > 0, hi, lo).astype(np.float32)
    elif kind == "checker":
        s = rng.uniform(40, 200)
        img = np.where(
            (np.floor(along / s) + np.floor(((yy - H / 2) * np.cos(th) - (xx - W / 2) * np.sin(th)) / s)) % 2 > 0,
            hi,
            lo,
        ).astype(np.float32)
    elif kind == "polys":
        img = np.full((H, W), rng.uniform(0, 255), np.float32)
        for _ in range(int(rng.integers(8, 30))):
            c = rng.uniform((0, 0), (W, H))
            pts = c + rng.uniform(-300, 300, (int(rng.integers(3, 7)), 2))
            cv2.fillConvexPoly(img, cv2.convexHull(pts.astype(np.int32)), float(rng.uniform(0, 255)))
    elif kind == "texture":
        img = np.sum(
            [
                cv2.resize(
                    rng.uniform(-1, 1, (H // s, W // s)).astype(np.float32), (W, H), interpolation=cv2.INTER_CUBIC
                )
                * s**0.5
                for s in (4, 16, 64, 240)
            ],
            axis=0,
        )
        img = (img - img.min()) / np.ptp(img) * (hi - lo) + lo
    else:
        img = np.full((H, W), rng.uniform(0, 255), np.float32)
        for _ in range(int(rng.integers(10, 40))):
            r = int(rng.choice([rng.integers(5, 45), rng.integers(230, 420)]))  # circles that are not the ball's size
            cv2.circle(
                img,
                (int(rng.integers(0, W)), int(rng.integers(0, H))),
                r,
                float(rng.uniform(0, 255)),
                -1 if rng.random() < 0.6 else 4,
                cv2.LINE_AA,
            )
    return img.astype(np.float32)


def as_seen_at(c: np.ndarray, alpha: np.ndarray, f: float, c0: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(to, from): 2 × 2 maps giving a circle the outline of a sphere at pixel c, and making the patch's own (alpha) a circle
    of its minor axis."""
    m = cv2.moments(alpha)
    w, v = np.linalg.eigh(
        np.array([[m["mu20"], m["mu11"]], [m["mu11"], m["mu02"]]]) / m["m00"]
    )  # a filled ellipse: semi axis²/4
    back = v @ np.diag(np.sqrt(w[0] / w)) @ v.T
    off = c + 0.5 - c0
    phi = np.arctan2(off[1], off[0])
    turn = np.array([[np.cos(phi), -np.sin(phi)], [np.sin(phi), np.cos(phi)]])
    return turn @ np.diag([np.hypot(f, np.hypot(*off)) / f, 1.0]) @ turn.T, back


def paste(
    rng: np.random.Generator,
    img: np.ndarray,
    patch: np.ndarray,
    alpha: np.ndarray,
    dia: float,
    f: float,
    c0: np.ndarray,
) -> tuple[np.ndarray, float]:
    """The ball somewhere on the scene: (its center [x, y] OpenCV px, its diameter px)."""
    d = rng.uniform(180, 260)
    k = d / dia
    ang = rng.uniform(0, 360)
    n = patch.shape[0]
    r, th = 330 * np.sqrt(rng.random()), rng.uniform(0, 2 * np.pi)
    c = np.array([W / 2 + r * np.cos(th), H / 2 + r * np.sin(th)])
    to, back = as_seen_at(c, alpha, f, c0)
    A = to @ cv2.getRotationMatrix2D((0, 0), ang, k)[:, :2] @ back
    M = np.column_stack([A, c - A @ np.full(2, (n - 1) / 2)])
    lit = patch.astype(np.float32) * rng.uniform(0.45, 2.0) + rng.uniform(-10, 30)
    g = rng.uniform(0, 2 * np.pi)
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float32) - (n - 1) / 2
    lit *= 1 + rng.uniform(0, 0.4) * (xx * np.cos(g) + yy * np.sin(g)) / (n / 2)  # a light from one side
    p = cv2.warpAffine(np.clip(lit, 0, 255), M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    a = cv2.warpAffine(alpha.astype(np.float32) / 255, M, (W, H), flags=cv2.INTER_LINEAR)
    img *= 1 - a
    img += a * p
    return c, d


def finish(rng: np.random.Generator, img: np.ndarray) -> np.ndarray:
    img = cv2.GaussianBlur(img, (0, 0), rng.uniform(0.5, 1.8))
    img = img + rng.normal(0, rng.uniform(1, 5), img.shape)
    return np.clip(img, 0, 255).astype(np.uint8)


def load(path: str | None):
    """The detector module to judge (default: vision.detect)."""
    if not path:
        return detect
    spec = importlib.util.spec_from_file_location("judged", path)
    assert spec is not None and spec.loader is not None, path
    module = importlib.util.module_from_spec(spec)
    sys.modules["judged"] = module
    spec.loader.exec_module(module)
    return module


def judge(det, cam, cuts: list, i: int, seed: int) -> tuple[str, dict, float, np.ndarray | None]:
    """Scene i: (its kind, the hits and wrongs, the acquisition's ms, a view of a miss)."""
    rng = np.random.default_rng([seed, i])
    kind = KINDS[i % len(KINDS)]
    scene = background(rng, kind)
    neg = finish(np.random.default_rng([seed, i, 1]), scene.copy())
    patch, alpha, dia = cuts[int(rng.integers(len(cuts)))]
    c, d = paste(rng, scene, patch, alpha, dia, cam.f, np.array([cam.cx, cam.cy]))
    gray = finish(rng, scene)
    model = c + 0.5  # the detector speaks model pixels (pixel i covers [i, i+1))
    t = time.perf_counter()
    got = det.detect(gray)
    ms = (time.perf_counter() - t) * 1e3
    trk = det.detect(gray, (model[0] + rng.normal(0, 4), model[1] + rng.normal(0, 4), d * rng.uniform(0.95, 1.05)))
    r: dict = {"n": 1, "neg_fp": int(det.detect(neg) is not None)}
    for found, hit, wrong in ((got, "hit", "wrong"), (trk, "track_hit", "track_wrong")):
        if found is None:
            continue
        e = float(np.hypot(*(found.center - model)))
        right = e < 6 and abs(found.d_px - d) / d < 0.05
        r[hit if right else wrong] = 1
        if right and hit == "hit":
            r["err"], r["derr"] = e, (found.d_px - d) / d
    view = None
    if got is None or np.hypot(*(got.center - model)) >= 6:
        view = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
        cv2.circle(view, (int(c[0]), int(c[1])), int(d / 2), (0, 255, 0), 2)
        if got is not None:
            cv2.ellipse(view, (tuple(got.center - 0.5), got.axes, got.angle), (0, 0, 255), 3)
        cv2.putText(view, f"{i} {kind}", (10, 40), 0, 1.2, (0, 255, 255), 2)
        view = cv2.resize(view, (640, 480))
    return kind, r, ms, view


def table(rows: list[tuple[str, dict]]) -> None:
    keys = ("n", "hit", "wrong", "track_hit", "track_wrong", "neg_fp")
    print(f"{'kind':9s} {'n':>4s} {'found':>6s} {'wrong':>6s} {'track':>6s} {'twrong':>6s} {'fp(no ball)':>11s}")
    for name in (*KINDS, "ALL"):
        s = {k: sum(r.get(k, 0) for kind, r in rows if name in (kind, "ALL")) for k in keys}
        n = max(s["n"], 1)
        print(
            f"{name:9s} {s['n']:4d} {s['hit'] / n:6.1%} {s['wrong'] / n:6.1%} {s['track_hit'] / n:6.1%} {s['track_wrong'] / n:6.1%} {s['neg_fp'] / n:11.1%}"
        )
    err = np.array([r["err"] for _, r in rows if "err" in r] or [0.0])
    derr = np.array([r["derr"] for _, r in rows if "derr" in r] or [0.0])
    print(
        f"center error px p50 {np.median(err):.2f} p95 {np.percentile(err, 95):.2f}; diameter error p50 {np.median(derr):+.2%} |p95| {np.percentile(np.abs(derr), 95):.2%}"
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("calib")
    ap.add_argument("cutouts")
    ap.add_argument("--det", help="a detector module's file (default: vision/detect.py)")
    ap.add_argument("--n", type=int, default=900)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--save", help="write the first misses and wrong ones as an image")
    a = ap.parse_args()
    D = load(a.det)
    cam = Applied.load(a.calib).camera(Camera(rig_of()))
    det = D.Detector(
        cli._spec({**cli.DEFAULTS, **cli.ball_gate(cam, ballrun.BALLS["tennis"].radius * 1000)}),
        cam.f,
        (cam.cx, cam.cy),
    )
    z = np.load(a.cutouts)
    cuts = [(z[f"p{i}"], z[f"a{i}"], float(z["d"][i])) for i in range(len(z["d"]))]
    got = [judge(det, cam, cuts, i, a.seed) for i in range(a.n)]
    table([(kind, r) for kind, r, _, _ in got])
    ms = [m for _, _, m, _ in got]
    print(f"acquire ms p50 {np.median(ms):.2f} p95 {np.percentile(ms, 95):.2f}")
    bad = [v for _, _, _, v in got if v is not None][:12]
    if a.save and bad:
        bad += [np.zeros_like(bad[0])] * (-len(bad) % 3)
        cv2.imwrite(
            a.save,
            np.vstack([np.hstack(bad[k : k + 3]) for k in range(0, len(bad), 3)]),
            [cv2.IMWRITE_JPEG_QUALITY, 80],
        )


if __name__ == "__main__":
    main()
