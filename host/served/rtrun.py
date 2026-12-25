"""Thin runner delegating the 800 Hz tick loop to `sp2-daemon` (host/rtclient/)."""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import Any

import numpy as np

from control.estimator import HISTORY
from host.base.clock import Clock
from host.base.linkvocab import LinkError
from host.base.policyhooks import Coned
from host.base.rate import HOST_HZ
from host.base.refused import CAL_LATE, Reason
from host.base.threadguard import guarded
from host.link.calmodel import same_zeros
from host.rtclient.conn import RtError, RtRpcRefused
from host.rtclient.machine import RtMachine
from host.rtclient.protocol import CMD_FREEZE_TRIM, TapeSample, Telemetry
from host.rtclient.rises import Rises
from host.rules import zeros
from host.session.basicmodes import Ends, Hold
from host.session import heard
from host.session.host import Reading

from .cmdage import CommandAge
from .loopstats import LoopStats
from .realsensor import poll_sensor

KEEP, SYNC_HZ, POSE_TTL_S = 8192, 200.0, 0.05
Counters = tuple[int, int, int | None, dict[str, int]]  # RtRunner.mark: ticks, overruns, skipped, late by
CAL_ZERO = "set_cal_zero"  # the daemon's command that takes the crank zeros it drives by (`_sync_cal_if_changed`)


def _late(why: str) -> Reason:
    return Reason(
        f"the realtime daemon has not confirmed the calibrated zeros ({why}): the host tells it by itself, try again in a moment",
        CAL_LATE,
    )


