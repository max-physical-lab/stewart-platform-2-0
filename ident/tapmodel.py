"""What a tap rings at as a function of the drive: a response surface of the simulated machine's own tap (ident/sim.py `tap`,
ident/tap.py `ring`), so that the tap can go into the servo fit (ident/servo.py `fit_joint`) without a plant in the loop.

log f and log σ are quadratics in (log kp, log kv, log J0), each a scale on the fitted drive (balance/servo.py `load`),
fitted by least squares to a 3 × 3 × 3 grid of taps (×0.7, 1, ×1.4); `ident/tapmodel.json` holds the coefficients, the grid
and the held-out errors. A plant, rig or servo.json change makes it stale: rebuild on the lane
    sh tools/lane.sh 8 uv run python -m ident.tapmodel build
(`tests/test_ident_tapmodel.py` re-taps off-grid points and fails if the surface is off by more than 2 %).
"""

from __future__ import annotations

import itertools
import json
import multiprocessing as mp
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

PATH = Path(__file__).with_name("tapmodel.json")
GRID = (0.7, 1.0, 1.4)


def features(kp: float, kv: float, j0: float) -> np.ndarray:
    x = np.log([kp, kv, j0])
    return np.r_[1.0, x, x ** 2, x[0] * x[1], x[0] * x[2], x[1] * x[2]]


def predict(kp: float, kv: float, j0: float) -> tuple[float, float]:
    """(f Hz, σ 1/s) of the vertical centre tap, for the drive scaled by (kp, kv, J0) off the fitted one."""
    c = json.loads(PATH.read_text())
    phi = features(kp, kv, j0)
    return float(np.exp(phi @ c["f"])), float(np.exp(phi @ c["sigma"]))


def tap_of(scales, save: Path | None = None) -> tuple[float, float]:
    from balance.servo import load

    from . import sim, tap
    p, fixed = load()
    kp, kv, j0 = scales
    run = sim.tap(sim.World(servo={"kp": p["kp"] * kp, "kv": p["kv"] * kv}, j0=fixed["j0"] * j0, seed=1))
    if save is not None:
        save.parent.mkdir(parents=True, exist_ok=True)
        run.save(save)
    r = tap.ring(run)
    return r["f_hz"], r["sigma"]


def _grid_tap(a):
    i, scales = a
    return tap_of(scales, Path("design/out/tapgrid") / f"{i:02d}.npz")


def build() -> None:
    pts = list(itertools.product(GRID, GRID, GRID))
    rng = np.random.default_rng(7)
    held = [tuple(np.exp(rng.uniform(np.log(0.75), np.log(1.35), 3))) for _ in range(6)]
    with ProcessPoolExecutor(int(os.environ.get("SP2_WORKERS", 4)), mp_context=mp.get_context("spawn")) as ex:
        out = list(ex.map(_grid_tap, enumerate(pts + held)))
    for p, o in zip(pts + held, out):
        print("kp %.2f kv %.2f j0 %.2f -> f %.2f Hz sigma %.1f" % (*p, *o))
    y = np.log(np.array(out))
    A = np.array([features(*p) for p in pts])
    coef = [np.linalg.lstsq(A, y[:len(pts), k], rcond=None)[0] for k in range(2)]
    err = np.array([[abs(np.exp(features(*p) @ coef[k]) / np.exp(y[len(pts) + i, k]) - 1) for k in range(2)] for i, p in enumerate(held)])
    PATH.write_text(json.dumps({"f": coef[0].tolist(), "sigma": coef[1].tolist(), "grid": GRID,
                                "held_out_max_rel_err": {"f": float(err[:, 0].max()), "sigma": float(err[:, 1].max())}}, indent=1))
    print("held-out max relative error: f %.4f  sigma %.4f" % (err[:, 0].max(), err[:, 1].max()))


if __name__ == "__main__":
    if sys.argv[1:] == ["build"]:
        build()
