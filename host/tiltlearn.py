"""The camera mount's tilt learned from every serve (host/camtilt.py's read), for the rally's filter (host/wallflight.py).

A serve is a flight whose spin the host does not know (the hand's drop, or a ball found again) before any bounce or
wall: each of its frames is kept as the uncorrected point and its covariance's two parts (across the ray, along it:
R = σ_px²·A + σ_d²·B, so the noise learned since re-weighs them without measuring the frames again), refit every
camtilt.EVERY frames (≈ 0.2 ms vectorized, against ~3 ms measuring every frame again). The serve's latest fit that
passes camtilt.check is its read (a refit that fails leaves the last one standing: a hand that met the ball late does
not take back the clean fall before it); a serve ended (a bounce, a wall, a restart, a gap in the frames) keeps its
read among the last READS.

A ball may be held before it is let go (a hand, a holder: seconds of frames at rest, then the fall). The frames are a
sliding window (N_MAX), and the fall's onset is found in it (`_onset`: the vertical coordinate as flat then ½G·τ²,
the likelihood against no fall past ONSET_CHI2, the covariance's own z-part as the weight); the fit takes the frames
from there (a ball at rest in the fit reads as one thrown up and caught by gravity: camtilt.check's "rise"). A window
without a fall in it is no read yet; a window with one stops sliding.

The tilt in use is the reads fused robustly: their information-weighted mean, the read farthest from the others'
mean (leave one out, χ²₂ past GATE) dropped while three or more remain; two reads that disagree are both distrusted
(no tilt: the landing's bias learner, host/wallearn.py Aim, takes what is left) until a third tells them apart — so
one bad serve (a toss, a spun ball the checks let through) does not stand for a whole session, and the next good
serve takes it out. A mount really bumped is out-voted by the READS = 8 serves before it until its new reads are
the majority of them (about four serves: until then the old mean holds and the new reads are the outliers, leave one
out); the landing's bias learner (Aim re-acquires a step) carries the rally meanwhile. The fused read is used only
past camtilt.significant. The fusion is O(reads): each read's information once, leaving one out = subtracting it.

A fit that raises (a singular covariance, a NaN frame) is a read not had: recorded in `faults`, never raised on the
tick thread.
"""

from __future__ import annotations

from collections import deque

import numpy as np

from . import camtilt

N_MAX = 96  # a serve's frames kept (0.8 s at 120 fps: a fall from 3 m); a window without a fall slides
SLIDE = 24  # frames dropped when it is full
GAP = 0.1  # s: frames this far apart are not one serve (the filter forgets a ball at flight.lost = 0.25)
ONSET_CHI2 = 30.0  # the fall's likelihood over a ball at rest, in χ² (the search over the onset's place included)
MARGIN = 1  # frames after the onset the fit starts (the onset found a frame early is a frame of the ball still at rest)
READS = 8  # serves' reads kept
GATE = 13.8  # χ²₂'s 99.9 %: a read this far from the others' mean is an outlier
ERRORS = (np.linalg.LinAlgError, ValueError, FloatingPointError, ZeroDivisionError)


class Faults(deque):
    """The learners' errors (t, text), the last 16; `total` counts every one."""

    def __init__(self, items=(), maxlen: int | None = 16, total: int = 0):
        super().__init__(items, maxlen)
        self.total = total

    def append(self, x) -> None:
        self.total += 1
        super().append(x)

    def __reduce__(self):  # (copy and pickle: a plan's prediction copies the filter, the count goes with it)
        return type(self), (list(self), self.maxlen, self.total)


