"""The shadow's residuals and windows. Pure numpy: the engine and
the offline replay feed it; nothing here runs a simulator.

A sample is one real STATUS reading per leg whose stamp moved and whose qok bit is set, at its read time τ = stamp − θ
(host/tapes/runlog.py Run.read_t; θ = ClockModel.theta, G474 − host). The residual is real − shadow in encoder space at τ:
q_real − (crank_shadow(τ) − zero), zero = the real host's calibration (host.cal), i.e. (q_real + zero) − crank_shadow(τ);
crank angles here are from pose 0 (the encoders' frame before the zero error). Windows: the last completed WINDOW_S for
q / rms / max / bias / pose / delay_ms (host/tapes/tapestat.py, the one run statistic).
Masked readings are counted by reason, never scored."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np

from host.tapes import tapestat

MASKS = ("off", "nan", "settle", "behind")
NOW_S, WINDOW_S = 0.25, 2.0  # s: the samples kept beyond two windows (the margin), the completed window
POSE_ROWS = 50  # readings a window's pose residual is computed on (evenly spaced): FK is the costly part


@dataclass(frozen=True)
class Row:
    t: float  # host s: the reading's time (the legs' mean τ)
    tau: np.ndarray  # host s: each leg's read time
    real: np.ndarray  # crank rad from pose 0: q_real + zero
    shadow: np.ndarray  # crank rad from pose 0: the shadow's truth at tau
    ok: np.ndarray  # bool: the leg's reading is scored


class Samples:
    """The scored readings of the last few windows, and the masked ones counted by reason."""

    def __init__(self, keep: float = 2 * WINDOW_S + NOW_S):
        self.keep, self.rows = keep, deque()
        self.masked: dict[str, int] = dict.fromkeys(MASKS, 0)
        self.prev: np.ndarray | None = None

    def add(self, status, theta: float, shadow_crank_at, cal, mask_reason: str | None = None) -> int:
        """One STATUS event (host/shadow/events.py Status): the legs scored (0 when masked). `shadow_crank_at(tau[6])`: the
        shadow's crank truth (rad from pose 0) at each leg's τ, or None when its record does not reach τ (`behind`)."""
        stamp, q = np.asarray(status.stamp, float), np.asarray(status.q, float)
        moved = np.ones(6, bool) if self.prev is None else stamp != self.prev
        self.prev = stamp.copy()
        qok = np.array([status.qok >> i & 1 for i in range(6)], bool)
        live = moved & qok
        finite = np.isfinite(q) & np.isfinite(stamp)
        if mask_reason is not None:
            self.masked[mask_reason] += int(live.sum())
            return 0
        self.masked["nan"] += int((live & ~finite).sum())
        ok = live & finite
        if not ok.any():
            return 0
        tau = np.where(finite, stamp, np.nan) - theta
        crank = shadow_crank_at(np.where(ok, tau, np.nanmax(tau[ok])))
        if crank is None:
            self.masked["behind"] += int(ok.sum())
            return 0
        zero = np.zeros(6) if cal is None else np.asarray(cal, float)
        self.rows.append(Row(float(np.mean(tau[ok])), tau, q + zero, np.asarray(crank, float), ok))
        while self.rows and self.rows[0].t < self.rows[-1].t - self.keep:
            self.rows.popleft()
        return int(ok.sum())

    def between(self, t0: float, t1: float) -> list[Row]:
        return [r for r in self.rows if t0 <= r.t < t1]


def per_leg_rms(rows: list[Row]) -> list[float | None]:
    """Each leg's rms residual (rad) over its scored readings; None for a leg with none."""
    out = []
    for i in range(6):
        e = np.array([r.real[i] - r.shadow[i] for r in rows if r.ok[i]])
        out.append(float(np.sqrt(np.mean(e**2))) if len(e) else None)
    return out


def window(rows: list[Row], t0: float, t1: float, fk=None, min_peak: float = tapestat.MIN_PEAK) -> dict:
    """A window's statistics: per leg rms (q), all legs' rms / max / bias (rad), the pose residual's rms per axis (mm, deg:
    fk(crank[6]) -> pose[6], or no pose), the delay (ms, positive: the real machine behind the shadow; None: too slow)."""
    e = np.concatenate([r.real[r.ok] - r.shadow[r.ok] for r in rows]) if rows else np.zeros(0)
    out = {
        "t0": t0,
        "t1": t1,
        "window_s": t1 - t0,
        "n": int(len(e)),
        "q": per_leg_rms(rows),
        "rms": float(np.sqrt(np.mean(e**2))) if len(e) else None,
        "max": float(np.abs(e).max()) if len(e) else None,
        "bias": float(e.mean()) if len(e) else None,
        "pose": None,
        "delay_ms": None,
    }
    full = [r for r in rows if r.ok.all()]
    if fk is not None and full:
        pick = [full[k] for k in np.unique(np.linspace(0, len(full) - 1, min(POSE_ROWS, len(full))).astype(int))]
        d = np.array([np.asarray(fk(r.real)) - np.asarray(fk(r.shadow)) for r in pick])
        out["pose"] = np.sqrt((d**2).mean(0)).tolist()
    t = np.array([r.t for r in full])
    if len(t) >= 2 and np.all(np.diff(t) > 0):
        s = tapestat.stat(t, np.degrees([r.shadow for r in full]), np.degrees([r.real for r in full]), min_peak=min_peak)
        out["delay_ms"] = None if s.get("slow") else s["delay_ms"]
    return out


class Windows:
    """Samples, the sliding `now` and the last completed window, on the readings' clock."""

    def __init__(self, fk=None, every: float = WINDOW_S):
        self.samples, self.fk, self.every = Samples(), fk, every
        self.start: float | None = None
        self.last: dict | None = None

    def add(self, status, theta, shadow_crank_at, cal, mask_reason=None) -> int:
        n = self.samples.add(status, theta, shadow_crank_at, cal, mask_reason)
        rows = self.samples.rows
        if rows:
            t = rows[-1].t
            start = t if self.start is None else self.start
            while t >= start + self.every:
                self.last = window(self.samples.between(start, start + self.every), start, start + self.every, self.fk)
                start += self.every
            self.start = start
        return n
