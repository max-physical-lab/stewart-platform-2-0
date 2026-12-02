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
- the drive and its watchdog (`drive`, `_watch` below): a mode the page that started it no longer leads is replaced by Hold at the setpoint. Never a
  Release: the machine stays braked and holding (and the G474's own 250 ms, the link's loss and a killed server's close(stop=True) are behind it).
- companions: objects with start() and stop() the session runs with its own (stopped before the drives are told stop).

Every thread is guarded: one that dies of anything unforeseen ends the session (`_die`: a fatal error to the pages, the others stopped,
the drives told stop at once): a safety thread gone silently is the one failure this class must not have. The session never parks: the
G474 faults a host silent for 250 ms (host/served/realsession.py), so `RealGate` stays open whoever watches. A host that dies (host/served/realrun.py)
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

from host.base.threadguard import guarded
from host.session import machsel
from host.contract import verbs
from core import paths
from host import jsonlog
from . import readypush, realcmd, realframe, realhold, realmodes, realmove, realrecord, realscripts, realsessionrec
from host.machine.absent import AbsentMachine
from ..cal.calstore import CalStore, Conflict
from ..link.linkio import LinkError
from .realbuild import RealGate, build  # noqa: F401 (build: the server's entry, reallive.build)
from host.rules.opening import Opening
from .realsession import Session
from host.session.scriptrun import ScriptRun
from host.session.host import Hold
from ..safety import certify
from host.served.stopadmission import StopAdmission, TrimFreeze

if TYPE_CHECKING:
    from .realwall import RealWall
    from ..camera.visioncal import VisionCal

FRAME_FAILS = 12  # frames that fail in a row before the session is given up (fatal)
WATCH_HZ = 20  # the watchdog (`_watch`) looks this many times a second
RELEASE_WAIT = 0.5  # s: a port release waits this long for the calibration store's lock; past it the release stays pending (RealLive.release_claim)
FATAL_EXIT: Callable[[], None] | None = None  # the server's (host/server.py main): after a fatal session closed, the process exits for launchd


class _CommandEpoch(threading.local):
    """The Stop count a command was admitted under, per thread: None on a thread that runs no command (every thread starts there)."""

    epoch: int | None = None


_LOG = logging.getLogger("host.served.reallive")


class RealLive:
    def __init__(self, session: Session, spec: machsel.MachineSpec, rig: dict, emit, lease, ratio: float, scripts: dict | None = None, opening: Opening | None = None):
        self.session, self.spec, self.rig, self._out, self.lease, self.ratio = session, spec, rig, emit, lease, ratio
        self.opening = Opening() if opening is None else opening  # how its sessions are opened (host/rules/opening.py): a relink's, a reset's
        self.scripts = realscripts.REGISTRY if scripts is None else scripts  # name -> what hostframe.machine_hello reads (`.label`)
        self.completed = 0.0  # the largest script scale run to its end in this session (realscripts.max_scale)
        self.recording: realrecord.ServedRecording | None = None  # the tap on the host while a recorded script runs (under runner.lock)
        self.saving: set[str] = set()  # the recordings whose files the certify worker is writing (realrecord.save_soon): a delete of one waits
        self.session_rec: realrecord.ServedRecording | None = None  # the session recording `rec start` began, until `rec end` (host/served/realsessionrec.py; under runner.lock)
        self.trial, self.meter, self.trial_sig = None, None, "none"  # a real trial (`start_trial`), under runner.lock
        self.trial_mark: Any = None  # the runner's mark at the trial's start
        self.hold_tap = None  # a level hold's per-tick record (host/session/holdtap.py), under runner.lock
        self.stage_max: str | None = None  # --stage-max: the furthest stage this deploy opens; None: none (realmodes.start refuses)
        self.gate, self.still, self.fatal = RealGate(watched=False), None, False
        self.board = None  # the board record running or last run (host/calrun/boardrec.py; calhandlers.board_record)
        self.rig_kind = "platform"  # the served rig (host/served/realbuild.attach sets it); crank: self.crank is its Engine (host/cranklevel/rigengine.py)
        self.crank = None
        self.skip = None  # the skip monitor (host/calrun/skipmonitor.py): the crank rig's only (host/served/realbuild.py attach); None on a platform rig
        self.wall: RealWall | None = None  # the collision wall a non-crank rig's Stream and ranges walk (host/served/realwall.py RealWall, host/served/realbuild.py attach): None on a crank rig
        self.vision: VisionCal | None = None  # the vision calibration (host/camera/visioncal.py, host/served/realbuild.py attach)
        self.ready = readypush.ReadyPush(None if session is None else session.log)  # this live's readiness on the pages' wire (host/served/readypush.py): its revisions, the push before each frame
        self.planning = None  # a Go being certified and planned (host/served/realmove.py: certify.Watch), the frames' `certifying`
        self.shadow = None  # the shadow beside this machine (host/shadow/attach.py): None when SP2_SHADOW is off
        self.policy = verbs.policy_for(spec.kind)  # the rows on this machine's kind (an emulator's include its time: host/emu/emutime.py)
        self.inbox = Inbox(self.policy)
        self.throws, self.throw = 0, None  # an emulator's drops and throws (host/emu/emuworld.py), as the SIM counts them
        self.joints = None  # the last solvable pose's joints
        self.late_frames = 0  # frames whose slot had already passed when they were made (the schedule restarts from now: none is made up)
        self.started_by = None  # the page whose lease a non-Hold mode runs under (the watchdog's); read and written under runner.lock
        self.companions: list = []  # objects with start()/stop(): the session's own threads are these classes'; stopped before the drives are told stop
        self._stop, self._wake = threading.Event(), threading.Event()
        self._stopped_here: set = set()  # a Stop runs on its own thread while still waiting in the inbox (ids): the command thread skips them
        self._finishers: list[threading.Thread] = []  # the trial-finish threads (hold): joined, bounded, at the shutdown (FINISH_JOIN_S)
        self._finish_lock, self._finish_closed = threading.Lock(), False  # the list's lock; closed by the shutdown (realmodes.close_finishers)
        self._closing, self._closed = threading.Lock(), False
        self.stops = StopAdmission(
            TrimFreeze(self),
            run=lambda msg: self._run(None, msg),
            answer=lambda p, m, why: self._out(realcmd.refused(m, why, p)),
            start=lambda fn: threading.Thread(target=self._guarded(fn, "stop"), name="real-stop", daemon=True).start(),
            cancel=self._cancel_jobs,
        )
        # `swap` serialises the session's swap (demote, adopt, the shutdown) with a relink's halt check and adoption; a join is never made while
        # it is held. `serial_token`: the port claim (CalStore.claim_serial) the current session was opened under; None: no port.
        # `pending_release`: claims whose release the store refused (release_claim); retried before each try and at the shutdown. A refusal never
        # escapes those calls (a raise there would end the Unplug thread, and the hub would stay absent).
        self.stops.bind(session)  # the trim's freeze is the machine's: every session it opens reads the same cell (round 12 #145)
        self.swap, self.serial_token, self.pending_release = threading.Lock(), None, []
        self._pending_lock, self._retry_lock = threading.Lock(), threading.Lock()  # the list; one retry at a time (relink tries and the shutdown)
        self.pending_stop: list[str] = []  # the companions still running at the shutdown (_shutdown): the port claim is kept while they run
        self._cmd = _CommandEpoch()  # the epoch of the command this thread runs (`_run`)
        self._finishing: Any = None  # the page that left while its certified move or script ran on to its end (logged once), or None
        self.thread = threading.Thread(target=self._guarded(self._frames, "frame"), name="real-frames", daemon=True)  # alive as this is
        self._others = [
            threading.Thread(target=self._guarded(self._commands, "command"), name="real-commands", daemon=True),
            threading.Thread(target=self._guarded(self._watch, "watchdog"), name="real-watch", daemon=True),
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
            threading.Thread(target=self._warm_certify, name="real-warm", daemon=True).start()

    def _warm_certify(self) -> None:
        """The certify worker's first call paid its build: ~8.9 s on felix (docs/process/449-run-latency.md: the cold−warm gap of every script
        equals a zero-length plan_home's cold time). Started here, in the background, so the first Run or Go is not the one that pays it.
        Nothing waits on it; a failure is printed (the first certification builds it again, and says why it cannot)."""
        try:
            certify.worker(self.session.ready()[0].signature)  # (a new worker's child builds in its own process: this returns at once)
        except Exception as e:  # noqa: BLE001 a warm-up only: the first certification starts the worker again and reports why it cannot
            jsonlog.event(_LOG, logging.WARNING, "warmup_failed", f"warm-up: the certify worker did not start: {type(e).__name__}: {e}", worker="certify")

    @property
    def absent(self) -> bool:
        """No device behind the session yet (host/machine/absent.py): nothing drives, and the frames say `no_device`."""
        return isinstance(self.session.machine, AbsentMachine)

    def demote(self, why: str, first: float | None = None) -> None:
        """The device's port is gone (host/served/relink.py Unplug), or the emulated machine is opened again (host/emu/emureset.py): this session becomes
        an absent one, the old session is closed (its drives told stop; for a device that is gone the stop cannot reach it, and the firmware's
        silence handling holds the drives). The host commands nothing while absent. The device is looked for again, as live.opening says
        (a Relink, started now, its first try `first` s on); the pages see `no_device` with `why` from the next frame."""
        from .relink import Relink  # lazy: defers numba

        done = [c for c in self.companions if isinstance(c, Relink)]  # (an earlier one has adopted: connected now)
        for c in done:
            c.request_stop()  # halt first: a try that has not adopted never will (its halt check and adoption run under `swap`)
        with self.swap:  # the whole swap, the check, the new try and its start: one step against shutdown, which sets `_closed` under this lock
            try:  # (a recording under way is written with what it has: its worker is the old session's; best effort, as in the shutdown)
                realsessionrec.finish(self, "closed")
            except Exception as e:  # noqa: BLE001 (said, not raised: the swap and the port's release below still follow)
                jsonlog.event(_LOG, logging.ERROR, "recording_end_failed", f"demote: ending the recording failed: {type(e).__name__}: {e}")
            old, self.session = self.session, Session.absent(why)
            self.stops.bind(self.session)  # (the freeze outlives the session: round 12 #145)
            try:
                # Session.close joins its runner (up to 2 s) while swap is held: the tick never takes swap, so nothing here waits on itself
                old.close(stop=True)
            finally:
                self._let_go_port()  # the port is let go with the old session: its marker and note go, even if its close raised
            relink = None
            if not (self._closed or self._stop.is_set()):  # a shutdown begun: no new try (it would never be halted)
                relink = Relink(self, self.spec, first)
            self.companions = [c for c in self.companions if c not in done] + ([relink] if relink is not None else [])
            if relink is not None and self.thread.is_alive():
                relink.start()
        for c in done:
            c.stop()  # the tries end, joined outside `swap` (a try past its last halt check finishes under `swap`: closed there, not adopted)

    def _stop_companions(self) -> list[str]:
        """Every companion's stop, even when an earlier one raised; the names of those that did not stop (stop() returned False, or raised).
        Companions whose stop() returns nothing are stopped and counted as stopped."""
        pending: list[str] = []
        for c in list(self.companions):
            try:
                if c.stop() is False:
                    pending.append(type(c).__name__)
            except Exception as e:  # noqa: BLE001 (one companion's failure is said, and the others still stop)
                pending.append(f"{type(c).__name__} ({type(e).__name__}: {e})")
        return pending

    def _let_go_port(self) -> None:
        """The session's port claim goes (its marker and note). Never raises (see release_claim)."""
        token, self.serial_token = self.serial_token, None
        if token is not None:
            self.release_claim(token)

    def release_claim(self, token: str) -> None:
        """Lets one port claim go. A store refusal (Conflict: the lock stayed taken for RELEASE_WAIT) or an OSError on the marker keeps the
        claim in `pending_release`, and retry_pending_release takes it up. Those two never escape; any other exception is a bug and propagates."""
        try:
            CalStore(lock_timeout=RELEASE_WAIT).release_serial(token)
        except (Conflict, OSError) as e:
            self._keep_pending(token, e)

    def _keep_pending(self, token: str, e: Exception) -> None:
        """Keeps a refused release for the next retry. Each growth prints the count: a claim is made once per adoption, so a count that keeps
        climbing means the store refuses for long, which is the thing to look at."""
        with self._pending_lock:
            self.pending_release.append(token)
            n = len(self.pending_release)
        jsonlog.event(_LOG, logging.WARNING, "release_pending", f"serial: the port's release is pending ({type(e).__name__}: {e}); {n} pending; the next try or the shutdown retries them", pending=n)

    def retry_pending_release(self) -> None:
        """Retries the pending releases, once each, one retry at a time (an old relink's retry, still running after its join timed out, can run
        beside the shutdown's). A token leaves the list before its attempt, so none is released twice; a refused attempt puts it back. Store
        refusals never escape (see release_claim)."""
        with self._retry_lock:
            with self._pending_lock:
                tokens = list(self.pending_release)
                self.pending_release.clear()
            for token in tokens:
                self.release_claim(token)

    def adopt(self, session: Session, spec: machsel.MachineSpec, token: str | None = None) -> None:
        """The device an absent hub waited for is here (host/served/relink.py): its session takes over, with the port claim `token` it was
        opened under, and a crank-level rig's loop is made for it and started with the session's threads. The absent session is closed (it
        has nothing to stop). Called by the relink under `swap`, after its halt check."""
        if self.serial_token is not None:  # (never: demote and the shutdown let the claim go under the same lock; a claim left here would go unmarked)
            raise RuntimeError("adopt over a live port claim")
        old, self.session, self.spec, self.serial_token = self.session, session, spec, token
        self.stops.bind(session)  # (the freeze outlives the session: round 12 #145)
        old.close(stop=False)
        if self.rig_kind == verbs.CRANK:
            from .realbuild import attach  # lazy: defers numba

            attach(self, self.rig_kind, str(paths.runs_dir()))  # (the crank rig's engine runs on the session's one tick from attach)
        if not self.absent:  # the device is back: held (nothing moves until a page releases and enables; the opened G474 is stopped too)
            self.hold("the device came back: held until a page releases and enables")

    def stop(self) -> None:
        """Past this nothing of the session runs: threads ended, the tick loop stopped, the drives told stop (braked and holding), the port let go."""
        self._stop.set()
        self._wake.set()
        self.gate.close()
        for t in (self.thread, *self._others):
            if t.is_alive() and t is not threading.current_thread():
                t.join(3.0)
        self._shutdown()

    # ---- the Stop admission (host/served/stopadmission.py) as the verbs and the pages see it ----
    def _stop_fallback(self, kind, msg, page, e: Exception) -> bool:
        """A Stop whose admission or queueing raised (round 10 B6): its page is told, and the Stop still goes to the machine: its run gives
        the token back, and a run that raises is refused to the page by the queue. A Stop never disappears. The Stop is submitted FIRST: a page
        answer that raises (its socket gone) cannot strand the admitted token (round 12 #149)."""
        try:
            self.stops.submit_stop(kind, page, msg)
        finally:
            self._tell_refused(page, msg, f"{type(e).__name__}: {e}")
            self._wake.set()
        return True

    def shutdown(self) -> None:
        """The session's shutdown (the same one a fatal end runs on its own thread): closes the machine's companions and drives."""
        self._shutdown()

    @property
    def finish_threads(self) -> tuple[threading.Thread, ...]:
        """The trial-finish threads still tracked (a finished one is dropped when the next is started)."""
        return tuple(self._finishers)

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
        return self._guarded(self._watch, "watchdog")

    def admitted_epoch(self) -> int:
        return self.stops.admitted_epoch(self._cmd.epoch)  # (this thread's command, or the current)

    def command(self, msg, page=None) -> bool:
        """A page's command: whether the session took it (the lease's: hwc.serve.lease). A claim is taken and nothing more.
        A Stop voids only the starts admitted before it (admitted_epoch); a start admitted after a power Stop is still held by that Stop's
        trailing hold, which runs after the G474's reply (realstops.py, pinned by tests/test_real_stop_batch.py)."""
        verdict = realcmd.admit(self, msg, page)
        if verdict is not True:
            return bool(verdict)
        key, kind = id(msg), self.policy.key(msg)
        is_stop = kind in verbs.stop_now_keys()
        try:
            why = self.stops.admit(key, kind, is_stop, msg, self.policy.drives)  # (stopadmission: the admission under its lock)
        except Exception as e:  # a Stop's freeze or Follow close raised: admit has bumped the count and taken the token (its finally)
            if not is_stop:
                raise
            return self._stop_fallback(kind, msg, page, e)
        if why is not None:
            self._out(realcmd.refused(msg, why, page))
            return False
        if is_stop:
            self._stopped_here.add(key)  # (before it is queued: the command thread must find it marked)
        try:
            dropped = self.inbox.put(page, msg)  # a Stop drops the drives queued before it
        except Exception as e:
            if not is_stop:
                raise
            self._stopped_here.discard(key)
            return self._stop_fallback(kind, msg, page, e)
        for _, m, _ in dropped:
            self.stops.drop_admitted(id(m))
        try:
            for p, m, why in dropped:
                if self.policy.key(m) in verbs.stop_now_keys():  # a Stop is never answered 'dropped': its own call runs and answers it
                    self._stopped_here.discard(id(m))
                else:
                    self._tell_refused(p, m, why)
        finally:  # (round 11 #137: whatever the answering raised, an admitted Stop is still submitted: its token is never left pending)
            if is_stop:
                self.stops.submit_stop(kind, page, msg)
            self._wake.set()
        return True

    def _tell_refused(self, page, msg, why: str) -> None:
        """A command's refusal to its page; an emit that raises is printed, not raised (the Stop's submit is already made, or still goes on)."""
        try:
            self._out(realcmd.refused(msg, why, page))
        except Exception as e:  # noqa: BLE001 the page cannot be told; the Stop is the thing that must go on
            jsonlog.event(_LOG, logging.WARNING, "refusal_not_sent", f"dropped command's refusal not sent: {type(e).__name__}: {e}")

    # ---- the session's end ----
    def _cancel_jobs(self) -> None:
        """A Stop's cancel of the calibration work under way (StopAdmission.run_stop: on its own thread, after the token is given back): the
        page is told which job was stopped and what the calibration file took (round 18 #213); a failure is logged, never raised."""
        from host.calrun import caljobs  # lazy: defers aiohttp/numba

        try:
            report = caljobs.cancel_report()
        except Exception as e:  # noqa: BLE001 (a job or camd that cannot be cancelled is said; the Stop is not undone by it)
            jsonlog.event(_LOG, logging.ERROR, "job_cancel_failed", f"the Stop could not cancel the calibration job: {type(e).__name__}: {e}")
            return
        if report is not None:
            jsonlog.event(_LOG, logging.WARNING, "job_stopped", report)
            self._out({"type": "job_stopped", "message": report})

    def _guarded(self, fn, name: str):
        """The session's thread target under the guard (host/base/threadguard.py): a death of any kind ends the session (a thread that ends
        silently is a safety function gone)."""
        return guarded(fn, lambda e: self._die(f"the {name} thread died: {type(e).__name__}: {e}"))

    def _die(self, message: str) -> None:
        """The session is over: told fatally, the other threads stopped, the machine braked and let go now (the hub's stop() finds it done)."""
        if self.fatal:
            return
        self.fatal = True
        jsonlog.event(_LOG, logging.CRITICAL, "fatal", f"fatal: {message}")  # (the server's log, launchd's: the pages' sockets close at the fatal, and so does the process)
        # `fatal` first: the hub closes every page's socket at a message with fatal: true (hwc.serve.app _broadcast), so what follows it is lost
        self._out({"type": "fatal", "why": message})  # (the server exits once the drives are told stop; launchd restarts it)
        self._out({"type": "error", "message": f"{message}. Restart the server", "fatal": True})
        self._stop.set()
        self._wake.set()
        threading.Thread(target=self._shutdown, name="real-close", daemon=True).start()  # (off this thread: it ends now, the hub sees a dead session)

    def _shutdown(self) -> None:
        """The link closed once: the companions stopped, the tick loop stopped, a stop written to the drives while the port is still open (never a
        release), the port let go. A port already gone cannot take the write: the firmware's silence handling holds the drives."""
        from .relink import Relink  # lazy: defers numba

        with self._closing:  # (Unplug.stop joins under it; nothing in demote waits on it, and demote takes only `swap`)
            with self.swap:  # `_closed` and the halt of every try are set under the lock demote uses: a try made after this is never made
                if self._closed:
                    return
                self._closed = True
                tries = [c for c in self.companions if isinstance(c, Relink)]
                for c in tries:
                    c.request_stop()
            self.pending_stop = self._stop_companions()  # (outside `swap`: a join never holds it; a try still waiting on it finds its halt set, and closes what it opened)
            with self.swap:
                try:
                    realsessionrec.finish(self, "closed")  # (best effort: the process may end before its worker has written)
                    self.session.close(stop=True)
                except Exception as e:  # noqa: BLE001 (said, not raised: the port's release and the fatal exit below still follow)
                    jsonlog.event(_LOG, logging.ERROR, "shutdown_close_failed", f"shutdown: closing the session failed: {type(e).__name__}: {e}")
                finally:
                    if self.pending_stop:  # a thread still runs: the claim stays with the session, not released under it
                        jsonlog.event(_LOG, logging.WARNING, "shutdown_still_running", f"shutdown: still running after stop: {', '.join(self.pending_stop)}; the port claim is kept")
                    else:
                        self._let_go_port()  # (the port is let go: its marker beside the calibration, and the note, core/owner.py; even if close raised)
            realmodes.join_finishers(realmodes.close_finishers(self))  # the trial finishes still running: their evidence first (bounded); none starts after
            self.retry_pending_release()  # the last try at a release that stayed pending (it does not raise)
        if self.fatal and FATAL_EXIT is not None:
            FATAL_EXIT()

    # ---- threads ----
    def _frames(self) -> None:
        period, nxt, fails = 1 / realframe.FRAME_HZ, time.monotonic(), 0
        while not self._stop.is_set():
            nxt += period
            if self._stop.wait(max(0.0, nxt - time.monotonic())):
                return
            if (why := self.session.runner.failed) is not None:  # the host died (its drives were told stop)
                self._die(f"the host died: {why}")
                return
            if not self.gate.watched:
                continue
            self.ready.push(self, self._out)  # before the frame that may show its change; never a frame failure (readypush)
            try:
                self._out(realframe.frame(self))
                fails = 0
            except Exception as e:  # noqa: BLE001 a frame that cannot be made is not the machine's trouble: told, and given up if it stays so
                fails += 1
                if fails == 1:
                    self._out({"type": "error", "message": f"frame: {type(e).__name__}: {e}"})
                if fails >= FRAME_FAILS:
                    self._die(f"frames fail: {type(e).__name__}: {e}")
                    return
            now = time.monotonic()
            if now - period > nxt:  # more than a period late: that slot is dropped, not made up with a burst
                self.late_frames += 1
            nxt = max(nxt, now - period)

    def _run(self, page, msg, epoch: int | None = None) -> str | None:
        """One command, its refusal (anything it raises: a bug is a refusal, not a dead thread) said to its page (none: nobody to tell).
        `epoch`: the Stop count it was admitted under (admitted_epoch). Returns the refusal's words, or None when it went."""
        self._cmd.epoch = epoch
        try:
            realcmd.run(self, page, msg)
            return None
        except (ValueError, LinkError) as e:
            why = str(e)
        except Exception as e:  # noqa: BLE001 the refusal's text is the reason the page is told
            why = f"{type(e).__name__}: {e}"
        finally:
            self._cmd.epoch = None
        if page is not None:
            self._out(realcmd.refused(msg, why, page))
        return why

    def _commands(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(0.5)
            self._wake.clear()
            while not self.inbox.empty() and not self._stop.is_set():
                before = self.stops.epoch  # (before the get: a Stop that lands after it is newer than this command, and may be ahead of its write)
                page, msg = self.inbox.get()
                epoch = self.stops.take_admitted(id(msg))
                if id(msg) in self._stopped_here:  # a Stop: run already, on its own thread
                    self._stopped_here.discard(id(msg))
                    continue
                if epoch is not None and epoch != self.stops.epoch and self.policy.key(msg) not in verbs.stop_now_keys():
                    # admitted before a Stop: it never runs after that Stop (#198: the enable queued in the gap between admission and the put)
                    self._out(realcmd.refused(msg, "a Stop came after it was admitted: not run", page))
                    continue
                self._run(page, msg, epoch)
                if self.stops.epoch != before and msg.get("type") == "power" and msg.get("action") != "stop":
                    # a Stop came while this power action was on its way out: it may have gone out after the Stop, so the Stop is said again
                    stop = {"type": "power", "action": "stop"}
                    self.stops.take_token()
                    self.stops.submit_stop(self.policy.key(stop), None, stop)

    # ---- the drive: a mode a page started runs on the host under its lease (the watchdog holds it when that page lets go) ----

    def drive(self, page, mode, recording: realrecord.ServedRecording | None = None, since=None, epoch: int | None = None, label: str | None = None) -> None:
        """A mode the page `page` started (a script): the host's from now, under that page's lease; `recording` taps the host from the same tick.
        `since` (a certified start: the setpoint it was certified from) has what the certification (up to 2·policy.CERTIFY_S s) assumed looked at again
        under the tick's lock, ValueError if not: the machine still on, the lease still the page's, no script running, the setpoint where it was;
        `epoch` (the Stop count taken before certifying): no Stop since (check_stop)."""
        with self.session.runner.lock:
            h = self.session.host
            self.stops.check(epoch)
            seen = self.stops.epoch  # (the thaw below is kept only if no Stop came since: thaw_if_no_stop)
            if since is not None:
                self.session.require_on()
                if page is not None and self.lease.holder != page:
                    raise ValueError("not run: the lease moved on while it was certified")
                if isinstance(h.mode, ScriptRun) or not np.allclose(h.setpoint, since):
                    raise ValueError("not run: the machine moved while it was certified")
            realmodes.refuse_second_tap(self, recording)
            if recording is not None:
                recording.attach(h, self.session.machine, self.session.runner)
            h.mode, self.started_by, self.recording = mode, page, recording
            if label is not None:  # the session's label (Move, Script, Stream) is written with the install, under the same lock: a Stop's hold after it keeps its own label (#199)
                self.session.mode = label
            # the last step: a NEW drive is installed, so the trim follows its target again (a Stop froze it: _stop_everything_trim). Only here,
            # after every fallible step above, so a failed install leaves the freeze as it was (round 7 P1, P2); and only if no Stop came since
            # (docs/pitfalls.md#trim-freeze-rule)
            # (round 10: the Stop's freeze is written under the admission lock alone, so the thaw is ordered by it, not by the runner's lock)
            self.stops.thaw_if_no_stop(seen)

    def start_trial(self, page, p, rec, sig: str, epoch: int | None = None) -> None:
        """A real trial the page `page` started: installed under the runner's lock by host/served/realmodes.py install_trial."""
        realmodes.install_trial(self, page, p, rec, sig, epoch)

    def hold(self, why: str | None = None, keep_label: bool = False, stopped: bool = False) -> None:
        """The host holds where it is (never a Release); with `why` (the watchdog's) it is logged and told to the pages. `keep_label`:
        the mode's label stays (a script or move that ended, or was stopped: still Script or Move), else idle. `stopped`: a Stop's trailing hold,
        the one hold that freezes the trim (round 9 decision 4): it writes trim_frozen under the runner's lock; any other leaves the trim's freeze as it is."""
        with self.session.runner.lock:
            end = realhold.locked(self, why, stopped)
        realhold.after(self, end, why, keep_label)

    def hold_locked(self, why: str | None, stopped: bool):
        return realhold.locked(self, why, stopped)

    def hold_after(self, end, why: str | None, keep_label: bool) -> None:
        realhold.after(self, end, why, keep_label)

    def _watch(self) -> None:
        h = self.session.host
        while not self._stop.wait(1 / WATCH_HZ):
            try:
                with self.session.runner.lock:
                    by = self.started_by
                    lost = by is not None and self.lease.holder != by and not isinstance(h.mode, Hold)
                    m = h.mode
                    running = isinstance(m, (ScriptRun, realmove.Go))
                    tr = self.trial
                    over = (running and m.over(h.t)) or (self.recording is not None and not running and tr is None)  # (or the host dropped it: the machine left `on`)
                    if tr is not None and self.meter is not None:
                        self.meter.sample(h.t, h.measured(), lost=h.lost is not None)
                    trial_over = tr is not None and tr.over(h.t)
                if lost and running and not over:  # a certified move or script ends at rest; held mid-way, its speed drops to 0 in one tick
                    if self._finishing != by:  # (30,394 deg/s² on 11-30, the acceleration guard stopped the machine): it runs on to its end, held there
                        self._finishing = by
                        self.session.log.add("leader_left", why=f"page #{by} no longer leads: the certified {type(m).__name__} runs to its end")
                elif lost:
                    self._finishing = None
                    self.hold(f"page #{by} no longer leads (the lease is {self.lease.holder})")
                elif trial_over:
                    self.hold()
                elif over:  # a script that has run its length: held at home, the recording (if any) written
                    self._finishing = None
                    self.hold(keep_label=True)
                realsessionrec.limit(self)
            except Exception as e:  # noqa: BLE001 the check failed: the safe side, a Hold, and told; the thread goes on
                self._out({"type": "error", "message": f"watchdog: {type(e).__name__}: {e}"})
                self.hold(f"the watchdog failed ({type(e).__name__}): holding")
