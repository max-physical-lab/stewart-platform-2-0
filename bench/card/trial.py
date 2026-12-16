"""One Balance trial as the scorecard reads it, from either machine: the ball's sightings, the commanded tilt, the target moves.

SIM and REAL give the same `Trial`: a tape (bench/ballrun.py read_ball: any recorded run, a hub's `--record`, simulated or real) or the in-process
simulator's log (evals/scenarios.py run). Every later number (bench/card/measure.py) is a function of this and nothing else, so the same
metric on the two machines is the same arithmetic on the same kind of record. Sightings only: a frame without the ball is not in `xy`.
Dense data is thinned to SIGHT_HZ (a simulated 1 kHz log would otherwise differ from a 60 Hz camera in every speed it takes), and the tilt is
resampled to TILT_HZ, so a rate taken from it is the same on both.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
from numpy.typing import NDArray

SIGHT_HZ = 60.0
TILT_HZ = 50.0


@dataclass(frozen=True)
class Trial:
    t: NDArray[np.float64]  # (n,) s, the ball's sightings (increasing), on the trial's clock
    xy: NDArray[np.float64]  # (n, 2) mm on the plate
    tilt_t: NDArray[np.float64]  # (m,) s, a uniform TILT_HZ grid
    tilt: NDArray[np.float64]  # (m, 2) deg: the commanded (roll, pitch) from the level the balancer started at
    marks: tuple[
        tuple[float, float, float], ...
    ]  # (t, x, y): each move of the target, on the same clock; the first target is `goal0`
    t_end: float  # s: the trial's end (a ball unseen at the end shows as a gap to it)
    cap_deg: float  # the law's tilt cap (deg): its cone
    goal0: tuple[float, float] = (0.0, 0.0)
    edge_mm: float = 140.0  # the plate's radius (rig platform.radius): a ball farther than this is off it
    seen_pct: float = 100.0  # share of the camera's frames that had the ball
    meta: dict[str, Any] = field(
        default_factory=dict
    )  # variant, source (sim|real), ball {radius_mm, breakaway_deg, …}, seed, case

    def to_dict(self) -> dict[str, Any]:
        """The trial as JSON (the raw record a run keeps, so it can be scored again on axes that did not exist when it ran): sightings to 0.1 ms and
        0.01 mm, the tilt to 0.001 deg; the tilt's times are the uniform grid (not stored)."""
        return {
            "t": np.round(self.t, 4).tolist(),
            "xy": np.round(self.xy, 2).tolist(),
            "tilt": np.round(self.tilt, 3).tolist(),
            "marks": [list(m) for m in self.marks],
            "t_end": round(self.t_end, 4),
            "goal0": list(self.goal0),
            "cap_deg": self.cap_deg,
            "edge_mm": self.edge_mm,
            "seen_pct": self.seen_pct,
            "meta": self.meta,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Trial:
        tilt = np.asarray(d["tilt"], float).reshape(-1, 2)
        return cls(
            np.asarray(d["t"], float),
            np.asarray(d["xy"], float).reshape(-1, 2),
            np.arange(len(tilt)) / TILT_HZ,
            tilt,
            tuple((float(a), float(b), float(c)) for a, b, c in d["marks"]),
            float(d["t_end"]),
            float(d["cap_deg"]),
            (float(d["goal0"][0]), float(d["goal0"][1])),
            float(d["edge_mm"]),
            float(d["seen_pct"]),
            d["meta"],
        )


def thin(t: NDArray[np.float64], hz: float) -> NDArray[np.intp]:
    """The indices of `t` that leave no two samples closer than 1/hz (all of them for data already sparser)."""
    keep = [0]
    for i in range(1, len(t)):
        if t[i] - t[keep[-1]] >= 1.0 / hz - 1e-9:
            keep.append(i)
    return np.array(keep, dtype=np.intp)


def of(
    t: NDArray[np.float64],
    xy: NDArray[np.float64],
    tick_t: NDArray[np.float64],
    tilt: NDArray[np.float64],
    marks: list[tuple[float, float, float]],
    t_end: float,
    **kw: Any,
) -> Trial:
    """A trial from raw samples: sightings (`t`, `xy`; NaN rows are dropped), the commanded tilt per tick (`tick_t`, `tilt` (k, 2) deg), the target
    moves, all on one clock; the clock starts at the first of the sightings or ticks."""
    seen = np.isfinite(xy[:, 0]) & np.isfinite(t)
    t, xy = t[seen], xy[seen]
    t0 = float(min(t[0] if len(t) else tick_t[0], tick_t[0]))
    t, tick_t = t - t0, tick_t - t0
    i = thin(t, SIGHT_HZ) if len(t) else np.empty(0, dtype=np.intp)
    grid = np.arange(0.0, max(float(tick_t[-1]), 0.0), 1.0 / TILT_HZ)
    base = tilt[0]
    rel = np.stack([np.interp(grid, tick_t, tilt[:, k] - base[k]) for k in (0, 1)], axis=1)
    return Trial(t[i], xy[i], grid, rel, tuple((m - t0, x, y) for m, x, y in marks), t_end - t0, **kw)


def from_log(log: dict[str, Any], marks: list[tuple[float, float, float]] | None = None, **kw: Any) -> Trial:
    """A trial of the in-process simulator (evals/scenarios.py `run`'s log: `t`, `pos` the ball's truth, `cmd` the commanded pose)."""
    t = np.asarray(log["t"], float)
    return of(
        t,
        np.asarray(log["pos"], float)[:, :2],
        t,
        np.asarray(log["cmd"], float)[:, 3:5],
        marks or [],
        float(t[-1]),
        **kw,
    )
