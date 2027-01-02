"""The real (or emulated) machine as a hwc session: what the server's hub serves the pages (host/server.py `--machine emu|real:<dev>`).

One process owns the machine. This is the session the hub (hwc.serve.app) runs for it: the pages, scripts and agents are its clients;
everyone sees the same frames, and the lease says who commands (host/served/realcmd.py). It wraps host/served/realsession.Session (the link, the
host's tick loop on the wall clock, the power rules: not copied) and adds the threads a served session needs:

- the threads, the order a command is admitted and queued in, and the Stops beside the queue are hwc.serve.machine.live.Live's, which this
  class fills in: frames are host/served/realframe.py's, FRAME_HZ a second while a page watches, and the hub's loop never waits on the G474's
  reply (a power action takes up to REPLY_TIMEOUT). A platform Stop sends the G474 stop before any lock, and its trailing hold waits for the
  runner's lock at most STOP_WAIT_S (hwc.serve.machine.power); inline (only when the Stop's thread cannot start) the hub waits ~0.7 s at most
  for a power Stop.
- the drive and its watchdog (`drive`, `watchdog` below): a mode the page that started it no longer leads is replaced by Hold at the setpoint. Never a
  Release: the machine stays braked and holding (and the G474's own hold and release, the link's loss and a killed server's close(stop=True) are behind it).
- companions: objects with start() and stop() the session runs with its own (stopped before the drives are told stop).

Every thread is guarded: one that dies of anything unforeseen ends the session (`end.die`: a fatal error to the pages, the others stopped,
the drives told stop at once): a safety thread gone silently is the one failure this class must not have. The session never parks: the
G474 holds a host silent for 250 ms at the measured pose, for ever (host/served/realsession.py), so `RealGate` stays open whoever watches. A host that dies (hwc/serve/machine/runner.py)
ends the session the same way; under `host.server` the process then exits 75 for launchd to restart (see FATAL_EXIT).
The construction is host/served/realbuild.py's (`build`, re-exported here)."""

from __future__ import annotations

from hwc.serve.control.work import Work
from hwc.serve.control import bench as benchctl
import logging
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import numpy as np
from hwc.serve.inbox import Waiting
from hwc.serve.machine.live import Live

from hwc.ops import jsonlog
from hwc.motor.fwcfg import const
from hwc.motor.linkvocab import LinkError
from host.base.refused import SETPOINT_MOVED
from hwc.serve.refused import Refused
from host.calrun.consistency import Consistency
from host.contract.verbtable import VERBS as verbs
from host.machine.absent import AbsentMachine
from host.rules.opening import Opening
from host.served.stopadmission import StopAdmission, TrimFreeze
from host.session import machsel
from hwc.serve.machine.modes import cut
from hwc.serve.machine.modes import Hold
from host.session.scriptrun import ScriptRun

from ..safety import certify
from . import (
    autorecord,
    idlepark,
    jobs,
    readypush,
    realcmd,
    realframe,
    realhold,
    realwatch,
    realrecord,
    realroutines,
    realsessionrec,
    realstart,
    recalibrate,
)
from .livestate import RELEASE_WAIT, PortClaimState, RecordingState, TrialState
from .realbuild import RealGate, build  # noqa: F401 (build: the server's entry, reallive.build)
from .realend import SessionEnd
from .realsession import Session
from .realtwin import Twin

if TYPE_CHECKING:
    from ..calrun.tiltwatch import TiltWatch
    from ..camera.visioncal import VisionCal
    from .realwall import RealWall

FATAL_EXIT: Callable[[], None] | None = (
    None  # the server's (host/server.py main): after a fatal session closed, the process exits for launchd
)


_LOG = logging.getLogger("host.served.reallive")


