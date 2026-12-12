"""A companion of RealLive for the emulated machine (host/served/reallive.py `companions`): its link time runs slowly while nobody is using it.

An emulated hub with no lease holder, nothing running still stepped the whole machine in real time: the emulator's physics plus the
firmware's bus traffic cost about a core on felix for a SIM hub that nobody had touched for 40 min (#589; measured by cProfile of the idle emulator: the
physics step is two thirds of its CPU, the rest the world's bus events). Nothing observable happens in that state, so its time need not run at the user's
rate: after IDLE_S s of it the link clock's scale drops to IDLE_K (host/link/linkio.py Clock.set_scale: the emulator and the hub's loops read the same file
and both slow down), and the user's own rate (sim.timescale) is back as soon as anything is not idle: a claim, a drive on, a mode running, a recording.
A paused clock (sim.pause) or a rate the user set meanwhile is theirs: not touched. A real machine's time is the world's: never."""

from __future__ import annotations

import logging
import threading

from host import jsonlog

IDLE_S = 60.0  # s of the idle state before the clock slows
IDLE_K = 0.05  # link s per wall s while idle (a twentieth of the work; nothing moves)
POLL = 1.0  # s between looks while running at the user's rate
WAKE_POLL = 0.1  # s between looks while slowed: a claim is answered within it (wall)
RESTING = ("off", "on", "stopped", "fault")  # the machine's states that go nowhere by themselves (not booting, enabling, clearing...)
_LOG = logging.getLogger("host.served.emuidle")


def idle(live) -> bool:
    """Nobody uses the emulated machine: no lease holder, no mode, no script or recording, and it rests (a hub that
    nobody touched sits enabled and held as often as released, or dark and waiting for `power motor on`: both are the SIM's normal idle, #589; a claim
    brings the user's rate back at once, and the power-up's dwell then runs at it)."""
    s = live.session
    if s.emulator is None or live.lease.holder is not None or live.started_by is not None or live.recording is not None:
        return False
    if s.mode != "idle":
        return False
    st = s.status()
    return st.state in RESTING


class IdleThrottle:
    def __init__(self, live, idle_s: float = IDLE_S, k: float = IDLE_K):
        self.live, self.idle_s, self.k = live, idle_s, k
        self.slowed = False  # this thread slowed the clock (and so is the one to restore it)
        self.rate = 1.0  # the user's rate before it did (Clock.set_scale keeps the last positive scale as `k`, its own too)
        self._since: float | None = None  # monotonic s the idle state began
        self._halt = threading.Event()
        self._thread = threading.Thread(target=self._run, name="emu-idle", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def join(self, timeout: float | None = None) -> None:
        self._thread.join(timeout)

    def stop(self) -> None:
        self._halt.set()
        if self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(2.0)
        self._restore("the hub stops")

    def _restore(self, why: str) -> None:
        if self.slowed:
            self.slowed = False
            clock = self.live.session.clock
            if clock.scale > 0:  # (a pause the user set while it was slowed stays)
                clock.set_scale(self.rate)
            jsonlog.event(_LOG, logging.INFO, "emu_idle_end", f"emulated machine: link time back at the user's rate ({why})")

    def look(self, now: float) -> None:
        """One look at the machine at monotonic time `now`."""
        live = self.live
        clock = live.session.clock
        if self.slowed:
            if not idle(live) or clock.scale != self.k:  # (used, or the user changed the rate or paused: theirs)
                self._since = None
                if clock.scale == self.k:
                    self._restore("it is used")
                else:
                    self.slowed = False
            return
        if clock.scale <= 0 or not idle(live):
            self._since = None
            return
        if self._since is None:
            self._since = now
        elif now - self._since >= self.idle_s:
            self.rate = clock.scale
            clock.set_scale(self.k)
            self.slowed = True
            jsonlog.event(_LOG, logging.INFO, "emu_idle_begin", f"emulated machine: idle for {self.idle_s:g} s, link time slowed to {self.k:g} of the wall's")

    def _run(self) -> None:
        import time

        while not self._halt.wait(WAKE_POLL if self.slowed else POLL):
            try:
                self.look(time.monotonic())
            except Exception as e:  # noqa: BLE001 -- a look that failed (a session swap, a clock file): said, tried again
                jsonlog.event(_LOG, logging.WARNING, "emu_idle_look_failed", f"emulated machine idle look failed: {type(e).__name__}: {e}")
