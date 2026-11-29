"""Still frames of the board, pure numpy (06 P3.7a): what the calibration fit and the skip monitor both read a still from.

Moved here from ident/boardcal.py so that the skip monitor (host/skipmonitor.py) can take a still without importing balance.camera, and with
it mujoco. A still is a run of camd frames where the cranks and the board hold still; `stills()` finds them, `rows_q()` gives each frame its
crank angle (q, rad) from legsd's theta or the hub's q.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from host.crankrig.crankmap import th_q  # the one definition of the crank map

# a still: this long (s), every leg within STILL_DEG of its first frame (0.05° of crank ≈ 0.1 mm of plate: the real gate), the
# corners' median shift within STILL_PX (a median: one frame's 0.1–0.2 px noise peaks past 0.5 px over 140 coordinates)
STILL_S, STILL_DEG, STILL_PX = 0.4, 0.05, 1.0
MIN_IDS = 12


@dataclass
class Still:
    t: tuple[float, float]
    q: np.ndarray  # (6,) rad: the host's crank angle (host/crankrig/crankmap.th_q of legsd's theta)
    ids: np.ndarray
    px: np.ndarray  # (k, 2) raw OpenCV pixels, the median over the still
    frames: int


def rows_q(rows: list[dict]) -> list[dict]:
    """Each row's crank angle q (rad): a row carrying legsd's theta (deg) is converted with th_q; one carrying q (the hub) keeps it;
    a row with neither is not a still (stills() skips it)."""
    out = []
    for r in rows:
        if "q" not in r and "theta" in r:
            r = {**r, "q": np.radians([th_q(i, th) for i, th in enumerate(r["theta"])]).tolist()}
        out.append(r)
    return out


def stills(rows: list[dict]) -> list[Still]:
    """Runs of frames (rows_q's q) where every leg stays within STILL_DEG and the corners' median shift within STILL_PX, ≥ STILL_S."""
    out, run = [], []

    def close(run):
        if len(run) < 3 or run[-1]["t"] - run[0]["t"] < STILL_S:
            return
        common = set(run[0]["ids"]).intersection(*[r["ids"] for r in run[1:]])
        ids = np.array(sorted(common), int)
        if len(ids) < MIN_IDS:
            return
        px = np.median([np.array(r["px"])[[r["ids"].index(i) for i in ids]] for r in run], 0)
        out.append(Still((run[0]["t"], run[-1]["t"]), np.mean([r["q"] for r in run], 0), ids, px, len(run)))

    for r in rows:
        if "q" not in r or len(r["ids"]) < MIN_IDS:
            close(run)
            run = []
            continue
        if run:
            a = run[0]
            moved_deg = np.degrees(np.abs(np.subtract(r["q"], a["q"]))).max()
            both = sorted(set(r["ids"]) & set(a["ids"]))
            d = np.array(r["px"])[[r["ids"].index(i) for i in both]] - np.array(a["px"])[[a["ids"].index(i) for i in both]]
            moved_px = float(np.median(np.hypot(*d.T))) if both else np.inf
            if moved_deg > STILL_DEG or moved_px > STILL_PX:
                close(run)
                run = []
        run.append(r)
    close(run)
    return out

