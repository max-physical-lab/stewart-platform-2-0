"""calrun.zero.apply{source:"imu"} (#311): the whole turns of legs a boot or a relabel left in doubt, chosen by the plate IMU's gravity.

A boot labels each crank with its encoder's residue plus the calibration's whole turn (firmware/g474/core/fw_turn.c): right only near the
calibration's pose, so a plate at rest elsewhere can read a turn off on a leg, which the continuity check holds Enable for
(host/safety/lastpose.py) and, until now, a person resolved. The IMU measures the plate's attitude on its own (gravity in the sensor's
frame, host/sense/imumount.py), independent of the reads and of the last-pose file: each choice of whole turns in [−MAX_DOUBT, MAX_DOUBT] on the doubted
legs gives a pose by the FK, and its vertical, seen through the sensor's axes, is compared with the one the IMU reads. A turn moves the
plate by degrees (one leg's 22.5° crank: ≥ 7.7° of tilt on the bench, 12-04), the IMU and the FK agree to ~1° (the zeros, backlash, the
base's level), so a choice is taken only when it alone fits: the best within OK_DEG and every other at least APART_DEG off. That is what a re-zero applies.

Gravity carries tilt only (#340): a choice over two or more legs that moves the plate mostly in yaw or translation fits as well as the right
one (12-05, REAL near home: 3 doubted legs 0/20 told apart). Then the plate is probed (`probe`): each doubted leg moved by a few degrees
relative to where it stands (TAKEUP_DEG to put its backlash on one flank, then PROBE_DEG), gravity read before and after the PROBE_DEG
step, and the change compared with what each remaining choice predicts (dTilt/dq depends on the pose, so the choices differ: at the
12-05 pose the nearest other choice ≥ 0.355° combined over the three probes, the truth's own change ~3.5° each; each probe's
scale fitted within GAIN). The move is safe whatever
the leg's turn label: it is relative in the encoder frame, the host's IK given the FK of the held cranks plus the step (`Nudge`), and
every remaining choice's path must close. Differences of two readings, the zeros' and the base's ~1° drop out. The drives are enabled for
it under the continuity hold (`held_lifted`: that hold only), and stopped after: no person.

The IMU is read through its stored calibration (#418, host/cal/imucal.py: the mount, the accelerometer's gain and bias, the base's level):
the CAD's frame with no bias put gravity 9.3° off at every pose (sweep6-1207), past OK_DEG; with the stored fit the holds are 0.05-0.15° off.
`axes` below is the sensor's axes (3×3, a level base) or that calibration (`imucal.Cal`)."""

from __future__ import annotations

import itertools
import math
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import numpy as np

from host.base.refused import Refused
from host.cal import imucal
from host.link.calmodel import TURN
from host.sense import imumount as IM
from host.session.host import Hold

MAX_DOUBT = 4  # whole turns each doubted leg may be off, searched both ways (#340/#418): the largest measured. 12-07 22:28 the camera's and the
# continuity check's turns agree on legs 1, 4, 5 at +4, −3, +4; the old ±1 search could not name them, and its one "alone fit" (2.3°) was a
# wrong choice. A doubt beyond the box is not searched: a single leg at ±5..±8 is refused every time (tests/test_imuturn.py), and the
# uniqueness gate (APART_DEG) refuses the six-leg case the box leaves open (1104 choices within 5° at 22:28).
OK_DEG, APART_DEG = 2.5, 5.0  # the best's tilt against the IMU at most; every other choice's at least
TAKEUP_DEG, PROBE_DEG, NUDGE_S, SETTLE_S = (
    3.0,
    8.0,
    1.0,
    0.5,
)  # crank deg: the backlash's take-up (≥ its 0.7-2.3°), the probed step; s a step takes, s at rest after
ACC_DEG_S2 = 40.0  # deg/s²: the Nudge's peak acceleration (8° in 1 s = 39.5, REAL 12-07), the bound a larger step's time is taken from
GAIN = (0.8, 1.2)  # the probe's step as made / as asked: the range its fitted factor may take
D_OK_DEG, D_APART_DEG = 0.17, 0.20  # the probes' combined misfit: the best's at most, every other's at least (the one choice the error bound leaves).
# Derivation (bench/results/2026-12-13-imu434/): CAD legs, all 64 gravity-ambiguous 3-leg mislabels at home and 12-05: the truth ≤ 0.025° (step 15% off),
# the next ≥ 0.20° (home), ≥ 0.355° (12-05). REAL 12-07: truth 0.113-0.134°, next 0.247-0.273°; D_OK = its largest truth + 3.5× the runs' spread (0.01°).
# #434 sweep (D_OK 0.30; D_APART 0.20|0.22|0.25|0.28|0.30): home noise-free refused 0|0|0|0|16; home noisy ok of 640: 640|592|496|492|488; leg wrong at 1.0/1.5/2.0×:
#   3,33,86 | 1,30,76 | 1,24,59 | 1,17,44 | 0,8,27. None passes all three: the prior 0.17/0.20 ships (same run: noisy 640/640, leg wrong 0,4,15). Pinned: tests/test_imuturn_limit_mc.py
STREAM_HZ, SECS, MIN_SAMPLES = 100, 1.0, 50  # Hz, s of gravity read at rest, samples it needs
WINDOWS = 3  # reads of SECS at most until MIN_SAMPLES (REAL 12-07, the drives on in the probe: one read gave 45; off and stopped: 100/s)
EZ = np.array([0.0, 0.0, 1.0])
type Axes = np.ndarray | imucal.Cal  # the sensor's axes in the plate's frame (3×3, a level base), or its stored calibration