class TiltLearn:
    def __init__(self, c: float, cl: float, prior_rad: float):
        self.c, self.cl, self.prior = c, cl, prior_rad
        self.reads: deque = deque(maxlen=READS)  # (ρ (2,), Σ (2, 2)) of the serves ended
        self.read: tuple | None = None  # the serve in flight's latest read that passes
        self.cov: np.ndarray | None = None  # the fused read's covariance (rad²)
        self.key = None
        self.k = 0  # frames in the window
        self.nf = 0  # frames of this serve seen
        self.last = -np.inf  # the last frame's time
        self.onset: int | None = None  # the fall's first frame in the window (the refit before found it)
        self._t = np.empty(N_MAX)
        self._z = np.empty((N_MAX, 3))
        self._A = np.empty((N_MAX, 3, 3))
        self._B = np.empty((N_MAX, 3, 3))
        self.why: dict[str, int] = {}  # the checks' rejections, counted
        self.faults = Faults()  # (t, the error) of fits that raised

    def frame(self, key, t: float, z, A, B, px: float, d_px: float) -> bool:
        """A serve's frame (its flight `key`): uncorrected point z, R's parts A, B; px, d_px the noise now -> whether
        the fused tilt may have moved (a read refit, or the serve before this frame's ended)."""
        moved = False
        if key != self.key or t - self.last > GAP:
            moved = self.end()
            self.key = key
        self.last = t
        if self.k >= N_MAX:  # full: the frames before the fall (or the oldest, with no fall in it) go
            if self.onset == 0:
                return moved  # (the fall fills the window: the frames after it are not needed)
            drop = SLIDE if self.onset is None else self.onset
            for a in (self._t, self._z, self._A, self._B):
                a[:N_MAX - drop] = a[drop:]
            self.k -= drop
            self.onset = None if self.onset is None else 0
        k = self.k
        self._t[k], self._z[k], self._A[k], self._B[k] = t, z, A, B
        self.k, self.nf = k + 1, self.nf + 1
        if self.nf < camtilt.N_MIN or self.nf % camtilt.EVERY:
            return moved
        return self._refit(px, d_px) or moved

    def end(self) -> bool:
        """The serve in flight over: its read kept -> whether the fused tilt may have moved."""
        moved = self.read is not None
        if self.read is not None:
            self.reads.append(self.read)
        self.read, self.key, self.k, self.nf, self.onset = None, None, 0, 0, None
        return moved

    def _refit(self, px: float, d_px: float) -> bool:
        """The window's fall from its onset on -> whether the serve's read changed."""
        k = self.k
        try:
            j = self._onset(px, d_px)
            self.onset = j
            s = 0 if j is None else j + MARGIN
            if j is None or k - s < camtilt.N_MIN:
                return False  # (no fall yet, or too few frames of it)
            R = px * px * self._A[s:k] + d_px * d_px * self._B[s:k]
            r = camtilt.fit(self._t[s:k], self._z[s:k], R, self.c, self.prior, self.cl)
            why = camtilt.check(r)
        except ERRORS as e:
            self.faults.append((float(self._t[k - 1]), f"{type(e).__name__}: {e}"))
            r, why = None, "error"
        if why is not None or r is None:
            self.why[str(why)] = self.why.get(str(why), 0) + 1
            return False  # (the read before it, if any, stands)
        self.read = (np.asarray(r["rho"][:2], float), np.asarray(r["cov"], float))
        return True

    def _onset(self, px: float, d_px: float) -> int | None:
        """The window's first frame of the fall (the ball at rest before it, ½G·τ² of the vertical after), or None: the
        weighted least squares of z = z0 − ½G·max(t − t_j, 0)² for each j with N_MIN frames after it, the best past
        ONSET_CHI2 better than a ball that never fell. (A ball that was already falling when first seen has no such
        corner: it gets a late j or None, and camtilt.check judges the fit as for any serve.)"""
        k = self.k
        J = k - camtilt.N_MIN + 1
        if J < 1:
            return None
        t, z = self._t[:k], self._z[:k, 2]
        var = px * px * self._A[:k, 2, 2] + d_px * d_px * self._B[:k, 2, 2]
        if not np.all(var > 0.0):
            raise ValueError("onset: a frame's z variance not positive")
        w = 1.0 / var
        W = float(w.sum())
        z = z - float(w @ z) / W  # (the weighted mean out: the cost below is about the shape)
        dt = np.maximum(t[:, None] - t[None, :J], 0.0)
        Y = z[:, None] + 0.5 * camtilt.G_MM * dt * dt
        S1 = w @ Y
        cost = w @ (Y * Y) - S1 * S1 / W
        j = int(np.argmin(cost))
        return j if float(w @ (z * z)) - float(cost[j]) > ONSET_CHI2 else None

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
    if not reads:
        return None
    rho = np.array([np.asarray(r, float)[:2] for r, _ in reads])
    C = np.array([np.asarray(c, float) for _, c in reads])
    I = _inv2(C)  # noqa: E741 — the information of each read, once
    h = np.einsum("nij,nj->ni", I, rho)
    keep = np.ones(len(reads), bool)
    while True:
        idx = np.flatnonzero(keep)
        Is, hs = I[idx].sum(0), h[idx].sum(0)
        cov = _inv2(Is)
        mean = cov @ hs
        if len(idx) == 1:
            return mean, cov
        covl = _inv2(Is - I[idx])  # (leaving one out = subtracting its information)
        e = rho[idx] - np.einsum("nij,nj->ni", covl, hs - h[idx])
        d = np.einsum("ni,nij,nj->n", e, _inv2(C[idx] + covl), e)
        i = int(np.argmax(d))
        if d[i] <= GATE:
            return mean, cov
        if len(idx) == 2:
            return None
        keep[idx[i]] = False


def _inv2(M: np.ndarray) -> np.ndarray:
    """The inverses of 2×2 matrices (..., 2, 2); a non-positive determinant or a NaN raises ValueError (a fault)."""
    a, b, c, d = M[..., 0, 0], M[..., 0, 1], M[..., 1, 0], M[..., 1, 1]
    det = a * d - b * c
    if not np.all(det > 0.0):
        raise ValueError("singular covariance")
    return np.stack([np.stack([d, -b], -1), np.stack([-c, a], -1)], -2) / det[..., None, None]