class RealLive(Live):
    name = "real"
    end: SessionEnd  # (what session_end gives)
    restops_after_enable = True  # hwc.serve.machine.power: inline under the runner lock, after the Enable's write
    logger = _LOG
    plain_refusals = (ValueError, LinkError)

    def __init__(
        self,
        session: Session,
        spec: machsel.MachineSpec,
        rig: dict,
        emit,
        lease,
        ratio: float,
        opening: Opening | None = None,
        twin: Twin | None = None,
    ):
        self._active: tuple[Session, machsel.MachineSpec] = (
            session,
            spec,
        )  # atomic (session, spec) pair; swapped under `swap` (N1)
        super().__init__(
            emit,
            lease,
            verbs.policy_for(
                spec.kind
            ),  # the rows on this machine's kind (an emulator's include its time: host/emu/emutime.py)
            kind=spec.kind,
            gate=RealGate(watched=False),
            waiting=Waiting(const("USB_QUIET"), verbs.only_ends),  # (the bound is the G474's own host-silence budget)
            frame_hz=realframe.FRAME_HZ,
        )
        self.rig = rig
        self.ratio = ratio
        self.twin = twin  # the machine's twin (host/served/realtwin.py): the hub's for its lifetime, shared by every session it opens; closed at the shutdown. None: each session owns its own
        self.opening = (
            Opening() if opening is None else opening
        )  # how its sessions are opened (host/rules/opening.py): a relink's, a reset's
        self.recs = RecordingState(
            auto=autorecord.Switch(spec.kind, realsessionrec.default_on(spec.kind))
        )  # script recording, session_rec (`rec start`/`end`), and `saving` set (host/served/livestate.py)
        self.trials = TrialState()  # active trial, meter, and trial-finish threads (host/served/livestate.py)
        self.port = PortClaimState(
            RELEASE_WAIT
        )  # the serial port claim (not the page lease): serial_token, pending_release, pending_stop (host/served/livestate.py)
        self.current_trial = None  # a drive current published and not written (host/calrun/calcurrent.py Trial)
        self.tilt: TiltWatch | None = (
            None  # the IMU tilt watch (host/calrun/tiltwatch.py, host/rules/zeroswatch.py): the platform rig's (host/served/realbuild.py attach)
        )
        self.wall: RealWall | None = (
            None  # the collision wall the Stream and ranges walk (host/served/realwall.py RealWall, host/served/realbuild.py attach)
        )
        self.consistency = (
            Consistency()
        )  # the watches' one verdict and its age (host/calrun/consistency.py, #1120): the frame's `consistency`
        self.vision: VisionCal | None = (
            None  # the vision calibration (host/camera/visioncal.py, host/served/realbuild.py attach)
        )
        self.ready = readypush.ReadyPush(
            None if session is None else session.log
        )  # this live's readiness on the pages' wire (host/served/readypush.py): its revisions, the push before each frame
        self.routines = realroutines.Registry(self)  # the compiles of the routines page (host/served/realroutines.py)
        self.recal = recalibrate.Recalibrate(self)  # the zeros' whole recovery, one job (host/served/recalibrate.py)
        self.idle = idlepark.IdlePark(self)  # the end of work: hold, then park (host/served/idlepark.py)
        self.jobs = jobs.Journal()  # the Move jobs' journal (host/served/jobs.py): their ids, rows and lookups
        if session is not None:
            session.journal = self.jobs  # (its power answers are rowed there: host/served/realsession.py `send_power`)
        self.planning = None  # the start under way, from its first wait to its install (host/safety/certify.py certifying): the frames' `certifying`
        self.throws, self.throw = (
            0,
            None,
        )  # an emulator's drops and throws (host/emu/emuworld.py), as the SIM counts them
        self.joints = None  # the last solvable pose's joints
        self.started_hold: int | None = (
            None  # the G474's host-silence hold (its count) live as that mode was installed (SC3, #1199)
        )
        self.stops.bind(
            session
        )  # the trim's freeze is the machine's: every session it opens reads the same cell (round 12 #145)
        self._finishing: Any = (
            None  # the page that left while its certified move or script ran on to its end (logged once), or None
        )

    # ---- hwc.serve.machine.live.Live ----
    def session_end(self) -> SessionEnd:
        return SessionEnd(self, lambda: FATAL_EXIT)

    def make_stops(self, **wiring: Any) -> None:
        self.stops = StopAdmission(
            TrimFreeze(self),
            cancel=self.end.guarded(self.end.cancel_jobs, "stop-cancel"),
            **wiring,
        )

    def greeting(self) -> dict:
        return realframe.hello(self)

    def frame(self) -> dict:
        return realframe.frame(self)

    def before_frame(self) -> None:
        self.ready.push(self, self._out)  # before the frame that may show its change; never a frame failure (readypush)

    def died(
        self,
    ) -> (
        str | None
    ):  # the host died: its drives were told stop, or the words say the stop did not reach them (a stop_failed row)
        return self.snapshot()[0].runner.failed

    def started(self) -> None:
        if not self.absent:  # the certify worker's build starts now, not at the first Run (see _warm_certify)
            threading.Thread(
                target=self.end.guarded(self._warm_certify, "certify-warm"), name="real-warm", daemon=True
            ).start()

    def watch(self) -> None:
        realwatch.watch(self)

    def admit(self, msg: Any, page: Any) -> bool | str:
        return realcmd.admit(self, msg, page)

    def refused(self, msg: Any, why: str, page: Any, code: str | None = None) -> dict:
        return realcmd.refused(msg, why, page, code)

    def run(self, page: Any, msg: dict) -> None:
        realcmd.run(self, page, msg)

    def queued_refusal(self, msg: dict) -> str | None:
        return self.recal.refusal(msg, self.policy, realcmd.is_stop(msg))

    def _warm_certify(self) -> None:
        """The certify worker's first call paid its build: ~8.9 s on felix (docs/process/449-run-latency.md: the cold−warm gap of every script
        equals a zero-length plan_home's cold time). Started here, in the background, so the first Run or Go is not the one that pays it.
        Nothing waits on it; a failure is printed (the first certification builds it again, and says why it cannot)."""
        try:
            certify.planner(
                self.session.ready()[0].signature
            )  # (a new worker's child builds in its own process: this returns at once)
        except Exception as e:  # noqa: BLE001 a warm-up only: the first certification starts the worker again and reports why it cannot
            jsonlog.event(
                _LOG,
                logging.WARNING,
                "warmup_failed",
                f"warm-up: the certify worker did not start: {type(e).__name__}: {e}",
                worker="certify",
            )

    def snapshot(self) -> tuple[Session, machsel.MachineSpec]:
        """Atomic read of the current (session, spec) pair, never torn across demote/adopt (N1)."""
        return self._active

    @property
    def session(self) -> Session:
        return self._active[0]

    @session.setter
    def session(self, value: Session) -> None:  # test-only shim: prod swaps `_active` atomically in demote/adopt
        self._active = (value, self._active[1])
        if value is not None:
            value.journal = self.jobs

    @property
    def spec(self) -> machsel.MachineSpec:
        return self._active[1]

    @spec.setter
    def spec(
        self, value: machsel.MachineSpec
    ) -> None:  # test-only shim: prod swaps `_active` atomically in demote/adopt
        self._active = (self._active[0], value)

    @property
    def absent(self) -> bool:
        """No device behind the session yet (host/machine/absent.py): nothing drives, and the frames say `no_device`."""
        return isinstance(self._active[0].machine, AbsentMachine)

    def demote(self, why: str, first: float | None = None, cause: str = "no_board") -> None:
        """The device's port is gone (host/served/relink.py Unplug), or the emulated machine is opened again (host/emu/emureset.py): this session becomes
        an absent one, the old session is closed (its drives told stop; for a device that is gone the stop cannot reach it, and the firmware's
        silence handling holds the drives). The host commands nothing while absent. The device is looked for again, as live.opening says
        (a Relink, started now, its first try `first` s on); the pages see `no_device` with `why` and `cause` (host/machine/absent.py CAUSES) from the next frame."""
        from .relink import Relink  # lazy: defers numba

        done = [c for c in self.companions if isinstance(c, Relink)]  # (an earlier one has adopted: connected now)
        for c in done:
            c.request_stop()  # halt first: a try that has not adopted never will (its halt check and adoption run under `swap`)
        with self.swap:  # the whole swap, the check, the new try and its start: one step against shutdown, which sets `_closed` under this lock
            realhold.close(self)
            old, cur_spec = self._active
            absent = Session.absent(why, cause, twin=self.twin)
            self._active = (absent, cur_spec)
            self.stops.bind(absent)  # (the freeze outlives the session: round 12 #145)
            try:
                # Session.close joins its runner (up to 2 s) while swap is held: the tick never takes swap, so nothing here waits on itself
                old.close(stop=True)
            finally:
                self._let_go_port()  # the port is let go with the old session: its marker and note go, even if its close raised
            relink = None
            if not (self._closed or self._stop.is_set()):  # a shutdown begun: no new try (it would never be halted)
                relink = Relink(self, cur_spec, first)
            self.companions = [c for c in self.companions if c not in done] + ([relink] if relink is not None else [])
            if relink is not None and self.thread.is_alive():
                relink.start()
        for c in done:
            c.stop()  # the tries end, joined outside `swap` (a try past its last halt check finishes under `swap`: closed there, not adopted)
        if (
            self.twin is not None
        ):  # an emulator opened again with another ball: its twin is that ball's (outside `swap`: a build in hand holds the twin's lock)
            self.twin.use(self.opening.ball)

    def _let_go_port(self) -> None:
        self.port.let_go(self.release_claim)

    def release_claim(self, token: str) -> None:
        self.port.release_claim(token)

    def retry_pending_release(self) -> None:
        self.port.retry_pending(self.release_claim)

    def adopt(self, session: Session, spec: machsel.MachineSpec, token: str | None = None) -> None:
        """The device an absent hub waited for is here (host/served/relink.py): its session takes over, with the port claim `token` it was opened
        under (the platform rig's companions have run since the hub's start). The
        absent session is closed. Called by the relink under `swap`, after its halt check."""
        if (
            self.port.serial_token is not None
        ):  # (never: demote and the shutdown let the claim go under the same lock; a claim left here would go unmarked)
            raise RuntimeError("adopt over a live port claim")
        old, _ = self._active
        self._active, self.port.serial_token = (session, spec), token
        session.journal = self.jobs
        self.stops.bind(session)  # (the freeze outlives the session: round 12 #145)
        old.close(stop=False)
        if not isinstance(
            session.machine, AbsentMachine
        ):  # the device is back: held (nothing moves until a page releases and enables; the opened G474 is stopped too)
            self.hold("the device came back: held until a page releases and enables")
            threading.Thread(
                target=self.end.guarded(self._warm_certify, "certify-warm"), name="real-warm", daemon=True
            ).start()  # (as start() does for a hub that began with its device)

    # ---- the drive: a mode a page started runs on the host under its lease (the watchdog holds it when that page lets go) ----

    def drive(
        self,
        page,
        mode,
        recording: realrecord.ServedRecording | None = None,
        since=None,
        work: Work | None = None,
        action: str = "move",
        rate_deg_s: float | None = None,
        trial: Callable[[], None] | None = None,
    ) -> None:
        """A mode the page `page` started, the host's from now under that page's lease (host/served/realstart.py). `work`: this thread's, when none is given."""
        realstart.start(self, page, mode, recording, since, work or self.work, action, rate_deg_s, trial)

    def check_install(self, s, page, work: Work, since=None) -> None:
        """What the start of a move, a script, a stream or a trial by `page` was let through on, looked at again where its mode replaces the hold, under
        `s`'s runner lock (ValueError: nothing is installed); it waits for nothing and changes nothing. Its `work` is not over: no Stop first, then
        nothing else that ended it. Then, with `since`, the setpoint it was certified from: on, the lease still the page's, no script, the setpoint
        where it was."""
        work.check()
        if since is None:
            return
        h = s.host
        s.require_on()  # (under the lock, where the tick that takes an Enable in cannot run: it would drop this install)
        if page is not None and self.lease.holder != page:
            raise ValueError("not run: the lease moved on while it was certified")
        if page is None and not isinstance(h.mode, Hold):  # (the idle park gives way to whatever was started meanwhile)
            raise ValueError("not run: something else was started while it was certified")
        if page is None and (has := benchctl.holder(self)) is not None:  # (and to whoever took the machine)
            raise ValueError(f"not run: {has}")
        if isinstance(h.mode, ScriptRun) or not np.allclose(h.setpoint, since):
            raise Refused("not run: the machine moved while it was certified", code=SETPOINT_MOVED)

    def hold(self, why: str | None = None, label: str | None = "idle", stopped: bool = False, ends=None) -> bool:
        """The host holds where it is (never a Release); with `why` (the watchdog's) it is logged and told to the pages. `label`: the session mode the
        hold says (idle; None: the mode's own stays, a script or move that ended, or was stopped: still Script or Move). `stopped`: a Stop's
        trailing hold (the move's verdict says stopped); the trim's freeze is the daemon's, mirrored, never a hold's to write (#1678). `ends`: the mode
        this is the end of: once another has its place, nothing is held. -> whether it held."""
        s, sp = self.snapshot()
        with s.runner.lock:
            if ends is not None and s.host.mode is not ends:
                return False
            end = realhold.locked(self, why, stopped, session=s, label=label, spec=sp)
        realhold.after(self, end, why, session=s)
        return True

    def hold_locked(self, why: str | None, stopped: bool, session=None, label: str | None = "idle", spec=None):
        return realhold.locked(self, why, stopped, session=session, label=label, spec=spec)

    def hold_after(self, end, why: str | None, session=None) -> None:
        realhold.after(self, end, why, session=session)

    def end_motion(self, why: str, keep: Callable[[int | None], bool]) -> None:
        """The motion under way stops and the host holds (`why`), unless `keep(the page that started it)`."""
        s = self.snapshot()[0]
        with s.runner.lock:  # (a start installs under it: what runs and who asked for it are one answer)
            if keep(self.started_by):
                return
            ran = s.host.mode
            cut(s.host, why)
        self.hold(ends=ran)  # (outside the lock: the tape it ends must not hold up a Stop; a newer mode keeps going)

    def pin_hold(self, why: str) -> None:
        self.idle.pin(why)

    def unpin_hold(self, why: str) -> None:
        self.idle.lift(why)