@dataclass(frozen=True)
class Rest:
    """The plate at rest as the IMU saw it: gravity (unit, sensor frame, bias and gain removed), the gyro's mean rate there (rad/s, sensor axes: its
    bias at rest) and the ESP stamps (s mod 100) of the window's first and last sample."""

    f: np.ndarray
    w: np.ndarray
    first: float
    last: float


def rest(machine, cal: imucal.Cal | None = None, between: Callable[[], None] | None = None) -> Rest:
    """The plate IMU's mean specific force and mean rate at rest (reads of SECS link s until MIN_SAMPLES, WINDOWS at most; the stream stopped
    after), gravity's bias and gain removed by `cal`. A read can come back short: the listen ends at 50 ms of quiet (host/machine/realesp.py
    QUIET), and lines can be lost on the link (`lost`); which one cut REAL's probe read to 45 is in the refusal. `between`: called after each read
    (the slip sentinel looks at the reads there: a move and back inside the window is seen, #541)."""
    machine.esp(IM.RANGE.command)
    texts: list[str] = []
    reads: list[tuple[int, int]] = []  # (IMU samples, lines the link lost) per read
    try:
        for _ in range(WINDOWS):
            got = machine.esp(f"imu {STREAM_HZ}", wait=SECS)
            texts += [ln["text"] for ln in got["lines"]]
            reads.append((sum(IM.parse(ln["text"], IM.RANGE) is not None for ln in got["lines"]), int(got.get("lost", 0))))
            if between is not None:
                between()
            if sum(n for n, _ in reads) >= MIN_SAMPLES:
                break
    finally:
        machine.esp("imu 0")
    return mean_rest(texts, cal, reads)


def gravity(machine, cal: imucal.Cal | None = None, between: Callable[[], None] | None = None) -> np.ndarray:
    """The plate IMU's mean specific force at rest, a unit vector in the sensor's frame (`rest`'s)."""
    return rest(machine, cal, between).f


def mean_rest(texts: list[str], cal: imucal.Cal | None = None, reads: list[tuple[int, int]] | None = None) -> Rest:
    """The unit mean of the IMU samples among `texts` (lines of the ESP), its bias and gain removed by `cal`, and their mean rate; Refused under MIN_SAMPLES."""
    ss = [s for s in (IM.parse(t, IM.RANGE) for t in texts) if s is not None]
    if len(ss) < MIN_SAMPLES:
        how = "" if reads is None else f" in {len(reads)} reads of {SECS} s (samples, lines lost: {reads})"
        raise Refused(f"zero.apply imu: {len(ss)} IMU samples{how} (≥ {MIN_SAMPLES} wanted): is the ESP's IMU there?")
    m = np.mean([s[0] for s in ss], axis=0)
    if cal is not None:
        m = cal.specific_force(m)
    return Rest(m / np.linalg.norm(m), np.mean([s[1] for s in ss], axis=0), ss[0][3], ss[-1][3])


