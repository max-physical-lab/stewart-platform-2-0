"""The host driving a real (or emulated) machine, headless: the bring-up session.

The same Host as the live session's (host/session/host.py), on the wall clock (host/served/rtrun.py), over host/rtclient/machine.py.
It is what bring-up needs before the pages do: connect (the calibration refused if absent: host/session/machsel.py), power (enable, release,
stop, clear), hold, a certified way home and Balance, a status report, the event log.

Safety: a release is not guarded on the pose (host/safety/powerrules.py: 2.0's gearbox holds a released plate by its friction). Enable is
refused while the pose is unknown; a way to home is certified in the motion space
(host/safety/guard.py) before it is driven; a crashed tick loop stops the drives (host/served/rtrun.py).
Its commands are host/served/realcmd.py's. `close()`: the tick loop stops, the drives are told `stop` (braked and holding), the port is let go.
"""

from __future__ import annotations

import contextlib
import logging
import os
from dataclasses import replace
from typing import TYPE_CHECKING, Any

import numpy as np

from host.link import calgeom, wire
from host.emu import geomsim
from host.calrun import reconcile, zerocheck
from host.session import machsel
from control.estimator import HISTORY
from core import paths
from ..safety import certify, powerrules, powerview
from host.rules import zeros
from host.rules.opening import Opening
from host.machine.absent import AbsentMachine
from host.rules.applied import Applied
from ..link.calmodel import IDENTITY, Calib
from ..cal.calstore import CalStore
from host.session.host import Hold, Host
from ..safety.lastpose import Keeper
from ..safety.lampwant import LampWant
from ..safety.supplywant import SupplyWant
from host.base.clock import Clock, shared_clock
from host.base.eventlog import EventLog
from host.base.rate import HOST_HZ
from host.base.refused import SETPOINT_MOVED, Refused, refused_for
from host.session.ready import NotReady, await_ready
from .rtrun import RtRunner
from .realsensor import check_spec as check_camera  # (the camera spec, judged here and by host/tools/preflight.py)
from host.session.homeplan import (
    home_plan,
)  # the certified, planned way home (host/safety/certify.py and host/session/simulate.py use it there too)
from . import realreport, realreprobe, realturn
from .realreprobe import Waiting
from .realtwin import Twin
from core.rig import rig_of  # (core/rig.py: the same read the deploy check gates with, host/tools/preflight.py)
from host.tapes import tape
from hw.ball import BALLS, BENCH
from .realsensor import open_sensor
from host.session.basicmodes import cut
from hwc.ops import jsonlog

if TYPE_CHECKING:
    from ..emu.process import EmuProcess

_log = logging.getLogger(__name__)
RELEASE_PATIENCE_S = (
    1.0  # link s: how long a release is asked again while a moment lifts its refusal (Session.drive_power)
)
RELEASE_ASK_S = 0.2  # link s between two asks
ON_SETTLE_S = (
    2.0  # link s: how long a command that drives waits for the host's tick to take an Enable in (Session.wait_driving)
)
# s: how long a hold's setpoint must have stood before a start takes it (Session.wait_still), two of the daemon's telemetry frames apart (TELEM_STRIDE
# ticks: 20 ms). On the emulator the setpoint differed in every such frame while the daemon moved it (3 stopped moves, 2 routine ends), so one
# unchanged interval already says it stopped; the second is margin (chosen).
STOOD_S = 0.04
READY_TIMEOUT = 15.0  # link s: what Session.open waits for the machine and its clock fit (host/session/ready.py)


def ensure_emulated_state_dir() -> None:
    """Creates the state directory of an emulated machine at open. Its missing directory would read as an unknown record (supplywant.recorded),
    which is a fault on a real machine (an unmounted volume) and nothing here."""
    paths.state_dir().mkdir(parents=True, exist_ok=True)


def own_file(stem: str, boot_truth: bool) -> str:
    """A state file of this machine's (last_pose, motor_supply, lamp, idlepark). A simulated machine that boots with its reads as truth (#346) is new at
    each open: its own file, emptied here, before the boot CONFIG would name the last emulator's legs (the G474 refuses them as ambiguous: #684)."""
    if not boot_truth:
        return str(paths.state_dir() / f"{stem}.json")
    path = paths.state_dir() / f"{stem}.emu.json"
    with contextlib.suppress(
        OSError
    ):  # (its own first start; a real machine's missing directory is a fault: supplywant.recorded)
        path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    return str(path)


