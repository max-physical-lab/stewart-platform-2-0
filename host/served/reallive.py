"""The real (or emulated) machine as a hwc session: what the server's hub serves the pages (host/server.py `--machine emu|real:<dev>`).

One process owns the machine. This is the session the hub (hwc.serve.app) runs for it: the pages, scripts and agents are its clients;
everyone sees the same frames, and the lease says who commands (host/served/realcmd.py). It wraps host/served/realsession.Session (the link, the
host's tick loop on the wall clock, the power rules: not copied) and adds the threads a served session needs:

- frames: host/served/realframe.py's, FRAME_HZ a second, while a page watches;
- commands: the hub's loop never waits on the G474's reply (a power action takes up to REPLY_TIMEOUT), they run here, Release first
  (hwc.serve.inbox). A Stop does not wait behind an Enable's G474 reply: host/served/realstops.py runs Stops on a batch thread of their own (a Stop of
  one kind joins the waiting call of that kind; another kind queues behind the batch, in order, so a power Stop can wait for a running stopScript). A platform Stop sends the G474 stop before any lock, and its trailing hold waits for the runner's lock
  at most STOP_WAIT_S (host/session/powerverb.py); what was queued before a Stop is dropped by the inbox, as in the simulated session. Inline (only when the
  Stop's thread cannot start, realstops._spawn) the hub waits ~0.7 s at most for a power Stop (REPLY_TIMEOUT + STOP_WAIT_S).
- the drive and its watchdog (`drive`, `watchdog` below): a mode the page that started it no longer leads is replaced by Hold at the setpoint. Never a
  Release: the machine stays braked and holding (and the G474's own hold and release, the link's loss and a killed server's close(stop=True) are behind it).
- companions: objects with start() and stop() the session runs with its own (stopped before the drives are told stop).

Every thread is guarded: one that dies of anything unforeseen ends the session (`end.die`: a fatal error to the pages, the others stopped,
the drives told stop at once): a safety thread gone silently is the one failure this class must not have. The session never parks: the
G474 holds a host silent for 250 ms at the measured pose, for ever (host/served/realsession.py), so `RealGate` stays open whoever watches. A host that dies (host/served/rtrun.py)
ends the session the same way; under `host.server` the process then exits 75 for launchd to restart (see FATAL_EXIT).
The construction is host/served/realbuild.py's (`build`, re-exported here)."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import numpy as np
from hwc.serve.inbox import Inbox

from host import jsonlog
from host.base.linkvocab import LinkError
from host.base.refused import SETPOINT_MOVED, Refused, refused_for
from host.cal import zerogate
from host.calrun.consistency import Consistency
from host.contract import verbs
from host.machine.absent import AbsentMachine
from host.rules.opening import Opening
from host.served.stopadmission import StopAdmission, TrimFreeze
from host.session import leasing, machsel
from host.session.basicmodes import cut
from host.session.host import Hold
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
    realmodes,
    realmove,
    realrecord,
    realroutines,
    realsessionrec,
    recalibrate,
)
from .inboxage import Waiting
from .livestate import RELEASE_WAIT, PortClaimState, RecordingState, TrialState
from .realbuild import RealGate, build  # noqa: F401 (build: the server's entry, reallive.build)
from .realend import SessionEnd
from .realsession import Session
from .realtwin import Twin

if TYPE_CHECKING:
    from ..calrun.tiltwatch import TiltWatch
    from ..camera.visioncal import VisionCal
    from .realwall import RealWall

FRAME_FAILS = 12  # frames that fail in a row before the session is given up (fatal)
WATCH_HZ = 20  # the watchdog (`watchdog`) looks this many times a second
FATAL_EXIT: Callable[[], None] | None = (
    None  # the server's (host/server.py main): after a fatal session closed, the process exits for launchd
)


class _CommandEpoch(threading.local):
    """The Stop count a command was admitted under, per thread: None on a thread that runs no command (every thread starts there)."""

    epoch: int | None = None


_LOG = logging.getLogger("host.served.reallive")


class RealLive:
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
        self.rig = rig
        self._out = emit
        self.lease = lease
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
        self.stage_max = (
            self.opening.stage_max
        )  # --stage-max (SP2_STAGE_MAX): the furthest stage this deploy opens; None: none (realmodes.start refuses)
        self.gate, self.still, self.fatal = RealGate(watched=False), None, False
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
        self.planning = None  # the start under way, from its first wait to its install (host/safety/certify.py certifying): the frames' `certifying`
        self.policy = verbs.policy_for(
            spec.kind
        )  # the rows on this machine's kind (an emulator's include its time: host/emu/emutime.py)
        self.inbox, self.waiting = Inbox(self.policy), Waiting()  # (inboxage.py)
        self.throws, self.throw = (
            0,
            None,
        )  # an emulator's drops and throws (host/emu/emuworld.py), as the SIM counts them
        self.joints = None  # the last solvable pose's joints
        self.late_frames = 0  # frames whose slot had already passed when they were made (the schedule restarts from now: none is made up)
        self.started_by = (
            None  # the page whose lease a non-Hold mode runs under (the watchdog's); read and written under runner.lock
        )
        self.started_hold: int | None = (
            None  # the G474's host-silence hold (its count) live as that mode was installed (SC3, #1199)
        )
        self.companions: list = []  # objects with start()/stop(): the session's own threads are these classes'; stopped before the drives are told stop
        self._stop, self._wake = threading.Event(), threading.Event()
        self._stopped_here: set = (
            set()
        )  # a Stop runs on its own thread while still waiting in the inbox (ids): the command thread skips them
        self._closing, self._closed = threading.Lock(), False
        self.end = SessionEnd(
            self, lambda: FATAL_EXIT
        )  # the session's end (realend.py): its thread guard, fatal end and shutdown
        self.stops = StopAdmission(
            TrimFreeze(self),
            run=lambda msg: self.run_command(None, msg),
            answer=lambda p, m, why: self._out(realcmd.refused(m, why, p)),
            start=lambda fn: threading.Thread(
                target=self.end.guarded(fn, "stop"), name="real-stop", daemon=True
            ).start(),
            cancel=self.end.guarded(self.end.cancel_jobs, "stop-cancel"),
            complete=self.stop_completed,
        )
        # `swap` serialises the session's swap (demote, adopt, the shutdown) with a relink's halt check and adoption; a join is never made while
        # it is held. Port claim state (`serial_token`, `pending_release`, `pending_stop`) lives in `self.port`.
        self.stops.bind(
            session
        )  # the trim's freeze is the machine's: every session it opens reads the same cell (round 12 #145)
        self.swap = threading.Lock()
        # Orders a Follow's already-locked store publication against session replacement.
        self.cal_publication = threading.Lock()
        self._cmd = _CommandEpoch()  # the epoch of the command this thread runs (`run_command`)
        self._finishing: Any = (
            None  # the page that left while its certified move or script ran on to its end (logged once), or None
        )
        self.thread = threading.Thread(
            target=self.end.guarded(self._frames, "frame"), name="real-frames", daemon=True
        )  # alive as this is
        self._others = [
            threading.Thread(target=self.end.guarded(self._commands, "command"), name="real-commands", daemon=True),
            threading.Thread(target=self.end.guarded(self.watchdog, "watchdog"), name="real-watch", daemon=True),
        ]

    # ---- hwc.serve.app.Session ----
    def hello(self) -> dict:
        if self.fatal:  # a page joining a session that is dying is told so (the hub answers it fatally), not left with a hello and silence
            raise RuntimeError("the host died: restart the server")
        return realframe.hello(self)

    def start(self) -> None:
        self.thread.start()
        for t in self._others:
            t.start()
        for c in self.companions:
            c.start()
        if not self.absent:  # the certify worker's build starts now, not at the first Run (see _warm_certify)
            threading.Thread(
                target=self.end.guarded(self._warm_certify, "certify-warm"), name="real-warm", daemon=True
            ).start()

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
        with self.cal_publication:
            self._active = (value, self._active[1])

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
            try:  # (a recording under way is written with what it has: its worker is the old session's; best effort, as in the shutdown)
                realsessionrec.finish(self, "closed")
            except Exception as e:  # noqa: BLE001 (said, not raised: the swap and the port's release below still follow)
                jsonlog.event(
                    _LOG,
                    logging.ERROR,
                    "recording_end_failed",
                    f"demote: ending the recording failed: {type(e).__name__}: {e}",
                )
            old, cur_spec = self._active
            absent = Session.absent(why, cause, twin=self.twin)
            with self.cal_publication:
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
        with self.cal_publication:
            self._active, self.port.serial_token = (session, spec), token
        self.stops.bind(session)  # (the freeze outlives the session: round 12 #145)
        old.close(stop=False)
        if not isinstance(
            session.machine, AbsentMachine
        ):  # the device is back: held (nothing moves until a page releases and enables; the opened G474 is stopped too)
            self.hold("the device came back: held until a page releases and enables")
            threading.Thread(
                target=self.end.guarded(self._warm_certify, "certify-warm"), name="real-warm", daemon=True
            ).start()  # (as start() does for a hub that began with its device)

    def stop(self) -> None:
        """Past this nothing of the session runs: threads ended, the tick loop stopped, the drives told stop (braked and holding), the port let go."""
        self._stop.set()
        self._wake.set()
        self.gate.close()
        for t in (self.thread, *self._others):
            if t.is_alive() and t is not threading.current_thread():
                t.join(3.0)
        self.end.shutdown()

    # ---- the Stop admission (host/served/stopadmission.py) as the verbs and the pages see it ----
    def _stop_fallback(self, kind, msg, page, e: Exception) -> bool:
        """A Stop whose admission or queueing raised (round 10 B6): its page is told, and the Stop still goes to the machine: its run gives
        the token back, and a run that raises is refused to the page by the queue. A Stop never disappears. The Stop is submitted FIRST: a page
        answer that raises (its socket gone) cannot strand the admitted token (round 12 #149)."""
        try:
            self.stops.submit_stop(kind, page, msg)
        finally:
            self.tell_refused(page, msg, f"{type(e).__name__}: {e}")
            self._wake.set()
        return True

    def shutdown(self) -> None:
        """The session's shutdown (the same one a fatal end runs on its own thread): closes the machine's companions and drives."""
        self.end.shutdown()

    @property
    def threads(self) -> tuple[threading.Thread, ...]:
        """The session's own loop threads (frame, command, watchdog)."""
        return (self.thread, *self._others)

    @property
    def closed(self) -> bool:
        return self._closed

    def wake(self) -> None:
        self._wake.set()

    @property
    def finish_threads(self) -> tuple[threading.Thread, ...]:
        """The trial-finish threads still tracked (a finished one is dropped when the next is started)."""
        with self.trials.finish_lock:
            return tuple(self.trials.finishers)

    @property
    def frames_body(self):
        """The frame loop's body (what `start` runs on the frame thread, unguarded here: the thread's guard is the constructor's)."""
        return self._frames

    @property
    def commands_body(self):
        """The command loop's body (what `start` runs on the command thread; unguarded, as the constructor's `_commands` is)."""
        return self._commands

    def stop_loops(self) -> None:
        """Asks the frame, command and watchdog loops to end: the stop event set, the command loop woken (the shutdown's first step)."""
        self._stop.set()
        self._wake.set()

    @property
    def watchdog_body(self):
        """The watchdog thread's body with its thread guard (what `start` runs on the watchdog thread)."""
        return self.end.guarded(self.watchdog, "watchdog")

    def admitted_epoch(self) -> int:
        return self.stops.admitted_epoch(self._cmd.epoch)  # (this thread's command, or the current)

    def stop_completed(self, page, msg) -> None:
        """An id-bearing public power Stop is answered only after its own board outcome is known."""
        if msg.get("type") != "power" or msg.get("action") != "stop":
            return
        ident, ask = msg.get("id"), msg.get("ask")
        valid_ask = isinstance(ask, int) and not isinstance(ask, bool) and ask >= 1
        if not isinstance(ident, str) and not valid_ask:
            return
        self._out(
            {
                "type": "power",
                "action": "stop",
                "to": page,
                "ok": True,
                "data": {},
                **({"id": ident} if isinstance(ident, str) else {}),
                **({"ask": ask} if valid_ask else {}),
            }
        )

    def command(self, msg, page=None) -> bool:
        """A page's command: whether the lease is the page's for it (hwc.serve.lease): the session took it, and it is one that takes the
        lease (leasing.gives_lease). A claim is taken and nothing more.
        A Stop voids only the starts admitted before it (admitted_epoch); a start admitted after a power Stop is still held by that Stop's
        trailing hold, which runs after the G474's reply (realstops.py, pinned by tests/test_real_stop_batch.py)."""
        verdict = realcmd.admit(self, msg, page)
        if verdict is not True:
            return bool(verdict)
        key, kind = id(msg), self.policy.key(msg)
        is_stop = kind in verbs.stop_now_keys()
        try:
            why = self.stops.admit(
                key, kind, is_stop, msg, self.policy.drives
            )  # (stopadmission: the admission under its lock)
        except (
            Exception
        ) as e:  # a Stop's freeze or Follow close raised: admit has bumped the count and taken the token (its finally)
            if not is_stop:
                raise
            return self._stop_fallback(kind, msg, page, e)
        if why is not None:
            self._out(realcmd.refused(msg, why, page))
            return False
        if is_stop:
            self._stopped_here.add(key)  # (before it is queued: the command thread must find it marked)
        else:
            leasing.stamp(self, msg, page)
        try:
            self.waiting.queued(msg, self.policy, self.planning)
            dropped = self.inbox.put(page, msg)  # a Stop drops the drives queued before it
        except Exception as e:
            if not is_stop:
                raise
            self._stopped_here.discard(key)
            return self._stop_fallback(kind, msg, page, e)
        for _, m, _ in dropped:
            self.stops.drop_admitted(id(m))
            self.waiting.forget(m)
        try:
            for p, m, why in dropped:
                if (
                    self.policy.key(m) in verbs.stop_now_keys()
                ):  # a Stop is never answered 'dropped': its own call runs and answers it
                    self._stopped_here.discard(id(m))
                else:
                    self.tell_refused(p, m, why)
        finally:  # (round 11 #137: whatever the answering raised, an admitted Stop is still submitted: its token is never left pending)
            if is_stop:
                self.stops.submit_stop(kind, page, msg)
            self._wake.set()
        return leasing.gives_lease(self, msg, page)

    def tell_refused(self, page, msg, why: str) -> None:
        """A command's refusal to its page; an emit that raises is printed, not raised (the Stop's submit is already made, or still goes on)."""
        try:
            self._out(realcmd.refused(msg, why, page))
        except Exception as e:  # noqa: BLE001 the page cannot be told; the Stop is the thing that must go on
            jsonlog.event(
                _LOG,
                logging.WARNING,
                "refusal_not_sent",
                f"dropped command's refusal not sent: {type(e).__name__}: {e}",
            )

    # ---- the session's end: host/served/realend.py (SessionEnd) ----
    # ---- threads ----
    def _frames(self) -> None:
        period, nxt, fails = 1 / realframe.FRAME_HZ, time.monotonic(), 0
        while not self._stop.is_set():
            nxt += period
            if self._stop.wait(max(0.0, nxt - time.monotonic())):
                return
            # the host died: its drives were told stop, or `why` says the stop did not reach them (a stop_failed row)
            if (why := self.snapshot()[0].runner.failed) is not None:
                self.end.die(f"the host died: {why}")
                return
            if not self.gate.watched:
                continue
            self.ready.push(
                self, self._out
            )  # before the frame that may show its change; never a frame failure (readypush)
            try:
                self._out(realframe.frame(self))
                fails = 0
            except Exception as e:  # noqa: BLE001 a frame that cannot be made is not the machine's trouble: told, and given up if it stays so
                fails += 1
                if fails == 1:
                    self._out({"type": "error", "message": f"frame: {type(e).__name__}: {e}"})
                if fails >= FRAME_FAILS:
                    self.end.die(f"frames fail: {type(e).__name__}: {e}")
                    return
            now = time.monotonic()
            if now - period > nxt:  # more than a period late: that slot is dropped, not made up with a burst
                self.late_frames += 1
            nxt = max(nxt, now - period)

    def run_command(self, page, msg, epoch: int | None = None) -> str | None:
        """One command, its refusal (anything it raises: a bug is a refusal, not a dead thread) said to its page (none: nobody to tell).
        `epoch`: the Stop count it was admitted under (admitted_epoch). Returns the refusal's words, or None when it went."""
        self._cmd.epoch = epoch
        code: str | None = None
        job: str | None = None
        try:
            realcmd.run(self, page, msg)
            return None
        except Refused as e:
            why, code, job = str(e), e.code, e.job
        except (ValueError, LinkError) as e:
            why = str(e)
        except Exception as e:  # noqa: BLE001 the refusal's text is the reason the page is told
            why = f"{type(e).__name__}: {e}"
        finally:
            self._cmd.epoch = None
        if page is not None:
            self._out({**realcmd.refused(msg, why, page, code), **({"job": job} if job is not None else {})})
        return why

    def _commands(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(0.5)
            self._wake.clear()
            self.run_queued()

    def run_queued(self) -> None:
        """Run what is queued, until it is empty: an urgent one first; one a Stop came after, or one that waited with no command running, is refused."""
        while not self.inbox.empty() and not self._stop.is_set():
            before = (
                self.stops.epoch
            )  # (before the get: a Stop that lands after it is newer than this command, and may be ahead of its write)
            page, msg = self.inbox.get()
            epoch = self.stops.take_admitted(id(msg))
            late = self.waiting.refusal(msg, self.policy) or self.recal.refusal(msg, self.policy, realcmd.is_stop(msg))
            if id(msg) in self._stopped_here:  # a Stop: run already, on its own thread
                self._stopped_here.discard(id(msg))
                continue
            if late or (
                epoch is not None and epoch != self.stops.epoch and self.policy.key(msg) not in verbs.stop_now_keys()
            ):
                # admitted before a Stop: it never runs after that Stop (#198: the enable queued in the gap between admission and the put)
                self._out(realcmd.refused(msg, late or "a Stop came after it was admitted: not run", page))
                continue
            self.waiting.timed(self.run_command, page, msg, epoch)
            if (
                self.stops.epoch != before
                and msg.get("type") == "power"
                and msg.get("action") not in ("stop", "enable")
            ):
                # a Stop came while this power action was on its way out: it may have gone out after the Stop, so the Stop is said again.
                # Not an Enable: energize_locked / begin_enable say it inline under the lock after their write (#242), the one owner
                stop = {"type": "power", "action": "stop"}
                self.stops.take_token()
                self.stops.submit_stop(self.policy.key(stop), None, stop)

    # ---- the drive: a mode a page started runs on the host under its lease (the watchdog holds it when that page lets go) ----

    def drive(
        self,
        page,
        mode,
        recording: realrecord.ServedRecording | None = None,
        since=None,
        epoch: int | None = None,
        action: str = "move",
        rate_deg_s: float | None = None,
    ) -> None:
        """A mode the page `page` started, the host's from now under that page's lease; `recording` taps the host from the same tick. `since` (the setpoint
        a start was certified from) and `epoch` (the Stop count taken before certifying) are what `check_install` looks at again."""
        s, _ = self.snapshot()
        with realsessionrec.handover(self, s) as given, s.runner.lock:
            h = s.host
            self.check_install(s, page, since, epoch, self.planning)
            if (why := zerogate.drive_gate(self, installing=True, action=action, rate_deg_s=rate_deg_s)) is not None:
                raise refused_for("not run", why)
            zerogate.arm_home_recovery(self, s, mode, action)
            realmodes.refuse_second_tap(self, recording)
            if isinstance(mode, ScriptRun):
                mode.rebase(
                    s.runner.next
                )  # (it starts at the next tick, not at the one it was built at: no first step along its way)
                if recording is not None:
                    # the routine's own time 0, host s, and its length: the recording's windows are cut from it (after the way home), and a
                    # playback's frames say how far into it they are
                    recording.meta["script_t0"] = mode.t0 + mode.home.T
                    recording.meta["script_T"] = mode.script.duration
            if recording is not None:
                realsessionrec.yield_auto(self, recording, given)
                recording.attach(h, s.machine, s.runner, camera=realrecord.camera_of(self), ball=self.opening.ball)
            cut(h, f"a {mode.label} took its place")
            h.mode, self.started_by, self.recs.recording = (
                mode,
                page,
                recording,
            )  # (the mode carries the session's label: Move, Script, Stream, #199, #843)
            if isinstance(mode, realmove.Go):
                self.jobs.placed(mode, s)
            self.started_hold = (
                s.machine.motion_hold()
            )  # (a run asked for during a hold is its explicit end: realhold.broken)

    def check_install(self, s, page, since, epoch: int | None, watch: certify.Watch | None) -> None:
        """What the start of a move, a script, a stream or a trial by `page` was let through on, looked at again where its mode replaces the hold, under
        `s`'s runner lock (ValueError: nothing is installed). No Stop since the count `epoch`, and no `mode idle` or Release (the start's `watch`). With
        `since`, the setpoint it was certified from: on, the lease still the page's, no script, the setpoint where it was."""
        self.stops.check(epoch)
        if watch is not None:
            watch.check()
        if since is None:
            return
        h = s.host
        s.require_on()  # (under the lock, where the tick that takes an Enable in cannot run: it would drop this install)
        if page is not None and self.lease.holder != page:
            raise ValueError("not run: the lease moved on while it was certified")
        if page is None and not isinstance(h.mode, Hold):  # (the idle park gives way to whatever was started meanwhile)
            raise ValueError("not run: something else was started while it was certified")
        if page is None and (has := leasing.holder(self)) is not None:  # (and to whoever took the machine)
            raise ValueError(f"not run: {has}")
        if isinstance(h.mode, ScriptRun) or not np.allclose(h.setpoint, since):
            raise Refused("not run: the machine moved while it was certified", code=SETPOINT_MOVED)

    def start_trial(self, page, p, rec, sig: str, epoch: int | None = None) -> None:
        """A real trial the page `page` started: installed under the runner's lock by host/served/realmodes.py install_trial."""
        realmodes.install_trial(self, page, p, rec, sig, epoch)

    def hold(self, why: str | None = None, label: str | None = "idle", stopped: bool = False) -> None:
        """The host holds where it is (never a Release); with `why` (the watchdog's) it is logged and told to the pages. `label`: the session mode the
        hold says (idle; None: the mode's own stays, a script or move that ended, or was stopped: still Script or Move). `stopped`: a Stop's
        trailing hold (the move's verdict says stopped); the trim's freeze is the daemon's, mirrored, never a hold's to write (#1678)."""
        s, sp = self.snapshot()
        with s.runner.lock:
            end = realhold.locked(self, why, stopped, session=s, label=label, spec=sp)
        realhold.after(self, end, why, session=s)

    def hold_locked(self, why: str | None, stopped: bool, session=None, label: str | None = "idle", spec=None):
        return realhold.locked(self, why, stopped, session=session, label=label, spec=spec)

    def hold_after(self, end, why: str | None, session=None) -> None:
        realhold.after(self, end, why, session=session)

    def watchdog(self) -> None:
        while not self._stop.wait(1 / WATCH_HZ):
            realhold.watch(self)
            leasing.watch_hold(self)
