"""The identification protocol: trajectories about home that excite the legs (all six together) without breaking the bench's limits.

    uv run python -m host.analysis.protocol OUTDIR     writes OUTDIR/<name>.json = {"name", "dt", "traj"} (traj: N x 6 theta, dt 5 ms)

Each starts and ends at rest at HOME (theta 16), so it can be posted to a daemon right after `arrive`ing at home and replayed
(host/analysis/replay.py). Amplitude is velocity-limited: a chirp's A(f) = min(amax, vmax / (2 pi f)), so its speed never passes `vmax`;
a step ramps at `slew`. The numbers are the protocol's (PROTOCOL): `vmax` is the stated speed bound the tests hold each trajectory to.
  p1_chirp_lin          0.2 -> 15 Hz linear chirp, 40 s, amax 8 deg, vmax 60 deg/s: the fit set
  p2_chirp_log_holdout  0.5 -> 10 Hz log chirp, 30 s, amax 4 deg, vmax 40 deg/s: held out of the fit
  p3_steps              steps of +3 -3 +10 -10 +20 -5 deg, slew 200 deg/s, 0.8 s holds: the nonlinear (rate limit, friction) look"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys

import numpy as np

DT, HOME = 0.005, 16.0  # s; theta (deg) of the legs' home


def chirp(f0: float, f1: float, T: float, amax: float, vmax: float, log: bool, ramp: float = 1.0) -> np.ndarray:
    """theta (deg, one leg) of a sine sweeping f0 -> f1 Hz over T s about HOME, faded in and out over `ramp` s (rest at both ends)."""
    t = np.arange(0, T + DT / 2, DT)
    k = (f1 / f0) ** (1 / T)
    ph = 2 * np.pi * (f0 * (k ** t - 1) / np.log(k) if log else f0 * t + (f1 - f0) * t ** 2 / (2 * T))
    f = f0 * k ** t if log else f0 + (f1 - f0) * t / T
    A = np.minimum(amax, vmax / (2 * np.pi * f))
    env = np.minimum(1, np.minimum(t, T - t) / ramp)
    return HOME + A * env * np.sin(ph)


def _ramp(cur: float, tgt: float, slew: float) -> list[float]:
    n = math.ceil(abs(tgt - cur) / slew / DT - 1e-9)  # (ceil: the speed is at most `slew`)
    return [] if n < 1 else list(np.linspace(cur, tgt, n + 1)[1:])


def steps(levels: list[float], slew: float, hold: float) -> np.ndarray:
    """theta (deg, one leg): from HOME to HOME + each level in turn (a ramp at `slew` deg/s, then `hold` s), then back to HOME."""
    x, cur = [HOME], HOME
    for lv in levels:
        tgt = HOME + lv
        x += _ramp(cur, tgt, slew) + [tgt] * int(hold / DT)
        cur = tgt
    return np.array(x + _ramp(cur, HOME, slew) + [HOME] * int(hold / DT))


# name -> (theta of one leg, vmax deg/s: the bound its speed is held to)
PROTOCOL = {"p1_chirp_lin": (chirp(0.2, 15, 40, 8, 60, False), 60.0),
            "p2_chirp_log_holdout": (chirp(0.5, 10, 30, 4, 40, True), 40.0),
            "p3_steps": (steps([3, -3, 10, -10, 20, -5], 200, 0.8), 200.0)}


def trajectories() -> dict[str, dict]:
    """name -> {"name", "dt", "traj"} (all six legs the same)."""
    return {n: {"name": n, "dt": DT, "traj": np.tile(x[:, None], (1, 6)).tolist()} for n, (x, _) in PROTOCOL.items()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m host.analysis.protocol", description=(__doc__ or "").splitlines()[0])
    ap.add_argument("outdir")
    a = ap.parse_args(argv)
    os.makedirs(a.outdir, exist_ok=True)
    for n, tr in trajectories().items():
        with open(os.path.join(a.outdir, f"{n}.json"), "w") as f:
            json.dump(tr, f)
        th = np.array(tr["traj"])
        print(n, f"{len(th) * DT:.1f} s", "theta", th.min().round(1), th.max().round(1), "vmax", round(float(np.abs(np.diff(th[:, 0])).max() / DT), 1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
