"""Which legs slipped, and by how much, from gravity at one or more rest poses (the IMU's `slip` solver; pure: no hub, no link).

The gyro adds a second, dynamic channel (`Obs.spin`): the plate's rotation between two consecutive poses, yaw included, which gravity cannot see (REAL hop
records with virtual slips, 12-12: legs named 80/80 one-leg, 20/20 two, 16/16 three with both; gravity alone 75/80, 15/20, 14/16 and ambiguous in most; with 0.7°
of unmodeled calibration error on every leg gravity alone falls to 60/80 and 9/20, the gyro keeps 72/80 and 19/20). The accelerometer's translation is not used: the
twin hypotheses differ by ~2.4 mg, the FK-vs-measured residual of the dynamic accelerations is 47 mg.

A slip leaves the plate where it was and the encoders reading wrong on k legs: reads = truth − delta on those legs (`Hyp.delta` is what is
ADDED to the reads to get the truth: crank rad, any size, whole turns and the fraction alike). Gravity sees the plate's tilt only, two numbers
a pose, so one pose names a one-leg slip and no more: any two legs can be made to fit it (REAL-model sim, 12-11: 12/14 one-leg slips named from
one pose, 0/16 two-leg). More poses (relative encoder moves, host/calrun/imuturn.py's Nudge) tell the choices apart: `plan_probe` picks the
move that separates the surviving ones most.

`solve` searches every leg subset up to MAX_LEGS and ranks the hypotheses that fit by chi² plus PENALTY per slipped leg (a (k+1)-leg one wins
only when it explains the poses better than that: the sim's rule): a coarse grid of offsets in one compiled loop (host/calrun/imusearch.py
`misfits`, the whole-turn search's kernel; offsets to ±180° of crank with one leg, ±90° two, ±45° three: a crank's offset is its own mod 360°),
the best few refined by least squares. Out: `clean` (the reads fit gravity as they are, or only offsets under TRIM_DEG do), `slip` (one hypothesis
is left within LIKELY of the best score, from MIN_POSES poses), `ambiguous` (several are: probe, `plan_probe`), `unexplained` (nothing up to
MAX_LEGS fits: not a slip gravity can name, the camera's)."""

from __future__ import annotations

import itertools
import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass

import numpy as np
from scipy.optimize import least_squares

from host.calrun import imusearch
from host.cal import imucal

