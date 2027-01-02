"""How a session on a real or emulated machine is opened: the gate, the link, the parts built on them and the order they start in, each undone if a
later one fails. The session itself is host/served/realsession.py's."""

from __future__ import annotations

import contextlib
import logging
import os
from dataclasses import replace

from core import paths
from core.rig import rig_of  # (core/rig.py: the same read the deploy check gates with, host/tools/preflight.py)
from hwc.motor.clock import Clock, shared_clock
from hwc.motor.eventlog import EventLog
from hwc.motor.rate import HOST_HZ
from host.calrun import reconcile, zerocheck
from host.emu import geomsim
from host.link import calgeom
from host.rules.applied import Applied
from host.rules.opening import Opening
from host.session import machsel
from host.session.ready import NotReady, await_ready
from host.tapes import tape
from hw.ball import BENCH
from hwc.ops import jsonlog

from ..cal.calstore import CalStore
from ..safety.lampwant import LampWant
from ..safety.lastpose import Keeper
from ..safety.supplywant import SupplyWant
from . import realreprobe
from .realreprobe import Waiting
from .realsensor import check_spec as check_camera  # (the camera spec, judged here and by host/tools/preflight.py)
from .realsession import Session, ensure_emulated_state_dir, own_file
from .realtwin import Twin

_log = logging.getLogger(__name__)
READY_TIMEOUT = 15.0  # link s: what open_session waits for the machine and its clock fit (host/session/ready.py)


def open_session(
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
        log = EventLog(
            log_path, clock, raw_by_daemon=spec.kind != "emu"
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
            parts.callback(_quietly, machine.close)  # (before the emulator's: the machine lets go of its link first)
        finally:
            if w is not None:
                os.close(w)  # (the emulator inherited its own copy, and the pipe's EOF is its exit)
        rev0 = calib.rev
        if real:
            calib = _settle_journal(machine, calib, lambda: CalStore(calib_path, geom=geom), log)
        s = Session(machine, calib, clock, log, emulator, rate, ball, twin)
        s._owns_twin, s.geom = own_twin, geom
        parts.pop_all()  # the session's close owns the machine, the emulator, the clock and the twin from here
        own.callback(
            _quietly, s.close
        )  # (first of own's undos: then the log, and the pipe if the sensor never took it)
        machine.hear(s.host.latency)
        _read_calibration_side(s, spec, calib_path)
        keep_state(
            s, real if continuity is None else continuity, boot_truth, spec.kind == "emu"
        )  # (continuity: the real machine by default; emu opts in)
        s.runner.start()
        s._attach(camera, r)
        unread.clear()  # (the sensor's now: its close closes it)
        _finish_open(s, real, ready_timeout, unpowered_ok, (calib, rev0, boot_truth))
        own.pop_all()  # opened: nothing to undo
    return s


def _settle_journal(machine, calib, store, log: EventLog):
    """A journal a dead host left is settled from what the G474 holds, before anything else may move it -> the calibration that stands."""
    calib = reconcile.reconcile(machine, store(), calib, log)
    zerocheck.restore_flags(machine, store)  # a re-zero whose zeros no still has checked yet (host/calrun/zerocheck.py)
    if (
        machine.hold_enable is None
    ):  # (a held machine keeps its CRC accepted: no CONFIG overwrites what the journal cannot settle)
        machine.adoptable = frozenset()
    return calib


def _read_calibration_side(s: Session, spec: machsel.MachineSpec, calib_path) -> None:
    """The session's calibration file, and what the host applies of the identification beside it (logged), from this session's start."""
    s.calib_path = calib_path
    s.applied = Applied.load(calib_path or paths.calibration_path(), s.log)
    if (
        spec.kind == "emu" and (ident := geomsim.load_or_refuse(rig_of(), calib_path)) is not None
    ):  # the simulated machine's legs: the file its emulator is built on
        s.applied = replace(s.applied, geom=geomsim.sections(ident))
    if (ik := s.applied.legs_ik(rig_of())) is not None:
        s.host.use_ik(ik, s.applied.geom)


def opened_session(spec: machsel.MachineSpec, o: Opening, twin: Twin | None = None) -> Session:
    """`open_session` for `spec` as the hub's opening says (host/rules/opening.py; MachineRefused / LinkError: why not). Every hub runs
    the whole-turn continuity gate (#346): the SIM hub's Enable is judged as REAL's, from its own state dir (SP2_STATE_DIR)."""
    emu = spec.kind == "emu"
    return open_session(
        spec,
        o.scale if emu else 1.0,
        log_path=o.log_path,
        ball=o.ball,
        twin=twin,
        camera=o.camera,
        emu={"ball": o.truth or o.ball, "booted": o.booted, "unpowered": not (o.powered or o.booted)} if emu else None,
        unpowered_ok=True,
        continuity=True,
        boot_truth=emu,
    )


def keep_state(s: Session, continuity: bool, boot_truth: bool, emulated: bool = False) -> None:
    """What this machine keeps across its hub's restarts: the whole-turn continuity's last pose, and the motor supply and lamp asked for."""
    if emulated:
        ensure_emulated_state_dir()
    if continuity:
        s.keeper = Keeper(s.machine, own_file("last_pose", boot_truth), s.log)
        s.runner.doubt = s.keeper.trip_driven  # (the runner's trip seam, #1282)
    s.supply = SupplyWant(own_file("motor_supply", boot_truth))
    s.lamp = LampWant(own_file("lamp", boot_truth))


def _finish_open(s: Session, real: bool, ready_timeout: float | None, unpowered_ok: bool, finish: tuple) -> None:
    """What an open does once the tick runs: the reprobe and the wait for every leg's read (a G474 whose drives give no read stays `waiting`
    when `unpowered_ok`), then the keeper's start (`finish`: start_keeper's arguments; a waiting session does it when its drives read)."""
    if ready_timeout is not None:
        try:
            if real:
                s.reprobe(ping_wait=realreprobe.PING_WAIT)
            await_ready(s, ready_timeout)
        except NotReady as e:
            if not (
                unpowered_ok and e.link is None and e.legs
            ):  # (a link that is down is the board's silence, not the drives')
                raise
            s.waiting = Waiting(list(e.legs), str(e), finish, s.machine.status().back is not None)
            s.log.add("waiting_for_power", legs=list(e.legs), why=str(e))
    if (
        s.keeper is not None and s.waiting is None
    ):  # (before Enable: a G474 that lost its turns while the host was away is held here)
        s.start_keeper(*finish)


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
