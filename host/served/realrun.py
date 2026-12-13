"""The host's tick loop on the wall clock, for a real (or emulated) machine: host/session/runner.py's role without a simulation.

Every 1/rate link seconds: the machine's status in, `Host.tick(t, status)`, the crank angles out with the tick's
actual time as their tag (as the simulated link's: host/session/runner.py) (host/machine/machine.py `send`). One thread; the host and its mode are touched only under `lock`
(the session's commands take it too). A tick that runs a whole period late is counted (`overruns`) and the
schedule restarts from now: no burst of catch-up frames, since the G474 plays frames out at their tags
(g474-delivery.md §2) and a crowd of late ones is worse than one skipped. The lateness of every tick against
its schedule is kept (`jitter`: the host's own, beside host/link/usb.py TICK_JITTER's assumed 30 µs σ).

A guard's trip (host/safety/accel.py GuardTrip: the acceleration cap, the jump check, a leg's turn gone unknown under drive) is a fault, not a death: the drives
are told `stop`, the host is put in Hold (a script ends, its tape is kept), `tripped` says why, and the loop ticks on (`_trip`; the user 2026-12-07). Anything
else a tick raises (a mode's bug, a pose with no IK), or a thread that dies of anything else (host/base/threadguard.py), is the host's death: the drives are
told `stop` (braked and holding) and the loop ends; `failed` says why. A machine that cannot be read (LinkError) skips the tick, counted.
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from typing import TYPE_CHECKING, Callable, Protocol, runtime_checkable

from host import jsonlog
import numpy as np

from host.base import heap
from host.base.stallctx import Snapshot
from host.base.stallwatch import StallWatch
from host.base.threadguard import guarded
from host.machine.machine import ServedMachine
from ..safety.accel import A_LIM, AccelGuard, GuardTrip
from host.session.host import Hold, Host
from host.session.switch import SourceSwitch
from ..link.fwcfg import const
from ..link.linkio import Clock, LinkError
from .realsensor import measured_plate
from host.base.rate import HOST_HZ
from host.session.brake import stop_mode

if TYPE_CHECKING:
    from host.tapes.runlog import SentLog

KEEP = 8192  # tick latenesses kept
LATE_BY = ("lock", "work", "wake")
JUMP = np.radians(2.0)  # rad a tick: how much any crank's angle sent may change per tick elapsed since the last sent (1600°/s at 800 Hz:
# no planned move comes near it). Per tick ELAPSED, not per tick run: a starved tick thread (2026-12-01, felix at load 27: 22 ms and 47 ms
# between ticks inside a move) sends the next point of the same trajectory, its label that much later, which the G474 plays in order;
# measured per tick run, those 3.5° and 9.3° steps of a planned move killed the host, which stopped the machine mid-move. Capped at the
# G474's playout horizon (FW_HOLD 25 ms, 20 ticks: 40°): past it the G474 holds its last frame, so a later point is a real step.
FW_HOLD = const("HOLD")  # s: fw_cfg.h FW_HOLD, how long the G474 plays past its last TARGET
ENABLE_GAP = np.radians(3.0)  # rad: the first angles sent with the drives on may differ from what they read by this much


def tick_thread_qos() -> None:
    """Darwin: the calling thread at USER_INTERACTIVE QoS, the highest class the scheduler gives a thread that is not a UI handler, so the
    tick is not queued behind default-QoS work under load. Elsewhere nothing changes."""
    if sys.platform != "darwin":
        return
    import ctypes

    rc = ctypes.CDLL("libSystem.B.dylib").pthread_set_qos_class_self_np(0x21, 0)  # QOS_CLASS_USER_INTERACTIVE
    if rc != 0:  # not fatal (the tick still runs, at default QoS), but said: the scheduling the tick was measured with is not in place
        jsonlog.event(
            logging.getLogger(__name__), logging.WARNING, "qos_failed", f"realrun: pthread_set_qos_class_self_np failed ({rc}): the tick runs at default QoS"
        )


def tick_thread_time_constraint(period: float, computation: float, constraint: float) -> None:
    """Darwin: the calling thread under a Mach time-constraint policy: each `period` s it is due `computation` s of CPU that must finish
    within `constraint` s, so the scheduler runs it ahead of default-QoS work instead of queueing it. Elsewhere nothing changes."""
    if sys.platform != "darwin":
        return
    import ctypes

    class Timebase(ctypes.Structure):
        _fields_ = [("numer", ctypes.c_uint32), ("denom", ctypes.c_uint32)]

    class TimeConstraint(ctypes.Structure):
        _fields_ = [("period", ctypes.c_uint32), ("computation", ctypes.c_uint32), ("constraint", ctypes.c_uint32), ("preemptible", ctypes.c_int)]

    lib = ctypes.CDLL("libSystem.B.dylib")
    tb = Timebase()
    lib.mach_timebase_info(ctypes.byref(tb))
    per_s = tb.denom / tb.numer * 1e9  # mach absolute units per second
    pol = TimeConstraint(int(period * per_s), int(computation * per_s), int(constraint * per_s), 0)
    THREAD_TIME_CONSTRAINT_POLICY = 2
    kr = lib.thread_policy_set(lib.mach_thread_self(), THREAD_TIME_CONSTRAINT_POLICY, ctypes.byref(pol), 4)
    if kr != 0:  # KERN_SUCCESS is 0; as above, said and not fatal
        jsonlog.event(
            logging.getLogger(__name__),
            logging.WARNING,
            "time_constraint_failed",
            f"realrun: thread_policy_set(time constraint) failed (kern {kr}): the tick has no real-time policy",
        )


STEP_NOTE = 0.5  # a guard reading over this share of the cap is logged with its source (`cmd_step`, #384)


SLICE = 0.05  # wall s: the longest sleep of the tick's wait (a new clock scale or a stop is seen within it)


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
        self.host, self.machine, self.clock, self.rate, self.log = host, machine, clock, rate, log
        self.sensor = sensor
        self.doubt: Callable[[], None] = lambda: None  # raises GuardTrip when a leg's turn went unknown under drive (host/safety/lastpose.py)
        self.sensor_fault: str | None = None  # the camera's first fault: kept; the host holds at once (_look)
        self.lock = threading.RLock()
        self.next = clock.now()  # link s of the next tick
        self.ticks = self.overruns = self.skipped = 0
        self.late_by: dict[str, int] = dict.fromkeys(LATE_BY, 0)  # the overruns, by what held the tick before (`late_cause`)
        self.late = np.zeros(KEEP)
        self.period = LoopStats(rate)  # the period between ticks (the one timing model: mark/window for a run, summary for the whole life)
        self.failed: str | None = None
        self.tripped: str | None = None  # the last guard trip's why (`_trip`): kept until the drives are on again
        self.trips = 0  # guard trips in this runner's life
        self.trips_held = 0  # of which the session's watchdog has held on (host/served/realhold.py _new_trip)
        self._halt = False  # a trip's stop is sent and the G474 still says `on`: nothing is sent until it says otherwise
        self._sent: np.ndarray | None = None  # the last angles sent while the drives were on (the jump guard's reference)
        self._sent_t = 0.0  # and the link time they were sent at
        self._rebased = 0  # the host's `rebased` (host/cranklevel/rigengine.py) the guard last saw
        self._trim_deg: np.ndarray | None = None  # the host's trim at the last tick (deg): its step goes into `cmd_step`
        self._switches = 0  # the host's source switches (host/session/switch.py) already logged
        self.roles_of: object | None = None  # the host the two protocol checks below were made on (attach replaces it)
        self._is_switch = self._is_step = False
        self.accel = AccelGuard()  # X68: the commanded crank's acceleration while the drives are on (host/safety/accel.py)
        self.sent_log: SentLog | None = None  # while a recording runs: (link s, crank angles sent) per tick (host/served/realrecord.py ServedRecording)
        self._stop = threading.Event()
        self.thread: threading.Thread | None = None
        self.stalls = StallWatch(self._stalled, snapshot=Snapshot(self._stalled).take)  # run gaps (#342) and silences (#945): who held it, or was it run
        self.beat_at: float | None = None  # perf_counter of the tick thread's last turn (the stall watch's, as link.beat_at)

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
        self.stalls.start()

    def stop(self) -> None:
        self._stop.set()
        self.stalls.stop()
        if self.thread is not None:
            self.thread.join(2.0)
        heap.powered(False)

    def _stalled(self, **fields) -> None:
        if self.log is not None:
            self.log.add("stall_context" if "context" in fields else "thread_stall" if "thread" in fields else "process_stall", **fields)

    @staticmethod
    def late_cause(waited: float, worked: float, period: float) -> str:
        """Why a tick started a period late, from the tick before it: it ran past the period, mostly waiting for the lock (a command,
        a plan: "lock") or computing ("work"); or it did not, and the loop was not woken or not run in time ("wake": another
        thread held the interpreter, or the OS)."""
        if waited + worked < period:
            return "wake"
        return "lock" if waited >= worked else "work"

    def wait_until(self, t: float) -> None:
        """Asleep until link time t (paused or held: Clock.wall's poll, so a resume is seen that soon). The tick thread is a time-constraint
        thread (tick_thread_time_constraint): its sleep wakes on time. Measured 12-06 at 800 Hz, felix under 12 busy loops on 8 cores: a sleep
        to the deadline 3 µs late at p50, 5 µs at p99, 0.2 % of a core; the spin it replaces (sleep to 1.5 ms before, then time.sleep(0))
        took a whole core, overran the computation the policy declares, and was demoted: 156 ms late at p50, 634 ms at p99. A slice is at
        most SLICE wall s, so a slow clock (sim.timescale near 0: one period is long in wall time) still sees a new scale and a stop that soon."""
        c = self.clock
        while (now := c.now()) < t and not self._stop.is_set():
            self.beat_at = time.perf_counter()  # (a paused or held clock is waited out here: still a turn)
            time.sleep(min(c.wall(t - now), SLICE))

    def loop(self) -> None:
        """The tick thread's body (start() runs it)."""
        tick_thread_qos()
        tick_thread_time_constraint(1 / self.rate, 0.5 / self.rate, 1 / self.rate)
        period = 1 / self.rate
        prev: float | None = None
        waited = worked = 0.0  # link s the last tick waited for the lock, and ran under it
        while not self._stop.is_set():
            self.wait_until(self.next)
            if self._stop.is_set():  # (stopped in the wait: no tick after stop)
                break
            self.beat_at = time.perf_counter()
            now = self.clock.now()
            if prev is not None:
                self.period.observe(now - prev)
            prev = now
            if (why := self.machine.reader_failed) is not None:  # the link's reader thread died (host/machine/realmachine.py): nothing to tick through
                raise RuntimeError(why)
            with self.lock:
                got = self.clock.now()  # the tick's time is this one, taken with the lock: the status is read after it, so no STATUS is newer than the
                try:  # tick that handles it (`now` above is the schedule's and the period's; a tick that waited for the lock stamped its STATUS early
                    self.tick(got)  # by the wait, which pulled the clock fit's uplink minimum that far below the truth for minutes: #782)
                except GuardTrip as e:
                    self._trip(e)
            done = self.clock.now()
            self.late[self.ticks % KEEP] = now - self.next
            self.ticks += 1
            if now - self.next >= period:  # a whole period late: restart the schedule from now
                self.overruns += 1
                self.late_by[self.late_cause(waited, worked, period)] += 1
                self.next = now + period
            else:
                self.next += period
            waited, worked = got - now, done - got

    def tick(self, t: float) -> None:
        """One tick at link time t (the loop's step, taken under `lock`): the status in, the host's angles judged and sent."""
        try:
            st = self.machine.status()
        except LinkError:
            self.skipped += 1
            return
        heap.powered(st.state in ("enabling", "on") or self._said(st) in ("enabling", "on"))  # (either word: a stale link reads `fault` while they follow)
        if (sensor := self.sensor) is not None:
            self._look(sensor)
        self.doubt()
        q = self.host.tick(t, st)
        if self._halting(st):
            return
        if st.state == "on":  # the drives follow: a jump is told to nothing (2026-11-27: Enable, each crank 9° at once, the rods torn apart)
            if self._sent is None:  # on again (after a trip: its fault is cleared by this Enable)
                self.tripped = None
            ref, what = (self._sent, "the last tick's") if self._sent is not None else (st.q, "the drives' read")
            gap = np.abs(np.asarray(q, float) - ref).max()
            ticks = min(max(1.0, (t - self._sent_t) * self.rate), FW_HOLD * self.rate) if self._sent is not None else 1.0
            if not gap <= (
                JUMP * ticks if self._sent is not None else ENABLE_GAP
            ):  # (not `>`: a NaN gap is no jump by that, and a non-finite angle must be told to nothing)
                raise GuardTrip(
                    f"the host's angles jumped {np.degrees(gap):.1f}° (or is not finite) from {what} angles in {ticks:.1f} ticks: told to "
                    f"nothing (deg: sent {np.degrees(q).round(2).tolist()}, {what} {np.degrees(ref).round(2).tolist()}; "
                    f"source: {self.host.path if isinstance(self.host, StepSource) else None})"
                )
            self._sent, self._sent_t = np.asarray(q, float).copy(), t
            if (n := self.host.rebased) != self._rebased:  # the host let go of its command (a stop, a release): it sends the
                self._rebased = n  # reads, a step the jump check above bounds; the guard's velocity reference starts again from them
                self.accel.reset()
            self.note_switch()
            try:
                self.accel.push(t, q)  # raises past the cap: a trip (`_trip`: the drives told to stop), not a smoothed angle
            finally:
                self.note_step(t, q)
        elif self._said(st) != "on":  # the G474 says its drives do not follow: the next Enable starts over
            self._sent = None  # (a host-side stale status, its own stall past LINK_TIMEOUT, reads `fault` while the G474 still plays: kept,
            self.accel.reset()  # 12-05 c1205g; a real loss writes `stop` (host/link/linksup.py _lose), so a STATUS says so before any Enable)
        self.machine.send(q, t)
        if self.sent_log is not None:
            self.sent_log.append((t, np.array(q, float)))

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
            self.roles_of, self._is_switch, self._is_step = host, isinstance(host, SwitchSource), isinstance(host, StepSource)
        return self._is_switch, self._is_step

    def note_switch(self) -> None:
        """The host's source switch of this tick (host/session/switch.py), logged (`source_switch`): its difference taken out as an offset or
        passed on to the guards, each one seen. A rig's own host has no switch: nothing."""
        host: object = self.host  # (typed Host, but a rig attaches its own: see SwitchSource)
        if not self.roles()[0]:
            return
        sw = host.switch
        n = sw.switches
        if n == self._switches:
            return
        self._switches = n
        if self.log is not None and sw.seen is not None:
            self.log.add("source_switch", **sw.seen)

    def note_step(self, t: float, q) -> None:
        """A tick whose guard reading passed half the cap: logged (`cmd_step`) with what the host commanded from and the trim's own
        step, so a step the guard stops on names its writer (#384: a still Hold's leg stepped 0.07° after tick gaps, writer unknown)."""
        a = self.accel.a
        host: object = self.host  # (typed Host, but a rig attaches its own: see StepSource)
        src = host if self.roles()[1] else None  # (a rig's own host, the crank Engine, names no source: none logged)
        trim = None if src is None else src.trim
        trim = None if trim is None else np.degrees(np.asarray(trim, float))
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

    def _look(self, sensor) -> None:
        """The camera's frames in, under the lock, before the tick. A camera that fails is not the host's death: its first fault is
        kept, and a mode that takes frames is put in Hold where the platform stands, so nothing is driven on a view that is gone.
        A frame that breaks the host (a mode's bug) is the tick's death (`_died`), as before."""
        frames = sensor.poll()
        for f in frames:
            self.host.frame(f)
        if self.host.setpoint is not None:  # (the crank rig's Engine has no pose)
            sensor.look(frames, lambda: measured_plate(self.host))
        if sensor.fault is not None and self.sensor_fault is None:
            self.sensor_fault = sensor.fault
            if self.host.mode is not None and self.host.mode.frame is not None:  # (the crank rig's Engine has no mode: it takes no frames)
                self.host.mode = stop_mode(self.host)
            if self.log is not None:
                self.log.add("camera_fault", why=self.sensor_fault)

    def _trip(self, e: GuardTrip) -> None:
        """A guard's trip, under the lock: the drives told stop (braked and holding), the host put in Hold where it stands (a script or move
        ends: host/served/realhold.py keeps its tape), the guards' references dropped; `tripped` says why until the drives are on again.
        The loop and the hub go on (the user 2026-12-07); the session shows the fault (host/served/reallive.py _frames)."""
        self.tripped, self.trips, self._halt = str(e), self.trips + 1, True
        self._sent = None
        self.accel.reset()
        if self.host.mode is not None:  # (the crank rig's Engine has no mode: it holds by its own stop)
            self.host.mode = Hold(self.host.setpoint)
        stop_failed = None
        try:
            self.machine.power("stop")
        except (ValueError, LinkError) as err:  # (refused: nothing was running; no answer: the G474's 250 ms silence hold keeps the drives where they stand)
            stop_failed = f"{type(err).__name__}: {err}"
        if self.log is not None:
            self.log.add("guard_trip", why=self.tripped, n=self.trips, stop_failed=stop_failed)

    def _died(self, e: BaseException) -> None:
        """The tick thread's death, whatever raised it (the guard re-raises it, so the thread's hook prints the traceback): `failed` says why,
        and the drives are told stop (braked and holding: never released). The session reacts to `failed` (host/served/reallive.py _frames)."""
        self.failed = f"{type(e).__name__}: {e}"
        if self.log is not None:
            self.log.add("host_died", why=self.failed)
        try:
            self.machine.power("stop")
        except (ValueError, LinkError):
            pass  # (refused: nothing was running; no answer: the G474's own 250 ms)

    def mark(self) -> tuple[int, int, int, dict]:
        """The counters now (ticks, overruns, skipped, overruns by cause): what `since` measures a run's loop by."""
        return self.ticks, self.overruns, self.skipped, dict(self.late_by)

    def since(self, m: tuple[int, int, int, dict]) -> dict:
        """The loop since `mark` m: ticks, overruns, skipped, the overruns by cause, and the lateness (ms) of the ticks run since (the
        last KEEP of them)."""
        n = min(self.ticks - m[0], KEEP)
        out: dict = {"ticks": self.ticks - m[0], "overruns": self.overruns - m[1], "skipped": self.skipped - m[2]}
        out["late_by"] = {k: self.late_by[k] - m[3][k] for k in LATE_BY}
        if n <= 0:
            return {**out, "mean_ms": None, "max_ms": None}
        late = self.late[np.arange(self.ticks - n, self.ticks) % KEEP] * 1e3
        return {**out, "mean_ms": float(late.mean()), "max_ms": float(late.max())}

    def jitter(self) -> dict:
        """Tick lateness (ms): the median, p99, and max over the last KEEP ticks."""
        n = min(self.ticks, KEEP)
        if n == 0:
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


# ---- the tick's statistics (one timing model: folded in from the former looptime module, P1.14b2): the period between ticks, histogram and p99, life and
# a window; the runner feeds it each tick (`period.observe`), the crank rig's run takes its own window (`period.mark`, `period.window`) ----
# x the nominal period: a period above it is an overrun. Measured on the real loop (105 runs, W-A and W-C): effective period median 6.25 ms
# (not 1/HZ = 5), MAD 1.05 ms (sigma ~1.55), p99.9 11.4 ms. 1.5 x 5 = 7.5 ms sits 0.8 sigma above the median: the loop's own count is
# 308 of 25,215 ticks (1.2 %) over it, while 4.2 % of per-tick periods exceed it (unresolved: the count keeps no per-loop distribution).
# Derived bound median + 3.09 x 1.4826 x MAD = 11.0 ms (alpha 1e-3); not applied.
OVERRUN = 1.5
BIN_MS = 0.01  # the percentile's resolution (ms)
TOP_MS = 100.0  # bins cover [0, TOP_MS); a period at or beyond it lands in the overflow bin, reported as TOP_MS
BINS = round(TOP_MS / BIN_MS)  # 10000 bins; index BINS is the overflow bin


class _Acc:
    def __init__(self, hz: float):
        self.hz, self.n, self.total, self.peak, self.over = hz, 0, 0.0, 0.0, 0
        self.hist = [0] * (BINS + 1)

    def add(self, period: float) -> None:
        self.n += 1
        self.total += period
        self.peak = max(self.peak, period)
        if period > OVERRUN / self.hz:
            self.over += 1
        self.hist[min(int(period * 1e3 / BIN_MS), BINS)] += 1

    def p99(self) -> float | None:
        """Nearest rank: the smallest bin edge with at least ceil(0.99 n) periods at or below it (integer arithmetic: no float rounding)."""
        if self.n == 0:
            return None
        rank = (99 * self.n + 99) // 100  # ceil(0.99 n)
        cum = 0
        for k, c in enumerate(self.hist):
            cum += c
            if cum >= rank:
                return TOP_MS if k == BINS else round((k + 1) * BIN_MS, 6)
        raise AssertionError("histogram count disagrees with n")

    def out(self) -> dict:
        return {
            "loop_ms_max": 1e3 * self.peak,
            "loop_ms_mean": 1e3 * self.total / self.n if self.n else 0.0,
            "overruns": self.over,
            "loops": self.n,
            "p99_ms": self.p99(),
            "p99_samples": self.n,
        }


class LoopStats:
    def __init__(self, hz: float):
        self.hz = hz
        self._lock = threading.Lock()  # leaf lock: keeps _Acc.n and _Acc.hist consistent across tick and readers (N6)
        self._life, self._win = _Acc(hz), _Acc(hz)

    def observe(self, period: float) -> None:
        """One iteration's period (s), measured from the previous iteration's start, on the link clock. A link hold is not in any period:
        link time does not run while the link is held (Clock.now is frozen), so a held span adds nothing here (checked in `_loop`, which
        passes now() differences only; not tested on its own)."""
        with self._lock:
            self._life.add(period)
            self._win.add(period)

    def summary(self) -> dict:
        with self._lock:
            return self._life.out()

    def mark(self) -> None:
        """Start a new window (a run's arming)."""
        fresh = _Acc(self.hz)
        with self._lock:
            self._win = fresh

    def window(self) -> dict:
        with self._lock:
            return self._win.out()
