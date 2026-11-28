"""The shadow's residuals, windows and state (docs/unify-plan/05 §8.3–8.4, P2.4a). Pure numpy: the engine (child process) and
the offline replay feed it; nothing here runs a simulator.

A sample is one real STATUS reading per leg whose stamp moved and whose qok bit is set, at its read time τ = stamp − θ
(ident/log.py Run.read_t; θ = ClockSync.theta, G474 − host). The residual is real − shadow in encoder space at τ:
q_real − (crank_shadow(τ) − zero), zero = the real host's calibration (host.cal), i.e. (q_real + zero) − crank_shadow(τ);
crank angles here are from pose 0 (the encoders' frame before the zero error). Windows: a sliding NOW_S for `now` (each leg's
rms), and the last completed WINDOW_S for q / rms / max / bias / pose / delay_ms (host/tapestat.py, the one run statistic).
Masked readings are counted by reason, never scored."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np

from host import tapestat

MASKS = ("off", "nan", "lost", "settle", "behind", "paused")
NOW_S, WINDOW_S = 0.25, 2.0  # s: the sliding `now`, the completed window
DRIFT_HOLD, STATE_HOLD = 0.25, 0.1  # s: a residual over the threshold, a real state the shadow does not share, before `drift`
STATUS_LOST, ANSWER_LOST, LAG_LOST = 0.05, 0.5, 1.5  # s: no STATUS (linkcore LINK_TIMEOUT), no answer from the child, behind
MIN_PEAK = 10.0  # deg/s: a window slower than this has no delay (tapestat)
POSE_ROWS = 50  # readings a window's pose residual is computed on (evenly spaced): FK is the costly part
DEG = 180 / np.pi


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
        out.append(float(np.sqrt(np.mean(e ** 2))) if len(e) else None)
    return out


def window(rows: list[Row], t0: float, t1: float, fk=None, min_peak: float = MIN_PEAK) -> dict:
    """A window's statistics: per leg rms (q), all legs' rms / max / bias (rad), the pose residual's rms per axis (mm, deg:
    fk(crank[6]) -> pose[6], or no pose), the delay (ms, positive: the real machine behind the shadow; None: too slow)."""
    e = np.concatenate([r.real[r.ok] - r.shadow[r.ok] for r in rows]) if rows else np.zeros(0)
    out = {"t0": t0, "t1": t1, "window_s": t1 - t0, "n": int(len(e)), "q": per_leg_rms(rows),
           "rms": float(np.sqrt(np.mean(e ** 2))) if len(e) else None, "max": float(np.abs(e).max()) if len(e) else None,
           "bias": float(e.mean()) if len(e) else None, "pose": None, "delay_ms": None}
    full = [r for r in rows if r.ok.all()]
    if fk is not None and full:
        pick = [full[k] for k in np.unique(np.linspace(0, len(full) - 1, min(POSE_ROWS, len(full))).astype(int))]
        d = np.array([np.asarray(fk(r.real)) - np.asarray(fk(r.shadow)) for r in pick])
        out["pose"] = np.sqrt((d ** 2).mean(0)).tolist()
    t = np.array([r.t for r in full])
    if len(t) >= 2 and np.all(np.diff(t) > 0):
        s = tapestat.stat(t, np.array([r.shadow for r in full]) * DEG, np.array([r.real for r in full]) * DEG, min_peak=min_peak)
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

    def now(self) -> list[float | None]:
        rows = self.samples.rows
        return per_leg_rms(self.samples.between(rows[-1].t - NOW_S, np.inf)) if rows else [None] * 6


class StateMachine:
    """§8.4: warming, paused, lost, off, drift, tracking — and uncal (no threshold: the numbers, no verdict)."""

    def __init__(self, threshold: float | None):
        self.threshold = threshold
        self.over_since: float | None = None  # a leg over the threshold since
        self.diff_since: float | None = None  # the real state not the shadow's since
        self.state, self.why = "warming", None

    def update(self, t: float, *, warming=False, paused=False, real_state=None, shadow_state=None, last_status=None,
               answer_age=0.0, lag_s=0.0, now=None, refused=None) -> tuple[str, str | None]:
        self.state, self.why = self._judge(t, warming, paused, real_state, shadow_state, last_status, answer_age, lag_s,
                                           now, refused)
        return self.state, self.why

    def _judge(self, t, warming, paused, real_state, shadow_state, last_status, answer_age, lag_s, now, refused):
        if warming:
            return "warming", None
        if paused:
            return "paused", "the hub's tick is late: the shadow waits"
        if last_status is None or t - last_status > STATUS_LOST:
            return "lost", "no STATUS from the machine"
        if answer_age > ANSWER_LOST:
            return "lost", "no answer from the shadow"
        if lag_s > LAG_LOST:
            return "lost", f"the shadow is {lag_s:.1f} s behind"
        differ = real_state is not None and shadow_state is not None and real_state != shadow_state
        self.diff_since = (self.diff_since if self.diff_since is not None else t) if differ else None
        if self.threshold is None:
            return ("off", "machine off: nothing to compare") if real_state != "on" else ("uncal", "no shadow floor: numbers only")
        if refused:
            return "drift", f"python fw refused {refused}"
        if differ and t - self.diff_since >= STATE_HOLD:
            return "drift", f"real {real_state}, shadow {shadow_state}"
        if real_state != "on":
            self.over_since = None
            return "off", "machine off: nothing to compare"
        worst = None if now is None else max(((x, i) for i, x in enumerate(now) if x is not None), default=None)
        if worst is not None and worst[0] > self.threshold:
            self.over_since = self.over_since if self.over_since is not None else t
            if t - self.over_since >= DRIFT_HOLD:
                return "drift", f"leg {worst[1]} {worst[0]:.4f} rad > {self.threshold:.4f}"
        else:
            self.over_since = None
        return "tracking", None
