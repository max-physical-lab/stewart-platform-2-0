"""Opt-in diagnostic comparison on the hub's existing IMU and daemon streams."""

from __future__ import annotations

from collections import deque
from functools import partial
import math
from queue import Empty, Full, Queue
import threading
import time

import numpy as np
from scipy.spatial.transform import Rotation

from host.base.stopthread import join as join_thread
from host.cal import imucal
from host.cal.camnoise import STILL
from host.calrun.calreads import store
from host.machine import espaux
from host.machine.espaux import GyroArrival, Heard
from host.rtclient.protocol import Telemetry
from host.sense.motionpairs import MotionPairs
from host.sense.motionwindow import MotionWindow

# Diagnostic pairing limits. These do not set an alarm threshold or a Stop deadline.
LAG_S = 0.0105
POSE_GAP_S, GYRO_GAP_S, WAIT_S = 0.05, 0.025, 0.03
STREAM_POLL_S = 0.05
STREAM_RETRY_S = 1.0


class MotionProbe:
    """A read-only second tap owned by TiltWatch. The reader threads only enqueue."""

    def __init__(self, live, begin_stream=None) -> None:
        self.live = live
        self._begin_stream = begin_stream
        self._closed = threading.Event()
        self._enabled = threading.Event()
        self._enabled.set()
        self._switch = object()
        self._thread = threading.Thread(target=self._run, name="gyro-motion-probe", daemon=True)
        self._queue: Queue = Queue(maxsize=128)
        self._overflow = threading.Event()
        self._bound = None
        self._lease = None
        self.stream_unavailable = "no session"
        self._retry_at = 0.0
        self._generation = 0
        self._stream_check_at = 0.0
        self._reset()

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> bool:
        self._closed.set()
        return join_thread(self._thread, "gyro motion probe")

    def ended(self) -> bool:
        return not self._thread.is_alive()

    def set(self, on: bool) -> None:
        """Enable or disable the probe; its worker releases the stream when disabled."""
        self._switch = object()
        (self._enabled.set if on else self._enabled.clear)()

    def _reset(self) -> None:
        self.pairs = MotionPairs(LAG_S, POSE_GAP_S, GYRO_GAP_S, WAIT_S, 32, 32)
        self.window = MotionWindow()
        self.hold: deque[tuple[float, bool]] = deque(maxlen=16)
        self.cal = None
        self.cal_token = None
        self.cal_reason = "no current IMU calibration"
        self.q_at_rest: np.ndarray | None = None
        self.read_clock: tuple[np.ndarray, np.ndarray] | None = None
        self.peak = self.samples = 0

    def _unbind(self) -> None:
        if self._bound is None:
            return
        s, _, heard, enqueue = self._bound
        if s.runner.motion_pose_tap is enqueue:
            s.runner.motion_pose_tap = None
        if heard.gyro_tap is enqueue:
            heard.gyro_tap = None
        self._generation += 1
        if self._lease is not None:
            self._lease.stop()
            self._lease = None
        self._bound = None
        self.stream_unavailable = "no session"

    def _bind(self, s) -> None:
        self._unbind()
        self._reset()
        if s is None:
            return
        if not hasattr(s.runner, "motion_pose_tap"):
            self._stream_status(s, "motion telemetry unavailable")
            return
        link = s.machine.link
        if link is None or not isinstance(heard := link.on_aux, Heard):
            self._stream_status(s, "no IMU stream")
            return
        if heard.gyro_tap is not None or s.runner.motion_pose_tap is not None:
            self._stream_status(s, "motion observation tap already in use")
            return
        self._generation += 1
        generation = self._generation
        self._stream_check_at = 0.0
        self._retry_at = 0.0

        def enqueue(data: Telemetry | GyroArrival | None):
            try:
                self._queue.put_nowait((s, generation, time.monotonic(), data))
            except Full:
                self._overflow.set()

        self._bound = s, link, heard, enqueue
        s.runner.motion_pose_tap = heard.gyro_tap = enqueue

    def _stream_status(self, s, reason: str | None) -> None:
        changed = reason != self.stream_unavailable
        self.stream_unavailable = reason
        if changed and self.live.session is s:
            if reason is not None:
                self._report(s, reason)
                self._reset()
            s.log.add("imu_motion_stream", available=reason is None, reason=reason)

    def _sync_stream(self, s) -> None:
        """Keep one session's lease while its drives are powered, including Stop."""
        status = s.machine.status()
        active = status.state == "on" or "on" in status.drives
        off = status.state in ("off", "booting", "stopped") and all(d == "off" for d in status.drives)
        if off:
            if self._lease is not None:
                self._lease.stop()
                self._lease = None
            self._stream_status(s, "drives are off")
            return
        if not active:
            self._stream_status(s, "drive power is unknown")
            return
        if self._lease is None:
            self._acquire_stream(s)
            if self._lease is None:
                return
        self._check_stream(s, self._lease)

    def _current_stream(self, s, link, heard) -> bool:
        return self.live.session is s and s.machine.link is link and link.on_aux is heard

    def _start_allowed(self, s, link, heard, generation: int, switch: object) -> bool:
        if (
            not self._current_stream(s, link, heard)
            or self._bound is None
            or self._bound[0] is not s
            or self._generation != generation
            or self._switch is not switch
            or self._closed.is_set()
            or not self._enabled.is_set()
        ):
            return False
        try:
            power = s.machine.status()
            return power.state == "on" or "on" in power.drives
        except (ValueError, OSError, TypeError):
            return False

    def _acquire_stream(self, s) -> None:
        if time.monotonic() < self._retry_at:
            return
        if self._begin_stream is None:
            self._stream_status(s, "IMU stream acquisition unavailable")
            return
        if self._bound is None:
            return
        _, link, heard, _ = self._bound
        current = partial(self._current_stream, s, link, heard)
        allowed = partial(self._start_allowed, s, link, heard, self._generation, self._switch)
        self._lease, reason = self._begin_stream(s.machine, current=current, start_allowed=allowed)
        if self._lease is None:
            self._retry_at = time.monotonic() + STREAM_RETRY_S
            self._stream_status(s, reason)

    def _check_stream(self, s, lease) -> None:
        if lease.state() == "starting":
            self._stream_status(s, "IMU stream starting")
            return
        if lease.state() == "failed":
            lease.stop()
            self._lease = None
            self._retry_at = time.monotonic() + STREAM_RETRY_S
            self._stream_status(s, "IMU stream start was not confirmed")
            return
        link = s.machine.link
        if link is None:
            self._stream_status(s, "no IMU stream")
            return
        heard = link.on_aux
        if (
            isinstance(heard, Heard)
            and (heard.stopped() or (heard.rate is None and heard.cfg is None))
            and link.clock.now() - heard.imu_at >= espaux.STREAM_LIVE_S
        ):
            lease.stop()
            self._lease = None
            self._retry_at = time.monotonic() + STREAM_RETRY_S
            self._stream_status(s, "IMU stream stopped; waiting to query again")
        elif (
            not isinstance(heard, Heard)
            or heard.rate != espaux.IMU_RATE_MAX
            or espaux.parse_cfg(heard.cfg or "") != espaux.RANGE
        ):
            self._stream_status(s, "IMU stream rate or configuration is unqualified")
        elif not espaux.flowing(s.machine):
            self._stream_status(s, "IMU stream is not delivering samples")
        else:
            self._stream_status(s, None)

    def _maintain_stream(self, s, now: float) -> None:
        if now < self._stream_check_at:
            return
        self._stream_check_at = now + STREAM_POLL_S
        try:
            self._sync_stream(s)
        except (ValueError, OSError, TypeError) as err:
            self._stream_status(s, f"IMU stream unavailable: {err}")

    def _run(self) -> None:
        switch = self._switch
        try:
            while not self._closed.is_set():
                s = self.live.session
                if switch is not self._switch:
                    self._unbind()
                    self._reset()
                    switch = self._switch
                if not self._enabled.is_set():
                    if self._bound is not None:
                        self._unbind()
                        self._reset()
                    if s is not None:
                        self._stream_status(s, "monitor disabled")
                    self._closed.wait(STREAM_POLL_S)
                    continue
                if not self._binding_current(s):
                    self._bind(s)
                if s is not None and self._bound is not None:
                    self._maintain_stream(s, time.monotonic())
                self._poll(s, switch)
        finally:
            self._unbind()

    def _binding_current(self, s) -> bool:
        return (
            self._bound is not None
            and self._bound[0] is s
            and s.machine.link is self._bound[1]
            and self._bound[1].on_aux is self._bound[2]
        )

    def _poll(self, s, switch: object) -> None:
        try:
            source, generation, receipt, data = self._queue.get(timeout=STREAM_POLL_S)
        except Empty:
            if s is not None and self.live.session is s and self._bound is not None:
                self._consume(self.pairs.advance(time.monotonic()))
            return
        if (
            not self._enabled.is_set()
            or switch is not self._switch
            or source is not s
            or generation != self._generation
            or self.live.session is not s
            or self._bound is None
            or self._bound[0] is not s
        ):
            return
        self._consume_queued(s, receipt, data)

    def _consume_queued(self, s, receipt: float, data) -> None:
        if self._overflow.is_set():
            self._overflow.clear()
            self._report(s, "motion input queue was full")
            self._reset()
            return
        if time.monotonic() - receipt > WAIT_S:
            self._report(s, "motion input waited too long in the probe")
            self._reset()
            return
        try:
            if not isinstance(data, GyroArrival) or self.stream_unavailable is None:
                self.consume(s, receipt, s.machine.clock.now(), data)
        except (ValueError, OSError, KeyError, TypeError) as err:
            self._report(s, str(err))
            self._reset()

    def _report(self, s, reason: str | None) -> None:
        if self.live.session is s and ((self.hold and not self.hold[-1][1]) or self.samples):
            s.log.add(
                "imu_motion_probe",
                samples=self.samples,
                peak_deg=math.degrees(self.peak),
                unavailable=reason,
                reference="command",
                lag_assumed_s=LAG_S,
            )

    def _load_cal(self, s) -> None:
        calibration = store(s)
        stamp = calibration.path.stat()
        token = (stamp.st_ino, stamp.st_mtime_ns)
        if self.cal_token != token:
            if self.cal_token is not None:
                self._report(s, "camera or IMU reference changed")
                self._reset()
            self.cal_token = token
            doc = calibration.read()
            if "gyro" not in (doc.get(imucal.KEY) or {}):
                self.cal_reason = "no stored gyro calibration"
            elif imucal.stale(calibration.history()):
                self.cal_reason = "IMU calibration predates the current encoder reference"
            else:
                cal = imucal.of(doc)
                if cal.kg is None:  # (a gyro section without its gain: unknown, never a guessed unit gain, #1677)
                    self.cal_reason = "no stored gyro calibration"
                else:
                    self.cal, self.cal_reason = cal, None

    def consume(self, s, receipt: float, now: float, data: Telemetry | GyroArrival | None) -> None:
        """Consume one decoded live input on the probe's single analysis thread."""
        if data is None:
            self._report(s, "gyro stream became unqualified")
            self._reset()
            return
        if isinstance(data, Telemetry):
            if data.board_state != "on" or not data.link_up or data.qok != 0x3F or data.tripped or data.lost_pose:
                self._report(s, "board or position unavailable")
                self._reset()
                return
            self._load_cal(s)
            self._pose(s, receipt, now, data)
        elif self.cal is not None and self.hold and data.sample - LAG_S >= self.hold[0][0]:
            if not 0.0 <= now - data.received <= WAIT_S:
                self._report(s, "gyro input arrived too late")
                self._reset()
                return
            gyro = self.cal.A @ (data.rate / self.cal.kg)
            self._consume(self.pairs.gyro(data.sample, gyro, receipt))

    def _pose(self, s, receipt: float, now: float, snap: Telemetry) -> None:
        at = s.machine.host_time(snap.link_s)
        if not math.isfinite(at) or not 0.0 <= now - at <= POSE_GAP_S:
            self._report(s, "command clock unavailable")
            self._reset()
            return
        if not self._fresh_reads(at, snap):
            self._report(s, "encoder reads unavailable or stale")
            self._reset()
            return
        holding = self._holding(snap)
        if holding and (self.pairs.invalid or self.hold and not self.hold[-1][1]):
            self._report(s, self.pairs.invalid or self.cal_reason or self.window.reason)
            self.pairs = MotionPairs(LAG_S, POSE_GAP_S, GYRO_GAP_S, WAIT_S, 32, 32)
            self.window = MotionWindow()
            self.hold.clear()
            self.peak = self.samples = 0
        self.hold.append((at, holding))
        if self.cal is None:
            return
        q = Rotation.from_euler("ZYX", snap.pose[3:][::-1], degrees=True).as_quat()
        self._consume(self.pairs.attitude(at, q, receipt))

    def _holding(self, snap: Telemetry) -> bool:
        if snap.mode_kind != "Hold":
            self.q_at_rest = None
            return False
        q_read = np.asarray(snap.q_read)
        holding = self.q_at_rest is None or bool(np.max(np.abs(q_read - self.q_at_rest)) <= STILL)
        if not holding or self.q_at_rest is None:
            self.q_at_rest = q_read
        return holding

    def _fresh_reads(self, at: float, snap: Telemetry) -> bool:
        read = np.asarray(snap.t_read)
        age = snap.board_now_s - read
        if not np.isfinite(snap.q_read).all() or not np.all((age >= 0.0) & (age <= POSE_GAP_S)):
            return False
        before, changed = self.read_clock if self.read_clock else (read, np.full(6, at))
        if np.any(read < before):
            return False
        changed = np.where(read > before, at, changed)
        self.read_clock = read, changed
        return bool(np.all(at - changed <= POSE_GAP_S))

    def _consume(self, pairs) -> None:
        for pair in pairs:
            holding = next((held for at, held in reversed(self.hold) if at <= pair.t - LAG_S), None)
            if holding is None:
                continue
            if (residual := self.window.observe(pair, holding=holding)) is not None:
                self.peak = max(self.peak, residual)
                self.samples += 1