class RtRunner:
    failed: str | None = None
    tripped: str | None = None
    sent_log: Any = None
    _tape_rec: Any = None
    _tape_over: Callable[[Counters], None] | None = None  # told when the tap leaves `_tape_rec` (set_recording)
    beat_at: float | None = None
    # the loop thread (rt-sync): public, the name tests/test_real_safety.py `ticking` reads (#1527)
    thread: threading.Thread | None = None
    _held: Any = None
    _held_at: float | None = None  # link s the daemon answered the `hold` of `_held` at (held_since); None: not yet
    _traj: Any = None
    _stream: Any = None  # the pose-stream mode the board was last asked to move for (SC3, #1199: one resume_motion per mode, never per tick)
    _last_cal: tuple[float, ...] | None = None
    # the host's calibration (`host.cal`) in the zeros the daemon took last; (): it has changed since, and the daemon has not said it took the new one
    _told_cal: tuple[float, ...] | None = None
    _pending_snap: Telemetry | None = None

    def __init__(
        self, host: Any, machine: RtMachine, clock: Clock, rate: float = HOST_HZ, log: Any = None, sensor: Any = None
    ) -> None:
        self.host: Any = host  # (the platform's Host: a test runs the runner on a stub)
        self.machine = machine
        # Replaced by StopAdmission.bind when served; an unattached runner has no pending Stop.
        self.stop_pending: Callable[[], bool] = lambda: False
        self.trim_freeze_failed: str | None = None  # the last trim freeze the daemon did not confirm (freeze_trim)
        self._freeze_latch = False  # a freeze_trim is in flight or stands: a pose target sent over it would thaw it
        self._unheard: dict[str, str] = {}  # the commands whose last send the daemon did not take, and why (_tell)
        self.clock = clock
        self.rate = float(rate)
        self.log = log
        self.sensor = sensor
        self.doubt: Callable[[str, bool], None] = lambda why, rotation: (
            None
        )  # the rising edge of a daemon guard trip (#1282): the keeper doubts the pose
        self.lock, self._rec_lock, self.period = threading.RLock(), threading.Lock(), LoopStats(self.rate)
        self.stalls, self.late, self.idle = self.period, np.zeros(KEEP), False
        self.ticks = self.overruns = self.trips = self.trips_held = 0
        # the daemon's ticks as its tape brought them (each sample, timed or not): what mark/since count (#1528)
        self.tape_ticks = 0
        self.late_by: dict[str, int] = {"lock": 0, "work": 0, "wake": 0}
        self._stop = threading.Event()
        self._applied_ticks = -1
        self._traj_id = 0
        self._recovery_expiry_sent = 0.0
        # the ticks heard of and not in the host's history yet (host time s, setpoint), under _rec_lock: more than the history keeps is of no use
        self._heard: deque[tuple[float, Sequence[float]]] = deque(maxlen=math.ceil(HISTORY * self.rate))
        self._timed = True  # the last telemetry mirrored had a host time
        self._rises = Rises()
        self.command_age = CommandAge()  # judged per telemetry frame, taken by the watchdog (realhold.watch)
        self.motion_pose_tap: Callable[[Telemetry], None] | None = None

    def set_recording(
        self, sent_log: Any, tape_rec: Any = None, over: Callable[[Counters], None] | None = None
    ) -> Counters:
        """Switch the tap, and the counters (`mark`) at the switch: taken under the lock on_tape counts and records under, so a recording's
        count and its tape cover the same batches (#1528). Not runner.lock: on_tape runs on the IPC reader thread, which also delivers the
        replies a runner.lock holder may wait on (job 34783: on_tape under runner.lock timed out a `power` RPC in 2 of 3 runs). That thread
        waits for no runner.lock either, so a recording that follows another at once takes the tap from it in this one call: `over` of the one
        that leaves is told the counters the next one begins at, and no batch comes between (#1959)."""
        with self._rec_lock:
            left, self._tape_over = self._tape_over, over
            self.sent_log, self._tape_rec = sent_log, tape_rec
            at = self._counters()
        if left is not None:
            left(at)
        return at

    @property
    def next(self) -> float:
        return self.clock.now()

    def start(self) -> None:
        if self.thread is not None and self.thread.is_alive():
            return
        self._stop.clear()
        self.machine.telemetry_cb, self.machine.on_tape_cb = self.on_telemetry, self.on_tape
        self.thread = threading.Thread(target=guarded(self._loop, self._died), name="rt-sync", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.machine.telemetry_cb = self.machine.on_tape_cb = None
        if (th := self.thread) is not None:
            th.join(timeout=2.0)
            self.thread = None

    def _died(self, e: BaseException) -> None:
        why = f"{type(e).__name__}: {e}"
        if self.log is not None:
            self.log.add("host_died", why=why)  # first: the row stands even if the stop below blocks
        # Dead from now (powerrules refuses Enable on it), but the stop's outcome is not known yet: it can block up to the RPC timeout, and
        # reallive ends the session on the first `failed` it reads, so the text says the stop is under way, never that it was taken.
        self.failed = f"{why} (telling the drives to stop)"
        try:
            self.machine.power("stop")
        except Exception as err:  # noqa: BLE001 — a death handler must always finish: any failure of its stop is the stop_failed row
            # A stop that cannot reach the daemon (most often it is the daemon that died) is not swallowed: it is the stop row of the
            # stop-row design (b9553354a, host/rtclient/machine.py `_close_stop`) with this cause, and `failed` says so, so nothing reads
            # "its drives were told stop" (reallive.py) when they were not. What holds the drives then: the board's host-quiet hold.
            # RtMachine.power's own failures are ValueError (a refusal) and LinkError (no daemon, a send or reply that failed); anything
            # else is a bug on that path, and it still ends here, with its type, rather than escaping with `failed` left "under way".
            failure = f"{type(err).__name__}: {err}"
            unsent = (
                f"the host's stop did not reach sp2-daemon ({failure})"
                if isinstance(err, (ValueError, LinkError))
                else f"the host's stop failed before its outcome was known ({failure})"
            ) + "; the board's host-quiet hold is the backstop"
            self.failed = f"{why} ({unsent})"
            if self.log is not None:
                self.log.add("stop_failed", cause="host_died", why=unsent)
        else:
            self.failed = why

    def on_telemetry(self, snap: Telemetry) -> None:
        # A frame can be replaced before it is read, so the edge is the count as well as the flag; the kind is known only when this is the one new trip.
        rising = snap.tripped and (self.tripped is None or snap.trips != self.trips)
        rotation = snap.rotation_trip and snap.trips == self.trips + 1
        self.ticks = snap.ticks
        self.overruns = snap.overruns
        self.trips = snap.trips
        self._pending_snap = snap
        self.period.update(snap)
        if snap.ticks > 0:
            self.late[snap.ticks % KEEP] = snap.jitter_max_ms * 1e-3
        self.tripped = (
            (self.machine.last_trip or "sp2-daemon guard trip")
            if snap.tripped
            else (None if snap.state == "on" else self.tripped)
        )
        if rising:
            self.doubt(
                self.tripped or "sp2-daemon guard trip", rotation
            )  # (once per trip: the trip stays latched in the telemetry)
        self.command_age.judge(self.host.mode, snap)
        if (tap := self.motion_pose_tap) is not None:
            tap(snap)

    def on_tape(self, samples: list[TapeSample]) -> None:
        timed = self.machine.timed(
            samples
        )  # (each tick at its host time on the link clock; one with none is counted, not kept: #1327)
        with self._rec_lock:
            self.tape_ticks += len(samples)  # (each tick the tape brought, kept or not: what mark counts, #1528)
            self._heard.extend((t, s.pose) for t, s in timed)
            if (sink := self.sent_log) is not None:
                for t, s in timed:
                    sink.append((t, np.asarray(s.q_cmd, dtype=float)))
            if (rec := self._tape_rec) is not None:
                # each drive's read time (G474 s) and the clock fit that maps it (the daemon's, as mirror_host keeps it), as the tape keeps them
                # tape keeps them (#1327: every read was stamped with its STATUS's arrival, θ 0)
                nan, theta = float("nan"), self.host.sync.theta
                for t, s in timed:
                    ok = [(s.qok >> i) & 1 for i in range(6)]
                    st_t = [s.t_read[i] if ok[i] else nan for i in range(6)]
                    q_r = [s.q_read[i] if ok[i] else nan for i in range(6)]
                    rec.record_tick(t, theta, s.q_cmd, s.pose, st_t, q_r, s.aim_age_ms)

    def _z_geom(self) -> np.ndarray:
        ik, cad = self.host.ik, self.host.cad
        return (
            np.zeros(6)
            if ik is cad
            else np.arctan2(np.einsum("ij,ij->i", ik.e1, cad.e2), np.einsum("ij,ij->i", ik.e1, cad.e1))
        )

    def mirror_host(self) -> None:
        """Mirror what the daemon has said since into the host (the runner loop's step): the latest telemetry, once, and the ticks the tape brought."""
        if (snap := self._pending_snap) is not None and snap.ticks != self._applied_ticks:
            self._mirror_snap(snap)
        self._mirror_tape()

    def _mirror_snap(self, snap: Telemetry) -> None:
        self._applied_ticks, st, now = snap.ticks, self.machine.to_status(snap), self.clock.now()
        ts = self.machine.host_time(snap.link_s)  # (NaN: no link time; the setpoint history keeps only timed ticks)
        with self.lock:
            self.host.t, self.host.power, self.host.unreachable = now, snap.board_state or "fault", snap.unreachable
            self.host.lost = "the crank angles have no platform pose" if snap.lost_pose else None
            if (
                snap.engine is not None
            ):  # the holds the engine re-aimed where it found the machine (sp2-core `follow_truth`), the frame's count (#1540)
                self.host.resynced = snap.engine["resynced"]
            self.host.freeze.value = (
                snap.trim_frozen
            )  # the daemon's TrimState is the freeze's one owner; the host only reads it back (#1678)
            self.host.setpoint = np.asarray(snap.pose, dtype=float)
            self._timed = math.isfinite(ts)
            if not self._timed:
                # no host time for this tick, while the daemon may still move the setpoint: a history left standing would be read as now
                # (stop_mode's brake from its last two ticks, a jump back to them). None is kept, so a stop holds the setpoint (#1327)
                self.host.ticks.clear()
            else:
                heard.hear(self.host.ticks, [(ts, snap.pose)], 1 / self.rate)
            z, trim = self._z_geom(), self.host.trim_target()
            self.host.trim = None if trim is None else np.asarray(trim, float).copy()
            self.host.q = np.asarray(snap.q_cmd, dtype=float) - z
            if snap.link_up:
                q_a = st.q if self.host.trim is None else st.q + self.host.trim
                self.host.enc = (
                    Reading.first(st.t, q_a) if self.host.enc is None else self.host.enc.update(replace(st, q=q_a))
                )  # (each drive's own G474 read time, #1327)
                self.host.sync.theta = self.machine.theta(snap)

    def _mirror_tape(self) -> None:
        with self._rec_lock:
            new = list(self._heard)
            self._heard.clear()
        if new and self._timed:  # (while the link time is unknown, what still comes is from before it was lost)
            with self.lock:
                heard.hear(self.host.ticks, new, 1 / self.rate)

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.beat_at = time.perf_counter()
            # Every end of this loop but a stop is the host's death: it raises into `_died` (the thread guard), which logs `host_died` and tells
            # the drives to stop. `failed` set means
            # that (reallive.py reads it as "the host died, its drives were told stop").
            if (err := self.machine.reader_failed) is not None:
                raise RuntimeError(err)
            self.mirror_host()
            if (sensor := self.sensor) is not None:
                with self.lock:
                    poll_sensor(self, sensor)
                if self.log is not None:
                    age = self.host.unposed_s
                    row = {"age_ms": None if age is None else round(age * 1e3, 1)}
                    self._rises.say(self.log, "frames_unposed", self.host.unposed, self.clock.now(), **row)
            self._sync_cal_if_changed()
            self.forward_mode()
            self._stop.wait(1.0 / SYNC_HZ)

    def freeze_trim(self) -> None:
        """Tell the daemon to freeze its trim where it is (a Stop's freeze, #1678): the daemon is the freeze's one owner, and a Stop that
        held the machine in the host (a stopScript) is not one the daemon saw, so its run sends this before it returns (its confirming reply
        is the daemon's apply). Raises when the daemon does not confirm (no client, unanswered, refused; the failure itself); the failure is recorded
        (`trim_freeze_failed`, the log's `trim_freeze_failed` row) before it raises, so the Stop riding on it still stops with the failure on
        record (rule 13). A confirmed freeze clears the record. The latch goes up before the send: a stream's pose target that reached the
        daemon after the freeze applied would thaw it again, and the mirror of the daemon's bit cannot be trusted to win that race. Only a
        refusal the daemon itself answered (`RtRpcRefused`) proves the freeze did not apply, so only it puts the latch down: a timeout after
        the send is ambiguous (the FreezeTrim may be applied), and any other failure settles the same way, recorded and raised with the latch
        still up."""
        self._freeze_latch = True
        try:
            client = self.machine.client
            if client is None or not client.connected:
                raise RtError("sp2-daemon client is not connected: no trim freeze was sent")
            client.rpc(CMD_FREEZE_TRIM, timeout_s=1.0)
        except Exception as e:  # one settle path: refused, unanswered and non-RtError all record, log and raise
            if isinstance(e, RtRpcRefused):
                self._freeze_latch = False  # the daemon definitively refused: no freeze applied, so no latch to hold
            why = f"{type(e).__name__}: {e}"
            self.trim_freeze_failed = why
            if self.log is not None:
                self.log.add("trim_freeze_failed", why=why)
            raise
        self.trim_freeze_failed = None
        if self.host is not None:
            self.host.freeze.value = True  # the daemon confirmed: mirror it now, ahead of the telemetry bit's next tick

    def _sync_cal_if_changed(self) -> None:
        """Tell the daemon the crank zeros it drives by when they have changed, and wait for its answer: no target goes out meanwhile. The backlash's
        part is worked out anew at each setpoint and stands still but for its last bits: that is no change (`same_zeros`, #2035)."""
        if (client := self.machine.client) is None or not client.connected:
            return
        with self.lock:
            base, z, cal = self.host.trim_target(), self._z_geom(), self._calibration()
            cur = (
                None
                if (base is None and not np.any(z))
                else tuple(float(x) for x in ((np.zeros(6) if base is None else np.asarray(base, float)) + z))
            )
            # (after a lost answer the daemon may hold either zero: it is told again, though the host's be back at what it last took)
            tell = not same_zeros(cur, self._last_cal) or CAL_ZERO in self._unheard
            if tell and cal != self._told_cal:
                self._told_cal = ()
        if not tell or self._tell(client, CAL_ZERO, "cal_sync_late", {"cal": None if cur is None else list(cur)}):
            # (what was not told is not what the daemon has: zeros that creep are told once they have crept a change)
            self._last_cal, self._told_cal = cur if tell else self._last_cal, cal

    def _calibration(self) -> tuple[float, ...] | None:
        return None if self.host.cal is None else tuple(map(float, self.host.cal))

    @property
    def cal_late(self) -> Reason | None:
        """Why the zeros the daemon drives by are not known to be the host's: it did not answer the last ones it was told; None: it took them. Until it
        does no motion is forwarded (`decide_forward_mode`), and no motion or Enable is let start (host/cal/zerogate.py drive_gate, `enable_late`).
        A trajectory the daemon plays already runs on, by the zeros it began with."""
        return None if (why := self._unheard.get(CAL_ZERO)) is None else _late(why)

    @property
    def enable_late(self) -> Reason | None:
        """`cal_late`, or a calibration the daemon has yet to take: zeros that arrive on a machine that is on turn its cranks to them, with nobody asking
        for a motion. The part of the trim that follows the drives' backlash (`Host.trim_target`) is not waited for: with the drives off it
        changes with every count of their encoders. Under the lock."""
        late = self.cal_late
        return late if late is not None or self._calibration() == self._told_cal else _late("they have just changed")

    def _tell(self, client: Any, cmd: str, row: str, *params: dict[str, Any]) -> bool:
        """Whether the daemon took `cmd`. One it did not take (no answer in 1 s, or its queue full) is said (`row`) and is the caller's to send again in
        the next round: one late answer is not a dead daemon. The second in a row raises: the loop's death, which tells the drives to stop (`_died`)."""
        try:
            client.rpc(cmd, *params, timeout_s=1.0)
        except RtError as e:
            if cmd in self._unheard:
                raise
            self._unheard[cmd] = str(e)
            if self.log is not None:
                self.log.add(row, why=str(e))
            return False
        self._unheard.pop(cmd, None)
        return True

    def traj_id_of(self, mode: Any) -> int | None:
        """The id the daemon was given for `mode` (`load_trajectory`), while it is the trajectory this runner forwarded last; else None. What
        an abandon names (host/served/realhold.py `daemon_dropped`, #1525). Under the lock."""
        return self._traj_id if mode is not None and mode is self._traj else None

    def _start_traj(self, client: Any, mode: Any) -> None:
        self._traj, self._traj_id, dur = mode, self._traj_id + 1, max(0.0, float(mode.plan.T))
        n = max(2, math.ceil(dur / max(1.0 / self.rate, dur / 15000.0)) + 1) if dur > 0 else 1
        dt = dur / (n - 1) if n > 1 else 1.0 / self.rate
        recovery = zeros.recovering(mode)
        try:
            if recovery:
                self._require_recovery_expiry(mode)
            if not self._resume(mode):
                self._traj = None
                return
            poses = [list(map(float, mode.plan(k * dt))) for k in range(n)]
            if recovery:
                self._require_recovery_expiry(mode)
                client.load_trajectory(self._traj_id, dt, poses, recovery=True)
                expiry = self._require_recovery_expiry(mode)
                self._write_recovery(mode, "start_recovery", {"traj_id": self._traj_id, "expires_at": expiry})
                self._recovery_expiry_sent = expiry
                self._require_recovery_expiry(mode)
            else:
                client.load_trajectory(self._traj_id, dt, poses)
                client.rpc("start_trajectory", timeout_s=1.0)
            with self.lock:
                mode.t0 = self.clock.now()
        except RtRpcRefused as e:
            self._traj = None
            self._abandon(mode, "trajectory_refused", e)
        except RtError as e:
            self._traj = None
            self._abandon(mode, "trajectory_unanswered", e)

    def _write_recovery(self, mode: Any, cmd: str, params: dict[str, Any]) -> None:
        """A recovery authorization write (start or renewal; the camera-recovery lease, not a page lease): made only while the proof the
        move was admitted under still holds (RtMachine.proven_send). Its reply is awaited outside that lock."""
        with self.machine.proven_send(mode.recovery_epoch) as client:
            ticket = client.begin_rpc(cmd, params, timeout_s=1.0)
        ticket.wait()

    def _require_recovery_expiry(self, mode: Any) -> float:
        """Check the installed Go and its evidence before issuing or renewing its recovery authorization."""
        try:
            with self.lock:
                if self.host.mode is not mode or mode.recovery_check is None:
                    raise RtError("the installed camera recovery ended")
                if why := mode.recovery_check():
                    raise RtError(why)
                expiry = mode.recovery_deadline() if mode.recovery_deadline is not None else None
            if expiry is None or not math.isfinite(expiry) or expiry <= time.monotonic():
                raise RtError("the camera's authorization for recovery expired during the check")
            return expiry
        except RtError:
            raise
        except Exception as err:
            raise RtError(f"camera recovery check failed: {type(err).__name__}: {err}") from err

    def _resume(self, mode: Any) -> bool:
        """SC3 (#1199): a new motion is the explicit request that ends a host-silence hold, asked once per motion. Refused (the board
        names another hold, or none) or unanswered (the daemon did not reply in time), the hold stands and the motion is abandoned:
        the host holds where it stands, labelled idle, so the watchdog (realhold.broken) ends its run and no tick asks again."""
        try:
            self.machine.resume_motion(mode.cone if isinstance(mode, Coned) else None)
        except RtRpcRefused as e:
            self._abandon(mode, "motion_refused", e)
            return False
        except RtError as e:
            self._abandon(mode, "motion_unanswered", e)
            return False
        return True

    def _abandon(self, mode: Any, kind: str, e: RtError) -> None:
        """A motion the daemon refused (`motion_refused` or `trajectory_refused`, #1416) or did not answer in time (`motion_unanswered` or
        `trajectory_unanswered`) is said once with the reason and abandoned: the host holds where it stands, labelled idle, so no pass of the
        loop sends it again (a mode left in place was rebuilt and refused on every pass, at SYNC_HZ). The watchdog (realhold.broken) ends the
        run when the refusal is the G474's hold or the machine left on; otherwise (a host stall or link blip, a lost pose, a full queue) the
        move is over in an idle Hold and the log row says why. A Go's own end says so too: `dropped`, never `short` for a move that did not run."""
        if zeros.recovering(mode):
            zeros.end_turns_proven(self.machine)
        with self.lock:
            if self.host.mode is mode:
                if isinstance(mode, Ends):
                    mode.dropped = f"{kind}: {e}"
                self.host.mode = Hold(self.host.measured(), "idle")
            if self.log is not None:
                self.log.add(kind, why=str(e))

    def _step_hold(self, mode: Hold) -> bool:
        """Whether the daemon is to be told to hold: once for each Hold the host is put in, whatever it replaces and whatever its label.
        Where the machine stops is the daemon's alone: it brakes from its own command's velocity (#1684, `brake_or_hold`), and holds the end
        of a trajectory that has run its length. `mode.target` is only the host's estimate of that place, from telemetry: sent as a pose, it
        would pull the plate off where it stopped (#1873). A move that something ended is logged with what did (`hold`), ahead of what the daemon says of
        its stop: a recovery move held ends in a power stop of the daemon's (cause `recovery_held`), whose row has no reason of the host's."""
        if mode is self._held:
            return False
        ended = self._traj
        if self.log is not None and isinstance(ended, Ends) and (why := ended.dropped or ended.cut) is not None:
            self.log.add("hold", why=why)
        self._held, self._held_at, self._traj = mode, None, None
        return True

    def held_since(self, mode: Any) -> float | None:
        """Since when (link s) the daemon holds for the host's Hold `mode`: a frame stamped later shows that hold's setpoint, an earlier one what
        came before it. None: the daemon has not been told that hold, or has not answered. Under the lock."""
        return self._held_at if mode is self._held else None

    def _tell_hold(self, client: Any) -> None:
        """The daemon's `hold` (`_tell`). One that did arrive is only repeated (brake.rs `brake_or_hold`: a brake under way brakes on, a hold stands)."""
        if self._tell(client, "hold", "hold_unanswered"):
            self._held_at = self.clock.now()
        else:
            self._held = None  # (no hold is told: `_step_hold` asks for this one again)

    def _renew_recovery(self, client: Any, mode: Any) -> None:
        try:
            expiry = self._require_recovery_expiry(mode)
        except RtError as err:
            self._abandon(mode, "recovery_expired", err)
            return
        if expiry > self._recovery_expiry_sent:
            try:
                self._write_recovery(mode, "renew_recovery", {"traj_id": self._traj_id, "expires_at": expiry})
                self._recovery_expiry_sent = expiry
            except RtError as e:
                self._abandon(mode, "recovery_refresh_failed", e)

    def decide_forward_mode(self) -> tuple[Any, bool, list[float] | None, Any, Any, bool]:
        """Select the next action and update forwarding state under the host lock."""
        send_hold, pose_vec, start_mode, new_stream = False, None, None, False
        with self.lock:
            mode = self.host.mode
            # A Stop has already been admitted, but its host Hold may be waiting for this lock.
            # pending() is a lock-free read: it never takes the admission lock under the runner lock.
            # Nor does a motion go out on zeros the daemon has not taken (`cal_late`). A hold waits for neither.
            if (self.stop_pending() or self.cal_late is not None) and not isinstance(mode, Hold):
                return None, False, None, None, None, False
            stream = None
            if not isinstance(mode, Hold):
                self._freeze_latch = False  # a motion is installed: it thaws the daemon's trim itself
                self._unheard.pop("hold", None)  # (the lost hold was the one before this motion)
            if isinstance(mode, Hold):
                send_hold = self._step_hold(mode)
            elif self.host.power != "on":
                self._traj = None
            elif hasattr(mode, "plan") and hasattr(mode.plan, "T"):
                self._held, start_mode = None, (None if mode is self._traj else mode)
            else:
                self._held, self._traj, stream = None, None, mode
                pose_vec = [float(x) for x in mode.pose(self.clock.now(), self.host)]
            changed, self._stream = stream is not self._stream, stream
            new_stream = changed and stream is not None
            if changed:
                self.host.asked.clear()  # (the daemon follows what the last stream asked for no more)
        return mode, send_hold, pose_vec, start_mode, stream, new_stream

    def forward_mode(self) -> None:
        if (client := self.machine.client) is None or not client.connected:
            return
        mode, send_hold, pose_vec, start_mode, stream, new_stream = self.decide_forward_mode()
        if new_stream and not self._resume(stream):  # a new stream mode is a new motion (SC3, #1199)
            return
        if start_mode is not None:
            self._start_traj(client, start_mode)
        elif zeros.recovering(mode) and mode is self._traj:
            self._renew_recovery(client, mode)
        elif send_hold:
            self._tell_hold(client)
        elif pose_vec is not None and not self._freeze_latch:
            # re-checked here, not only at decide time: a freeze that landed after the decision must not be thawed by this send
            client.send_pose_target(pose_vec, POSE_TTL_S)
            with self.lock:
                heard.ask(self.host.asked, self.clock.now(), pose_vec)

    def mark(self) -> Counters:
        """The counters a run's `since` takes its share from. Its ticks are the tape's (#1528), not the telemetry snapshot's: the
        snapshot comes on a stream of its own, so a span marked on it was up to 11 ticks off the tape it recorded (job 34778). The
        tape's ticks count each sample received and each the daemon dropped (`tape_dropped`), so a tick lost to the tape still
        shows as a tick its recording lacks."""
        with self._rec_lock:
            return self._counters()

    def _counters(self) -> Counters:
        # skipped is None, not 0: the daemon's telemetry carries no such count (protocol.py Telemetry: ticks, overruns, trips) and its
        # rt_loop rebases its grid after a late wake, counting each wake a period late as an overrun, so no never-run tick exists here.
        return self.tape_ticks + self.machine.tape_dropped, self.overruns, None, dict(self.late_by)

    def since(self, m: Counters, to: Counters | None = None) -> dict[str, Any]:
        """The ticks, overruns, skipped and late-by counts since `m` (mark()), up to `to` (None: now). `skipped` is None: the daemon sends no such count (see
        `_counters`). `mean_ms` and `max_ms` are NOT the span's: they are the daemon's jitter over its last 512 ticks as of the last
        telemetry received, `mean_ms` its p50 (the key name is kept: tape meta readers use it), `max_ms` its max; both None when the
        span had no tick."""
        now = self.mark() if to is None else to
        dt, ov = now[0] - m[0], now[1] - m[1]
        sk = None if now[2] is None or m[2] is None else now[2] - m[2]
        lb, (mm, mx) = (
            {k: n - m[3][k] for k, n in now[3].items()},
            (self.period.p50_ms, self.period.max_ms) if dt else (None, None),
        )
        return {"ticks": dt, "overruns": ov, "skipped": sk, "late_by": lb, "mean_ms": mm, "max_ms": mx}

    def jitter(self) -> dict[str, Any]:
        if self.ticks == 0:
            return {"n": 0}
        p = self.period
        return {
            "n": self.ticks,
            "p50_ms": p.p50_ms,
            "p99_ms": p.p99_ms,
            "max_ms": p.max_ms,
            "overruns": self.overruns,
            "skipped": None,  # (not measured: the daemon sends no skipped count, `_counters`)
        }
