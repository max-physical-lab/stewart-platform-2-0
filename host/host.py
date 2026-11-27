"""The host: the one controller, for the simulated machine and the real one.

Every tick (`rate` Hz) the active mode picks a pose setpoint; the host
checks only that every leg closes (otherwise it keeps the last reachable
setpoint and flags `unreachable`), turns it into crank angles
(balance/kin.py CrankIK, each leg on its pose-0 branch) and returns them
for the machine (host/machine.py). Geometric safety is not checked per
tick (a mesh query is 36 ms): a pose is certified before it is commanded,
a stream's targets on the wall (host/wallgate.py), a Go, a Script's way
home and a way out (host/safety.py, host/certify.py), and Balance keeps
its tilt under the cap certified at home (balance/control.py). It keeps the last HISTORY s of its setpoints, so a late
camera frame (and an external view) can be read against the plate pose of its exposure (`belief`):
- "lagged" (the default): the setpoint in force LAG (4 ms) earlier, which is where the platform is (the drives follow
  their setpoint that far behind; an encoder zero error is invisible);
- "command": the setpoint in force then (the ablation: 4 ms ahead of the plate, 0.9 deg and 1 mm off while it strokes).
The machine reports positions only; each drive's rate is the host's,
from that drive's last two reads and their own timestamps (`Reading`).

Power: the host acts on the machine's state (Status.state, host/firmware.py).
Only while it is "on" does the mode drive the setpoint; otherwise the host
follows the encoders (setpoint = the measured pose, crank angles = the reads:
what it sends is ignored, and a host that resumes starts from the truth).
On every transition into "on" the mode becomes Hold(the measured pose)
(`resynced` counts them, so the caller can tell its own mode was dropped).

Modes (`mode`): Hold(pose), Follow(t -> pose) a scripted trajectory streamed
as it is, Balance (host/modes.py), Motion (host/motion.py: Stream, Move). Units: mm, deg, s; crank angles rad.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, replace
from typing import Protocol

import numpy as np
from numpy.typing import ArrayLike

from balance.estimator import HISTORY
from balance.kin import ZERO, CrankIK, pose_rotation

from .clocksync import ClockSync
from .level import SENT, Level, ramp
from .machine import Status
from .rate import RATE

FAR_SEEDS = tuple(np.array([0, 0, z, 0, 0, 0.0]) for z in (40, 80, 120, 138))  # poses FK also starts from when pose 0 and the last pose fail
FAR_EVERY = 200
NEAR_STEP = 0.01  # rad: nearest_pose's angle grid
NEAR_BACKOFF = 0.97  # how far inside the closing fraction it draws  # ticks between those (800 Hz: 4 a second; each failed Newton costs)

BELIEFS = ("command", "lagged")
AGE_MAX = 0.1  # s: a read is carried this far at its rate, no farther (Reading.at; the G474's FW_READ_FRESH)
LAG = 0.004  # s: the platform follows its setpoint this far behind (the drives' following lag); belief "lagged" reads it that late


@dataclass(frozen=True)
class Reading:
    """The host's view of the encoders: per drive the last read (t, q) and
    the rate between its last two reads."""
    t: np.ndarray
    q: np.ndarray
    qd: np.ndarray

    def at(self, t: float) -> np.ndarray:
        """Crank angles carried to time t: at most AGE_MAX s past the read (an older read is not carried further: a clock
        map that is off, or a drive that stopped answering, would otherwise send its last rate on for seconds), never back."""
        return self.q + self.qd * np.clip(t - self.t, 0.0, AGE_MAX)

    def update(self, st: Status) -> Reading:
        """With the reads in `st`; a drive not read yet (t NaN: a machine still
        booting) has no angle (NaN), its first read no rate."""
        qd = [((q - q0) / (t - t0) if math.isfinite(t0) else 0.0) if math.isfinite(t) and not t <= t0 else qd0
              for t, q, t0, q0, qd0 in zip(st.t.tolist(), st.q.tolist(), self.t.tolist(), self.q.tolist(),
                                           self.qd.tolist())]  # (per drive in floats: numpy's 6-wide ops cost ~4 µs)
        return Reading(st.t.copy(), st.q.copy(), np.array(qd))


class Mode(Protocol):
    """What the host asks its mode each tick; `trims`, `may_trim`, `ext`, `frame` are optional (read with getattr/hasattr)."""

    def pose(self, t: float, host: Host) -> np.ndarray: ...


class Hold:
    """Hold one pose."""

    def __init__(self, pose: ArrayLike = ZERO):
        self.target = np.array(pose, float)

    def pose(self, t: float, host: Host) -> np.ndarray:
        return self.target


class Follow:
    """A trajectory f(t − t0) -> pose, t0 = its first tick; holds f(duration) after."""

    def __init__(self, f, duration: float = np.inf):
        self.f, self.duration, self.t0 = f, duration, None

    def pose(self, t: float, host: Host) -> np.ndarray:
        self.t0 = t if self.t0 is None else self.t0
        return np.asarray(self.f(min(t - self.t0, self.duration)), float)


class Host:
    def __init__(self, rig: dict, rate: float = RATE, belief: str = "lagged"):
        if not rate > 0:
            raise ValueError(f"host rate {rate} Hz: need > 0")
        if belief not in BELIEFS:
            raise ValueError(f"belief {belief!r}: one of {BELIEFS}")
        self.ik, self.rate, self.belief_kind = CrankIK(rig), rate, belief
        self.center = self.ik.center
        self.q = self.ik.solve(ZERO, np.zeros(self.ik.n))
        self._solved: tuple[bytes, np.ndarray, np.ndarray] | None = None  # (pose, its crank angles, ok): the last IK with every leg closed
        self.setpoint = ZERO.copy()
        self.unreachable = False
        self.mode: Mode = Hold()
        self.enc: Reading | None = None
        self.t = 0.0  # host time of the last tick
        self.ticks: deque = deque()  # (t, setpoint) per tick
        self._fk = ZERO.copy()  # the last FK pose: the next one's guess
        self.power = "on"  # the machine's state at the last tick
        self.lost: str | None = None  # why the encoders' crank angles have no pose (FK); None: they have one
        self.folded: list[int] | None = None  # the legs on their other branch: a pose, but not one to drive from
        self.resynced = 0
        self._near: tuple[bytes, np.ndarray | None] | None = None  # nearest_pose's last answer
        self._unsolved = 0  # solves in a row that found no pose
        self.sync = ClockSync()  # the G474's clock (its reads' stamps) → the host's
        self.trim: np.ndarray | None = None  # the encoders' zero error as corrected (crank rad): reads + trim, sends − trim
        self.cal: np.ndarray | None = None  # the calibrated zero error (ident/, crank rad): the trim at rest, under the level's
        self.level: Level | None = None  # the zero error's estimate (host/level.py; a mode builds it), kept across modes
        self.trim_dropped = 0  # ticks whose trimmed angles closed on no pose near the setpoint (sent untrimmed)

    def tick(self, t: float, status: Status) -> np.ndarray:
        """One host tick at time t: the crank angles to send."""
        self._retrim()
        if self.trim is not None:  # the machine's angles as the host's: its zero error taken out
            status = replace(status, q=status.q + self.trim)
        z = np.zeros_like(status.q)
        self.sync.status(t, status)
        self.enc = (self.enc or Reading(status.t, status.q, z)).update(status)  # (G474 time)
        self.t = t
        was, self.power = self.power, status.state
        if self.power != "on" or was != "on" or self.lost:  # not driving, just on, or lost: the truth, held
            now = self.enc.at(self.sync.local(t))
            pose, why = self._solve(now)
            if why:  # no pose to drive from: the cranks held where they were when it was lost
                if self.lost is None or not np.isfinite(self.q).all():  # (lost while booting: none were known)
                    self.q = now
                self.lost = why
                return self._keep(t)
            self.lost, self.q, self.setpoint = None, now, pose
            self.unreachable = False
            if self.power == "on":  # on again, or found again: hold there
                self.mode = Hold(self.setpoint)
                self.resynced += 1
            return self._keep(t)
        pose = np.asarray(self.mode.pose(t, self), float)
        q, ok = self._reach(pose)
        self.unreachable = not ok.all()
        if not self.unreachable:
            self.q, self.setpoint = q, pose.copy()
        return self._keep(t)

    def nearest_pose(self, q: np.ndarray) -> np.ndarray | None:
        """The pose to draw for crank angles that close on none (past the toggle: every crank straight up). Drawing only: nothing is driven
        from it, so it is a function of the angles to 0.6° alone (encoder noise must not move the picture: at the toggle the pose
        changes without bound for a tiny angle) and of no earlier call: the angles are rounded, pulled toward pose 0 to just inside the
        fraction that closes (bisected, 3% in: off the edge, where the pose still has a derivative), each solve a Newton from fixed seeds."""
        q = np.round(np.asarray(q, float) / NEAR_STEP) * NEAR_STEP
        key = q.tobytes()
        if self._near is not None and self._near[0] == key:
            return self._near[1]
        pose = self._fk_fixed(q)
        if pose is None:
            lo, hi = 0.0, 1.0
            for _ in range(20):
                mid = (lo + hi) / 2
                if self._fk_fixed(q * mid) is None:
                    hi = mid
                else:
                    lo = mid
            pose = self._fk_fixed(q * lo * NEAR_BACKOFF)
        self._near = (key, pose)
        return pose

    def _fk_fixed(self, q: np.ndarray) -> np.ndarray | None:
        """FK from pose 0 and the far seeds, Newton alone (the answer a function of q only); none: no pose closes."""
        for guess in (ZERO, *FAR_SEEDS):
            try:
                return self.ik.forward(q, guess, chord=False)
            except ValueError:
                pass
        return None

    def _reach(self, pose: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """ik.reach(pose, self.q), a held pose solved once: with every leg closed the angles are the pose's alone
        (the last angles are only a stuck leg's fallback), so the last such solve answers the same bits again."""
        key = pose.tobytes()
        if self._solved is not None and self._solved[0] == key:
            return self._solved[1].copy(), self._solved[2]
        q, ok = self.ik.reach(pose, self.q)
        self._solved = (key, q.copy(), ok) if ok.all() else None
        return q, ok

    def _keep(self, t: float) -> np.ndarray:
        self.ticks.append((t, self.setpoint))
        while len(self.ticks) > 1 and self.ticks[1][0] < t - HISTORY:
            self.ticks.popleft()
        if self.trim is None:
            return self.q
        sent = self.q - self.trim
        if self.lost is not None or self.power != "on":  # no pose yet, or nothing driven (the angles are only held and reported): the trim is not judged
            return sent  # against a setpoint that is not where the machine is (judged, it was dropped each time the ramp crossed the toggle: a sawtooth)
        try:  # the angles sent close on a pose near the setpoint (the trim is the zero error's, not a move)
            dev = np.abs(self.ik.forward(sent, self.setpoint) - self.setpoint)
            ok = dev[:3].max() <= SENT[0] and dev[3:].max() <= SENT[1]
        except ValueError:
            ok = False
        if not ok:
            self.trim, self.cal, self.trim_dropped = None, None, self.trim_dropped + 1  # (the calibrated zero too: it is no zero error, and
            return self._rebase(sent)  # left, the ramp would take the machine to it again, by its whole size, at the ramp's speed)
        return sent

    def _rebase(self, raw: np.ndarray) -> np.ndarray:
        """The trim is off, so the host's frame is the machine's: what the drives are told is what they read. A hold is re-aimed at the pose
        the angles read close on; sending the held pose's angles (in the trimmed frame) untrimmed instead moves every crank by its whole
        trim (2026-11-27: at Enable, 9° on each leg at once, the rods torn apart)."""
        self.q = raw.copy()
        pose, why = self._solve(raw)
        if why is None:
            self.setpoint = pose
            if isinstance(self.mode, Hold):
                self.mode = Hold(pose)
        return self.q

    def set_cal(self, cal: np.ndarray) -> None:
        """The calibrated zero error (crank rad): refused if taking it out moves the plate's model past SENT (mm, deg) at pose 0. A trim
        that large is no zero error: `_keep` would drop it at the first tick the drives are on, and the encoders' angles are off by whole
        turns or a wrong origin, which belongs to the firmware's origin (landing window, turns), not to a host correction."""
        cal = np.asarray(cal, float)
        dev = np.abs(self.ik.forward(self.ik.solve(ZERO, np.zeros(self.ik.n)) - cal, ZERO) - ZERO)
        if dev[:3].max() > SENT[0] or dev[3:].max() > SENT[1]:
            raise ValueError(f"calibration zero error {np.degrees(cal).round(1).tolist()}° moves the plate {dev[:3].max():.1f} mm / "
                             f"{dev[3:].max():.1f}° (the trim's limit {SENT[0]} mm / {SENT[1]}°): fix the firmware origin (turns, landing), "
                             "not the host's zero")
        self.cal = cal

    def _retrim(self) -> None:
        """The trim toward the level estimate's (on top of the calibrated zero error `cal`) for a mode that opts in
        (`trims`), else toward `cal` (0: none), while the mode
        allows a change (`may_trim()`, default yes): host/level.py RAMP."""
        lv = self.level if getattr(self.mode, "trims", False) else None
        if self.trim is None and lv is None and self.cal is None:
            return
        may = getattr(self.mode, "may_trim", None)
        if may is None or may():
            want = self.cal if lv is None else lv.trim() if self.cal is None else self.cal + lv.trim()
            self.trim = ramp(self.trim, want, 1 / self.rate)

    def frame(self, f) -> None:
        """A camera frame reached the host (balance/sensor.py Frame); an external camera's view (balance/exttrack.py
        View, `external`) goes to the mode's `ext`, if it takes them."""
        if getattr(f, "external", False):
            if (ext := getattr(self.mode, "ext", None)) is not None:
                ext(f, self)
        elif (frame := getattr(self.mode, "frame", None)) is not None:
            if f.t > f.ready:  # a stamp is a clock's claim: one after the frame's arrival (a clock offset) is clamped to it, since
                f = replace(f, t=f.ready)  # a frame cannot be exposed after it arrived (the filters would run ahead of the host)
            frame(f, self)

    def pose_at(self, t: float, kind: str | None = None) -> np.ndarray:
        """The pose the host believes the plate had at time t (mm, deg). `kind` another belief than the host's own."""
        kind = kind or self.belief_kind
        if kind == "lagged":  # the platform follows its setpoint LAG late: that setpoint is where it was
            return _last(self.ticks, t - LAG - 1e-12, ZERO)
        if kind == "command":  # the tick at t itself is not in force yet
            return _last(self.ticks, t - 1e-12, ZERO)
        raise ValueError(f"belief {kind!r}: one of {BELIEFS}")

    def belief(self, t: float, kind: str | None = None) -> tuple[np.ndarray, np.ndarray]:
        """(R, plate origin mm) at time t: pose_at as the camera needs it."""
        pose = self.pose_at(t, kind)
        return pose_rotation(*pose[3:]), self.center + pose[:3]

    def reads(self, t: float, base) -> tuple[np.ndarray, np.ndarray] | None:
        """The latest encoder reads at host time t: (their pose off `base` (mm, deg), each drive's age (s)), or None
        (a drive not read yet, or no pose). Unlike `measured`, the reads as they are, not carried to t (as
        rl/encoder.py). Read-only: the host's FK state (`_fk`, `folded`) is the tick's alone."""
        if self.enc is None or not np.isfinite(self.enc.q).all():
            return None
        try:
            pose = self.ik.forward(self.enc.q, self._fk)
        except ValueError:
            return None
        return pose - np.asarray(base, float), self.sync.local(t) - self.enc.t

    def _solve(self, q) -> tuple[np.ndarray, str | None]:
        """(pose of crank angles q, None), from the last pose, else from pose 0;
        a platform with legs folded through the line of their rod (released at a
        large yaw, it falls so: 38.75° no, 45° leg 4, 54° legs 0, 2, 4) has a pose,
        but with those legs on their other branch, where the host's IK does not
        drive: (that pose, why; `folded` names them); angles with no pose on any
        branches (encoders gone wrong): (the last pose there was, why). Only the
        tick decides `lost`."""
        if not np.isfinite(q).all():  # a drive the machine has not read yet
            return self._fk.copy(), "no encoder reads yet: the machine has no origins (booting, or its boot failed)"
        if self.folded is not None and (got := self.ik.folded(q, (self._fk,))) is not None:  # most likely still
            return self._fold(*got)
        why = None
        far = FAR_SEEDS if self._unsolved % FAR_EVERY == 0 else ()  # (a machine found far from pose 0, e.g. the cranks up at z 138: Newton from pose 0 does not reach it)
        for guess in (self._fk, ZERO, *far):
            try:
                self._fk = self.ik.forward(q, guess)
                self.folded, self._unsolved = None, 0
                return self._fk.copy(), None
            except ValueError as e:
                why = f"the crank angles have no platform pose ({e})"
        self._unsolved += 1
        if (got := self.ik.folded(q, (self._fk, ZERO))) is not None:
            return self._fold(*got)
        self.folded = None
        return self._fk.copy(), why

    def _fold(self, pose, legs: list[int]) -> tuple[np.ndarray, str]:
        self._fk, self.folded = pose, legs
        which = f"legs {', '.join(map(str, legs))} are" if len(legs) > 1 else f"leg {legs[0]} is"
        return pose.copy(), (f"{which} folded through the line of the rod (the crank past its toggle: the other IK "
                             "branch); the host drives each leg on its pose-0 branch, not from there: lift the "
                             "platform back by hand (simulation: Reset)")

    def fk(self, q) -> np.ndarray:
        """Pose of crank angles q (None: pose 0; no pose: the last there was)."""
        return ZERO.copy() if q is None else self._solve(q)[0]

    def measured(self) -> np.ndarray:
        """The pose the encoders say now (at the last tick)."""
        return self.fk(None if self.enc is None else self.enc.at(self.sync.local(self.t)))


def _last(hist: deque, t: float, empty):
    """The value of the last entry at or before t (empty if none)."""
    out = empty
    for ti, v in hist:
        if ti > t:
            break
        out = v
    return out
