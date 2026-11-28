"""The real (or emulated) machine as a hwc session: what the server's hub serves the pages (host/server.py `--machine emu|real:<dev>`).

One process owns the machine. This is the session the hub (hwc.serve.app) runs for it: the pages, scripts and agents are its clients;
everyone sees the same frames, and the lease says who commands (host/realcmd.py). It wraps host/realsession.Session (the link, the
host's tick loop on the wall clock, the power rules: not copied) and adds the threads a served session needs:

- frames: host/realframe.py's, FRAME_HZ a second, while a page watches;
- commands: the hub's loop never waits on the G474's reply (a power action takes up to REPLY_TIMEOUT), they run here, Release first
  (hwc.serve.inbox). Stop does not wait here at all: it runs on a thread of its own at once, so an Enable that is waiting for its reply
  never delays it; what was queued before a Stop is dropped by the inbox, as in the simulated session;
- watchdog (WATCH_HZ): a mode the page that started it no longer leads (it left, or another page took the lease) is replaced by Hold at
  the setpoint. Never a Release: the machine stays braked and holding (and the G474's own 250 ms, the link's loss and a killed server's
  close(stop=True) are behind it).

Every thread is guarded: one that dies of anything unforeseen ends the session (`_die`: a fatal error to the pages, the others stopped,
the drives told stop at once): a safety thread gone silently is the one failure this class must not have. The session never parks: the
G474 faults a host silent for 250 ms (host/realsession.py), so `RealGate` stays open whoever watches. A host that dies (host/realrun.py)
ends the session the same way; under `host.server` the process then exits 75 for launchd to restart (13 §A6: FATAL_EXIT)."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

import numpy as np
from hwc.serve.gate import Gate
from hwc.serve.inbox import Inbox

from . import hostframe, machsel, owner, realcmd, realframe, realmove, realrecord, realscripts
from .host import Hold
from .linkio import LinkError
from .policy import REAL_POLICY
from .realsession import Session, rig_of

WATCH_HZ = 20
FRAME_FAILS = 12  # frames that fail in a row before the session is given up (fatal)
FATAL_EXIT: Callable[[], None] | None = None  # the server's (host/server.py main): after a fatal session closed, the process exits for launchd (13 §A6)


class RealGate(Gate):
    """Open whoever watches: a machine that is driven cannot park. `watch` only records (the frame thread sends while watched)."""

    @property
    def open(self) -> bool:
        return True


class RealLive:
    def __init__(self, session: Session, spec: machsel.MachineSpec, rig: dict, emit, lease, ratio: float,
                 scripts: dict | None = None):
        self.session, self.spec, self.rig, self._out, self.lease, self.ratio = session, spec, rig, emit, lease, ratio
        self.scripts = realscripts.REGISTRY if scripts is None else scripts  # name -> what hostframe.machine_hello reads (`.label`)
        self.completed = 0.0  # the largest script scale run to its end in this session (realscripts.max_scale)
        self.recording: realrecord.Recording | None = None  # the tap on the host while a recorded script runs (under runner.lock)
        self.gate, self.still, self.fatal = RealGate(watched=False), None, False
        self.inbox = Inbox(REAL_POLICY)
        self.joints = None  # the last solvable pose's joints
        self.late_frames = 0  # frames whose slot had already passed when they were made (the schedule restarts from now: none is made up)
        self.started_by = None  # the page whose lease a non-Hold mode runs under (the watchdog's); read and written under runner.lock
        self._stop, self._wake = threading.Event(), threading.Event()
        self._stopped_here: set = set()  # Stops run on their own thread, still waiting in the inbox (ids): the command thread skips them
        self._closing, self._closed, self._stops = threading.Lock(), False, threading.Lock()  # _stops: the Stop thread's (one at a time)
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
            if is_stop := REAL_POLICY.key(msg) == ("power", "stop"):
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

    def _stop_soon(self, page, msg) -> None:
        """A Stop on a thread of its own, at once. While one is waiting for its REPLY (up to REPLY_TIMEOUT) the next ones wait for the run
        after it, all together: a burst of Stops is two sends at most, and each of its pages is told the answer that run got."""
        with self._stops:
            self._stop_waiting.append((page, msg))
            if self._stopping:
                return
            self._stopping = True
        threading.Thread(target=self._guarded(self._stop_loop, "stop"), name="real-stop", daemon=True).start()

    def _stop_loop(self) -> None:
        while True:
            with self._stops:
                batch, self._stop_waiting = self._stop_waiting, []
                if not batch:
                    self._stopping = False
                    return
            why = self._run(*batch[0])  # one send for the batch; the page of each other Stop is told what this one was (nothing: it went)
            for page, msg in batch[1:]:
                if why is not None and page is not None:
                    self._out(realcmd.refused(msg, why, page))

    # ---- who drives ----
    def driver(self):
        return self.lease.holder

    def drive(self, page, mode, recording: realrecord.Recording | None = None, since=None, epoch: int | None = None) -> None:
        """A mode the page `page` started (a script): the host's from now, under that page's lease; `recording` taps the host from the same tick.
        `since` (a certified start: the setpoint it was certified from) has what the certification (up to 2·policy.CERTIFY_S s) assumed looked at again
        under the tick's lock, ValueError if not: the machine still on, the lease still the page's, no script running, the setpoint where it was;
        `epoch` (the Stop count taken before certifying): no Stop since, even one followed by an Enable (DV6)."""
        with self.session.runner.lock:
            h = self.session.host
            if epoch is not None and epoch != self._stop_epoch:
                raise ValueError("not run: a Stop came while it was certified")
            if since is not None:
                self.session.require_on()
                if page is not None and self.lease.holder != page:
                    raise ValueError("not run: the lease moved on while it was certified")
                if isinstance(h.mode, realscripts.Run) or not np.allclose(h.setpoint, since):
                    raise ValueError("not run: the machine moved while it was certified")
            if recording is not None:
                recording.attach(h, self.session.machine, self.session.runner)
            h.mode, self.started_by, self.recording = mode, page, recording

    def hold(self, why: str | None = None, keep_label: bool = False) -> None:
        """The host holds where it is (never a Release); with `why` (the watchdog's) it is logged and told to the pages. `keep_label`:
        the mode's label stays (a script or move that ended, or was stopped: still Script or Move, D9), else idle."""
        s = self.session
        with s.runner.lock:
            m = s.host.mode
            done = isinstance(m, realscripts.Run) and m.over(s.host.t)
            if done and isinstance(m, realscripts.Run):
                self.completed = max(self.completed, m.scale)
            s.host.mode, self.started_by = Hold(s.host.setpoint), None
            rec, self.recording = self.recording, None
            if rec is not None:
                rec.detach()  # (under the tick's lock: no tick is half through the tap)
        if not keep_label:
            s.mode = "hold"
        if rec is not None:
            realrecord.save_soon(self, rec, "done" if done else why or "stopped")
        if why is not None:
            s.log.add("watchdog_hold", why=why)
            self._out({"type": "error", "message": f"holding: {why}"})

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
        self._out({"type": "error", "message": f"{message}. Restart the server", "fatal": True})
        self._out({"type": "fatal", "why": message})  # (13 §A6: the server exits once the drives are told stop; launchd restarts it)
        self._stop.set()
        self._wake.set()
        threading.Thread(target=self._shutdown, name="real-close", daemon=True).start()  # (off this thread: it ends now, the hub sees a dead session)

    def _shutdown(self) -> None:
        """The link closed once: the tick loop stopped, the drives told stop (braked and holding, never released), the port let go."""
        with self._closing:
            if self._closed:
                return
            self._closed = True
            self.session.close(stop=True)
            owner.release()  # (host/owner.py: the port is let go)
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

    def _watch(self) -> None:
        h = self.session.host
        while not self._stop.wait(1 / WATCH_HZ):
            try:
                with self.session.runner.lock:
                    by = self.started_by
                    lost = by is not None and self.lease.holder != by and not isinstance(h.mode, Hold)
                    m = h.mode
                    running = isinstance(m, (realscripts.Run, realmove.Go))
                    over = (running and m.over(h.t)) or (self.recording is not None and not running)  # (or the host dropped it: the machine left `on`)
                if lost:
                    self.hold(f"page #{by} no longer leads (the lease is {self.lease.holder})")
                elif over:  # a script that has run its length: held at home, the recording (if any) written
                    self.hold(keep_label=True)
            except Exception as e:  # the check failed: the safe side, a Hold, and told; the thread goes on
                self._out({"type": "error", "message": f"watchdog: {type(e).__name__}: {e}"})
                self.hold(f"the watchdog failed ({type(e).__name__}): holding")


def build(spec: machsel.MachineSpec, scale: float, log_path, emit, lease) -> RealLive:
    """The session, not started: the calibration gate and the link (MachineRefused / LinkError say why not), the twin's facts the
    frames and Balance need, the drive's ratio; Session.open returns once the G474 is ready (its reads valid, its clock fitted: not
    ready within its ready_timeout: refused). Slow (seconds):
    hwc.serve runs it in an executor."""
    from balance.params import drive  # noqa: PLC0415
    from balance.servo import load  # noqa: PLC0415

    s = Session.open(spec, scale if spec.kind == "emu" else 1.0, log_path=log_path)
    try:
        if spec.device is not None:  # the G474's port: who holds it, for the next opener's words (host/owner.py; the lock is the port's)
            owner.claim(spec.device, f"host.server {spec}")
        rig = rig_of()
        live = RealLive(s, spec, rig, emit, lease, drive(rig, load()[1]["j0"])["ratio"])
        hostframe.drawn(s.ready()[0]).target([0, 0, 0, 0, 0, 0])  # its IK kernels loaded now, not by the first frame
    except BaseException:
        s.close()
        owner.release()
        raise
    return live