MAX_LEGS = 3  # the most legs one slip may span (the user's: one, two or three)
# grid per leg count: (span deg, step deg); the compiled search costs len**k choices per leg subset per pose (k=3: 13**3 × 20 subsets ≈ 44k)
GRIDS = {1: (180.0, 2.5), 2: (90.0, 5.0), 3: (45.0, 7.5)}
CLEAN_DEG = 1.0  # the reads fit as they are: rms tilt at most this (the holds' floor: median 0.33°, p99 0.77°, max 0.88° over 370 holds, 12-05 and 12-11, stored imu calibration)
COARSE_DEG = 3.0  # a grid choice is refined when its rms tilt is under this (a grid step of 7.5° is ≤ 1.3° of tilt off the true offset)
ACCEPT_DEG = 1.0  # a refined hypothesis fits when its rms tilt is under this (the same floor)
DISTINCT_DEG = 6.0  # two hypotheses on the same legs are the same one within this (crank deg, each leg): one pose pins an offset to ~1.2° of crank per 0.4° of tilt, and the least-squares stops anywhere on that flat floor (sim 12-11: at 2° one slip made several "distinct" survivors)
KEEP = 12  # grid choices refined per leg subset
TRIM_DEG = 3.0  # an offset under this on a leg is no slip (3° of crank is ~1° of tilt: the noise): a hypothesis is its legs past it
SIGMA_DEG = 0.4  # one pose's tilt noise (rms; the holds' floor: median 0.33°)
MODEL_REL = 0.10  # the FK's error grows with the plate's tilt (CAD legs, backlash, the mount): a fraction of it, rms. REAL 12-11 case A, seven poses of a known
# one-leg slip, tilts 1-16°: the true explanation's residual 0.23-2.37° (0.06-0.18 of the tilt, median 0.075); the holds' floor (tilt ≤ 12°) is the part under SIGMA_DEG
PENALTY = 15.0  # chi² charged per slipped leg (its offset, and which leg of six). REAL-like sim 12-11 (model error 7.5% of tilt, 12 slips a cell, probes ±20°, 6 rounds): 6 / 10 / 15 → one leg 8 / 9 / 11 right of 12, no wrong leg; two legs 2 / 3 / 4 right, 1 / 2 / 3 wrong; three legs 1 / 0 / 1 right, 0 / 4 / 6 wrong. One leg is what the penalty buys; more legs are caught by the check after the write
LIKELY = 9.0  # a hypothesis is out when its score is this much (3σ) over the best's
REFINE = 30  # grid choices refined in all, the best by coarse tilt
MIN_POSES = 2  # a slip is named only from this many rest poses (the second is the first's verification)
SURVIVORS = 8  # hypotheses kept for the probe planner
PROBE_DEG = 20.0  # a probe move stays within this (crank deg, each leg) of the first reads (sim 12-11, 16 slips each: ±10° left two legs 2/16 and three legs 2/16 named, ±20° 16/16 and 13/16, no wrong leg)
ROUNDS = 6  # probe rounds before the camera (same sim: two legs 2–5 rounds, three legs 2–6)
SIGMA_SPIN_DEG = 0.12  # one hop's rotation residual per axis, gyro against FK (REAL clean hops, stored model: 0.087 rms per axis, 273 hops; the margin is for the legs' own calibration error)
SPIN_TILT_REL = 0.15  # the hop's tilt-axis tolerance as a fraction of its angle (REAL 12-12, four live probe hops of 9-11° on the injected leg 1 +8°: the x error 1.6-2.0°, y ≤ 0.4°;
# the gyro's rotation agreed with gravity's change to 0.41°, the FK's did not: 1.5°, the tilt error at each pose; the 273 recorded small hops: 0.09° per axis)
SIGMA_SPIN_YAW_DEG = 0.25  # the hop's yaw tolerance (the same four live hops: the z error 0.02-0.28°; the recorded ones 0.09°)
SEP_CAP_DEG = 2.0  # a probe's gain per pair of survivors saturates here (≈ 3× the noise): many pairs apart beat one pair far apart


@dataclass(frozen=True)
class Obs:
    """One rest pose: the encoders' reads (crank rad, calibrated) and the IMU's gravity in the plate's frame (`imucal.Cal.A @ f`, unit)."""

    q: np.ndarray
    g: np.ndarray
    spin: np.ndarray | None = None  # (3, 3) the plate's rotation from the previous pose to this one, measured by the gyro (plate frame), or None

    @property
    def weight(self) -> float:
        """This pose's tolerance against a pose at rest near home: the noise and the model's error that grows with the tilt (SIGMA_DEG, MODEL_REL)."""
        tilt = math.degrees(math.acos(float(np.clip(self.g[2], -1.0, 1.0))))
        return math.hypot(SIGMA_DEG, MODEL_REL * tilt) / SIGMA_DEG

    @staticmethod
    def of(cal: imucal.Cal, q, f) -> Obs:
        """From the sensor-frame unit gravity `f` (host/calrun/imuturn.py `gravity`)."""
        return Obs(np.asarray(q, float), cal.A @ np.asarray(f, float))


@dataclass(frozen=True)
class Hyp:
    legs: tuple[int, ...]
    delta: tuple[float, ...]  # crank rad added to the reads of `legs` for the truth
    misfit: float  # rms tilt over the poses (deg)
    spin_chi: float = 0.0  # chi² of the gyro's hops against this hypothesis's FK rotations (0 without a gyro hop)

    def corrected(self, q) -> np.ndarray:
        out = np.asarray(q, float).copy()
        out[list(self.legs)] += np.asarray(self.delta)
        return out

    def same(self, other: Hyp) -> bool:
        return self.legs == other.legs and bool(np.all(np.abs(np.degrees(np.subtract(self.delta, other.delta))) < DISTINCT_DEG))