def mean_gravity(texts: list[str], cal: imucal.Cal | None = None, reads: list[tuple[int, int]] | None = None) -> np.ndarray:
    """The unit mean of the IMU samples among `texts` (lines of the ESP), its bias and gain removed by `cal`; Refused under MIN_SAMPLES."""
    return mean_rest(texts, cal, reads).f


STAMP_WRAP = 100.0  # s: the ESP's sample stamp wraps (host/sense/imumount.py parse)
MIN_SPIN_SAMPLES, MAX_SPIN_GAP_S = 20, 0.25  # a hop's gyro samples: at least this many, no hole longer than this (a rotation lost in a hole is not integrated)


def _after(stamp: float, ref: float) -> float:
    """s from `ref` to `stamp` on the wrapped stamp clock, within ±half a wrap."""
    return (stamp - ref + STAMP_WRAP / 2) % STAMP_WRAP - STAMP_WRAP / 2


def spin(texts: list[str], before: Rest, after: Rest, cal: imucal.Cal) -> np.ndarray | None:
    """The plate's rotation (3×3, plate frame, body-fixed: R_aᵀ R_b) over the move whose sample lines are `texts`, between the rest windows
    `before` and `after`: the gyro's rate less its bias (the two windows' means, linear in time across the hop), the sensitivity and axes of
    `cal`, trapezoid steps of the stamps' own dt, composed. The same hop REAL records measured 0.09° (per axis, rms) off FK. None when the lines
    leave too few samples or a hole longer than MAX_SPIN_GAP_S inside the hop (gravity alone then)."""
    from scipy.spatial.transform import Rotation  # lazy: scipy

    ss = [s for s in (IM.parse(t, IM.RANGE) for t in texts) if s is not None]
    ss = [s for s in ss if _after(s[3], before.last) > 0 and _after(s[3], after.first) < 0]
    if len(ss) < MIN_SPIN_SAMPLES:
        return None
    t = np.cumsum([0.0] + [_after(b[3], a[3]) for a, b in itertools.pairwise(ss)])
    if (np.diff(t) <= 0).any() or np.diff(t).max() > MAX_SPIN_GAP_S:
        return None
    w = np.array([s[1] for s in ss])
    frac = ((t - t[0]) / (t[-1] - t[0]))[:, None]
    um = 0.5 * ((w - ((1 - frac) * before.w + frac * after.w))[1:] + (w - ((1 - frac) * before.w + frac * after.w))[:-1])
    steps = Rotation.from_rotvec(((um / cal.kg) @ cal.A.T) * np.diff(t)[:, None]).as_matrix()
    out = np.eye(3)
    for s_ in steps:
        out = out @ s_
    return out


def axes_frame(axes: Axes) -> tuple[np.ndarray, np.ndarray]:
    """(the sensor's axes in the plate's frame, the true vertical in the base's frame) of `axes` (3×3, a level base) or an `imucal.Cal`."""
    if isinstance(axes, imucal.Cal):
        return axes.A, axes.up
    return np.asarray(axes, float), EZ


def tilt(ik, q: np.ndarray, axes: Axes, f: np.ndarray) -> float:
    """deg between the vertical the FK of `q` (crank rad, calibrated) puts in the sensor's frame and the IMU's `f`; inf: no pose closes."""
    A, up = axes_frame(axes)
    try:
        return imucal.angle_deg(imucal.plate_vertical(ik, up, q), A @ f)
    except ValueError:
        return math.inf


def fits(ik, q: np.ndarray, legs: list[int], axes: Axes, f: np.ndarray) -> list[tuple[float, tuple[int, ...]]]:
    """The whole-turn choices in [−MAX_DOUBT, MAX_DOUBT] on `legs` whose pose closes, with their tilt against the IMU's `f` (deg), sorted:
    every choice under APART_DEG and at least the four best (all `choose`, `truth` and the probes read; the rest of the search is not listed).
    The search runs as one compiled loop (host/calrun/imusearch.py)."""
    from host.calrun import imusearch  # lazy: numba

    A, up = axes_frame(axes)
    n = len(legs)
    t = imusearch.tilts(ik, q, legs, MAX_DOUBT, A @ f, up)
    ok = np.flatnonzero(np.isfinite(t))
    order = ok[np.argsort(t[ok], kind="stable")]
    m = max(4, int(np.count_nonzero(t[order] < APART_DEG)))
    return [(float(t[c]), imusearch.choice(int(c), n, MAX_DOUBT)) for c in order[:m]]


