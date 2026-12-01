"""The real (or emulated) machine as a hwc session: what the server's hub serves the pages (host/server.py `--machine emu|real:<dev>`).

One process owns the machine. This is the session the hub (hwc.serve.app) runs for it: the pages, scripts and agents are its clients;
everyone sees the same frames, and the lease says who commands (host/served/realcmd.py). It wraps host/served/realsession.Session (the link, the
host's tick loop on the wall clock, the power rules: not copied) and adds the threads a served session needs:

- frames: host/served/realframe.py's, FRAME_HZ a second, while a page watches;
- commands: the hub's loop never waits on the G474's reply (a power action takes up to REPLY_TIMEOUT), they run here, Release first
  (hwc.serve.inbox). Stop does not wait here at all: host/served/realstops.py runs it on a thread of its own at once, so an Enable that is waiting
  for its reply never delays it; what was queued before a Stop is dropped by the inbox, as in the simulated session;
- the drive and its watchdog (host/served/realdrive.py): a mode the page that started it no longer leads is replaced by Hold at the setpoint. Never a
  Release: the machine stays braked and holding (and the G474's own 250 ms, the link's loss and a killed server's close(stop=True) are behind it).
- companions: objects with start() and stop() the session runs with its own (stopped before the drives are told stop).

Every thread is guarded: one that dies of anything unforeseen ends the session (`_die`: a fatal error to the pages, the others stopped,
the drives told stop at once): a safety thread gone silently is the one failure this class must not have. The session never parks: the
G474 faults a host silent for 250 ms (host/served/realsession.py), so `RealGate` stays open whoever watches. A host that dies (host/served/realrun.py)
ends the session the same way; under `host.server` the process then exits 75 for launchd to restart (13 §A6: FATAL_EXIT).
The construction is host/served/realbuild.py's (`build`, re-exported here)."""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from hwc.serve.inbox import Inbox

from .. import machsel, verbs
from core import paths
from . import realcmd, realframe, realrecord, realscripts
from ..absent import AbsentMachine
from ..cal.calstore import CalStore, Conflict
from ..link.linkio import LinkError
from .realdrive import Drive
from .realbuild import RealGate, build  # noqa: F401 (build: the server's entry, reallive.build)
from ..opening import Opening
from .realsession import Session
from .realstops import Stops

if TYPE_CHECKING:
    from .realwall import RealWall
    from ..camera.visioncal import VisionCal

FRAME_FAILS = 12  # frames that fail in a row before the session is given up (fatal)
RELEASE_WAIT = 0.5  # s: a port release waits this long for the calibration store's lock; past it the release stays pending (RealLive.release_claim)
FATAL_EXIT: Callable[[], None] | None = None  # the server's (host/server.py main): after a fatal session closed, the process exits for launchd (13 §A6)