@dataclass(frozen=True)
class Verdict:
    status: str  # clean | slip | ambiguous | unexplained
    baseline: float  # the reads' own rms tilt (deg)
    best: Hyp | None = None
    survivors: tuple[Hyp, ...] = ()


def _attitude(ik, q) -> np.ndarray:
    """The plate's rotation matrix (plate to base) the FK of the reads `q` gives (ValueError: no pose closes)."""
    from scipy.spatial.transform import Rotation  # lazy: scipy

    pose = ik.forward(np.asarray(q, float), np.zeros(6))
    return Rotation.from_euler("ZYX", pose[[5, 4, 3]], degrees=True).as_matrix()


def _plate_vertical(ik, cal: imucal.Cal, q) -> np.ndarray:
    """The unit vertical the FK of the reads `q` puts in the plate's frame (ValueError: no pose closes)."""
    return _attitude(ik, q).T @ cal.up


def _spin_error(Ra: np.ndarray, Rb: np.ndarray, measured: np.ndarray) -> np.ndarray:
    """deg (3): the rotation vector between the hop FK predicts (Raᵀ Rb) and the one the gyro measured."""
    from scipy.spatial.transform import Rotation  # lazy: scipy

    return np.degrees(Rotation.from_matrix((Ra.T @ Rb).T @ measured).as_rotvec())


def _spin_sigma(measured: np.ndarray) -> np.ndarray:
    """deg (3): the tolerance on a hop's rotation error per plate axis. The tilt axes (x, y) carry the FK's tilt error at both poses, which grows with
    the hop (SPIN_TILT_REL of its angle); the yaw (z) is the gyro's own (gravity cannot see it: this is the axis that tells adjacent legs apart)."""
    from scipy.spatial.transform import Rotation  # lazy: scipy

    tilt = math.hypot(SIGMA_SPIN_DEG, SPIN_TILT_REL * float(np.degrees(np.linalg.norm(Rotation.from_matrix(measured).as_rotvec()))))
    return np.array([tilt, tilt, SIGMA_SPIN_YAW_DEG])


def spin_chi(ik, obs: list[Obs], legs: tuple[int, ...], d) -> float:
    """chi² of the gyro's hops of `obs` (each against the previous pose) for the reads corrected by (`legs`, `d`); a pose that does not close costs 1e4."""
    s = 0.0
    for a, b in itertools.pairwise(obs):
        if b.spin is None:
            continue
        try:
            s += float(
                ((_spin_error(_attitude(ik, _corrected(a.q, legs, d)), _attitude(ik, _corrected(b.q, legs, d)), b.spin) / _spin_sigma(b.spin)) ** 2).sum()
            )
        except ValueError:
            s += 1e4
    return s


def _corrected(q, legs: tuple[int, ...], d) -> np.ndarray:
    out = np.asarray(q, float).copy()
    out[list(legs)] += d
    return out


def tilt_rms(ik, cal: imucal.Cal, obs: list[Obs], legs: tuple[int, ...] = (), d=()) -> float:
    """The rms (deg, each pose's angle over its weight: at the noise's scale) over `obs` of the angle between the vertical the FK of the reads
    (legs `legs` moved by `d`) gives and gravity; inf: a pose does not close."""
    acc = 0.0
    for o in obs:
        try:
            v = _plate_vertical(ik, cal, _corrected(o.q, legs, d))
        except ValueError:
            return math.inf
        acc += (math.degrees(math.acos(float(np.clip(v @ o.g, -1.0, 1.0)))) / o.weight) ** 2
    return math.sqrt(acc / len(obs))


def _residual(ik, cal: imucal.Cal, obs: list[Obs], legs: tuple[int, ...], d: np.ndarray) -> np.ndarray:
    """Per pose the tilt error (deg over its weight), then per gyro hop the rotation error (deg over `_spin_sigma` per axis, in SIGMA_DEG's unit)."""
    out, att = [], []
    for o in obs:
        try:
            R = _attitude(ik, _corrected(o.q, legs, d))
        except ValueError:
            out.append(np.full(3, 90.0))  # (a pose that does not close: far off, the fit steps back)
            att.append(None)
            continue
        att.append(R)
        out.append(np.degrees(R.T @ cal.up - o.g) / o.weight)
    for (_a, ra), (b, rb) in itertools.pairwise(zip(obs, att, strict=True)):
        if b.spin is None:
            continue
        out.append(np.full(3, 90.0) if ra is None or rb is None else _spin_error(ra, rb, b.spin) / _spin_sigma(b.spin) * SIGMA_DEG)
    return np.concatenate(out)


