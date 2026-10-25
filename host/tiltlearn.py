"""The camera mount's tilt learned from every serve (host/camtilt.py's read), for the rally's filter (host/wallflight.py).

A serve is a flight whose spin the host does not know (the hand's drop, or a ball found again) before any bounce or
wall: each of its frames is kept as the uncorrected point and its covariance's two parts (across the ray, along it:
R = σ_px²·A + σ_d²·B, so the noise learned since re-weighs them without measuring the frames again), refit every
camtilt.EVERY frames (≈ 0.2 ms vectorized, against ~3 ms measuring every frame again). The serve's latest fit that
passes camtilt.check is its read; a serve ended (a bounce, a wall, a restart) keeps its read among the last READS.

The tilt in use is the reads fused robustly: their information-weighted mean, the read farthest from the others'
mean (leave one out, χ²₂ past GATE) dropped while three or more remain; two reads that disagree are both distrusted
(no tilt: the landing's bias learner, host/wallearn.py Aim, takes what is left) until a third tells them apart — so
one bad serve (a toss, a spun ball the checks let through) does not stand for a whole session, and the next good
serve takes it out. The fused read is used only past camtilt.significant.

A fit that raises (a singular covariance, a NaN frame) is a read not had: recorded in `faults`, never raised on the
tick thread.
"""

from __future__ import annotations

from collections import deque

import numpy as np

from . import camtilt

N_MAX = 96  # a serve's frames kept (0.8 s at 120 fps: a fall from 3 m)
READS = 8  # serves' reads kept
GATE = 13.8  # χ²₂'s 99.9 %: a read this far from the others' mean is an outlier
ERRORS = (np.linalg.LinAlgError, ValueError, FloatingPointError, ZeroDivisionError)


class TiltLearn:
    def __init__(self, c: float, cl: float, prior_rad: float):
        self.c, self.cl, self.prior = c, cl, prior_rad
        self.reads: deque = deque(maxlen=READS)  # (ρ (2,), Σ (2, 2)) of the serves ended
        self.read: tuple | None = None  # the serve in flight's latest read that passes
        self.cov: np.ndarray | None = None  # the fused read's covariance (rad²)
        self.key = None
        self.k = 0
        self._t = np.empty(N_MAX)
        self._z = np.empty((N_MAX, 3))
        self._A = np.empty((N_MAX, 3, 3))
        self._B = np.empty((N_MAX, 3, 3))
        self.why: dict[str, int] = {}  # the checks' rejections, counted
        self.faults: deque = deque(maxlen=16)  # (t, the error) of fits that raised

    def frame(self, key, t: float, z, A, B, px: float, d_px: float) -> bool:
        """A serve's frame (its flight `key`): uncorrected point z, R's parts A, B; px, d_px the noise now -> whether
        the serve's read was refit (the fused tilt may have moved)."""
        if key != self.key:
            self.end()
            self.key = key
        if self.k >= N_MAX:
            return False
        k = self.k
        self._t[k], self._z[k], self._A[k], self._B[k] = t, z, A, B
        self.k = k + 1
        if self.k < camtilt.N_MIN or self.k % camtilt.EVERY:
            return False
        self._refit(px, d_px)
        return True

    def end(self) -> bool:
        """The serve in flight over: its read kept -> whether the fused tilt may have moved."""
        moved = self.read is not None
        if self.read is not None:
            self.reads.append(self.read)
        self.read, self.key, self.k = None, None, 0
        return moved

    def _refit(self, px: float, d_px: float) -> None:
        k = self.k
        R = px * px * self._A[:k] + d_px * d_px * self._B[:k]
        try:
            r = camtilt.fit(self._t[:k], self._z[:k], R, self.c, self.prior, self.cl)
            why = camtilt.check(r)
        except ERRORS as e:
            self.faults.append((float(self._t[k - 1]), f"{type(e).__name__}: {e}"))
            r, why = None, "error"
        if why is not None or r is None:
            self.why[str(why)] = self.why.get(str(why), 0) + 1
            self.read = None
            return
        self.read = (np.asarray(r["rho"][:2], float), np.asarray(r["cov"], float))

    def tilt(self) -> np.ndarray:
        """The mount's turn to use (rad, (3,), ρ_z = 0): the reads fused robustly, past the significance gate; else 0."""
        reads = list(self.reads) + ([self.read] if self.read is not None else [])
        self.cov = None
        try:
            fused = fuse(reads)
            if fused is None:
                return np.zeros(3)
            rho, cov = fused
            self.cov = cov
            return np.array([rho[0], rho[1], 0.0]) if camtilt.significant(rho, cov) else np.zeros(3)
        except ERRORS as e:
            self.faults.append((float("nan"), f"{type(e).__name__}: {e}"))
            return np.zeros(3)


def fuse(reads: list) -> tuple[np.ndarray, np.ndarray] | None:
    """Reads (ρ, Σ) -> their robust information-weighted mean (module doc), or None (none, or two that disagree)."""
    keep = list(reads)
    while keep:
        rho, cov = _mean(keep)
        if len(keep) == 1:
            return rho, cov
        d = []
        for i, (r, c) in enumerate(keep):
            m, mc = _mean(keep[:i] + keep[i + 1:])
            e = r - m
            d.append(float(e @ np.linalg.solve(c + mc, e)))
        i = int(np.argmax(d))
        if d[i] <= GATE:
            return rho, cov
        if len(keep) == 2:
            return None
        keep.pop(i)
    return None


def _mean(reads: list) -> tuple[np.ndarray, np.ndarray]:
    info = sum(np.linalg.inv(c) for _, c in reads)
    cov = np.linalg.inv(info)
    return cov @ sum(np.linalg.solve(c, r) for r, c in reads), cov
