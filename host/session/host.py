"""The host: the one controller, for the simulated machine and the real one.

Every tick (`rate` Hz) the active mode picks a pose setpoint; the host
checks only that every leg closes (otherwise it keeps the last reachable
setpoint and flags `unreachable`), turns it into crank angles
(kin/crank.py CrankIK, each leg on its pose-0 branch) and returns them
for the machine (host/machine/machine.py). Geometric safety is not checked per
tick (a mesh query is 36 ms): a pose is certified before it is commanded,
a stream's targets on the wall (host/safety/wallgate.py), a Go, a Script's way
home and a way out (host/safety/guard.py, host/safety/certify.py), and Balance keeps
its tilt under the cap certified at home (control/balancer.py). It keeps its last setpoints (`ticks`, host/session/heard.py), so a late camera frame (and an
external view) can be read against the plate pose of its exposure (`belief`): the setpoint in force LAG (4 ms) earlier, which is where the platform is (the
drives follow their setpoint that far behind; an encoder zero error is invisible).
The machine reports positions only; each drive's rate is the host's,
from that drive's last two reads and their own timestamps (`Reading`).

Power: the host acts on the machine's state (Status.state: the G474's, host/link/wire.py STATES). Only while it is "on" does the mode drive
the setpoint; otherwise the host follows the encoders (setpoint = the measured pose, crank angles = the reads: what it sends is ignored,
and a host that resumes starts from the truth). On every transition into "on" the mode becomes Hold(the measured pose)
(`resynced` counts them). A running motion that such a transition drops is not silent: `cancelled` says which one and why, until a
motion runs again (a status gap does not resume it: the G474 holds its last frame ~25 ms after its last target, so the machine stops,
and a resumed trajectory would start from a pose it no longer has; the operator re-issues the motion).
Modes (`mode`): Hold(pose), Follow(t -> pose) a scripted trajectory streamed
as it is, Balance (host/session/modes.py), Stream and Go (host/session/streammode.py, realmove.py). Units: mm, deg, s; crank angles rad.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Protocol

import numpy as np

from kin.crank import ZERO, CrankIK, pose_rotation
from kin.lash import crank_ik

from host.clock.latency import LatencyMeter
from host.clock.registry import Clocks
from host.base.fwcfg import const
from host.rules.level import ramp, settle, tick_s
from host.session import heard
from host.session.basicmodes import Follow as Follow, Hold  # (Follow: re-exported, its importers name it here)
from host.session.switch import SourceSwitch, tick as switch_tick
from host.base.linkvocab import Status
from host.safety.powerrules import STATES
from host.base.rate import HOST_HZ
from host.session.posefind import PoseFinder

ENABLE_FROM = STATES[
    "enable"
]  # the machine states an Enable starts from (host/safety/powerrules.py): the host's own request stands in them
AGE_MAX = 0.1  # s: a read is carried this far at its rate, no farther (Reading.at; the G474's FW_READ_FRESH)
LAG = 0.004  # s: the platform follows its setpoint this far behind (the drives' following lag); the plate pose belief reads it that late


@dataclass(frozen=True)
class Reading:
    """The host's view of the encoders: per drive the last read (t, q) and
    the rate between its last two reads (NaN: it has not been read twice, so its speed is not known)."""

    t: np.ndarray
    q: np.ndarray
    qd: np.ndarray

    @classmethod
    def first(cls, t: np.ndarray, q: np.ndarray) -> Reading:
        """Each drive's first read."""
        return cls(t.copy(), q.copy(), np.full(len(q), np.nan))

    def at(self, t: float) -> np.ndarray:
        """Crank angles carried to time t: at most AGE_MAX s past the read (an older read is not carried further: a clock
        map that is off, or a drive that stopped answering, would otherwise send its last rate on for seconds), never back.
        A drive with no rate yet is not carried."""
        return self.q + np.where(np.isfinite(self.qd), self.qd, 0.0) * np.clip(t - self.t, 0.0, AGE_MAX)

    def update(self, st: Status) -> Reading:
        """With the reads in `st`; a drive not read yet (t NaN: a machine still
        booting) has no angle (NaN), its first read no rate."""
        qd = [
            ((q - q0) / (t - t0) if math.isfinite(t0) else math.nan) if math.isfinite(t) and not t <= t0 else qd0
            for t, q, t0, q0, qd0 in zip(
                st.t.tolist(), st.q.tolist(), self.t.tolist(), self.q.tolist(), self.qd.tolist(), strict=True
            )
        ]  # (per drive in floats: numpy's 6-wide ops cost ~4 µs)
        return Reading(st.t.copy(), st.q.copy(), np.array(qd))


