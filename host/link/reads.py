"""What a drive's read IS, and how often and how freshly it arrives: defined once, for a recorded run (host/tapes/runlog.py `Run`):
a per-tick series of one drive's G474 stamp.

A read is new when the stamp it carries moves: the G474 stamps each position read with its own TIM time (host/clock/model.py), and the
STATUS that carries it comes every tick, so a stamp repeats until the next read. (The host-time stamp `stamp − theta` is NOT an
identity: the clock fit's theta changes with every STATUS, so one read looks like many.) Legacy .npz files kept only that host-time
stamp: for them a jump of more than LEGACY_JUMP is a new read (theta drifts by < 0.1 ms between ticks). A stamp that goes BACK
(the G474 restarted and counts from 0) is a new read too; the interval across the restart is left out, so no interval is negative.

The firmware's own thresholds for a read that is too old or a drive that stopped following its F5s are read from its header
(host/link/fwcfg.py `const`: firmware/g474/core/fw_cfg.h), not copied: `follow_stalls` is firmware/g474/core/fw_reads.c `follow_check` on a recorded run.
"""

from __future__ import annotations

import math

import numpy as np

from host.link.fwcfg import const

LEGACY_JUMP = 2e-3  # s: a legacy host-time stamp that moved this much between ticks is a new read
ALTERNATING = (
    1.6  # an interval this many times its neighbour's: the short/long pattern of the reads' slot rotation (12/24 ms)
)


FOLLOW_WIN, FOLLOW_MOVE, FOLLOW_SPAN, READ_FRESH = (
    const(n) for n in ("FOLLOW_WIN", "FOLLOW_MOVE", "FOLLOW_SPAN", "READ_FRESH")
)


def fresh(stamp: np.ndarray, tol: float = 0.0) -> np.ndarray:
    """(n,) bool: the ticks whose stamp is a new read (finite, and moved by more than `tol` since the tick before)."""
    stamp = np.asarray(stamp, float)
    moved = np.r_[True, ~(np.abs(np.diff(stamp)) <= tol)]  # (a NaN before it: moved)
    return moved & np.isfinite(stamp)


def intervals_ms(stamp: np.ndarray, tol: float = 0.0, keep: np.ndarray | None = None) -> np.ndarray:
    """Spacing in ms of the new reads in one drive's per-tick stamps (`keep`: the ticks to count, e.g. after the stream starts)."""
    stamp = np.asarray(stamp, float)
    new = fresh(stamp, tol)
    if keep is not None:
        new &= keep
    d = np.diff(stamp[new]) * 1e3
    return d[d > 0]  # (a stamp that went back is the G474 restarting: a new read, but no interval across the restart)


def cadence(x: np.ndarray) -> dict:
    """Rhythm of intervals x (ms): n, median, p99, std, mean Hz, and the share of intervals that alternate short/long."""
    if len(x) == 0:
        return {"n": 0, "median": math.nan, "p99": math.nan, "std": math.nan, "hz": math.nan, "alternating": math.nan}
    alt = (
        float(np.mean((x[1:] > ALTERNATING * x[:-1]) | (x[:-1] > ALTERNATING * x[1:]))) if len(x) > 2 else float("nan")
    )
    return {
        "n": len(x),
        "median": float(np.median(x)),
        "p99": float(np.percentile(x, 99)),
        "std": float(x.std()),
        "hz": float(1e3 / x.mean()),
        "alternating": alt,
    }


def line(name: str, x: np.ndarray) -> str:
    c = cadence(x)
    return f"{name}: n {c['n']:5d}  median {c['median']:5.2f}  p99 {c['p99']:5.2f}  std {c['std']:5.2f} ms  mean {c['hz']:5.1f} Hz  alternating {c['alternating']:4.0%}"


def ages(t_read: np.ndarray, t: np.ndarray) -> np.ndarray:
    """Age (s) at each time in `t` of the newest read at or before it (the reads' times `t_read`, ascending); NaN before the first."""
    if len(t_read) == 0:  # a drive never read: no index to take (np.where evaluates both branches)
        return np.full(np.shape(t), np.nan)
    k = np.searchsorted(t_read, t, side="right") - 1
    return np.where(k >= 0, t - t_read[np.clip(k, 0, None)], np.nan)


def follow_stalls(t_read: np.ndarray, q: np.ndarray, t_sent: np.ndarray, sent: np.ndarray) -> list[float]:
    """Host times (s) at which the firmware's follow check (firmware/g474/core/fw_reads.c follow_check) would fire on this drive: the
    reads have spanned less than FOLLOW_MOVE (crank deg) for FOLLOW_WIN after the targets sent first spanned more than FOLLOW_SPAN in
    that window. Reads and sent are crank rad. The caller picks the stretch (the firmware checks only while the drive is on and
    following); after a fire the window starts again, as there."""
    move, span = np.radians(FOLLOW_MOVE), np.radians(FOLLOW_SPAN)
    target = sent[np.clip(np.searchsorted(t_sent, t_read, side="right") - 1, 0, None)]
    out: list[float] = []
    anchor: float | None = None
    rlo = rhi = lo = hi = 0.0
    spanned: float | None = None  # when the targets first spanned more than FOLLOW_SPAN (the firmware's fz_c)
    for t, r, g in zip(t_read, q, target, strict=True):
        if anchor is None or max(rhi, r) - min(rlo, r) > move:
            anchor = t
            rlo = r
            rhi = r
            lo = g
            hi = g
            spanned = None
            continue
        rlo, rhi, lo, hi = min(rlo, r), max(rhi, r), min(lo, g), max(hi, g)
        if spanned is None and hi - lo > span:
            spanned = t
        if spanned is not None and t - spanned > FOLLOW_WIN:
            out.append(float(t))
            anchor = None
    return out