def _closes(table: list[tuple[float, tuple[int, ...]]]) -> None:
    """Refused when no choice in the search closes its pose (ambiguity is the gate's: `choose`, `truth`)."""
    if not table:
        raise Refused(f"zero.apply imu: no whole turns within ±{MAX_DOUBT} of the reads close the pose")


def choose(ik, q: np.ndarray, legs: list[int], axes: Axes, f: np.ndarray) -> tuple[np.ndarray, list[tuple[float, tuple[int, ...]]]]:
    """The calibrated angles with the whole turns of `legs` the IMU alone fits, and every choice's tilt (deg, sorted). Refused when no
    choice fits within OK_DEG, two are closer than APART_DEG, or the best is on the search's edge."""
    q = np.asarray(q, float)
    table = fits(ik, q, legs, axes, f)
    _closes(table)
    best, nxt = table[0][0], table[1][0] if len(table) > 1 else math.inf
    if not (best <= OK_DEG and nxt >= APART_DEG):
        raise Refused(f"no whole turns fit alone (best {best:.2f}°, next {nxt:.2f}°; want ≤ {OK_DEG}° and ≥ {APART_DEG}°)", detail=table)  # (#913)
    out = q.copy()
    out[legs] += np.asarray(table[0][1]) * TURN
    return out, table


def vertical(ik, q: np.ndarray, axes: Axes, guess=None) -> np.ndarray:
    """The unit vertical the FK of `q` puts in the sensor's frame (what the IMU reads at rest). ValueError: no pose closes."""
    A, up = axes_frame(axes)
    return A.T @ imucal.plate_vertical(ik, up, q, guess)


def candidates(table: list[tuple[float, tuple[int, ...]]]) -> list[tuple[int, ...]]:
    """The whole-turn choices gravity cannot tell apart: within APART_DEG of the IMU (a choice past it is out whatever the probes say)."""
    return [ks for a, ks in table if a < APART_DEG]


def turned(q: np.ndarray, legs: list[int], ks) -> np.ndarray:
    out = np.asarray(q, float).copy()
    out[legs] += np.asarray(ks) * TURN
    return out


def change(ik, q: np.ndarray, leg: int, d: int, axes: Axes) -> np.ndarray:
    """The vertical's change (sensor frame, unit vectors' difference) the probe (leg, direction d) predicts from crank angles `q`: from after
    its take-up to after its step. ValueError: a pose on the way does not close."""
    a = np.asarray(q, float).copy()
    a[leg] += d * math.radians(TAKEUP_DEG)
    b = a.copy()
    b[leg] += d * math.radians(PROBE_DEG)
    for s_ in np.linspace(0.0, 1.0, 5):  # (the path closes for this choice: not only its ends)
        mid = np.asarray(q, float).copy()
        mid[leg] += d * s_ * math.radians(TAKEUP_DEG + PROBE_DEG)
        ik.forward(mid, np.zeros(6))
    return vertical(ik, b, axes) - vertical(ik, a, axes)


def plan(ik, q: np.ndarray, legs: list[int], cands: list[tuple[int, ...]], axes: Axes, left: list[int] | None = None) -> list[tuple[int, int]]:
    """The zero.apply imu probe planner, the owner of probes that tell apart whole-turn choices (host/calrun/slipsolve.py `plan_probe` is the other,
    for slip hypotheses: continuous offsets, a six-leg random relative move; they share the FK/vertical in host/cal/imucal.py, #536).
    The probes, the most telling first: for each doubted leg (of `left`, default all) the direction (±1) whose path closes for every choice and
    whose predicted changes are furthest apart (the closest two choices' misfit, gain fitted as the verdict does); a leg with none is left
    out. Refused when none is left."""
    out = []
    for leg in legs if left is None else left:
        best = None
        for d in (-1, 1):
            try:
                dv = [change(ik, turned(q, legs, ks), leg, d, axes) for ks in cands]
            except ValueError:
                continue
            sep = min((min(_misfit(dv[i], dv[j]), _misfit(dv[j], dv[i])) for i in range(len(dv)) for j in range(i)), default=math.inf)
            if best is None or sep > best[0]:
                best = (sep, d)
        if best is not None:
            out.append((best[0], leg, best[1]))
    if not out:
        raise Refused(f"zero.apply imu: no probe of legs {legs if left is None else left} closes for every whole-turn choice")
    return [(leg, d) for _, leg, d in sorted(out, key=lambda o: -o[0])]


