"""The ball's drop: where the drops the Monte Carlo verifies land (DROP, drop_case), and when a run counts as landed and settled
(LANDED_MM, DWELL, SETTLE_MM), and the catch page's phase limits (ARM_MM, WAIT_S, BOUNCE_MM). Light (numpy only): the host's world dice
(host/world/pitch.py), its frames and the real path (host/served/realframe.py) read it without the scenarios' camera and simulator."""

from __future__ import annotations

import math

import numpy as np

SETTLE_MM = 5.0  # mm: how far the platform may sit from settled before the run counts as landed
LANDED_MM = 0.5  # gap under the ball: still bouncing above it
DWELL = 0.5  # s settled before the run ends
ARM_MM = 5.0  # mm: a drop starts ≥ 10 mm up (DROP height); the ball before it rests or hops lower
WAIT_S = 1.0  # s of frames without the dropped ball before the drop counts as never coming
BOUNCE_MM = 15.0  # mm: a fall turning to a rise below this is a bounce (≥ one frame of fall at impact)


def judge_table() -> dict:
    """What the catch page and evals/scenarios.py judge a caught ball by: hello.judge on every machine (host/session/hostframe.py
    machine_hello), which the catch page reads, and the run meta's settle_mm (host/served/tape_export.py run_doc)."""
    return {
        "settle": SETTLE_MM,
        "landed_mm": LANDED_MM,
        "dwell": DWELL,
        "arm_mm": ARM_MM,
        "wait_s": WAIT_S,
        "bounce_mm": BOUNCE_MM,
    }


# The drops the Monte Carlo draws (evals/montecarlo.py, drop_case), and so
# verifies: within r mm of the center, height mm above the plate, each
# sideways velocity component within ±v/√2 mm/s (DROP_V: host/world/pitch.py's
# `verified` label is this square).
DROP = {"r": 60.0, "height": (10.0, 40.0), "v": 200.0}
DROP_V = DROP["v"] / math.sqrt(2)  # mm/s, per component


def drop_case(rng: np.random.Generator, u: np.ndarray) -> dict:
    """One of the drops the Monte Carlo verifies, toward unit u (2,) from the center: {xy, height, v} (plate mm,
    mm, mm/s; unrounded: evals/montecarlo.py rounds its cases, the live session's dice (host/world/world.py) not)."""
    return {
        "xy": u * DROP["r"] * np.sqrt(rng.uniform()),
        "height": float(rng.uniform(*DROP["height"])),
        "v": rng.uniform(-1, 1, 2) * DROP["v"] / np.sqrt(2),
    }