class FreezeCell:
    """The trim's freeze, as one cell: on the served machine the daemon owns the freeze (rtcore TrimState, established by a Stop — its own
    for a power Stop, told `FreezeTrim` for one held in the host, #1678 — or by its trim drop) and the runner mirrors its telemetry bit into
    this cell (host/served/rtrun.py `mirror_host`); the served machine binds one cell into every session it opens
    (host/served/stopadmission.py StopAdmission). A host alone (an emulator, a test) owns its own cell."""

    __slots__ = ("value",)

    def __init__(self) -> None:
        self.value = False


class Mode(Protocol):
    """What the host asks its mode each tick (host/session/basicmodes.py Hold and Follow, modes.py Balance, the rest). `frame`: the camera
    frames it takes (host/session/modes.py Balance), None for a mode that takes none."""

    @property
    def frame(self) -> Callable[[Any, Host], None] | None: ...

    label: str  # the session mode it is: what `Session.mode` and the frames say ("idle" for a Hold: or the run it was left by)

    def pose(self, t: float, host: Host) -> np.ndarray: ...


class Host:
    ik: CrankIK  # declared: use_ik assigns an untyped legs IK

    def __init__(self, rig: dict, rate: float = HOST_HZ):
        if not rate > 0:
            raise ValueError(f"host rate {rate} Hz: need > 0")
        self.ik = self.cad = CrankIK(
            rig
        )  # `cad`: the CAD legs, kept when `use_ik` takes identified ones: the IMU fit and its watches are on them (#941)
        self.rate = rate
        self.center = self.ik.center
        self.finder = PoseFinder(
            self.ik
        )  # the encoders' pose, and the camera's as it seeds it (host/session/posefind.py)
        self.q = self.ik.solve(ZERO, np.zeros(self.ik.n))
        self._solved: tuple[bytes, np.ndarray, np.ndarray] | None = (
            None  # (pose, its crank angles, ok): the last IK with every leg closed
        )
        self.setpoint = ZERO.copy()
        self.switch = SourceSwitch(
            rate
        )  # the sent angles' continuity across the host's source switches (host/session/switch.py, #384)
        self.unreachable = False
        self.mode: Mode = Hold()
        self.enc: Reading | None = None
        self.t = 0.0  # host time of the last tick
        self.ticks: deque[heard.Tick] = deque()  # the setpoints and the ticks they came into force on
        self.asked: deque[heard.Tick] = (
            deque()
        )  # what the daemon was sent, where one runs the ticks (host/served/orders.py)
        self.unposed = 0  # camera frames with a ball in them whose plate pose no tick told
        self.unposed_s: float | None = (
            None  # how far the nearest tick was from the last of them; None: there was none, it was not read
        )
        self.power = "on"  # the machine's state at the last tick
        self.lost: str | None = None  # why the encoders' crank angles have no pose (FK); None: they have one
        self.resynced = 0
        self.path = "mode"  # the last tick's command source: "mode" (the mode's pose) or "truth: …" (held at the reads, and why) (#384)
        self.cancelled: str | None = (
            None  # the running motion a transition into "on" dropped, and why (`resynced`); cleared by the next motion
        )
        self._cut: tuple[str, str] | None = (
            None  # (the mode's name, the status's fault or state) when the machine last stopped being driven under a motion
        )
        # the angles held while the drives energize (`_truth`): the truth as it was at the first tick of it, sent unchanged until it is on (#1500)
        self._enabling: np.ndarray | None = None
        # link s: the host's own Enable request (its write is out: realsession.py send_power) stands until then, or until the machine is heard
        # out of the states an Enable starts from (ENABLE_FROM); past it, still in one, the machine took no Enable (or failed it: a fault)
        self.enable_until: float | None = None
        self.energizing = False  # the last tick's word: the drives energize, by the machine's word (enabling) or the host's own request (`enable_until`, #1500)
        self.clocks = Clocks(
            const("RISE"), const("PLAY_REBASE")
        )  # the devices' clocks → the host's; "g474": its reads' stamps
        self.sync = self.clocks["g474"]
        self.latency = LatencyMeter(
            self.clocks
        )  # each stream's arrival − its stamp mapped (the G474's STATUS here; the ESP's lines: espaux.Heard)
        self.trim: np.ndarray | None = (
            None  # the encoders' zero error as corrected (crank rad): reads + trim, sends − trim
        )
        self.cal: np.ndarray | None = None  # the calibrated zero error (crank rad): the trim the host ramps to
        self.trim_v: np.ndarray | None = None  # the trim's speed (crank rad/s): host/rules/level.py ramp
        self.trim_t: float | None = None  # the last tick's time: the ramp steps by the time that passed, not by ticks
        self.freeze = FreezeCell()  # the trim's freeze (trim_frozen): served, the daemon's bit mirrored in; the served machine's cell is bound in (StopAdmission.bind)
        self.trim_dropped = 0  # ticks whose trimmed angles closed on no pose near the setpoint (sent untrimmed)
        self.legs_geom: dict | None = None  # the legs the IK was built from (`use_ik`); None: CAD's
        self.lash = None  # the drives' backlash (kin/lash.py LashIK, `use_ik`): its offset at the setpoint joins the trim's target
        self._lash: tuple[bytes, np.ndarray] | None = None  # (setpoint, the backlash's offset there): the last one told
        self._target: np.ndarray | None = None  # the trim's target as last computed (`trim_target`)
        # (the angles checked, the setpoint) the last `_keep` FK check closed on: the same bits again need no check
        self._kept: tuple[bytes, bytes] | None = None

    def use_ik(self, ik, geom: dict | None = None) -> None:
        """Drive the legs `ik` describes (host/rules/applied.py legs_ik: the identified ones, encoder angles in and out), before the machine
        runs (ValueError after its first tick: the reads, the trim and the pose it holds are the old legs'): the host's IK and FK both.
        A backlash (kin/lash.py LashIK) is not driven through the IK: its offset at the setpoint is part of the trim's target, so it
        moves at the trim's ramp, within the trim's share of the acceleration cap (`retrim`)."""
        if self.enc is not None:
            raise ValueError(
                "use_ik: the host has ticked (its reads and pose are the old legs'): set the legs before the machine runs"
            )
        self.lash = ik if hasattr(ik, "offset") else None
        self.legs_geom = geom  # the calibration sections `ik` was built from: a recording keeps them, so its export has the same legs (#931)
        ik = crank_ik(ik)
        self.ik, self.center = ik, ik.center
        self.q = ik.solve(ZERO, np.zeros(ik.n))
        self._solved = None
        self.finder.use_ik(ik)

    tick = switch_tick  # the tick's angles, continuous across the source switches (host/session/switch.py)

    @property
    def admitting(self) -> bool:
        """The last tick's word: the board may already admit the host's targets (the drives on, or energizing: it turns on before the host
        hears it, #1377, #1500). The switch's continuity holds while it does (switch.py)."""
        return self.power == "on" or self.energizing

    def _tick(self, t: float, status: Status) -> np.ndarray:
        self.retrim(t)
        if self.trim is not None:  # the machine's angles as the host's: its zero error taken out
            status = replace(status, q=status.q + self.trim)
        self.latency.heard("status", "g474", status.now, t, status.off)
        self.enc = Reading.first(status.t, status.q) if self.enc is None else self.enc.update(status)  # (G474 time)
        self.t = t
        was, self.power = self.power, status.state
        self._energize(t)
        if was == "on" and self.power != "on" and not isinstance(self.mode, Hold):
            self._cut = (type(self.mode).__name__, status.fault or status.state)
        if self.power != "on" or was != "on" or self.lost:  # not driving, just on, or lost: the truth, held
            return self._truth(t, was, self.enc)
        self.path = "mode"
        if not isinstance(self.mode, Hold):
            self.cancelled = None  # a motion runs: the one a gap cut (if any) is no longer what the machine is doing
        pose = np.asarray(self.mode.pose(t, self), float)
        q, ok = self._reach(pose)
        self.unreachable = not ok.all()
        if not self.unreachable:
            self.q, self.setpoint = q, pose.copy()
        return self._keep(t)

    def _energize(self, t: float) -> None:
        """`energizing` at the tick at t, from the machine's word just heard (`power`) and the host's own Enable request (`enable_until`)."""
        if self.power not in ENABLE_FROM or (self.enable_until is not None and t > self.enable_until):
            self.enable_until = None  # (heard enabling or on: the machine's word from here; still where an Enable starts past it: none taken)
        self.energizing = self.power == "enabling" or self.enable_until is not None

    def _truth(self, t: float, was: str, enc: Reading) -> np.ndarray:
        self.path = f"truth: power {self.power}, was {was}, lost {self.lost}"
        local = self.sync.local(t)
        # (#1124: a leg whose read is older than the carry holds at its last measured angle, never
        # at the carried-on extrapolation -- fault-holds-power is measured position)
        held = np.where(local - enc.t <= AGE_MAX, enc.at(local), enc.q)
        # While the drives energize, one constant: the angles as they were at the first tick of it. Their reads zig-zag as they energize,
        # and the carried reads follow each turn (0.04 deg steps, 25000-32000 deg/s^2 on the tags, job 33765), which a board already on,
        # or coming on, reads as a fault (#1500): the drives settling is no motion to track. It starts at the host's own Enable request
        # (`enable_until`), not at the machine's word: the host's newest STATUS may still say off while the board is enabling or on (its
        # reader behind under load, or the window, 24-51 ms in job 33730, between two ticks), and a board on admits the targets before
        # the host hears it. The switch into on is a continuity of its own (`admitting`, switch.py), from this constant to the first read on.
        # The reported pose is the constant too, measured at that first tick, while the board makes its check stroke (firmware/g474/core/fw_prove.c:
        # about 3 mm out and back to this same pose; 1.6 s, longer when it enables a leg again): nothing here drives or is judged meanwhile. (The daemon
        # sends nothing until on: enable_continuity.rs.)
        if self.energizing:
            if self._enabling is None:
                self._enabling = held.copy()
            held = self._enabling.copy()
        else:
            self._enabling = None
        self.finder.seen = None
        pose, why = self.finder.solve(held, self.t)
        if why:  # no pose to drive from: the cranks held where they were when it was lost (the reads while not driven: #361; booting: none known)
            if self.lost is None or was != "on" or self.power != "on" or not np.isfinite(self.q).all():
                self.q = held
            self.lost = why
            return self._keep(t)
        self.lost = None
        self.q = held
        self.setpoint = pose
        self.unreachable = False
        if self.power == "on":  # on again, or found again: hold there
            if self._cut is not None:
                name, cause = self._cut
                self.cancelled = f"{name} cancelled at t={t:.3f} s: the machine was {cause}; it holds where it is, re-issue the motion"
                self._cut = None
            self.mode = Hold(self.setpoint)  # (the motion is cancelled: idle)
            self.resynced += 1
        return self._keep(t)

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
        heard.forget(self.ticks, t)
        if self.trim is None:
            return self.q
        sent = self.q - self.trim
        if (
            self.lost is not None or self.power != "on"
        ):  # no pose yet, or nothing driven (the angles are only held and reported): the trim is not judged
            return sent  # against a setpoint that is not where the machine is (judged, it was dropped each time the ramp crossed the toggle: a sawtooth)
        x = sent + (0.0 if self._target is None else self._target)
        key = (x.tobytes(), self.setpoint.tobytes())
        try:  # the angles sent, the calibrated zero put back (the plate's model as it is, the ramp's remainder in it) must close on a pose.
            # (rule: docs/pitfalls.md#trim-freeze-rule)
            # How far that pose is from the setpoint is not judged: a trim is a repair (user 11-30: in any mode except while the trim is
            # frozen (trim_frozen: the daemon's freeze, mirrored here, thawed by the daemon on the next motion)),
            # and while it ramps the plate is off by what is left of it, at RAMP's speed, coming back (judged, a knocked leg's
            # correction dropped the whole calibration halfway).
            # A held machine sends the same bits tick after tick: ik.forward is a function of its inputs (kin/crank.py), so the bits that
            # closed last time close again and the Newton FK is not run (a 800 Hz tick, ~25 µs of it, in every hold with a trim).
            if key != self._kept:
                self.ik.forward(x, self.setpoint)
        except (
            ValueError
        ):  # no pose: a zero error no machine could have (the calibrated zero too is dropped: left, the ramp would take
            if self.trim_frozen:  # the trim is frozen: kept where it is (dropped, the held machine moves by its whole trim one tick later: round 9 nit 9)
                return sent
            self.trim, self.cal, self.trim_v, self.trim_dropped = (
                None,
                None,
                None,
                self.trim_dropped + 1,
            )  # the machine to it again, by its whole size)
            self._kept = None
            return self._rebase(sent)
        self._kept = key
        return sent

    def _rebase(self, raw: np.ndarray) -> np.ndarray:
        """The trim is off, so the host's frame is the machine's: what the drives are told is what they read. A hold is re-aimed at the pose
        the angles read close on; sending the held pose's angles (in the trimmed frame) untrimmed instead moves every crank by its whole
        trim (2026-11-27: at Enable, 9° on each leg at once, the rods torn apart)."""
        self.q = raw.copy()
        pose, why = self.finder.solve(raw, self.t)
        if why is None:
            self.setpoint = pose
            if isinstance(self.mode, Hold):
                self.mode = Hold(pose, self.mode.label)
        return self.q

    @property
    def trim_frozen(self) -> bool:
        """The trim is frozen where it is: served, the daemon's freeze mirrored from its telemetry (established by a Stop or a trim drop, thawed by
        the daemon on the next accepted motion); a host alone sets it through the setter."""
        return self.freeze.value

    @trim_frozen.setter
    def trim_frozen(self, frozen: bool) -> None:
        self.freeze.value = bool(frozen)

    def retrim(self, t: float) -> None:
        """The trim toward its target (`trim_target`: the calibrated zero error, the backlash at the setpoint) ramped by
        host/rules/level.py ramp, by the time since the last tick (a tick's own size stepped by ticks reads as acceleration through their jitter)."""
        dt = tick_s(t, self.trim_t, self.rate)
        self.trim_t = t
        want = self._target = self.trim_target()
        if self.trim_frozen and self.power == "on":  # the trim is frozen: brought to rest within its share (settle),
            self.trim, self.trim_v = settle(
                self.trim, dt, self.trim_v
            )  # then it stays where it is (no ramp, no frame taken) until the daemon thaws it.
            return  # With nothing driven the freeze holds nothing: the frame is taken at once like any other (REAL 12-12 #563:
            # a freeze a probe left behind kept the old trim off, the zeros a slip apply wrote after it never reached `host.enc.q`)
        if self.trim is None and want is None:
            self.trim_v = None
            return
        if (
            self.power != "on" or self.lost is not None
        ):  # nothing is driven: the frame is taken at once. A ramp is for a machine that moves; one
            self.trim = (
                None if want is None else np.asarray(want, float).copy()
            )  # left unfinished at Enable crept the cranks by what it had left
            self.trim_v = None  # (2026-11-27, real machine: 2-6° in 4 s)
            return
        self.trim, self.trim_v = ramp(self.trim, want, dt, self.trim_v)

    def trim_target(self) -> np.ndarray | None:
        """The trim's target: the calibrated zero error, plus the drives' backlash where it rests at the setpoint (kin/lash.py: the
        crank past the encoder toward its load's side), told once per setpoint. A setpoint whose load cannot be told (a leg not reaching
        it, a singular pose) keeps the offset last told (none before the first: zero), the zero error as it is now."""
        if self.lash is None:
            return self.cal
        cal = np.zeros(self.ik.n) if self.cal is None else np.asarray(self.cal, float)
        key = self.setpoint.tobytes()
        if self._lash is None or self._lash[0] != key:
            q, ok = self.ik.reach(self.setpoint)
            try:
                if not ok.all():
                    raise ValueError("a leg does not reach the setpoint")
                self._lash = (key, self.lash.offset(self.setpoint, q))
            except ValueError:
                self._lash = (key, np.zeros(self.ik.n) if self._lash is None else self._lash[1])
        return cal + self._lash[1]

    def fk(self, q) -> np.ndarray:
        """Pose of crank angles q (None: pose 0; no pose: the last there was)."""
        return ZERO.copy() if q is None else self.finder.solve(q, self.t)[0]

    def frame(self, f) -> None:
        """A camera frame reached the host (plant/sensor.py Frame): the mode's, if it takes frames (Mode.frame)."""
        if (frame := self.mode.frame) is not None:
            if (
                f.t > f.ready
            ):  # a stamp is a clock's claim: one after the frame's arrival (a clock offset) is clamped to it, since
                f = replace(
                    f, t=f.ready
                )  # a frame cannot be exposed after it arrived (the filters would run ahead of the host)
            frame(f, self)

    def pose_at(self, t: float) -> tuple[np.ndarray, float] | None:
        """(the pose the host believes the plate had at time t (mm, deg), s to the nearest tick known, 0: a tick tells it; host/session/heard.py `at`):
        the platform follows its setpoint LAG late, so that setpoint is where it was."""
        return heard.at(self.ticks, self.asked, t - LAG - 1e-12, 1 / self.rate)

    def belief(self, t: float) -> tuple[np.ndarray, np.ndarray, float] | None:
        """(R, plate origin mm, s to the nearest tick known) at time t: pose_at as the camera needs it."""
        if (at := self.pose_at(t)) is None:
            return None
        pose, to = at
        return pose_rotation(*pose[3:]), self.center + pose[:3], to

    def reads(self, t: float, base) -> tuple[np.ndarray, np.ndarray] | None:
        """The latest encoder reads at host time t: (their pose off `base` (mm, deg), each drive's age (s)), or None
        (a drive not read yet, or no pose). Unlike `measured`, the reads as they are, not carried to t. Read-only: the FK state (`finder.last`, `finder.folded`) is the tick's alone."""
        if self.enc is None or not np.isfinite(self.enc.q).all():
            return None
        try:
            pose = self.ik.forward(self.enc.q, self.finder.last)
        except ValueError:
            return None
        return pose - np.asarray(base, float), self.sync.local(t) - self.enc.t

    def read_age_ms(self) -> float | None:
        """How old the oldest drive's newest read was at the last tick (ms: the G474's clock at that tick less the read's stamp); None until every
        drive has been read once. The measured pose is these reads' FK, carried on at their rates (`measured`)."""
        if self.enc is None:
            return None
        age = self.sync.local(self.t) - self.enc.t
        return round(float(age.max()) * 1000, 1) if np.isfinite(age).all() else None

    def measured(self) -> np.ndarray:
        """The pose the encoders say now (at the last tick)."""
        return self.fk(None if self.enc is None else self.enc.at(self.sync.local(self.t)))
