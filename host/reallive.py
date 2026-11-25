"""The real (or emulated) machine as a hwc session: what the server's hub serves the pages (host/server.py `--machine emu|real:<dev>`).

One process owns the machine. This is the session the hub (hwc.serve.app) runs for it: the pages, scripts and agents are its clients;
everyone sees the same frames, and the lease says who commands (host/realcmd.py). It wraps host/realsession.Session (the link, the
host's tick loop on the wall clock, the power rules: not copied) and adds the three threads a served session needs:

- frames: host/realframe.py's, FRAME_HZ a second, while a page watches;
- commands: the hub's loop never waits on the G474's reply (a power action takes up to REPLY_TIMEOUT), they run here, Stop and Release first
  (hwc.serve.inbox);
- watchdog (WATCH_HZ): a mode the page that started it no longer leads (it left, or another page took the lease) is replaced by Hold at
  the setpoint. Never a Release: the machine stays braked and holding (and the G474's own 250 ms, the link's loss and a killed server's
  close(stop=True) are behind it).

The session never parks: the G474 faults a host that is silent for 250 ms (host/realsession.py), so `RealGate` stays open whoever watches.
A host that dies (host/realrun.py) ends the session with a fatal error and is not rebuilt by itself (`build` refuses until the server restarts)."""

from __future__ import annotations

import threading
import time

from hwc.serve.gate import Gate
from hwc.serve.inbox import Inbox

from . import hostframe, machsel, realcmd, realframe
from .host import Hold
from .linkio import LinkError
from .policy import REAL_POLICY
from .realsession import Session, rig_of

WATCH_HZ = 20
SETTLE = 5.0  # link s a build waits for the G474's first status (its clock mapped) before the pages are told it is there
FRAME_FAILS = 20  # frames that fail in a row before the session is given up (fatal)


class RealGate(Gate):
    """Open whoever watches: a machine that is driven cannot park. `watch` only records (the frame thread sends while watched)."""

    @property
    def open(self) -> bool:
        return True


class RealLive:
    def __init__(self, session: Session, spec: machsel.MachineSpec, rig: dict, emit, lease, scripts: dict | None = None):
        self.session, self.spec, self.rig, self._out, self.lease = session, spec, rig, emit, lease
        self.scripts = scripts or {}  # name -> what hostframe.machine_hello reads (`.label`); none yet
        self.gate, self.still, self.fatal = RealGate(watched=False), None, False
        self.inbox = Inbox(REAL_POLICY)
        self.joints = None  # the last solvable pose's joints
        self.started_by = None  # the page whose lease a non-Hold mode runs under (the watchdog's)
        self._stop, self._wake = threading.Event(), threading.Event()
        self.thread = threading.Thread(target=self._frames, name="real-frames", daemon=True)  # the session is as alive as this
        self._others = [threading.Thread(target=self._commands, name="real-commands", daemon=True),
                        threading.Thread(target=self._watch, name="real-watch", daemon=True)]

    # ---- hwc.serve.app.Session ----
    def hello(self) -> dict:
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
            if t.is_alive():
                t.join(3.0)
        self.session.close(stop=True)

    def command(self, msg, page=None) -> bool:
        """A page's command: whether the session took it (the lease's: hwc.serve.lease). A claim is taken and nothing more."""
        verdict = realcmd.admit(self, msg, page)
        if verdict is True:
            for p, m, why in self.inbox.put(page, msg):
                self._out(realcmd.refused(m, why, p))
            self._wake.set()
        return bool(verdict)

    # ---- who drives ----
    def driver(self):
        return self.lease.holder

    def drive(self, page, mode) -> None:
        """A mode the page `page` started (a script, a recording's): the host's from now, under that page's lease."""
        with self.session.runner.lock:
            self.session.host.mode, self.started_by = mode, page

    def _hold(self, why: str) -> None:
        s = self.session
        with s.runner.lock:
            s.host.mode, self.started_by = Hold(s.host.setpoint), None
        s.mode = "hold"
        s.log.add("watchdog_hold", why=why)
        self._out({"type": "error", "message": f"holding: {why}"})

    # ---- threads ----
    def _frames(self) -> None:
        period, nxt, fails = 1 / realframe.FRAME_HZ, time.monotonic(), 0
        while not self._stop.is_set():
            nxt += period
            if self._stop.wait(max(0.0, nxt - time.monotonic())):
                return
            if (why := self.session.runner.failed) is not None:  # the host died (its drives were told stop)
                self.fatal = True
                self._out({"type": "error", "message": f"the host died: {why}. Restart the server", "fatal": True})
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
                    self.fatal = True
                    self._out({"type": "error", "message": f"frames fail: {type(e).__name__}: {e}", "fatal": True})
                    return
            nxt = max(nxt, time.monotonic() - period)  # a slow frame is not made up with a burst

    def _commands(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(0.5)
            self._wake.clear()
            while not self.inbox.empty() and not self._stop.is_set():
                page, msg = self.inbox.get()
                try:
                    realcmd.run(self, page, msg)
                except (ValueError, LinkError) as e:
                    self._out(realcmd.refused(msg, str(e), page))

    def _watch(self) -> None:
        h = self.session.host
        while not self._stop.wait(1 / WATCH_HZ):
            if self.started_by is not None and self.lease.holder != self.started_by and not isinstance(h.mode, Hold):
                self._hold(f"page #{self.started_by} no longer leads (the lease is {self.lease.holder})")


def build(spec: machsel.MachineSpec, scale: float, log_path, emit, lease) -> RealLive:
    """The session, not started: the calibration gate and the link (MachineRefused / LinkError say why not), the twin's facts the
    frames and Balance need, and the G474's clock mapped. Slow (seconds): hwc.serve runs it in an executor."""
    s = Session.open(spec, scale if spec.kind == "emu" else 1.0, log_path=log_path)
    try:
        end = s.clock.now() + SETTLE
        while s.host.enc is None and s.clock.now() < end and s.runner.failed is None:
            s.clock.sleep(0.02)
        live = RealLive(s, spec, rig_of(), emit, lease)
        hostframe.drawn(s.ready()[0]).target([0, 0, 0, 0, 0, 0])  # its IK kernels loaded now, not by the first frame
    except BaseException:
        s.close()
        raise
    return live