class Session:
    def __init__(
        self,
        machine,
        calib,
        clock: Clock,
        log: EventLog,
        emulator: EmuProcess | None = None,
        rate: float = HOST_HZ,
        ball: str = BENCH,
        twin: Twin | None = None,
    ):
        self.machine = machine
        self.clock = clock
        self.log = log
        self.emulator = emulator
        self.ball = ball
        self.calib = calib  # (the machine's: the property below)
        self.twin = (
            Twin(ball) if twin is None else twin
        )  # a hub passes its own (RealLive.twin: shared by every session it opens); a session without one owns its own
        self._owns_twin = twin is None
        self.host = Host(rig_of(), rate)
        # no state seen yet (a Host starts "on": the sim's, powered at pose 0): the first tick takes the reads, so a G474 found on is never sent
        # pose 0's angles (its first tick, ahead of the stop at connect's status, sent Hold(ZERO): 7.9° from the reads, the host's death)
        self.host.power = "unknown"
        self.host.cal = (
            calib.zero_error if np.abs(calib.zero_error).max() > 0 else self.host.cal
        )  # the encoders' zero error, taken out of every read and send
        self.runner = RtRunner(self.host, machine, clock, rate, log)
        self.geom: dict | None = (
            None  # the rig's geometry the calibration is stamped with (host/link/calgeom.py geom_of): the real machine's only
        )
        self.waiting: Waiting | None = (
            None  # the drives give no read (the motor power is off): the session is connected and waits for them (realreprobe.power_step)
        )
        self.applied = Applied()  # the calibration as the host applies it (host/rules/applied.py; open loads it)
        self.keeper: Keeper | None = (
            None  # the whole-turn continuity (host/safety/lastpose.py): on for the real machine, opt-in for emu
        )
        self.turns = realturn.Turns()  # the whole-turn recovery of a waiting session's ambiguous legs (host/served/realturn.py), reset when it is ready
        self.supply: SupplyWant | None = (
            None  # the motor supply asked for, restored after a G474 reset (host/safety/supplywant.py)
        )
        self.lamp: LampWant | None = (
            None  # the lamp level asked for, restored after a G474 reset (host/safety/lampwant.py)
        )
        self.calib_path = (
            None  # the calibration file this session's store is (open sets it; None: the environment default)
        )
        self.journal: Any = None  # the hub's job journal (host/served/jobs.py), set by RealLive: `send_power` rows its answers there when set

    @property
    def _twin(self) -> tuple | None:
        """The twin's (Plant, Safety) if it is built, else None (a reader that must not build it: host/served/realwall.py, host/session/modegate.py)."""
        return self.twin.built

    @property
    def calib(self) -> Calib:
        """The calibration: the machine's, one store (its CONFIG is what the G474 is expected to hold). `Host.cal` is the running zero and stays apart."""
        return self.machine.calib

    @calib.setter
    def calib(self, value: Calib) -> None:
        # every calibration write ends the turns-proven state before the machine takes it (host/rules/zeros.py)
        zeros.end_turns_proven(self.machine)
        self.machine.calib = value
        self.log.calibration(value)

    @property
    def mode(self) -> str:
        """The session's mode, as the host's own mode says it (`Mode.label`): no second copy to keep in step (#843). A bare read of one attribute:
        it never waits on the runner's lock, so an E-stop's reader is never held."""
        return self.host.mode.label

    @classmethod
    def open(
        cls,
        spec: machsel.MachineSpec,
        scale: float = 1.0,
        calib_path=None,
        log_path=None,
        emu: dict | None = None,
        rate: float = HOST_HZ,
        ball: str = BENCH,
        prepare: bool = True,
        twin: Twin | None = None,
        link_timeout: float | None = None,
        ready_timeout: float | None = READY_TIMEOUT,
        unpowered_ok: bool = False,
        continuity: bool | None = None,
        boot_truth: bool = False,
        camera: str = "none",
    ) -> Session:
        """Gate (the calibration), connect, start the tick loop, and return once it is ready (host/session/ready.py: every leg's read valid and the
        clock fitted; LinkError naming what is missing after `ready_timeout` link s; None: return at once). MachineRefused / LinkError say
        why not. `unpowered_ok`: a G474 that answers while its legs give no read (the motor power is off: NotReady with its link up) is not a failure:
        the session is returned connected and `waiting` (the legs; the Powerup companion looks again, host/served/realpowerup.py), its open finished
        by `power_step` when every leg reads. `prepare`: build what Balance needs (the twin's facts, the motion space, the ball's lag fit: seconds of compute that would
        starve the link's threads) before the tick starts, not at the first Balance. `twin`: the hub's, built once and shared (it is built here if it
        is not yet, and the session leaves it to its owner); none: this session's own, closed with it. `camera`: host/served/realsensor.py's spec (a fault holds)."""
        spec = machsel.resolve(spec)  # (real:sn:<serial> -> the port it is on now; NoDevice if it is not plugged in)
        rig = (
            rig_of() if spec.kind == "real" else None
        )  # (the real machine's geometry gate; emu and sim have no stamp to check)
        calib = machsel.gate(spec, calib_path, rig=rig)
        assert calib is not None, "the simulated machine has no real link"
        real = (
            spec.kind == "real"
        )  # (an emulator holds the identity wiring, not this file: its journal is not the emulator's to settle)
        r = w = None  # the camera pipe's ends (emu): the read end is the host's, the write end the emulator's
        # What this open built, undone in reverse if it fails (#398: a failed try left its twin's wall process, its log, its clock file
        # and its camera pipe to the garbage collector, on every retry of a hub whose G474 had no motor power). Each undo is registered as
        # soon as its part exists, the first part included, and is quiet: the open's own exception is the one raised. Once the session is
        # built, its close owns the machine, the emulator, the clock and the twin.
        unread: list[int] = []  # the camera pipe's read end until the sensor takes it
        own_twin = twin is None  # (no hub's: this session's own, built here and closed with it)
        twin = Twin(ball) if twin is None else twin
        with (
            contextlib.ExitStack() as own,
            contextlib.ExitStack() as parts,
        ):  # own: until the open succeeds; parts: until the session has them
            clock = _clock(scale, spec.kind == "emu", parts)
            # The daemon writes the raw log (`raw_by_daemon`): a Python writer beside it would number the same segments (#1319).
            log = EventLog(
                log_path, clock, raw=spec.kind != "emu", raw_by_daemon=True
            )  # (an emulator's wire bytes are its own model's, ~12 GB/day)
            own.callback(_quietly, log.close)
            own.callback(_quietly, _close_all, unread)
            geom = calgeom.geom_of(rig) if rig is not None else None
            try:
                log.add("session", machine=str(spec), **tape.log_identity(), scale=scale, rate=rate, camera=camera)
                if prepare:
                    twin.get()  # (before the link opens: a host silent for 250 ms makes the G474 report host_quiet and hold at the measured pose)
                if own_twin:
                    parts.callback(_quietly, twin.close)
                # a journal a dead host left: the G474 may hold its new config, which the handshake must not overwrite (reconcile decides below)
                adopt = reconcile.journal_crcs(CalStore(calib_path, geom=geom), calib) if real else frozenset()
                check_camera(
                    camera, spec.kind
                )  # (before the link opens: a camera the machine cannot have is refused here, as preflight refuses it)
                if camera in ("emu", "emu-marks"):
                    r, w = os.pipe()
                    unread.append(r)
                    emu = {**(emu or {}), "camera_fd": w, "camera_marks": camera == "emu-marks"}
                machine, emulator = machsel.open_machine(spec, calib, clock, log, emu, link_timeout, adopt)
                if (
                    emulator is not None
                ):  # its wiring, turns and zero error are the emulator's (where its cranks landed), not the store's: the host
                    parts.callback(_quietly, emulator.close)
                    calib = emulator.calib  # kept the store's zero (0) and saw a cold emulator 10.5 mm, 4° off its landing, against its stops (11-30)
                parts.callback(
                    _quietly, machine.close
                )  # (before the emulator's: the machine lets go of its link first)
            finally:
                if w is not None:
                    os.close(w)  # (the emulator inherited its own copy, and the pipe's EOF is its exit)
            rev0 = calib.rev
            if real:  # a journal a dead host left is settled from what the G474 holds, before anything else may move it
                calib = reconcile.reconcile(machine, CalStore(calib_path, geom=geom), calib, log)
                zerocheck.restore_flags(
                    machine, lambda: CalStore(calib_path, geom=geom)
                )  # a re-zero whose zeros no still has checked yet (host/calrun/zerocheck.py)
                if (
                    machine.hold_enable is None
                ):  # (a held machine keeps its CRC accepted: no CONFIG overwrites what the journal cannot settle)
                    machine.adoptable = frozenset()
            s = cls(machine, calib, clock, log, emulator, rate, ball, twin)
            s._owns_twin, s.geom = own_twin, geom
            parts.pop_all()  # the session's close owns the machine, the emulator, the clock and the twin from here
            own.callback(
                _quietly, s.close
            )  # (first of own's undos: then the log, and the pipe if the sensor never took it)
            machine.hear(s.host.latency)
            s.calib_path = calib_path
            s.applied = Applied.load(calib_path or paths.calibration_path(), s.log)  # (logged: what the host applies)
            if (
                spec.kind == "emu" and (ident := geomsim.load_or_refuse(rig_of(), calib_path)) is not None
            ):  # the simulated machine's legs: the file its emulator is built on
                s.applied = replace(s.applied, geom=geomsim.sections(ident))
            if (
                ik := s.applied.legs_ik(rig_of())
            ) is not None:  # the identified legs, from this session's start (a later fit: the next session)
                s.host.use_ik(ik, s.applied.geom)
            s.keep_state(
                real if continuity is None else continuity, boot_truth, spec.kind == "emu"
            )  # (continuity: the real machine by default; emu opts in)
            s.runner.start()
            s._attach(camera, r)
            unread.clear()  # (the sensor's now: its close closes it)
            s._finish_open(real, ready_timeout, unpowered_ok, (calib, rev0, boot_truth))
            own.pop_all()  # opened: nothing to undo
        return s

    def keep_state(self, continuity: bool, boot_truth: bool, emulated: bool = False) -> None:
        """What this machine keeps across its hub's restarts: the whole-turn continuity's last pose, and the motor supply and lamp asked for."""
        if emulated:
            ensure_emulated_state_dir()
        if continuity:
            self.keeper = Keeper(self.machine, own_file("last_pose", boot_truth), self.log)
            self.runner.doubt = self.keeper.trip_driven  # (the runner's trip seam, #1282)
        self.supply = SupplyWant(own_file("motor_supply", boot_truth))
        self.lamp = LampWant(own_file("lamp", boot_truth))

    def _finish_open(self, real: bool, ready_timeout: float | None, unpowered_ok: bool, finish: tuple) -> None:
        """What an open does once the tick runs: the reprobe and the wait for every leg's read (a G474 whose drives give no read stays `waiting`
        when `unpowered_ok`), then the keeper's start (`finish`: start_keeper's arguments; a waiting session does it when its drives read)."""
        if ready_timeout is not None:
            try:
                if real:
                    self.reprobe(ping_wait=realreprobe.PING_WAIT)
                await_ready(self, ready_timeout)
            except NotReady as e:
                if not (
                    unpowered_ok and e.link is None and e.legs
                ):  # (a link that is down is the board's silence, not the drives')
                    raise
                self.waiting = Waiting(list(e.legs), str(e), finish, self.machine.status().back is not None)
                self.log.add("waiting_for_power", legs=list(e.legs), why=str(e))
        if (
            self.keeper is not None and self.waiting is None
        ):  # (before Enable: a G474 that lost its turns while the host was away is held here)
            self.start_keeper(*finish)

    def start_keeper(self, calib: Calib, rev0: int | None, boot_truth: bool) -> None:
        """The whole-turn check's reference at open, then its housekeeping. A committed calibration (`calib.rev` moved) seeds it from the
        reads; a simulated machine's boot reads are its truth (#346: its reference is them, not an earlier run's file), so the SIM's first
        Enable after a restart is judged against what the machine is, as the REAL's is judged against its last stop."""
        keeper = self.keeper
        assert keeper is not None
        if (
            calib.rev != rev0
        ):  # (after ready: reconcile committed a new calibration, and its angles are the reference of that frame)
            keeper.seed(calib, calib.rev)
        if boot_truth and self.machine.qok == wire.QOK_ALL:
            keeper.seed(calib, None, proved=range(wire.N))  # (the boot's reads are the truth: every leg)
        keeper.check()
        keeper.start()

    @classmethod
    def opened(cls, spec: machsel.MachineSpec, o: Opening, twin: Twin | None = None) -> Session:
        """Session.open for `spec` as the hub's opening says (host/rules/opening.py; MachineRefused / LinkError: why not). Every hub runs
        the whole-turn continuity gate (#346): the SIM hub's Enable is judged as REAL's, from its own state dir (SP2_STATE_DIR)."""
        emu = spec.kind == "emu"
        return cls.open(
            spec,
            o.scale if emu else 1.0,
            log_path=o.log_path,
            ball=o.ball,
            twin=twin,
            camera=o.camera,
            emu={"ball": o.truth or o.ball, "booted": o.booted, "unpowered": not (o.powered or o.booted)}
            if emu
            else None,
            unpowered_ok=True,
            continuity=True,
            boot_truth=emu,
        )

    # ---- operator ----
    def status(self):
        return self.machine.status()

    def wait(self, state: str | tuple, timeout: float = 20.0) -> bool:
        """Until the machine reports `state` (a name or a tuple of them); False after `timeout` link s."""
        states = (state,) if isinstance(state, str) else state
        end = self.clock.now() + timeout
        while self.clock.now() < end:
            if self.machine.status().state in states:
                return True
            self.clock.sleep(0.01)
        return False

    def drive_power(
        self, action: str, leg: int | None = None, patience: float = RELEASE_PATIENCE_S, by: dict | None = None
    ) -> None:
        """The power verb on the platform: the rules (`power_rules`), then the machine's action (`send_power`). The energizing verbs call the two
        halves themselves (host/session/powerverb.py energize_locked), so every read is made before their final Stop check (#242).
        A release is asked again (`RELEASE_ASK_S` apart, for `patience` link s) while it is refused for a reason a moment lifts: the platform still
        settling from a stop (the rules' `moving`, the G474's own at_rest check) or a leg's last read being old (~0.1 s). With the drives off
        already it is done (powerrules.check). Any other refusal is raised at once; the last one is raised when the patience is out.
        `by`: who asked (host/served/jobs.py), for the journal row of each try."""
        end = self.clock.now() + patience
        while True:
            try:
                if self.power_rules(action, leg):
                    self._power_row(action, by, leg, "already off")
                else:
                    self.send_power(action, leg, by=by)
                return
            except ValueError as e:
                if action == "release" and "not while off" in str(e):
                    return  # (the machine saw the drives off where the rules saw them on: already released, as the rules' own answer)
                if (
                    action != "release"
                    or "not while" in str(e)
                    or (isinstance(e, Refused) and e.code != "moving")
                    or self.clock.now() >= end
                ):
                    raise
                self.clock.sleep(RELEASE_ASK_S)

    def power_rules(self, action: str, leg: int | None = None) -> bool:
        """The reads and the rule set (host/safety/powerrules.py) on the View the reads give (host/safety/powerview.py): Refused unless the rules
        let `action` go; True: nothing to do (a release while off). I/O (the View): nothing that must follow a Stop check is placed after it.
        A Stop is never refused (powerrules.verdict), and its view would wait for the runner's lock (round 10 B1)."""
        if action == "stop":
            return False
        back = self.machine.status().back if action == "reboot" else None
        view = powerview.view(self.host, self.machine, failed=self.runner.failed, lock=self.runner.lock)
        # (a link that is down or a supply switched off is said as such, by the rules or by the machine: not as the wait)
        waiting = powerrules.effective_waiting(view, self.waiting)
        realreprobe.refuse_while_waiting(waiting, action, leg, back, reads_all=view.reads_all)
        nothing = powerrules.check(action, view, powerrules.Ctx("real", leg=leg, back=back))
        if action == "enable":
            with self.runner.lock:
                late = self.runner.orders.enable_late
            if late is not None:
                raise refused_for("enable", late)
        return nothing

    # the power actions the journal rows (a Stop is not one: it has its own note, host/link/stopnote.py, and is never delayed)
    JOURNALED = ("enable", "release", "clear", "reboot")

    def _power_row(self, action: str, by: dict | None, leg: int | None, answer: str) -> None:
        """The journal row of this try (host/served/jobs.py `power`): handed to its writer thread, no disk access here, so neither a Stop nor a
        Release waits for it. Nothing without a journal (a session no hub serves), and nothing for a Stop."""
        if self.journal is not None and action in self.JOURNALED:
            self.journal.power(action, by or {"page": None, "role": "host"}, answer, leg=leg)

    def send_power(self, action: str, leg: int | None = None, by: dict | None = None) -> None:
        """The machine's action: the one write of a power verb, no reads before it. Its answer is rowed in the journal (`_power_row`) before
        anything it sets in motion, and the refusal is rowed then raised unchanged."""
        try:
            self.machine.power(action, leg)
        except Exception as e:
            self._power_row(action, by, leg, str(e) or type(e).__name__)
            raise
        self._power_row(action, by, leg, "ok")
        if action == "reboot":
            self.turns.boots.forget(leg)
        # The drives energize from here, by the host's own word, for as long as a drive waits for the host to take an Enable in: its
        # newest STATUS may still say off while the board is on (#1500, Host.enable_until).
        if action == "enable":
            self.host.enable_until = self.clock.now() + ON_SETTLE_S
        if (
            action
            in (
                "release",
                "clear",
            )
        ):  # (the drives are off: no run is under way; a Stop's own hold, which every Stop takes, says idle and never waits on R here)
            with self.runner.lock:
                cut(self.host, f"power {action}")
                self.runner.orders.hold()

    def reprobe(self, settle: float = 1.0, off_wait: float = 5.0, ping_wait: float = 0.0) -> list[int]:
        """Control taken back with no person (at open, and at each look of the wait for the motor power): the legs with no valid read while the G474 is in
        fault or off (it gave up on them, "no reply 3x 150 ms", or the drives' supply was cycled and they came up enabled at an unknown angle, or a
        release let them go) whose drive is back are released, then rebooted once each, so the G474 reads them. The G474 says which drives are back
        (its heartbeat, Status.back: #412), so the host asks nothing; `ping_wait`: link s to wait for that report of a leg not reported yet (an open). A
        G474 without the heartbeat (a firmware from before it) never retries a leg by itself and is probed the old way: every silent leg is rebooted
        (realreprobe.py `_returned`). The hub's session, which carries the power verbs, opens only once every leg reads: without this the recorded
        recovery (release, reboot each leg) is unreachable.
        Releasing 2.0 is safe at any pose (its gearbox holds: user 12-01), so neither step waits for a person. The turns are the keeper's
        to check after (a power cycle relabels them). -> the legs rebooted."""
        return realreprobe.reprobe(self, settle, off_wait, ping_wait)

    def await_turns(self) -> bool:
        """Start the wait when the G474 names a leg ambiguous under a running session: see host/served/realreprobe.py await_turns."""
        return realreprobe.await_turns(self)

    def power_step(self) -> bool:
        """One look at a session whose drives gave no read (`waiting`), by the Powerup companion: see host/served/realreprobe.py power_step."""
        return realreprobe.power_step(self)

    def _attach(self, camera: str, fd: int | None) -> None:
        """The camera on the tick, once the link and the tick are up (its I/O may take seconds): attached under the lock."""

        sensor = open_sensor(
            camera,
            rig_of(),
            self.clock.now,
            fd=fd,
            theta=lambda: self.host.sync.theta,
            applied=self.applied,
            ball_radius_mm=BALLS[self.ball].radius_mm,
        )
        with self.runner.lock:
            self.runner.sensor = sensor

    def set_mode(self, mode: str) -> None:
        """Idle: the one mode a session sets itself (a page's `mode idle`). The ball modes are built by host/session/automodes.py from
        host/session/modectx.py's from_real and started as a trial (host/served/realmodes.py start): not here."""
        if mode != "idle":
            raise ValueError(
                f"mode {mode!r}: a ball mode is a trial (host/served/realmodes.py start); this session sets 'idle'"
            )
        self.require_on(settle=True)
        with self.runner.lock:
            cut(self.host, "mode idle")
            self.runner.orders.hold()
        self.log.add("mode", mode="idle")

    def wait_driving(self, timeout: float = ON_SETTLE_S) -> bool:
        """The drives on AND the host's tick has taken that in (False after `timeout` link s): the one wait for it. The machine says `on` a tick
        before the host does, and that tick replaces `host.mode` with a Hold (host/session/host.py `_truth`): a motion installed before it is
        dropped (#833, #863). Never call it holding the runner's lock: that tick takes it."""
        end = self.clock.now() + timeout
        if not self.wait("on", timeout):
            return False
        while self.host.power != "on" and self.clock.now() < end:
            self.clock.sleep(0.01)
        if self.host.power != "on":
            return False
        with (
            self.runner.lock
        ):  # (host.power turns on at the head of that tick, its Hold is written under this lock: the tick is done)
            return True

    def wait_still(self, watch: certify.Watch, timeout: float = ON_SETTLE_S) -> bool:
        """The setpoint a start is certified from at rest (False after `timeout` link s): the host holds and its setpoint stood for STOOD_S
        of that hold (stood), by the comparison a start's install makes (np.allclose: reallive.drive, realmodes). A hold's setpoint
        goes on moving after the hold is installed: the daemon brakes what drove (sp2-core brake.rs), and its pose filter closes on a streamed
        run's end (1e-4 mm a frame after a routine); a start certified from it meanwhile is refused at its install as a machine that moved
        (#1833). A mode that drives is not waited for: the start's own checks refuse it. `watch`: the start's; once its work is over (a
        Stop, a `mode idle`, a Release), the wait ends and refuses in its words. Never call it holding the runner's lock: the tick that mirrors
        the setpoint takes it."""
        end = self.clock.now() + timeout
        while True:
            watch.work.check()
            with self.runner.lock:
                mode = self.host.mode
                if not isinstance(mode, Hold) or stood(
                    self.host, self.runner.orders.held_since(mode), self.clock.now()
                ):
                    return True
            if self.clock.now() >= end:
                return False
            watch.progress("waiting for the hold to come to rest", None)
            self.clock.sleep(0.01)

    def require_on(self, planning: bool = False, settle: bool = False, still: certify.Watch | None = None) -> None:
        """What anything that drives needs (ValueError: not): the machine on, the host's tick past it, and the pose known. `settle`: wait for that
        tick (wait_driving; outside the runner's lock); else refuse at once, the form under the lock, where that tick cannot run. `planning`: a
        plan that drives nothing (a dry move) also goes ahead on a lost pose when the camera saw the plate lately (plan_start). `still`: the
        Watch of a start certified from the setpoint, which also waits for a hold's setpoint to stand (wait_still; outside the runner's lock)."""
        realreprobe.refuse_while_waiting(self.waiting, "drive")
        if (state := self.machine.status().state) != "on":
            then = "it is coming on: again once it is on" if state == "enabling" else "Enable it first"
            raise ValueError(f"the machine is {state}: {then}")
        if self.host.power != "on" and not (settle and self.wait_driving()):
            raise ValueError(
                "the drives just came on and the host has not taken that in yet: again in a moment (the tick that does would drop a motion)"
            )
        if self.host.lost and not (planning and self.host.camera.fresh(self.host.t) is not None):
            raise ValueError(f"not while the pose is unknown: {self.host.lost}")
        if still is not None and not self.wait_still(still):
            raise Refused(
                f"the setpoint was not seen at rest in the {ON_SETTLE_S:g} s this start waited for it: ask again once it rests (a start is certified from there)",
                code=SETPOINT_MOVED,
            )

    def plan_start(self) -> np.ndarray:
        """The pose a plan starts from (the caller holds the runner's lock): the setpoint, except a lost host with a fresh camera pose, which
        plans from the plate's pose the camera saw (the machine is there; its setpoint is not known to be). A dry plan only: a lost host
        drives nothing (require_on), and way_home, which installs a driven way, refuses a lost host instead of starting from the camera."""
        seen = self.host.camera.fresh(self.host.t) if self.host.lost else None
        return self.host.setpoint.copy() if seen is None else seen

    def way_home(self, plan=None, start=None):
        """The planned, certified fixed way from `start` (default: the setpoint) to home (ValueError: it leaves the motion space), to be run from
        the tick that installs it: Balance's and the scripts' (host/served/realscripts.py) first leg, the one way home
        (host/session/homeplan.py, no speed: the plate's limits). `plan(start, home, rate)` makes it somewhere else (the certify worker's
        process, so the host's tick is not made late by seconds of work on this one); default: here."""
        p, safety = self.ready()
        with self.runner.lock:
            if self.host.lost:  # a driven way: never from the camera's pose (a dry plan only, plan_start): the stored camera fit sits ~8 mm off
                raise ValueError(f"the host has no pose to drive home from: {self.host.lost}")
            if start is None:
                start = self.host.setpoint.copy()
            else:
                start = np.asarray(start, float)
        if plan is not None:
            return plan(start, p.home, self.runner.rate)
        return home_plan(safety, p.rig, self.runner.rate, start, p.home)

    def ready(self):
        """The twin (Plant, Safety) Balance plans on: built at the first ask if `open` did not (seconds of compute; the hub's is built once)."""
        return self.twin.get()

    def report(self) -> dict:
        """The session's state for an agent (host/served/realreport.py)."""
        return realreport.report(self)

    @classmethod
    def absent(cls, why: str, cause: str = "no_board", twin: Twin | None = None) -> Session:
        """A session with no machine behind it yet (host/machine/absent.py): what a hub serves while its device is not plugged in. Nothing is opened
        and nothing is driven; host/served/relink.py takes it over when the device comes (RealLive.adopt). `twin`: the hub's."""
        clock = Clock(1.0)
        return cls(AbsentMachine(why, cause), IDENTITY, clock, EventLog(None, clock, raw=False), twin=twin)

    def close(self, stop: bool = True) -> None:
        """Stop the tick loop, stop the drives (braked and holding, never released) and let go."""
        self.log.add(
            "ticks", **self.runner.jitter()
        )  # (the lateness ring lives in memory only: what the log keeps of how the tick ran)
        try:
            if self.keeper is not None:
                self.keeper.flush()  # (released drives still sagging: the reference is where they came to rest, not where they were let go, #940)
                self.keeper.stop()
            self.runner.stop()
            if self.runner.sensor is not None:
                self.runner.sensor.close()
        finally:  # the drives are told stop whatever the steps above did (one that raised is raised after the rest is let go)
            try:
                self.machine.close(stop=stop)
            finally:
                if self.emulator is not None:
                    self.emulator.close()
                if self.clock.path is not None:  # (the shared clock's file: the emulator that read it is gone)
                    self.clock.detach()
                    with contextlib.suppress(OSError):
                        os.unlink(self.clock.path)
                if self._owns_twin:  # the twin's Safety runs its wall in a process of its own (host/served/realwall.py); a hub's twin is the hub's to close
                    self.twin.close()


