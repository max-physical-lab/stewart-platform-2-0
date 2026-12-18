"""The time a tick is given (host/served/realrun.py RealRunner.loop, #782): the one the lock was taken at, so the STATUS it reads is never newer
than the tick's time. Broken variant: the time before the lock wait (a tick that waited 60 ms for a command or a plan stamps its STATUS 60 ms
early; the clock fit's uplink minimum (host/clock/model.py) then sits that far below the truth and its offset reads high for minutes)."""

from __future__ import annotations

import math
import threading
import time
from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from host.base.linkvocab import Status
from host.base.rate import HOST_HZ
from host.link import wire
from host.safety.accel import A_LIM, A_PLAN, guard_readings
from host.served import realrun
from host.served.realrun import RealRunner
from tests.machinestub import MachineStub

HOLD = 0.06  # wall s another thread holds the lock while a tick is due


class WallClock:
    def now(self) -> float:
        return time.monotonic()

    def wall(self, dt: float) -> float:
        return dt


class Machine(MachineStub):
    """Its STATUS read is stamped with the clock: when the tick read it."""

    def __init__(self, clock: WallClock):
        super().__init__()
        self.clock, self.read_at = clock, []

    def status(self):
        self.read_at.append(self.clock.now())
        return Status(np.zeros(6), np.zeros(6), state="off")

    @property
    def msg(self):
        return SimpleNamespace(status=Status(np.zeros(6), np.zeros(6), state="off"))

    def send(self, q, t=None):
        pass


class Host:
    rebased = 0
    mode = None  # no pose mode (the runner's host protocol)

    def __init__(self):
        self.ticks = []

    def tick(self, t, st):
        self.ticks.append(t)
        return np.zeros(6)


def test_a_tick_that_waited_for_the_lock_is_stamped_after_the_wait(monkeypatch):
    monkeypatch.setattr(realrun, "tick_thread_qos", lambda: None)
    monkeypatch.setattr(realrun, "tick_thread_time_constraint", lambda *a: None)
    clock = WallClock()
    machine, host = Machine(clock), Host()
    r = RealRunner(cast(Any, host), cast(Any, machine), cast(Any, clock), rate=100.0)
    held, release = threading.Event(), threading.Event()

    def hold():
        with r.lock:
            held.set()
            release.wait()

    h = threading.Thread(target=hold)
    h.start()
    held.wait()
    r.next = clock.now()  # a tick is due now, and the lock is held
    loop = threading.Thread(target=r.loop)
    loop.start()
    time.sleep(HOLD)
    release.set()
    h.join()
    time.sleep(0.05)
    r.stop()
    loop.join(2.0)
    assert host.ticks and len(host.ticks) == len(machine.read_at)
    assert all(t >= read - 1e-3 for t, read in zip(host.ticks, machine.read_at, strict=True)), (
        host.ticks[0],
        machine.read_at[0],
    )


class SendMachine(Machine):
    """It keeps every TARGET as the board reads it back (the wire's tag); the runner sends one each tick, drives on or off."""

    def __init__(self, clock: WallClock):
        super().__init__(clock)
        self.sent: list[tuple[float, float]] = []  # (tick time sent with, tag the board reads)

    def send(self, q, t=None):
        assert t is not None
        back = wire.decode(wire.encode(wire.Target(t, np.asarray(q, float)))[:-1])
        self.sent.append((t, back.tag))


def test_the_tick_time_is_the_tags_time_so_the_board_reads_the_pose_at_the_time_it_was_computed_for(monkeypatch):
    """#1433: the wire rounds the tag to whole µs; a tick's pose computed at the unrounded time was read by the board's acceleration guard
    up to ±125 deg/s² off under tick jitter (a move home planned at 4943 read 5003–5046). The clock here is monotonic floats, off the µs grid."""
    monkeypatch.setattr(realrun, "tick_thread_qos", lambda: None)
    monkeypatch.setattr(realrun, "tick_thread_time_constraint", lambda *a: None)
    clock = WallClock()
    machine, host = SendMachine(clock), Host()
    r = RealRunner(cast(Any, host), cast(Any, machine), cast(Any, clock), rate=400.0)
    r.next = clock.now()
    loop = threading.Thread(target=r.loop)
    loop.start()
    time.sleep(0.05)
    r.stop()
    loop.join(2.0)
    assert len(host.ticks) >= 3
    assert all(wire.tag_time(t) == t for t in host.ticks), host.ticks[:3]
    assert machine.sent and all(t == tag for t, tag in machine.sent), machine.sent[:3]


def _move_peak(t: np.ndarray, at: np.ndarray) -> float:
    """The board's reading (host/safety/accel.py guard_readings, its arithmetic) of a minimum-jerk crank move planned at A_PLAN: tags t,
    angles computed at times `at`, carried as float32 (the TARGET's angles)."""
    d = np.radians(12.44)
    dur = math.sqrt(10 / math.sqrt(3) * 12.44 / A_PLAN)
    u = np.clip((at - at[0]) / dur, 0, 1)
    q = (d * (10 * u**3 - 15 * u**4 + 6 * u**5)).astype(np.float32).astype(float)
    return float(guard_readings(t, np.repeat(q[:, None], 6, axis=1))[1].max())


def test_a_move_planned_within_the_cap_reads_within_it_on_jittered_ticks_only_at_the_tags_time():
    """Why the tick time is the tag's (#1433 replay): 100 tick schedules 10 µs late on average, the move's angles computed at the tag's
    time read under A_LIM every time; computed at the unrounded time (broken variant) the same schedules read over it."""
    rng = np.random.default_rng(1433)
    at_tag, at_raw = [], []
    for _ in range(100):
        t = 30.0 + rng.uniform(0, 1e-3) + np.arange(120) / HOST_HZ + rng.exponential(10e-6, 120)
        tags = np.array([wire.tag_time(x) for x in t])
        at_tag.append(_move_peak(tags, tags))
        at_raw.append(_move_peak(tags, t))
    assert max(at_tag) < A_LIM, max(at_tag)
    assert max(at_raw) > A_LIM, max(at_raw)
