"""Legacy Python wall-clock tick runner for AbsentMachine and unit/emu tests (real hardware uses Rust `sp2-daemon` via `rtrun.py`)."""

from __future__ import annotations

import sys
import threading
import time
from typing import TYPE_CHECKING, Callable, Protocol, runtime_checkable

import numpy as np

from host.base import heap
from host.base.stallctx import Snapshot
from host.base.stallwatch import PERIOD as WATCH_PERIOD, StallWatch
from host.base.threadguard import guarded
from host.machine.machine import ServedMachine
from host.machine.realmachine import RealMachine
from ..safety.accel import A_LIM, AccelGuard, GuardTrip
from host.session.host import Hold, Host
from host.session.switch import SourceSwitch
from host.base.fwcfg import const
from host.base.clock import Clock
from host.base.linkvocab import LinkError
from .loopstats import LoopStats
from .realsensor import poll_sensor
from host.base.rate import HOST_HZ
from host.link import wire

if TYPE_CHECKING:
    from host.tapes.runlog import SentLog

KEEP, LATE_BY = 8192, ("lock", "work", "wake")
JUMP = np.radians(2.0)
FW_HOLD = const("HOLD")
ENABLE_GAP = np.radians(3.0)


def tick_thread_qos() -> None:
    """Retired: real-time thread QoS is owned by Rust `sp2-daemon` (`rtcore/crates/sp2-daemon/src/os_rt.rs`)."""


def tick_thread_time_constraint(period: float, computation: float, constraint: float) -> None:
    """Retired: real-time Mach time-constraint policy is owned by Rust `sp2-daemon`."""
    del period, computation, constraint


STEP_NOTE = 0.5  # a guard reading over this share of the cap is logged with its source (`cmd_step`, #384)


SLICE = 0.05  # wall s: the longest sleep of the tick's wait (a new clock scale or a stop is seen within it)
IDLE_PERIOD = 0.02  # link s between ticks while resting: 12x inside FW_USB_QUIET (0.25 s), though the G474 asks nothing of a host while off
IDLE_WATCH = 0.02  # s between the stall watch's looks while resting: still sees a stall of STALL_S


def unpowered(st) -> bool:
    """The drives hold nothing and the G474 takes no TARGET: released ("off"), or a fault with every drive off (the motor supply cut)."""
    return st.state == "off" or (st.state == "fault" and all(d == "off" for d in st.drives))


@runtime_checkable
class StepSource(Protocol):
    """A host that says where its command came from (host/session/host.py Host, #384): the trim it adds, the last tick's command source and
    its power. A rig's own host (host/cranklevel/rigengine.py Engine, attached in its place) has none: its cmd_step rows carry None."""

    trim: np.ndarray | None
    path: str
    power: str


@runtime_checkable
class SwitchSource(Protocol):
    """A host with a source switch (host/session/host.py Host): a rig's own host (the crank Engine) has none."""

    switch: SourceSwitch