class RealLive(Stops, Drive):
    def __init__(self, session: Session, spec: machsel.MachineSpec, rig: dict, emit, lease, ratio: float,
                 scripts: dict | None = None, opening: Opening | None = None):
        self.session, self.spec, self.rig, self._out, self.lease, self.ratio = session, spec, rig, emit, lease, ratio
        self.opening = Opening() if opening is None else opening  # how its sessions are opened (host/opening.py): a relink's, a reset's
        self.scripts = realscripts.REGISTRY if scripts is None else scripts  # name -> what hostframe.machine_hello reads (`.label`)
        self.completed = 0.0  # the largest script scale run to its end in this session (realscripts.max_scale)
        self.recording: realrecord.ServedRecording | None = None  # the tap on the host while a recorded script runs (under runner.lock)
        self.trial, self.meter, self.trial_sig, self.trial_mark = None, None, "none", None  # a real trial (realdrive.start_trial), under runner.lock
        self.hold_tap = None  # a level hold's per-tick record (host/tapes/holdtap.py), under runner.lock
        self.stage_max: str | None = None  # --stage-max (08 §11): the furthest stage this deploy opens; None: none (realmodes.start refuses)
        self.gate, self.still, self.fatal = RealGate(watched=False), None, False
        self.board = None  # the board record running or last run (host/cal/boardrec.py; calhandlers.board_record)
        self.rig_kind = "platform"  # the served rig (host/served/realbuild.attach sets it); crank: self.crank is its Engine (host/cranklevel/rigengine.py)
        self.crank = None
        self.wall: RealWall | None = None  # the collision wall a non-crank rig's Stream and ranges walk (host/served/realwall.py RealWall, host/served/realbuild.py attach): None on a crank rig
        self.vision: VisionCal | None = None  # the vision calibration (host/camera/visioncal.py, host/served/realbuild.py attach)
        self.planning = None  # a Go being certified and planned (host/served/realmove.py: certify.Watch), the frames' `certifying`
        self.shadow = None  # the shadow beside this machine (host/shadow/attach.py): None when SP2_SHADOW is off
        self.policy = verbs.policy_for(spec.kind)  # the rows on this machine's kind (an emulator's include its time: host/emutime.py)
        self.inbox = Inbox(self.policy)
        self.throws, self.throw = 0, None  # an emulator's drops and throws (host/emuworld.py), as the SIM counts them
        self.joints = None  # the last solvable pose's joints
        self.late_frames = 0  # frames whose slot had already passed when they were made (the schedule restarts from now: none is made up)
        self.started_by = None  # the page whose lease a non-Hold mode runs under (the watchdog's); read and written under runner.lock
        self.companions: list = []  # objects with start()/stop(): the session's own threads are these classes' (C9); stopped before the drives are told stop
        self._stop, self._wake = threading.Event(), threading.Event()
        self._stopped_here: set = set()  # Stops run on their own thread, still waiting in the inbox (ids): the command thread skips them
        self._closing, self._closed, self._stops = threading.Lock(), False, threading.Lock()  # _stops: the Stop thread's (one at a time)
        # `swap` serialises the session's swap (demote, adopt, the shutdown) with a relink's halt check and adoption; a join is never made while
        # it is held. `serial_token`: the port claim (CalStore.claim_serial) the current session was opened under; None: no port.
        # `pending_release`: claims whose release the store refused (release_claim); retried before each try and at the shutdown. A refusal never
        # escapes those calls (a raise there would end the Unplug thread, and the hub would stay absent).
        self.swap, self.serial_token, self.pending_release = threading.Lock(), None, []
        self._pending_lock, self._retry_lock = threading.Lock(), threading.Lock()  # the list; one retry at a time (relink tries and the shutdown)
        self.pending_stop: list[str] = []  # the companions still running at the shutdown (_shutdown): the port claim is kept while they run
        self._stop_epoch, self._stopping, self._stop_waiting = 0, False, []
        self.thread = threading.Thread(target=self._guarded(self._frames, "frame"), name="real-frames", daemon=True)  # alive as this is
        self._others = [threading.Thread(target=self._guarded(self._commands, "command"), name="real-commands", daemon=True),
                        threading.Thread(target=self._guarded(self._watch, "watchdog"), name="real-watch", daemon=True)]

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

    @property
    def absent(self) -> bool:
        """No device behind the session yet (host/absent.py): nothing drives, and the frames say `no_device`."""
        return isinstance(self.session.machine, AbsentMachine)

    def demote(self, why: str, first: float | None = None) -> None:
        """The device's port is gone (host/link/relink.py Unplug), or the emulated machine is opened again (host/emureset.py): this session becomes
        an absent one, the old session is closed (its drives told stop; for a device that is gone the stop cannot reach it, and the firmware's
        silence handling holds the drives, R38). The host commands nothing while absent. The device is looked for again, as live.opening says
        (a Relink, started now, its first try `first` s on); the pages see `no_device` with `why` from the next frame."""
        from ..link.relink import Relink
        done = [c for c in self.companions if isinstance(c, Relink)]  # (an earlier one has adopted: connected now)
        for c in done:
            c.request_stop()  # halt first: a try that has not adopted never will (its halt check and adoption run under `swap`)
        with self.swap:  # the whole swap, the check, the new try and its start: one step against shutdown, which sets `_closed` under this lock
            old, self.session = self.session, Session.absent(why)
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
            except Exception as e:  # (one companion's failure is said, and the others still stop)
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
        print(f"serial: the port's release is pending ({type(e).__name__}: {e}); {n} pending; the next try or the shutdown retries them",
              file=sys.stderr, flush=True)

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
        """The device an absent hub waited for is here (host/link/relink.py): its session takes over, with the port claim `token` it was
        opened under, and a crank-level rig's loop is made for it and started with the session's threads. The absent session is closed (it
        has nothing to stop). Called by the relink under `swap`, after its halt check."""
        if self.serial_token is not None:  # (never: demote and the shutdown let the claim go under the same lock; a claim left here would go unmarked)
            raise RuntimeError("adopt over a live port claim")
        old, self.session, self.spec, self.serial_token = self.session, session, spec, token
        old.close(stop=False)
        if self.rig_kind == verbs.CRANK:
            from .realbuild import attach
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

    def command(self, msg, page=None) -> bool:
        """A page's command: whether the session took it (the lease's: hwc.serve.lease). A claim is taken and nothing more."""
        verdict = realcmd.admit(self, msg, page)
        if verdict is True:
            key = id(msg)
            if is_stop := self.policy.key(msg) == ("power", "stop"):
                self._stopped_here.add(key)  # (before it is queued: the command thread must find it marked)
                with self._stops:
                    self._stop_epoch += 1  # (a drive command already taken off the queue is older than this Stop: _commands)
            dropped = self.inbox.put(page, msg)  # a Stop drops the drives queued before it
            for p, m, why in dropped:
                self._out(realcmd.refused(m, why, p))
            if is_stop:
                if any(m is msg for _, m, _ in dropped):
                    self._stopped_here.discard(key)  # (a flood's: never queued)
                self._stop_soon(page, msg)
            self._wake.set()
        return bool(verdict)

    # ---- the session's end ----
    def _guarded(self, fn, name: str):
        def run() -> None:
            try:
                fn()
            except BaseException as e:  # (a thread that ends silently is a safety function gone)
                self._die(f"the {name} thread died: {type(e).__name__}: {e}")
        return run

    def _die(self, message: str) -> None:
        """The session is over: told fatally, the other threads stopped, the machine braked and let go now (the hub's stop() finds it done)."""
        if self.fatal:
            return
        self.fatal = True
        print(f"fatal: {message}", file=sys.stderr, flush=True)  # (the server's log, launchd's: the pages' sockets close at the fatal, and so does the process)
        # `fatal` first: the hub closes every page's socket at a message with fatal: true (hwc.serve.app _broadcast), so what follows it is lost
        self._out({"type": "fatal", "why": message})  # (13 §A6: the server exits once the drives are told stop; launchd restarts it)
        self._out({"type": "error", "message": f"{message}. Restart the server", "fatal": True})
        self._stop.set()
        self._wake.set()
        threading.Thread(target=self._shutdown, name="real-close", daemon=True).start()  # (off this thread: it ends now, the hub sees a dead session)

    def _shutdown(self) -> None:
        """The link closed once: the companions stopped, the tick loop stopped, a stop written to the drives while the port is still open (never a
        release), the port let go. A port already gone cannot take the write: the firmware's silence handling holds the drives (R38)."""
        from ..link.relink import Relink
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
                    self.session.close(stop=True)
                finally:
                    if self.pending_stop:  # a thread still runs: the claim stays with the session, not released under it
                        print(f"shutdown: still running after stop: {', '.join(self.pending_stop)}; the port claim is kept", file=sys.stderr,
                              flush=True)
                    else:
                        self._let_go_port()  # (the port is let go: its marker beside the calibration, and the note, core/owner.py; even if close raised)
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
            try:
                self._out(realframe.frame(self))
                fails = 0
            except Exception as e:  # a frame that cannot be made is not the machine's trouble: told, and given up if it stays so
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

    def _run(self, page, msg) -> str | None:
        """One command, its refusal (anything it raises: a bug is a refusal, not a dead thread) said to its page (none: nobody to tell).
        Returns the refusal's words, or None when it went."""
        try:
            realcmd.run(self, page, msg)
            return None
        except (ValueError, LinkError) as e:
            why = str(e)
        except Exception as e:
            why = f"{type(e).__name__}: {e}"
        if page is not None:
            self._out(realcmd.refused(msg, why, page))
        return why

    def _commands(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(0.5)
            self._wake.clear()
            while not self.inbox.empty() and not self._stop.is_set():
                epoch = self._stop_epoch  # (before the get: a Stop that lands after it is newer than this command, and may be ahead of its write)
                page, msg = self.inbox.get()
                if id(msg) in self._stopped_here:  # a Stop: run already, on its own thread
                    self._stopped_here.discard(id(msg))
                    continue
                self._run(page, msg)
                if self._stop_epoch != epoch and msg.get("type") == "power" and msg.get("action") != "stop":
                    # a Stop came while this power action was on its way out: it may have gone out after the Stop, so the Stop is said again
                    self._stop_soon(None, {"type": "power", "action": "stop"})