def _misfit(dv: np.ndarray, f: np.ndarray) -> float:
    """The squared distance of a measured change `f` from the predicted `dv` scaled by the factor that fits it best within GAIN (the step the
    drive made is not the one asked to a few %: backlash left, its own error; at 1 the rule refused every case at a 3% short step)."""
    k = min(max(float(f @ dv) / max(float(dv @ dv), 1e-30), GAIN[0]), GAIN[1])
    return float(np.sum((f - k * dv) ** 2))


class Sift:
    """The probes' verdict, one probe at a time. A choice's misfit only grows, so at D_APART_DEG it is out for good. A probe must close for the choices
    still in that `gravity` (the `fits` table) allows as the truth (≤ OK_DEG); another it cannot close for is out. REAL 12-13: for all, one leg or none."""

    def __init__(self, ik, q: np.ndarray, legs: list[int], cands: list[tuple[int, ...]], axes: Axes, gravity=None):
        self.ik, self.q, self.legs, self.axes = ik, q, legs, axes
        self.plausible = set(cands) if gravity is None else {ks for a, ks in gravity if a <= OK_DEG}
        self.e2: dict[tuple[int, ...], float] = dict.fromkeys(cands, 0.0)  # each choice's squared misfit over the probes
        self.probes, self.df = [], []  # the probes made, and gravity's measured change per probe

    def _in(self, ks) -> bool:
        return math.degrees(math.sqrt(self.e2[ks])) < D_APART_DEG

    def next(self) -> tuple[int, int] | None:
        """The most telling probe (`plan`, choices still in) of the legs left. None: told apart (more probes only add model error), or none closes."""
        live = [ks for ks in self.e2 if self._in(ks) and ks in self.plausible]
        left = [leg for leg in self.legs if leg not in {g for g, _ in self.probes}]
        if not left or (self.probes and len(live) < 2):
            return None
        try:
            return plan(self.ik, self.q, self.legs, live, self.axes, left)[0]
        except Refused:
            if not self.probes:
                raise
            return None

    def add(self, probe: tuple[int, int], f: np.ndarray) -> None:
        for ks in self.e2:
            try:
                self.e2[ks] += _misfit(change(self.ik, turned(self.q, self.legs, ks), *probe, self.axes), f)
            except ValueError:  # (no path for this choice: one out already keeps its misfit; a plausible one still in closes, `plan`)
                if self._in(ks):
                    if ks in self.plausible:
                        raise
                    self.e2[ks] = math.pi**2  # (180°: out)
        self.probes.append(probe)
        self.df.append(f)

    def choose(self) -> list[tuple[float, tuple[int, ...]]]:
        """Every choice's combined error (deg, sorted), the first the fit. Refused: none within D_OK_DEG, or two closer than D_APART_DEG."""
        table = sorted((math.degrees(math.sqrt(e2)), ks) for ks, e2 in self.e2.items())
        best, nxt = table[0][0], table[1][0] if len(table) > 1 else math.inf
        if not (best <= D_OK_DEG and nxt >= D_APART_DEG and table[0][1] in self.plausible):
            raise Refused(
                f"zero.apply imu: the probes fit no whole turns alone (best {best:.3f}°, next {nxt:.3f}°; want ≤ {D_OK_DEG}° and ≥ {D_APART_DEG}°): {table[:4]}"
            )
        return table


class Nudge(Hold):
    """The held cranks moved by `dq` (rad, six legs) over T s (a half cosine: its peak acceleration dq·π²/2T², 39 deg/s² for 8° in 1 s),
    each tick's pose the FK of the cranks, so the host's IK gives them back; then held where it came to (`target`). Hold's kind: a Stop
    brakes it like any hold (host/session/brake.py)."""

    frame = None  # (takes no camera frames)

    def __init__(self, ik, q0, dq, T: float, x0):
        self.ik, self.q0, self.dq, self.T, self.t0 = ik, np.array(q0, float), np.asarray(dq, float), float(T), None
        self._x = np.array(x0, float)
        super().__init__(ik.forward(self.q0 + self.dq, self._x))  # (ValueError: no pose at its end)

    def pose(self, t: float, host) -> np.ndarray:
        if self.t0 is None:
            self.t0 = t
        u = min(max((t - self.t0) / self.T, 0.0), 1.0)
        if u >= 1.0:
            return self.target
        q = self.q0 + self.dq * (1 - math.cos(math.pi * u)) / 2
        try:
            self._x = self.ik.forward(q, self._x)
        except ValueError:  # (no pose on the way: not met, `change` checked every choice's path; the last one is kept)
            pass
        return self._x


