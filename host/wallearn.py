"""What one wall bounce tells the rally's host (host/rallier.py): the wall's restitution and where its face really is.

`ew_frames` frames after a bounce the filter's state (frames since the bounce made it the ball's) is flown back to the
crossing time tw (drag, no spin: returning/nbfly.py track). Against the velocity the filter had before it (v_pre, from
the frames before):
- e_w = −(n·v_back) / (n·v_pre);
- the face: along the normal there is no gravity, so the incoming ball is n·x_in(t) = c + vn_pre·(t − tw) (c: the
  plane the filter crossed, its believed face + r) and the outgoing one n·x_back(tw) + vn_back·(t − tw); they meet at
  the true face, δ = vn_pre·(n·x_back(tw) − c)/(vn_pre − vn_back) mm along the normal (+: toward the room). A wall
  taped 10 mm off put the next contact 57 mm rms off and failed 5 rallies of 8 within 30 hits (rally/sweep.sh wd10):
  the tape's ±5 mm is not enough, the host measures it.
Each observation is fused with the host's belief (Gaussian, `fuse`).
"""

from __future__ import annotations

from collections import deque

import numpy as np

from returning.nbfly import coeffs, track

E_RANGE = (0.4, 1.0)  # an e_w outside: the bounce misread (not taken)
D_MAX = 60.0  # mm: a face offset larger in one bounce: misread


def observe(f, ball) -> tuple[float | None, float | None]:
    """(e_w, the face's offset mm along the wall's normal) from the filter `f` (host/wallflight.py WallFlight) after a
    bounce (f.wall_at); None where misread."""
    tw, v_pre, x_pre = f.wall_at
    n = max(1, int(np.ceil((f.t - tw) / 1e-3)))
    cd, cl = coeffs(ball)
    w = np.asarray(f.spin, float) if getattr(f, "lift", False) else np.zeros(3)  # (with the filter's lift: its hint)
    back = track(f.x[:3] * 1e-3, f.x[3:] * 1e-3, w, cd, cl, -(f.t - tw) / n, n)[-1] * 1e3
    nw = f.nw
    vn_pre, vn_back = float(nw @ v_pre), float(nw @ back[3:])
    e = -vn_back / vn_pre if vn_pre < 0 else None
    e = e if e is not None and E_RANGE[0] < e < E_RANGE[1] else None
    if vn_pre >= 0 or vn_back <= 0:
        return e, None
    a = float(nw @ x_pre)  # (the incoming's plane at tw: the face believed + r on a crossing, short of it on a snap)
    d = a - (f.d + f.r) + vn_pre * (float(nw @ back[:3]) - a) / (vn_pre - vn_back)
    return e, d if abs(d) < D_MAX else None


def fuse(belief: tuple[float, float], obs: float, var_obs: float) -> tuple[float, float]:
    m, var = belief
    return (m / var + obs / var_obs) / (1 / var + 1 / var_obs), 1 / (1 / var + 1 / var_obs)