def stood(host, since: float | None, now: float) -> bool:
    """The host's setpoint has stood for STOOD_S: the last tick known (host.ticks), those of that time before it and the one in force as it began all give it.
    That one may be older: where ticks are missing it is all that tells whether the setpoint moved meanwhile. Only ticks of the hold it is in count, stamped
    after the daemon took that hold (`since`, link s: Orders.held_since): those before it say nothing of where it comes to rest. The history is the last
    HISTORY s before `now`, whether ticks still come or not: a setpoint seen last before they stopped is not known to stand. Ticks of a shorter time than
    STOOD_S (also: a history cleared for ticks with no link time) are not enough. Under the runner's lock."""
    if since is None:
        return False
    known = [(t, p) for t, p in host.ticks if t > max(since, now - HISTORY)]
    # the ticks no later than that time's start: the last of them was in force then
    before = sum(t <= known[-1][0] - STOOD_S + 1e-9 for t, _ in known)
    return before > 0 and np.allclose([p for _, p in known[before - 1 :]], host.setpoint)


def _quietly(undo, *args) -> None:
    """One undo of a failed open: what it raises is logged, never raised (the open's own exception is the one the caller sees)."""
    try:
        undo(*args)
    except Exception as e:  # noqa: BLE001  # any undo's failure, whatever its type, must not replace the open's exception (KeyboardInterrupt still passes)
        jsonlog.event(
            _log, logging.WARNING, "open_undo_failed", f"undoing a failed open: {undo!r} raised {type(e).__name__}: {e}"
        )


def _close_all(fds: list[int]) -> None:
    for fd in fds:
        with contextlib.suppress(OSError):
            os.close(fd)


def _clock(scale: float, shared: bool, undo: contextlib.ExitStack) -> Clock:
    """The session's clock; `shared` (emu): in a file of its own, which the emulator reads and sim.pause / sim.timescale set. Its undo is
    registered from the file's creation (a Clock that refuses its scale still leaves the file to remove): the mapping, then the file."""
    path = shared_clock() if shared else None
    if path is not None:
        undo.callback(_quietly, _unlink, path)
    clock = Clock(scale, path)
    if path is not None:
        undo.callback(_quietly, clock.detach)
    return clock


def _unlink(path: str) -> None:
    """The shared clock's file, as Session.close lets it go (the emulator that read it is gone)."""
    with contextlib.suppress(OSError):
        os.unlink(path)