@contextmanager
def held_lifted(s):
    """Enable let through the whole-turn continuity's hold for the probe (any other hold is refused: it is not this one to lift), put back
    after. The keeper's reference does not follow the reads meanwhile (host/safety/lastpose.py `_continuous` reads its own hold too)."""
    m, k = s.machine, s.keeper
    held = m.hold_enable
    if held is not None and (k is None or k.held != held):
        raise Refused(f"zero.apply imu: Enable is held by {held!r}, not the whole-turn continuity: the probe does not lift it")
    m.hold_enable = None
    try:
        yield
    finally:
        if held is not None and m.hold_enable is None:
            m.hold_enable = held


def probe_enable(s) -> None:
    """The probe's Enable, the zeros' unverified flag (host/calrun/zerocheck.py) lifted for this one call and put back at once (unless
    something set another meanwhile): the probe is that check's own motion (3° + 8° a leg and back, inside its 11.25° bound), so the flag
    that waits for the check cannot refuse it; driving stays refused to everyone else (host/cal/zerogate.py). REAL 12-07: refused, every
    dark check after a re-zero failed. Refused: the Enable refused for another reason."""
    m = s.machine
    why = m.zeros_unverified
    m.zeros_unverified = None
    try:
        s.drive_power("enable")
    except ValueError as e:
        raise Refused(f"zero.apply imu: Enable refused for the probe ({e})") from e
    finally:
        if why is not None and m.zeros_unverified is None:
            m.zeros_unverified = why


def step(s, dq, voided: Callable[[], bool], settle: float = SETTLE_S) -> None:
    """One Nudge of the cranks by `dq` (rad, six legs), run to rest (T from the peak acceleration the 8° in 1 s step was proven at: ACC_DEG_S2);
    Refused if the session stopped driving (a Stop, the host's death, the drives not on) or the move closes on no pose."""
    if voided() or s.runner.failed is not None or s.machine.status().state != "on":
        raise Refused(f"zero.apply imu: the probe ended (a Stop, or the drives not on: {s.machine.status().state}; host: {s.runner.failed})")
    T = max(NUDGE_S, math.pi * math.sqrt(float(np.abs(np.degrees(dq)).max()) / (2 * ACC_DEG_S2)))
    try:
        with s.runner.lock:
            nudge = s.host.mode = Nudge(s.host.ik, s.host.q, dq, T, s.host.setpoint)
    except ValueError as e:
        raise Refused(f"zero.apply imu: the move {np.round(np.degrees(dq), 1).tolist()}° closes on no pose ({e})") from e
    s.clock.sleep(T + settle)
    if voided() or s.runner.failed is not None:
        raise Refused(f"zero.apply imu: the probe ended (a Stop, or the host: {s.runner.failed})")
    # (a transition took the host back to a hold: the move did not happen, and the probe's return would carry the leg past where it stood)
    if s.host.mode is not nudge:
        raise Refused(f"zero.apply imu: the move was dropped before it ran ({s.host.cancelled or 'the host took another mode'}): nothing was written")


LISTEN_START_S = 2.0  # the longest the stream is waited for before the move goes anyway (the hop is then gravity's alone: `spin` finds the hole)


@contextmanager
def listening(s, capture: list[str]) -> Iterator[None]:
    """The IMU's stream listened to on the side for the body's duration, into `capture` (the gyro's hop, `spin`). The stream is flowing before the
    body starts: whatever the body does (the Enable, the move) is then inside the hop (REAL 12-12: a hop that began at the move, after the
    Enable, read 1.1° short of FK; the 273 recorded ones were within 0.4°). A listen ends on 50 ms of quiet, so it is asked again until the
    body ends: the samples it misses leave a hole `spin` measures."""
    done = threading.Event()

    def pump() -> None:
        try:
            while not done.is_set():
                got = s.machine.esp(f"imu {STREAM_HZ}", wait=1.0)
                capture.extend(ln["text"] for ln in got["lines"])
                done.wait(0.05 if not got["lines"] else 0.02)
        except Exception:  # noqa: BLE001 best effort: a hop without samples is gravity's alone
            return

    th = threading.Thread(target=pump, name="slip-hop-listen", daemon=True)
    th.start()
    t_end = time.monotonic() + LISTEN_START_S
    while not capture and th.is_alive() and time.monotonic() < t_end:
        time.sleep(0.01)
    try:
        yield
    finally:
        done.set()
        th.join(3.0)