class Noise:
    """The camera's noise learned from its own frames: the 4th differences of consecutive, evenly spaced frames of one
    smooth stretch (no bounce between them) of the ball's pixel (u, v) and apparent diameter. On white noise σ a 4th
    difference has variance 70σ² (1, −4, 6, −4, 1: Rice 1984 Ann. Stat. 12, 1215; Hall, Kay & Titterington 1990
    Biometrika 77, 521), on the ball's own smooth track a few hundredths of a pixel beyond D_PX_MAX's distance; taken
    robustly (the median of the squares over the last `window` samples / the χ²₁ median 0.455). Model-free: the
    filter's innovations, the textbook covariance matching (Mehra 1972), had their prior's covariance to subtract, and a
    filter whose P is off (its noise assumed wrong is the point) read the pixel noise down to 0.05 px at 2 px.
    The host's assumption (FlightSpec px 0.6) was 0.3–3× the cameras drawn (U(0.2, 1.0) px, the diameter's ×5/3).

    `early` (docs/rally.md §4.13; 1: the rest state's frames only, 2: every frame's): until the 4th differences' n_min samples are in (frame ~24 for the pixel, ~44 for the diameter) the
    noise is the mean of the 3rd differences' squares (4 frames, var 20σ²; as smooth-track-proof for the diameter's perspective as
    the 4th's, 2× the samples per frame) once EARLY_PX / EARLY_D of them are in (frame ~8 / ~10), not the prior's guess:
    the 0.6 px guess at a 2 px camera read every frame 3–6× too sure of itself for the first 40 frames — and, held at rest, a
    ball's frames false-left the rest state on it (§4.12)."""

    def __init__(self, prior: tuple[float, float], window: int = 600, n_min: int = 40, early: int = 0):
        self.prior, self.n_min, self.early = prior, n_min, early
        self.e_px: deque = deque(maxlen=EARLY_WIN)
        self.e_d: deque = deque(maxlen=EARLY_WIN)
        self.buf: deque = deque(maxlen=5)
        self.key = None
        self.s_px: deque = deque(maxlen=2 * window)
        self.s_d: deque = deque(maxlen=window)
        self._px, self._d, self._new = prior[0], prior[1], 0  # the medians as last taken; samples since

    @property
    def ready(self) -> bool:
        return len(self.s_px) >= self.n_min

    @property
    def early_ok(self) -> bool:
        """The early estimate (not the prior's guess) is in use: both channels have their EARLY_PX / EARLY_D samples."""
        return bool(self.early) and len(self.e_px) >= EARLY_PX and len(self.e_d) >= EARLY_D

    @property
    def px(self) -> float:
        return self._px if self.early < 2 else self._early(self._px, 0)

    @property
    def d_px(self) -> float:
        return self._d if self.early < 2 else self._early(self._d, 1)

    def for_frame(self, rest: bool) -> tuple[float, float]:
        """(px, d_px) a frame's covariance is made with: the early estimate (when `early` and it stands) for a rest state's frame."""
        if rest and self.early == 1:
            return self._early(self._px, 0), self._early(self._d, 1)
        return self.px, self.d_px

    def _early(self, learned: float, ch: int) -> float:
        """The learned value, or while the channel has too few 4th differences, the early estimate (3rd differences)."""
        s, e, e_min = (self.s_px, self.e_px, EARLY_PX) if ch == 0 else (self.s_d, self.e_d, EARLY_D)
        if len(s) >= self.n_min or len(e) < e_min:
            return learned
        return float(np.clip(np.sqrt(np.mean(e) / VAR3), max(PX_LO, FLOOR * self.prior[ch]), PX_HI))

    def _refresh(self) -> None:
        """The medians taken again (np.median over up to 1200 samples: ~20 µs, once every REFRESH frames, not on every
        frame's measurement: the filter reads px and d_px twice a frame)."""
        self._px = self._of(self.s_px, self.prior[0])
        self._d = self._of(self.s_d, self.prior[1])
        self._new = 0

    def _of(self, s, prior: float) -> float:
        if len(s) < self.n_min:
            return prior
        lo = max(PX_LO, FLOOR * prior)  # (a frame-correlated error, a 4th difference of a smooth error, reads near 0)
        return float(np.clip(np.sqrt(np.median(s) / CHI1_MED / 70.0), lo, PX_HI))

    def frame(self, t: float, px, d_px: float, key) -> None:
        """A frame (exposure t, pixel, diameter) of the stretch `key` (a bounce or a restart: another)."""
        b = self.buf
        if key != self.key or (b and not 0.5 * FRAME_DT < t - b[-1][0] < 1.5 * FRAME_DT):
            b.clear()
        self.key = key
        b.append((t, float(px[0]), float(px[1]), float(d_px)))
        if self.early and len(b) >= 4 and d_px <= D_PX_MAX and b[-1][0] - b[-4][0] < 3.5 * FRAME_DT:
            d3 = DIFF3 @ np.array(list(b)[-4:])[:, 1:]
            self.e_px.extend((d3[0] ** 2, d3[1] ** 2))
            self.e_d.append(d3[2] ** 2)
        if len(b) < 5 or d_px > D_PX_MAX or max(r[0] for r in b) - min(r[0] for r in b) > 4.5 * FRAME_DT:
            return
        a = np.array(b)
        d4 = DIFF4 @ a[:, 1:]
        self.s_px.extend((d4[0] ** 2, d4[1] ** 2))
        self.s_d.append(d4[2] ** 2)
        self._new += 1
        if self._new >= REFRESH or len(self.s_d) <= self.n_min:  # (at n_min: ready at once on the learned value)
            self._refresh()


