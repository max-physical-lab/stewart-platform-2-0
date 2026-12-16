"""#308 trace: one trial of the boot-flip sweep (evals/montecarlo draws, seed 5), every host.session.simtrial.Trial.run call logged.

Records the physical crank of every leg (MuJoCo qpos, rad) at 5 ms rows from the trial's first walk (the base move and WARMUP run
inside Trial.run before the disturbance) and reports each leg's first jump of more than JUMP deg between two rows, plus the
crank at the first row, against a lash=0 run of the same trial.

    PYTHONPATH=. uv run python bench/results/2026-12-04-lash/trace_flip.py lash=1.2 0
"""

from __future__ import annotations

import sys

import numpy as np

from evals import montecarlo as mc
from evals import scenarios
from evals.perturb import parse
from host.session import simtrial

JUMP = 10.0  # deg between two consecutive rows: a turn (22.5 deg) is a jump, a settle is not


def traced_run(store: list):
    """Trial.run, wrapped so each call's log (from its first row) is kept in `store` before the caller sees it."""
    orig = simtrial.Trial.run

    def run(self, duration, log_every=0.005):
        log = orig(self, duration, log_every)
        store.append(log)
        return log

    return run, orig


def main(pert: str, index: int) -> None:
    rng = np.random.default_rng(5)
    draws = [mc.draw(rng) for _ in range(index + 1)]
    _, case, ball, cam = (index, *draws[index])
    store: list = []
    run, orig = traced_run(store)
    simtrial.Trial.run = run
    try:
        m, _ = scenarios.run(case, ball, camera=cam, seed=index, perturb=parse(pert))
    finally:
        simtrial.Trial.run = orig
    joints = np.degrees(
        np.concatenate([lg["joints"] for lg in store])[:, :, 0]
    )  # (rows, 6): each leg's crank (joints: rows × legs × 6)
    t = np.concatenate(
        [lg["t"] + lg.get("t0", 0.0) for lg in store]
    )  # (scenarios.run shifts the last call's t to its start)
    print(
        f"{pert} trial {index} case {case['kind']} ball {ball}: rows {len(t)}, lost {m['lost']}, settle {m['settle']}"
    )
    print("row0 crank deg:", np.round(joints[0], 2).tolist())
    n0 = len(store[0]["t"])  # rows of the warmup call (its end is the disturbance's start)
    print("crank at warmup end (deg):", np.round(joints[n0 - 1], 2).tolist())
    print("crank at disturbance start (deg):", np.round(joints[n0], 2).tolist())
    print("min deg:", np.round(joints.min(0), 2).tolist())
    print("max deg:", np.round(joints.max(0), 2).tolist())
    for leg in range(6):
        d = np.abs(np.diff(joints[:, leg]))
        k = np.flatnonzero(d > JUMP)
        if k.size:
            i = k[0]
            print(
                f"leg {leg}: first jump {d[i]:.1f} deg at t={t[i + 1]:.4f} s row {i + 1}: {joints[i, leg]:.2f} -> {joints[i + 1, leg]:.2f}"
            )
        else:
            print(f"leg {leg}: no jump over {JUMP} deg")


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]))
