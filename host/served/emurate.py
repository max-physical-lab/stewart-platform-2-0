"""A companion of RealLive for the emulated machine (host/served/reallive.py `companions`): the one that runs its link time below the rate asked
for (`Clock.k`, sim.timescale), for two reasons. `Clock.k` stays what was asked. A real machine's time is the world's: never touched; a paused
clock (sim.pause) is the user's.

Nobody uses it (#589): no lease holder, nothing running, and it still stepped the whole machine in real time, about a core on felix for a SIM hub
nobody had touched for 40 min. After IDLE_S s of that the scale drops to IDLE_K, and is `k` again as soon as anything is not idle: a claim, a
drive on, a mode running, a recording.

The emulator cannot keep up (#653): asked to run faster than it can, its world lags, link time is held at it (host/base/clock.py AHEAD) and then
moves only in the emulator's steps: every camera frame is stamped AHEAD early and ticks wake a whole period late. Measured 12-13 (16-core Linux,
camera on, the emulator at 0.26 of real time): asked 1.0 or 0.5 it was held at every tick and a balance trial's ticks ran over 4.8 % and 2.7 %;
asked 0.25, never held, 0.01 %. So a scale the link is held at drops to HEADROOM of what the emulator says it can run (Clock.capacity), and comes
back toward `k` as that rises. The world runs no slower for it: the emulator's speed set it already."""

from __future__ import annotations

import logging
import threading
import time

from hwc.ops import jsonlog
from host.session.basicmodes import at_rest

IDLE_S = 60.0  # s of the idle state before the clock slows
IDLE_K = 0.05  # link s per wall s while idle (a twentieth of the work; nothing moves); also the floor under a slow emulator's rate
POLL = 0.1  # s between looks: a claim on a slowed clock is answered within it (wall)
WINDOW = 5  # looks a judgement of the hold is made over (0.5 s)
HELD_SHARE = 0.5  # of a window's looks found held: the emulator is behind for good (a hiccup is one or none of them; only an emulator that stays AHEAD behind is found held look after look)
HEADROOM = 0.9  # of the emulator's capacity the link runs at (at 0.25 asked of 0.26 it was never held, 12-13)
STEP = 0.1  # the share a raise must gain to be made (the capacity reads a little differently every half second)
RESTING = (
    "off",
    "on",
    "stopped",
    "fault",
)  # the machine's states that go nowhere by themselves (not booting, enabling, clearing...)
_LOG = logging.getLogger("host.served.emurate")


def idle(live) -> bool:
    """Nobody uses the emulated machine: no lease holder, no mode, no script or recording, and it rests (a hub that
    nobody touched sits enabled and held as often as released, or dark and waiting for `power motor on`: both are the SIM's normal idle, #589; a claim
    brings the user's rate back at once, and the power-up's dwell then runs at it)."""
    s = live.session
    if (
        s.emulator is None
        or live.lease.holder is not None
        or live.started_by is not None
        or live.recs.recording is not None
    ):
        return False
    if not at_rest(s):
        return False
    st = s.status()
    return st.state in RESTING


class RateGovernor:
    def __init__(self, live, idle_s: float = IDLE_S, k: float = IDLE_K):
        self.live, self.idle_s, self.k = live, idle_s, k
        self.slowed = False  # the clock runs at IDLE_K by this thread's hand (and so it is the one to restore it)
        self._since: float | None = None  # monotonic s the idle state began
        self._held: list[bool] = []  # the window being looked over
        self._halt = threading.Event()
        self._thread = threading.Thread(target=self._run, name="emu-rate", daemon=True)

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
                clock.govern(clock.k)
            jsonlog.event(
                _LOG, logging.INFO, "emu_idle_end", f"emulated machine: link time back at the user's rate ({why})"
            )

    def look(self, now: float) -> None:
        """One look at the machine at monotonic time `now`."""
        live = self.live
        if live.session.emulator is None:
            return
        clock = live.session.clock
        if clock.scale <= 0:  # (sim.pause is the user's; its resume brings `k` back)
            self.slowed, self._since = False, None
            self._held.clear()
        elif self.slowed:
            if clock.scale != self.k:  # (the user set a rate meanwhile: theirs)
                self.slowed, self._since = False, None
            elif not idle(live):
                self._since = None
                self._restore("it is used")
        else:
            if not idle(live):
                self._since = None
            elif self._since is None:
                self._since = now
            if self._since is not None and now - self._since >= self.idle_s:
                clock.govern(self.k)
                self.slowed = True
                self._held.clear()
                jsonlog.event(
                    _LOG,
                    logging.INFO,
                    "emu_idle_begin",
                    f"emulated machine: idle for {self.idle_s:g} s, link time slowed to {self.k:g} of the wall's",
                )
            else:
                self._follow(clock)

    def _follow(self, clock) -> None:
        """The scale after a window of looks: down to what the emulator can run if the link was held, back up toward `k` as that rises."""
        self._held.append(clock.held())
        if len(self._held) < WINDOW:
            return
        held = sum(self._held) >= HELD_SHARE * len(self._held)
        self._held.clear()
        capacity = clock.capacity()
        if capacity is None:
            return
        scale, fits = clock.scale, max(HEADROOM * capacity, self.k)
        if held:
            to = min(
                clock.k, fits, max(HEADROOM * scale, self.k)
            )  # (held at `scale`: it cannot run that, whatever it says)
            if to >= scale:
                return
        else:
            to = min(clock.k, fits)
            if to <= scale or (to < clock.k and to < scale * (1 + STEP)):
                return
        clock.govern(to)
        jsonlog.event(
            _LOG,
            logging.INFO,
            "emu_rate",
            f"emulated machine: link time at {to:.3g} of the wall's (asked {clock.k:g}, the emulator runs {capacity:.3g})",
        )

    def _run(self) -> None:
        while not self._halt.wait(POLL):
            try:
                self.look(time.monotonic())
            except Exception as e:  # noqa: BLE001 -- a look that failed (a session swap, a clock file): said, tried again
                jsonlog.event(
                    _LOG,
                    logging.WARNING,
                    "emu_rate_look_failed",
                    f"emulated machine rate look failed: {type(e).__name__}: {e}",
                )