class RealRunner:
    def __init__(self, host: Host, machine: ServedMachine, clock: Clock, rate: float = HOST_HZ, log=None, sensor=None):
        """sensor: the camera on the tick (host/served/realsensor.py RealSensor; None: no camera), its frames in before each tick."""
        self.host = host
        self.machine = machine
        self.clock = clock
        self.rate = rate
        self.log = log
        self.sensor = sensor
        self.doubt: Callable[[str | None], None] = (
            lambda why: None
        )  # the keeper's trip seam (host/safety/lastpose.py trip_driven): why=None raises GuardTrip when a leg's turn went unknown under drive
        self.sensor_fault: str | None = None  # the camera's first fault: kept; the host holds at once (_look)
        self.lock = threading.RLock()
        self.next = clock.now()  # link s of the next tick
        self.ticks = self.overruns = self.skipped = 0
        self.late_by: dict[str, int] = dict.fromkeys(
            LATE_BY, 0
        )  # the overruns, by what held the tick before (`late_cause`)
        self.late = np.zeros(KEEP)
        self.idle = False  # the last tick found the machine resting (`resting`): the next one is IDLE_PERIOD away
        self.wake = threading.Event()  # set by the link as an Enable goes out: the idle wait ends there
        self.period = LoopStats(
            rate
        )  # the period between ticks (the one timing model: mark/window for a run, summary for the whole life)
        self.failed: str | None = None
        self.tripped: str | None = None  # the last guard trip's why (`_trip`): kept until the drives are on again
        self.trips = 0  # guard trips in this runner's life
        self.trips_held = 0  # of which the session's watchdog has held on (host/served/realhold.py _new_trip)
        self._halt = (
            False  # a trip's stop is sent and the G474 still says `on`: nothing is sent until it says otherwise
        )
        self._sent: np.ndarray | None = (
            None  # the last angles sent while the drives were on (the jump guard's reference)
        )
        self._sent_t = 0.0  # and the link time they were sent at
        self._in_hold = (
            False  # the G474's host-silence hold is live and the host has been left holding (`_board_hold`, SC3 #1199)
        )
        self._rebased = 0  # the host's `rebased` (host/cranklevel/rigengine.py) the guard last saw
        self._trim_deg: np.ndarray | None = (
            None  # the host's trim at the last tick (deg): its step goes into `cmd_step`
        )
        self._switches = 0  # the host's source switches (host/session/switch.py) already logged
        self.roles_of: object | None = None  # the host the two protocol checks below were made on (attach replaces it)
        self._is_switch = self._is_step = False
        self.accel = (
            AccelGuard()
        )  # X68: the commanded crank's acceleration while the drives are on (host/safety/accel.py)
        self.sent_log: SentLog | None = (
            None  # while a recording runs: (link s, crank angles sent) per tick (host/served/realrecord.py ServedRecording)
        )
        self._stop = threading.Event()
        self.thread: threading.Thread | None = None
        self.stalls = StallWatch(
            self._stalled, snapshot=Snapshot(self._stalled).take
        )  # run gaps (#342) and silences (#945): who held it, or was it run
        self.beat_at: float | None = (
            None  # perf_counter of the tick thread's last turn (the stall watch's, as link.beat_at)
        )

    def attach(self, host) -> None:
        """The one tick's host from now on (the platform's Host, or a rig's own host object with the same `tick(t, status)`, `frame`, `mode`
        and `setpoint`): a running runner is stopped and started again on it, so the old host is never ticked after the new one is set."""
        running = self.thread is not None and self.thread.is_alive()
        if running:
            self.stop()
        self.host = host
        self._stop.clear()
        if running:
            self.start()

    def start(self) -> None:
        sys.setswitchinterval(
            1e-4
        )  # the reader and the tick get the GIL within 0.1 ms of a frame, not 5 (the planner and the wall are threads here: 800 Hz p99.9 0.47 -> 0.38 ms beside a busy walk, not 0.5 ms)
        # (no gc.freeze here: the process's heap is frozen once, before its first session, host/base/heap.py; a freeze per start froze
        # each session's cycles for good, #398)
        self.next = self.clock.now() + 1 / self.rate
        self.thread = threading.Thread(target=guarded(self.loop, self._died), name="host-tick", daemon=True)
        self.thread.start()
        self.stalls.beats = {"host-tick": lambda: self.beat_at}
        if (link := self.machine.link) is not None:
            self.stalls.beats.update(link.beats())
            link.wake_tick = self.wake.set
        self._pace(False)
        self.stalls.start()
        if self.log is not None:  # (the link-stall metric's evidence that the watch ran: host/analysis/linkstall.py)
            self.log.add("stall_watch", who="python")

    def stop(self) -> None:
        self._stop.set()
        self.stalls.stop()
        if self.thread is not None:
            self.thread.join(2.0)
        self._pace(False)
        heap.powered(False)

    def _stalled(self, **fields) -> None:
        if self.log is not None:
            self.log.add(
                "stall_context" if "context" in fields else "thread_stall" if "thread" in fields else "process_stall",
                **fields,
            )

    @staticmethod
    def late_cause(waited: float, worked: float, period: float) -> str:
        """Why a tick started a period late, from the tick before it: it ran past the period, mostly waiting for the lock (a command,
        a plan: "lock") or computing ("work"); or it did not, and the loop was not woken or not run in time ("wake": another
        thread held the interpreter, or the OS)."""
        if waited + worked < period:
            return "wake"
        return "lock" if waited >= worked else "work"

    def wait_until(self, t: float) -> None:
        c = self.clock
        while (now := c.now()) < t and not self._stop.is_set():
            self.beat_at = time.perf_counter()
            if not self.idle:
                time.sleep(min(c.wall(t - now), SLICE))
            elif self.wake.wait(min(c.wall(t - now), SLICE)):
                self.wake.clear()
                self.next = c.now()
                return

    def resting(self, st) -> bool:
        """Nothing can move and nothing is being written down: the drives are unpowered by both words (`st` and the G474's own), no Enable is on its
        way, no recording takes the ticks, and the host's mode is a Hold (a rig's own host has none, and stays at full rate)."""
        link, m = self.machine.link, self.machine.msg
        return (
            unpowered(st)
            and (m is None or unpowered(m.status))
            and (link is None or link.enable_seq is None)
            and self.sent_log is None
            and isinstance(self.host.mode, Hold)
        )

    def _pace(self, idle: bool) -> None:
        """The tick, the link reader and the stall watch at their resting rates, or all at full."""
        self.idle = idle
        self.stalls.period = IDLE_WATCH if idle else WATCH_PERIOD
        if (link := self.machine.link) is not None:
            link.idle = idle

    def loop(self) -> None:
        """The tick thread's body (start() runs it)."""
        tick_thread_qos()
        tick_thread_time_constraint(1 / self.rate, 0.5 / self.rate, 1 / self.rate)
        period = step = 1 / self.rate  # `step`: the interval the coming tick was scheduled by
        prev: float | None = None
        waited = worked = 0.0  # link s the last tick waited for the lock, and ran under it
        while not self._stop.is_set():
            self.wait_until(self.next)
            if self._stop.is_set():  # (stopped in the wait: no tick after stop)
                break
            self.beat_at = time.perf_counter()
            now = self.clock.now()
            full = (
                step == period
            )  # (not a resting interval, nor one a wake cut: the period statistics and overruns are of the full rate)
            if prev is not None and full:
                self.period.observe(now - prev)
            prev = now
            if (
                why := self.machine.reader_failed
            ) is not None:  # the link's reader thread died (host/machine/realmachine.py): nothing to tick through
                raise RuntimeError(why)
            with self.lock:
                got = wire.tag_time(
                    self.clock.now()
                )  # the tick's time is this one (on the tag's µs grid: #1433), taken with the lock: the status is read after it, so no STATUS is newer than the
                try:  # tick that handles it (`now` above is the schedule's and the period's; a tick that waited for the lock stamped its STATUS early
                    self.tick(
                        got
                    )  # by the wait, which pulled the clock fit's uplink minimum that far below the truth for minutes: #782)
                except GuardTrip as e:
                    self._trip(e)
            done = self.clock.now()
            self.late[self.ticks % KEEP] = now - self.next
            self.ticks += 1
            behind = now - self.next >= step  # a whole step late: restart the schedule from now
            if full and behind:
                self.overruns += 1
                self.late_by[self.late_cause(waited, worked, period)] += 1
            step = IDLE_PERIOD if self.idle else period
            self.next = now + step if behind else self.next + step
            waited, worked = got - now, done - got

    def tick(self, t: float) -> None:
        """One tick at link time t (the loop's step, taken under `lock`): the status in, the host's angles judged and sent."""
        try:
            st = self.machine.status()
        except LinkError:
            self.skipped += 1
            return
        self._require_fresh_reads(st)
        heap.powered(
            st.state in ("enabling", "on") or self._said(st) in ("enabling", "on")
        )  # (either word: a stale link reads `fault` while they follow)
        self._pace(self.resting(st))
        if (sensor := self.sensor) is not None:
            poll_sensor(self, sensor)
        self.doubt(None)
        held = self._board_hold()
        q = self.host.tick(t, st)
        if self._withheld(st, held):
            return
        if (
            st.state == "on"
        ):  # the drives follow: a jump is told to nothing (2026-11-27: Enable, each crank 9° at once, the rods torn apart)
            if self._sent is None:  # on again (after a trip: its fault is cleared by this Enable)
                self.tripped = None
            ref, what = (self._sent, "the last tick's") if self._sent is not None else (st.q, "the drives' read")
            gap = np.abs(np.asarray(q, float) - ref).max()
            ticks = (
                min(max(1.0, (t - self._sent_t) * self.rate), FW_HOLD * self.rate) if self._sent is not None else 1.0
            )
            if not gap <= (
                JUMP * ticks if self._sent is not None else ENABLE_GAP
            ):  # (not `>`: a NaN gap is no jump by that, and a non-finite angle must be told to nothing)
                raise GuardTrip(
                    f"the host's angles jumped {np.degrees(gap):.1f}° (or is not finite) from {what} angles in {ticks:.1f} ticks: told to "
                    f"nothing (deg: sent {np.degrees(q).round(2).tolist()}, {what} {np.degrees(ref).round(2).tolist()}; "
                    f"source: {self.host.path if isinstance(self.host, StepSource) else None})"
                )
            self._sent, self._sent_t = np.asarray(q, float).copy(), t
            if (
                n := self.host.rebased
            ) != self._rebased:  # the host let go of its command (a stop, a release): it sends the
                self._rebased = n  # reads, a step the jump check above bounds; the guard's velocity reference starts again from them
                self.accel.reset()
            self.note_switch()
            try:
                self.accel.push(
                    t, q
                )  # raises past the cap: a trip (`_trip`: the drives told to stop), not a smoothed angle
            finally:
                self.note_step(t, q)
        elif self._said(st) != "on":  # the G474 says its drives do not follow: the next Enable starts over
            self._sent = None  # (a host-side stale status, its own stall past LINK_TIMEOUT, reads `fault` while the G474 still plays: kept,
            self.accel.reset()  # 12-05 c1205g; a real loss writes `stop` (host/link/linksup.py _lose), so a STATUS says so before any Enable)
        self.machine.send(q, t)
        if self.sent_log is not None:
            self.sent_log.append((t, np.array(q, float)))

    def _board_hold(self) -> bool:
        """SC3 (#1199): a host-silence hold the G474 reports abandons the motion under way. The host is left holding where the encoders say the
        platform stands (the watchdog ends the run and says why: host/served/realhold.py `broken`), and nothing is sent: the G474 refuses
        TARGETs until a MOTION. A Hold is no motion; any other mode is a motion asked for after the hold began, and its explicit request ends
        the hold. True: the hold stands."""
        if self.machine.motion_hold() is None:
            self._in_hold = False
            return False
        host = self.host
        if isinstance(host.mode, Hold):
            self._in_hold = True
            return True
        if not self._in_hold:  # the hold has just begun: the motion under way is abandoned
            self._in_hold = True
            host.mode = Hold(host.measured(), host.mode.label)
            if self.log is not None:
                self.log.add("motion_abandoned", why="the G474 holds after a host silence; a new motion ends it")
            return True
        try:
            self.machine.resume_motion()
        except (
            LinkError,
            ValueError,
        ) as e:  # the hold stands, and the motion asked is abandoned too (asked once, not per tick)
            host.mode = Hold(host.measured(), "idle")
            if self.log is not None:
                self.log.add("motion_refused", why=str(e))
            return True
        self._in_hold = False
        return False

    def _withheld(self, st, held: bool) -> bool:
        """Nothing is sent this tick: the G474 holds after a host silence (`held`: it refuses TARGETs, and the next one after the hold is
        judged from the drives' read), or a trip's stop is on its way (`_halting`)."""
        if held:
            self._sent = None
            self.accel.reset()
            return True
        return self._halting(st)

    def _require_fresh_reads(self, st) -> None:
        if self._halt or self._said(st) != "on":
            return
        if isinstance(self.machine, RealMachine) and self.machine.link is not None:
            if why := self.machine.motion_read_refusal():
                raise GuardTrip(why)

    def _said(self, st) -> str:
        """The drives' state in the G474's own latest word, not `st`'s: a stale or lost link reads `fault` there while they may still follow."""
        m = self.machine.msg
        return st.state if m is None else m.status.state

    def _halting(self, st) -> bool:
        """A trip's stop on its way: nothing is sent while the G474 itself still says `on` (it plays out FW_HOLD and holds; a stop it did not
        hear: past 250 ms it reports host_quiet and holds at the measured pose, never letting go by itself)."""
        if not self._halt:
            return False
        if self._said(st) == "on":
            return True
        self._halt = False
        return False

    def roles(self) -> tuple[bool, bool]:
        """(the host has a source switch, the host names its command's source), decided once per host: isinstance on a runtime-checkable
        Protocol inspects every member each call (µs, twice a tick); a host's attributes are set in its __init__, so the answer does not change."""
        host = self.host
        if host is not self.roles_of:
            self.roles_of, self._is_switch, self._is_step = (
                host,
                isinstance(host, SwitchSource),
                isinstance(host, StepSource),
            )
        return self._is_switch, self._is_step

    def note_switch(self) -> None:
        host: object = self.host
        if not self.roles()[0]:
            return
        sw = host.switch
        if sw.switches == self._switches:
            return
        self._switches = sw.switches
        if self.log is not None and sw.seen is not None:
            self.log.add("source_switch", **sw.seen)

    def note_step(self, t: float, q) -> None:
        a, host = self.accel.a, self.host
        src = host if self.roles()[1] else None
        trim = None if src is None or src.trim is None else np.degrees(np.asarray(src.trim, float))
        dtrim, self._trim_deg = (None if trim is None or self._trim_deg is None else trim - self._trim_deg), trim
        if a is None or self.log is None or not a.max() > STEP_NOTE * A_LIM:
            return
        leg = int(np.argmax(a))
        self.log.add(
            "cmd_step",
            t=t,
            leg=leg,
            a=round(float(a[leg]), 1),
            dq_deg=np.round(self.accel.dq, 5).tolist(),
            dt_ms=round(self.accel.dt * 1e3, 3),
            dt_prev_ms=round(self.accel.dt_prev * 1e3, 3),
            path=None if src is None else src.path,
            state=None if src is None else src.power,
            dtrim_deg=None if dtrim is None else np.round(dtrim, 5).tolist(),
            mode=type(self.host.mode).__name__,
        )

    def set_recording(self, sent_log, _tape_rec=None) -> tuple[int, int, int, dict]:
        self.sent_log = sent_log
        return self.mark()  # (under the tick's lock, as the tap's switch: no tick between, #1528)

    def _trip(self, e: GuardTrip) -> None:
        self.tripped, self.trips, self._halt, self._sent = str(e), self.trips + 1, True, None
        self.accel.reset()
        if self.host.mode is not None:
            self.host.mode = Hold(self.host.setpoint)
        stop_failed = None
        try:
            self.machine.power("stop")
        except (ValueError, LinkError) as err:
            stop_failed = f"{type(err).__name__}: {err}"
        if self.log is not None:
            self.log.add("guard_trip", why=self.tripped, n=self.trips, stop_failed=stop_failed)

    def _died(self, e: BaseException) -> None:
        self.failed = f"{type(e).__name__}: {e}"
        if self.log is not None:
            self.log.add("host_died", why=self.failed)
        try:
            self.machine.power("stop")
        except (ValueError, LinkError):
            pass

    def mark(self) -> tuple[int, int, int, dict]:
        return self.ticks, self.overruns, self.skipped, dict(self.late_by)

    def since(self, m: tuple[int, int, int, dict]) -> dict:
        n = min(self.ticks - m[0], KEEP)
        out: dict = {"ticks": self.ticks - m[0], "overruns": self.overruns - m[1], "skipped": self.skipped - m[2]}
        out["late_by"] = {k: self.late_by[k] - m[3][k] for k in LATE_BY}
        if n <= 0:
            return {**out, "mean_ms": None, "max_ms": None}
        late = self.late[np.arange(self.ticks - n, self.ticks) % KEEP] * 1e3
        return {**out, "mean_ms": float(late.mean()), "max_ms": float(late.max())}

    def jitter(self) -> dict:
        if (n := min(self.ticks, KEEP)) == 0:
            return {"n": 0}
        late = self.late[:n] * 1e3
        return {
            "n": self.ticks,
            "p50_ms": float(np.median(late)),
            "p99_ms": float(np.percentile(late, 99)),
            "max_ms": float(late.max()),
            "overruns": self.overruns,
            "skipped": self.skipped,
        }
