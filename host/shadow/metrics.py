"""The shadow's residuals and windows. Pure numpy: the engine and
the offline replay feed it; nothing here runs a simulator.

A sample is one real STATUS reading per leg whose stamp moved and whose qok bit is set, at its read time τ = stamp − θ
(host/tapes/runlog.py Run.read_t; θ = ClockModel.theta, G474 − host). The residual is real − shadow in encoder space at τ:
q_real − (crank_shadow(τ) − zero), zero = the real host's calibration (host.cal), i.e. (q_real + zero) − crank_shadow(τ);
crank angles here are from pose 0 (the encoders' frame before the zero error). Windows: the last completed WINDOW_S for
q / rms / max / bias / pose / delay_ms (host/tapes/tapestat.py, the one run statistic). The G474 reads the legs in turn, so a
STATUS moves one or two legs' stamps: pose and delay need all six at one time, and take each leg's readings interpolated to the
readings' times (`on_one_clock`; a real REAL log had no STATUS with all six fresh in 216 s, #1048).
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
    one = on_one_clock(rows)
    if one is None:
        return out
    t, real, shadow = one
    if fk is not None:
        pick = np.unique(np.linspace(0, len(t) - 1, min(POSE_ROWS, len(t))).astype(int))
        d = np.array([np.asarray(fk(real[k])) - np.asarray(fk(shadow[k])) for k in pick])
        out["pose"] = np.sqrt((d**2).mean(0)).tolist()
    s = tapestat.stat(t, np.degrees(shadow), np.degrees(real), min_peak=min_peak)
    out["delay_ms"] = None if s.get("slow") else s["delay_ms"]
    return out


def on_one_clock(rows: list[Row]) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """All six legs at one time: each leg's scored readings (real and shadow, both at that leg's own τ) interpolated to the readings'
    times that every leg has a reading on both sides of -> (t, real, shadow), N and N x 6; None when a leg has fewer than two or fewer
    than two times are left. Real and shadow are taken at the same τ, so the interpolation moves neither against the other."""
    t = np.unique([r.t for r in rows])
    legs = []
    for i in range(6):
        got = np.array([(r.tau[i], r.real[i], r.shadow[i]) for r in rows if r.ok[i]])
        if len(got) < 2:
            return None
        got = got[np.argsort(got[:, 0], kind="stable")]
        legs.append(got)
    t = t[(t >= max(g[0, 0] for g in legs)) & (t <= min(g[-1, 0] for g in legs))]
    if len(t) < 2:
        return None
    real = np.stack([np.interp(t, g[:, 0], g[:, 1]) for g in legs], 1)
    shadow = np.stack([np.interp(t, g[:, 0], g[:, 2]) for g in legs], 1)
    return t, real, shadow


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


def _q(values: list[float], q: float) -> float | None:
    return float(np.quantile(values, q)) if values else None


def _per_leg(windows: list[dict]) -> tuple[list[float | None] | None, list[float | None] | None, list[int]]:
    """Each leg's rms residual (rad) at the median and p90 of the windows that scored it, and how many did: a leg with no scored reading
    in a window is None there (per_leg_rms; #1076)."""
    q = [w["q"] for w in windows if w.get("q") is not None]
    if not q:
        return None, None, []
    legs = [[row[i] for row in q if row[i] is not None] for i in range(len(q[0]))]
    return [_q(v, 0.5) for v in legs], [_q(v, 0.9) for v in legs], [len(v) for v in legs]


def card(windows: list[dict]) -> dict:
    """A replay's windows summed up: per leg the residual rms (rad) at the median and p90 of the windows that scored that leg, the worst
    window's max, the median bias, the pose error (mm, deg) per axis at the median window, and the delay (ms) at the median and p90 of the
    windows that measured one."""
    q_median, q_p90, q_windows = _per_leg(windows)
    pose = np.array([w["pose"] for w in windows if w.get("pose")])
    delay = [w["delay_ms"] for w in windows if w.get("delay_ms") is not None]
    return {
        "windows": len(windows),
        "q_median": q_median,
        "q_p90": q_p90,
        "q_windows": q_windows,
        "max": max((w["max"] for w in windows if w.get("max") is not None), default=None),
        "bias_median": _q([w["bias"] for w in windows if w.get("bias") is not None], 0.5),
        "pose_median": np.median(pose, 0).tolist() if len(pose) else None,
        "pose_windows": len(pose),
        "delay_ms_median": _q(delay, 0.5),
        "delay_ms_p90": _q(delay, 0.9),
        "delay_windows": len(delay),
    }


def card_text(c: dict, res: dict, inputs: dict) -> str:
    """The card as the replay prints it: residuals in mrad."""

    def mrad(v: list[float | None] | None) -> str:
        return "-" if v is None else " ".join("-" if x is None else f"{1e3 * x:.2f}" for x in v)

    masked = ", ".join(f"{k} {n}" for k, n in res.get("masked", {}).items() if n)
    pose = "-" if c["pose_median"] is None else " ".join(f"{x:.3f}" for x in c["pose_median"])
    delay = (
        "-"
        if c["delay_ms_median"] is None
        else f"{c['delay_ms_median']:.2f} ms (p90 {c['delay_ms_p90']:.2f}, {c['delay_windows']} of {c['windows']} windows)"
    )
    cal, rig = inputs["calibration"], inputs["rig"]
    cal_name = cal.get("file") or f"rev {cal.get('rev')}"
    rig_name = rig.get("file") or "the one the log names"
    return "\n".join(
        (
            f"windows {c['windows']} ({WINDOW_S:g} s), skipped {res.get('skipped')}, masked: {masked or 'none'}",
            f"residual rms per leg, mrad: median {mrad(c['q_median'])}; p90 {mrad(c['q_p90'])} (windows per leg {' '.join(map(str, c['q_windows']))})",
            f"worst window max {mrad(None if c['max'] is None else [c['max']])} mrad, median bias {mrad(None if c['bias_median'] is None else [c['bias_median']])} mrad",
            f"pose error, median over the windows (x y z mm, roll pitch yaw deg): {pose} ({c['pose_windows']} windows)",
            f"delay, real behind shadow: {delay}",
            f"calibration: {cal_name}"
            + (
                f" then {len(cal['switched'])} rev switch(es), last rev {cal['switched'][-1]}"
                if cal.get("switched")
                else ""
            ),
            f"rig: {rig_name} (sha256 {rig['sha'][:12]})",
        )
    )