def _refine(ik, cal: imucal.Cal, obs: list[Obs], legs: tuple[int, ...], d0: np.ndarray) -> Hyp:
    r = least_squares(lambda d: _residual(ik, cal, obs, legs, d), d0, x_scale=0.1, diff_step=np.full(len(d0), 1e-4))
    return Hyp(legs, tuple(float(x) for x in r.x), tilt_rms(ik, cal, obs, legs, r.x), spin_chi(ik, obs, legs, r.x))


def _coarse(ik, cal: imucal.Cal, obs: list[Obs], legs: tuple[int, ...], k: int) -> list[tuple[float, tuple[int, ...], np.ndarray]]:
    """(rms tilt, legs, offsets) of the best grid choices of `legs` under COARSE_DEG."""
    span, step = GRIDS[k]
    grid = np.radians(np.arange(-span, span + step / 2, step))
    t = imusearch.misfits(ik, np.array([o.q for o in obs]), legs, grid, np.array([o.g for o in obs]), cal.up, np.array([o.weight for o in obs]))
    best = np.argsort(t)[:KEEP]
    return [(float(t[c]), legs, np.array([grid[(c // len(grid) ** j) % len(grid)] for j in range(k)])) for c in best if t[c] < COARSE_DEG]


def _trim(h: Hyp) -> Hyp:
    """`h` without the legs whose offset is under DISTINCT_DEG (a (k+1)-leg fit with one leg near 0 is the k-leg one)."""
    keep = [i for i, d in enumerate(h.delta) if abs(math.degrees(d)) >= TRIM_DEG]
    return Hyp(tuple(h.legs[i] for i in keep), tuple(h.delta[i] for i in keep), h.misfit, h.spin_chi)


def _distinct(found: list[Hyp]) -> list[Hyp]:
    out: list[Hyp] = []
    for h in sorted((_trim(h) for h in found), key=lambda h: (len(h.legs), h.misfit)):
        if h.legs and not any(h.same(o) for o in out):
            out.append(h)
    return out


def _fits(ik, cal: imucal.Cal, obs: list[Obs], max_legs: int, pool, plausible: Callable[[np.ndarray], bool] | None) -> tuple[bool, list[Hyp]]:
    """(whether any hypothesis fit, the distinct ones with legs left after the trim; one whose true pose at the first reads fails `plausible` is no fit): the coarse grids of every leg subset, the best refined."""
    grid = [c for k in range(1, max_legs + 1) for legs in itertools.combinations(sorted(pool), k) for c in _coarse(ik, cal, obs, legs, k)]
    found = [_refine(ik, cal, obs, legs, d0) for _, legs, d0 in sorted(grid, key=lambda c: c[0])[:REFINE]]
    ok = [h for h in found if h.misfit <= ACCEPT_DEG and (plausible is None or plausible(h.corrected(obs[0].q)))]
    return bool(ok), _distinct(ok)


def solve(
    ik,
    cal: imucal.Cal,
    obs: list[Obs],
    max_legs: int = MAX_LEGS,
    pool: Iterable[int] = range(6),
    min_poses: int = MIN_POSES,
    plausible: Callable[[np.ndarray], bool] | None = None,
) -> Verdict:
    """The explanation of `obs` (≥1 rest pose) with the fewest slipped legs. `pool`: the legs that may have slipped (all six; the continuity
    check's doubted ones). `slip` only when it is the one hypothesis left (every other, of any leg count, misfits past ACCEPT_DEG) and the reads
    were taken at `min_poses` poses or more: one pose cannot rule out a (k+1)-leg slip that looks like a k-leg one (sim, 12-11).
    `plausible(q)`: the plate was last inside the task space (a slip moves the reads, not the plate), so an explanation that puts it elsewhere is out."""
    if not obs:
        raise ValueError("slipsolve.solve: no rest pose")
    if not 1 <= max_legs <= max(GRIDS):
        raise ValueError(f"slipsolve.solve: max_legs {max_legs}: 1..{max(GRIDS)} (the grids)")
    base = tilt_rms(ik, cal, obs)
    if base <= CLEAN_DEG:
        return Verdict("clean", base)
    fitted, fit = _fits(ik, cal, obs, max_legs, pool, plausible)
    if not fit:  # nothing fits, or every fit is offsets under TRIM_DEG on its legs (the floor's, not a leg's)
        return Verdict("clean" if fitted else "unexplained", base)
    score = {h: len(obs) * h.misfit**2 / SIGMA_DEG**2 + h.spin_chi + PENALTY * len(h.legs) for h in fit}
    top = min(score.values())
    alive = sorted((h for h in fit if score[h] < top + LIKELY), key=lambda h: (score[h], len(h.legs)))
    survivors = tuple(alive[:SURVIVORS])
    return Verdict("slip" if len(alive) == 1 and len(obs) >= min_poses else "ambiguous", base, alive[0], survivors)


def separation(ik, cal: imucal.Cal, q, survivors: tuple[Hyp, ...], q_from=None) -> float:
    """How well a pose at the reads `q` tells the survivors apart: the sum over pairs of their predicted gravity's distance (deg), plus (with `q_from`,
    the pose the move starts at) their predicted hop rotation's distance in the gyro's terms, each pair capped at SEP_CAP_DEG; 0 when one cannot be
    asked (its pose does not close)."""
    try:
        v = [_plate_vertical(ik, cal, h.corrected(q)) for h in survivors]
        r = None if q_from is None else [(_attitude(ik, h.corrected(q_from)), _attitude(ik, h.corrected(q))) for h in survivors]
    except ValueError:
        return 0.0
    total = 0.0
    for i, j in itertools.combinations(range(len(survivors)), 2):
        s = math.degrees(float(np.linalg.norm(v[i] - v[j])))
        if r is not None:
            hop = r[j][0].T @ r[j][1]
            s += (
                float(np.linalg.norm(_spin_error(r[i][0], r[i][1], hop) / _spin_sigma(hop))) * SIGMA_DEG
            )  # (the yaw counts most: the tilt axes' tolerance is wide)
        total += min(s, SEP_CAP_DEG)
    return total


def plan_probe(
    ik,
    cal: imucal.Cal,
    q,
    survivors: tuple[Hyp, ...],
    home=None,
    max_deg: float = PROBE_DEG,
    tries: int = 300,
    seed: int = 0,
    allowed: Callable[[np.ndarray], bool] | None = None,
) -> tuple[np.ndarray, float]:
    """(the relative move of the reads (crank rad, six legs), the separation it buys): of `tries` random poses within `max_deg` a leg of `home`
    (the first reads: the moves never wander off the workspace; default `q`), the one every survivor closes and whose survivors' predicted
    gravity is furthest apart. The move is relative in the encoder frame, so it is the same physical move whichever survivor is true
    (host/calrun/imuturn.py `Nudge`). `allowed(q)`: the reads a true pose may have (each survivor's, after the move: a slip puts the plate where
    the reads do not say): a move any of them breaks is not asked."""
    rng = np.random.default_rng(seed)
    q = np.asarray(q, float)
    home = q if home is None else np.asarray(home, float)
    rivals = survivors if len(survivors) > 1 else (*survivors, Hyp((), (), math.inf))  # (the one left is asked against the reads as they are: its second pose)
    best = (np.zeros(6), 0.0)
    for _ in range(tries):
        move = home + np.radians(rng.uniform(-max_deg, max_deg, 6)) - q
        try:
            _plate_vertical(ik, cal, q + move)  # (the host's own IK must close on the reads it is asked to move to)
        except ValueError:
            continue
        if allowed is not None and not all(allowed(h.corrected(q + move)) for h in survivors):
            continue
        s = separation(ik, cal, q + move, rivals, q_from=q)
        if s > best[1]:
            best = (move, s)
    return best