DIFF4 = np.array([1.0, -4.0, 6.0, -4.0, 1.0])
DIFF3 = np.array([1.0, -3.0, 3.0, -1.0])
VAR3 = 20.0  # a 3rd difference of white noise σ: 20σ²
EARLY_PX, EARLY_D, EARLY_WIN = 8, 6, 80  # samples before the early estimate stands (pixel: 2 a frame, diameter: 1); the last EARLY_WIN kept
CHI1_MED = 0.4549  # the median of χ²₁
PX_LO, PX_HI = 0.05, 8.0
FLOOR = 0.3  # × the prior: the learned noise's floor (a frame-correlated error leaves the 4th differences small)
REFRESH = 8  # frames between the medians' refreshes
FRAME_DT = 1 / 120  # s (balance/sensor.py: the DECXIN-2633V2 at 120 fps)
D_PX_MAX = 110.0  # px: nearer (≲ 400 mm) the diameter's own 4th difference reaches ~0.05 px


class Aim:
    """The landing's bias learned hit to hit, the next strike aimed against it (integral action on the deadbeat's
    static map: its J ≈ 0, so what is left hit to hit is a bias plus white scatter). The host aims strike k at the
    target T + a_k; strike k+1's contact (its estimate at near range, carried to T's height along its v_in) says where
    strike k really came down, e_k = L_k − (T + a_k) = b + noise; b a random walk (σ `drift` mm a hit) under
    observations σ `obs`, from N(0, `prior`²); a = −b̂. What it takes up: the camera's mount turned (the incoming
    velocity read turned with it), the wall's azimuth (the ball off it turned 2×), the level left after the serve, the
    ball's and wall's models — none of them observable one hit at a time, all of them the same hit after hit.

    Robust to what is not a bias: an innovation past the χ²₂ gate of its own spread (var + drift² + obs², not a fixed
    mm) is not taken — unless REACQ in a row agree among themselves (within the gate of the scatter around their mean):
    then the bias stepped (a bumped mount, a moved wall) and b̂ is re-acquired at their mean, so a large true bias or a
    step never locks the learner out. |b̂| ≤ `cap` (a bias that large is a fault, not a calibration: the aim would
    leave the plate) with conditional integration (anti-windup: at the cap only the inward part is taken), and a strike
    the host could not fly as planned (`clamped`: its pose unreachable inside its window, host/host.py) is not an
    observation of the bias at all."""

    def __init__(self, prior: float = 15.0, obs: float = 20.0, drift: float = 1.5, gate: float = 13.8,
                 cap: float = 100.0):
        self.b, self.var = np.zeros(2), prior ** 2
        self.obs, self.drift, self.gate, self.cap = obs, drift, gate, cap
        self.n, self.reacq, self.skipped = 0, 0, 0
        self.rej: deque = deque(maxlen=REACQ)

    def landing(self, C, v_in, z: float) -> np.ndarray:
        """mm: the strike's incoming ball (contact C, v_in) where it crosses the height z (the nominal contact's)."""
        C, v = np.asarray(C, float), np.asarray(v_in, float)
        return C[:2] + v[:2] * (C[2] - z) / max(-float(v[2]), 1.0)

    def take(self, e, clamped: bool = False) -> bool:
        """An observation e of the bias (mm, 2) -> whether b̂ moved."""
        e = np.asarray(e, float)
        if not np.all(np.isfinite(e)) or clamped:
            self.skipped += 1
            return False
        nu = e - self.b
        if float(nu @ nu) / (self.var + self.drift ** 2 + self.obs ** 2) > self.gate:
            self.rej.append(e)
            return self._reacquire()
        self.rej.clear()
        self.var += self.drift ** 2
        k = self.var / (self.var + self.obs ** 2)
        self.b = self._capped(self.b + k * nu)
        self.var *= 1.0 - k
        self.n += 1
        return True

    def _reacquire(self) -> bool:
        if len(self.rej) < REACQ:
            return False
        r = np.array(self.rej)
        m = r.mean(0)
        if float(((r - m) ** 2).sum(1).max()) > self.gate * self.obs ** 2:
            return False  # (wild ones, not a step: still not taken)
        self.b, self.var = self._capped(m), self.obs ** 2 / len(r) + self.drift ** 2
        self.rej.clear()
        self.n, self.reacq = self.n + 1, self.reacq + 1
        return True

    def _capped(self, b) -> np.ndarray:
        """b within |b| ≤ cap: past it, the old b̂ moved only inward (its component along b̂ not grown)."""
        a, a0 = float(np.linalg.norm(b)), float(np.linalg.norm(self.b))
        if a <= self.cap:
            return b
        if a0 >= self.cap - 1e-9:  # (at the cap: the outward part of the step dropped)
            u, d = self.b / a0, b - self.b
            b = self.b + d - max(float(d @ u), 0.0) * u
            a = float(np.linalg.norm(b))
        return b * min(1.0, self.cap / a)


REACQ = 3  # innovations past the gate in a row that agree: the bias stepped