def _step(s, leg: int, deg: float, voided: Callable[[], bool]) -> None:
    """One Nudge of `leg` by `deg`."""
    dq = np.zeros(6)
    dq[leg] = math.radians(deg)
    step(s, dq, voided)


def probe(s, sift: Sift, voided: Callable[[], bool], cal: imucal.Cal | None = None) -> None:
    """The drives on (the continuity's hold lifted for it), the trim frozen (the cranks move by the steps alone), each probe `sift` asks for: the
    take-up, gravity, the step, gravity, back to where the leg stood; the change of gravity goes to `sift`. The drives stopped after, whatever
    happened."""
    ask = sift.next()  # (before the drives: with no probe that closes, nothing moves)
    with held_lifted(s):
        probe_enable(s)
        try:
            if not s.wait_driving(10.0):
                raise Refused("zero.apply imu: the drives did not come on for the probe")
            with s.runner.lock:
                s.host.trim_frozen = True
            while ask is not None:
                leg, d = ask
                _step(s, leg, d * TAKEUP_DEG, voided)
                fa = gravity(s.machine, cal)
                _step(s, leg, d * PROBE_DEG, voided)
                fb = gravity(s.machine, cal)
                _step(s, leg, -d * (TAKEUP_DEG + PROBE_DEG), voided)
                sift.add(ask, fb - fa)
                ask = sift.next()
        finally:
            s.drive_power("stop")
            s.wait("stopped", 10.0)


def truth(s, legs: list[int], voided: Callable[[], bool] = lambda: False, writes: bool = True) -> np.ndarray:
    """The session's calibrated reads with the doubted legs' whole turns the IMU chooses (all six: the others as read): by gravity when it
    alone tells them apart, else by the probes (the reads after them: the legs are back, only whole turns are applied). `voided`: a Stop
    since the command was admitted (the probe ends at its next step). `writes` False (the zeros check, which writes no zero): a fit older than the
    zeros still decides, being made with the whole turns right (it needed Enable) and a few degrees from a turn of 22.5° (#895)."""
    st = s.machine.status()
    q = np.asarray(st.q, float) + s.calib.zero_error
    from host.calrun.calreads import store  # lazy: the store

    if writes:  # (as the slip path: zeros written through axes the newer zeros disagree with are refused, #812)
        imucal.refuse_stale(store(s).history(), "calrun.zero.apply imu")
    ik, axes = s.host.ik, imucal.of(store(s).read())
    table = fits(ik, q, legs, axes, gravity(s.machine, axes))
    _closes(table)
    cands = candidates(table)
    how = "gravity"
    if table[0][0] <= OK_DEG and len(cands) == 1:
        out = turned(q, legs, table[0][1])
    elif table[0][0] <= OK_DEG:
        sift = Sift(ik, q, legs, cands, axes, table)
        probe(s, sift, voided, axes)
        if s.log is not None:  # (what the probes measured, refused or not: REAL's misfit is model error to be explained, #340)
            s.log.add(
                "imu_probes",
                q=q.tolist(),
                legs=[int(g) for g in legs],
                probes=[[int(g), int(d)] for g, d in sift.probes],
                df=[d.tolist() for d in sift.df],
                cands=[[int(k) for k in ks] for ks in cands],
                imu_rev=axes.rev,
                at=time.time(),
            )
        ptable = sift.choose()
        out = turned(np.asarray(s.machine.status().q, float) + s.calib.zero_error, legs, ptable[0][1])
        table, how = ptable, f"probes {sift.probes}"
    else:
        hint = "" if axes.rev is not None else " (no stored IMU calibration, #418: `imurec calibrate` on the record stores it once its gate passes)"
        raise Refused(f"zero.apply imu: no whole turns fit (best {table[0][0]:.2f}°; want ≤ {OK_DEG}°){hint}: {table[:4]}")
    if s.log is not None:
        s.log.add("imu_turns", legs=legs, how=how, table=[(round(a, 3), k) for a, k in table[:5]], imu_rev=axes.rev, at=time.time())
    return out
