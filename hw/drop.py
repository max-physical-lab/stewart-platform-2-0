"""The ball's drop: where the drops the Monte Carlo verifies land (DROP, drop_case), and when a run counts as landed and settled
(LANDED_MM, DWELL, SETTLE_MM). Light (numpy only): the host's world dice (host/world/pitch.py), its frames and the
real path (host/served/realframe.py) read it without the scenarios' camera and simulator."""

from __future__ import annotations

import math

import numpy as np

SETTLE_MM = 5.0  # mm: how far the platform may sit from settled before the run counts as landed
LANDED_MM = 0.5  # gap under the ball: still bouncing above it
DWELL = 0.5  # s settled before the run ends


def judge_table() -> dict:
    """What counts as a caught ball, as evals/scenarios.py judges a run: hello.judge on every machine (host/session/hostframe.py machine_hello),
    which the catch page reads, and the run meta's settle_mm (host/served/tape_export.py run_doc)."""
    return {"settle": SETTLE_MM, "landed_mm": LANDED_MM, "dwell": DWELL}


# The drops the Monte Carlo draws (evals/montecarlo.py, drop_case), and so
# verifies: within r mm of the center, height mm above the plate, each
# sideways velocity component within ±v/√2 mm/s (DROP_V: host/world/pitch.py's
# `verified` label is this square).
DROP = {"r": 60.0, "height": (10.0, 40.0), "v": 200.0}
DROP_V = DROP["v"] / math.sqrt(2)  # mm/s, per component


def drop_case(rng: np.random.Generator, u: np.ndarray) -> dict:
    """One of the drops the Monte Carlo verifies, toward unit u (2,) from the center: {xy, height, v} (plate mm,
    mm, mm/s; unrounded: evals/montecarlo.py rounds its cases, the live session's dice (host/world/world.py) not)."""
    return {"xy": u * DROP["r"] * np.sqrt(rng.uniform()), "height": float(rng.uniform(*DROP["height"])),
            "v": rng.uniform(-1, 1, 2) * DROP["v"] / np.sqrt(2)}
