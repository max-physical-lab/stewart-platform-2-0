"""The resting tick (host/served/realrun.py): with the drives off the hub ran its tick, its link reader and its stall watch flat out (46 % of a
core on the REAL hub). Resting, the tick is IDLE_PERIOD apart and the reader batches; an Enable going out wakes both before its frame is written.
Broken variants: no rest (800 ticks a second while off), a rest deaf to the Enable (up to IDLE_PERIOD late), a rest while something can move or
is being recorded."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.base import heap
from host.link.linkcore import IDLE_GATHER, LinkCore
from host.base.linkvocab import Status
from host.served import realrun
from host.served.realrun import IDLE_PERIOD, RealRunner
from host.session.basicmodes import Hold
from tests.machinestub import MachineStub

PERIOD = 1 / 800


class World:
    """A link clock that moves only as the tick waits; `at` maps a time to what happens then (during a wait, as another thread would do it)."""

    def __init__(self, at: dict[float, Any]):
        self.t, self.at, self.flag = 0.0, dict(at), False

    def now(self) -> float:
        return self.t

    def wall(self, dt: float) -> float:
        return dt

    def pass_(self, dt: float) -> None:
        end = self.t + dt
        for when in sorted(self.at):
            if when <= end and not self.flag:
                self.t = max(self.t, when)
                self.at.pop(when)()
                if self.flag:
                    return
        self.t = end

    # the runner's wake event
    def set(self) -> None:
        self.flag = True

    def clear(self) -> None:
        self.flag = False

    def wait(self, timeout: float) -> bool:
        if not self.flag:
            self.pass_(timeout)
        return self.flag


class Machine(MachineStub):
    def __init__(self, world: World, until: float):
        super().__init__()
        self.world, self.until, self.state = world, until, "off"
        self.drives: tuple[str, ...] = ("off",) * 6
        self.link = SimpleNamespace(enable_seq=None, idle=False, wake_tick=lambda: None, beats=dict)
        self.sent: list[tuple[float, bool]] = []  # (link s, the reader was batching)
        self.runner: RealRunner | None = None

    def status(self) -> Status:
        return Status(np.zeros(6), np.zeros(6), state=self.state, drives=self.drives)

    @property
    def msg(self):
        return SimpleNamespace(status=self.status())

    def send(self, q, t=None) -> None:
        assert t is not None  # (the engine's tick stamps every setpoint)
        self.sent.append((t, self.link.idle))
        if t >= self.until:
            assert self.runner is not None
            self.runner.stop()

    def power(self, action, leg=None) -> None:
        pass


def _host(mode: Any = None) -> Any:
    return SimpleNamespace(
        mode=Hold() if mode is None else mode, rebased=0, setpoint=None, path="mode", tick=lambda t, st: np.zeros(6)
    )


def _in(sent: list[tuple[float, bool]], a: float, b: float) -> int:
    return sum(a <= t < b for t, _ in sent)


def test_the_tick_rests_while_off_and_an_enable_wakes_it_at_once(monkeypatch):
    wake_at, on_at, off_at = 1.005, 1.105, 1.305
    machine: Machine

    def enable() -> None:  # (what RealMachine does before the POWER frame: host/machine/realmachine.py _command)
        LinkCore.set_enable_pending(cast(Any, machine.link), 1)

    def acked() -> None:
        machine.link.enable_seq, machine.state = None, "on"

    def released() -> None:
        machine.state = "off"

    world = World({wake_at: enable, on_at: acked, off_at: released})
    machine = Machine(world, until=2.305)
    runner = RealRunner(cast(Any, _host()), cast(Any, machine), cast(Any, world))
    machine.runner, runner.wake = runner, cast(Any, world)
    machine.link.wake_tick = world.set
    monkeypatch.setattr(realrun.time, "sleep", world.pass_)
    monkeypatch.setattr(realrun, "tick_thread_qos", lambda: None)
    monkeypatch.setattr(realrun, "tick_thread_time_constraint", lambda *a: None)
    runner.next = PERIOD
    try:
        runner.loop()
    finally:
        heap.powered(False)

    assert _in(machine.sent, 0.0, 1.0) == pytest.approx(1.0 / IDLE_PERIOD, abs=2)  # resting: 50 a second, not 800
    assert all(idle for t, idle in machine.sent if 0.1 < t < 1.0)  # and the reader batches
    woken = next((t, idle) for t, idle in machine.sent if t >= wake_at)
    assert woken == (pytest.approx(wake_at, abs=1e-9), False)  # at the Enable, not at the next resting tick
    assert _in(machine.sent, wake_at, wake_at + 0.1) == pytest.approx(
        80, abs=1
    )  # pending: full rate before the drives say anything
    assert _in(machine.sent, on_at, on_at + 0.1) == pytest.approx(80, abs=1)
    assert _in(machine.sent, off_at + 0.1, off_at + 0.9) == pytest.approx(
        0.8 / IDLE_PERIOD, abs=2
    )  # off again: rests again
    assert runner.overruns == 0  # a resting interval is no overrun
    assert runner.period.summary()["loop_ms_max"] < 2 * PERIOD * 1e3  # nor in the loop's period figures


ON, OFF = ("on",) * 6, ("off",) * 6


@pytest.mark.parametrize(
    ("why", "change", "rests"),
    [
        ("off and still", {}, True),
        ("motor supply off: a fault with every drive off", {"state": "fault"}, True),
        ("a fault that holds", {"state": "fault", "drives": ON}, False),
        ("a fault with one leg holding", {"state": "fault", "drives": ("off",) * 5 + ("on",)}, False),
        ("stopped: braked and holding", {"state": "stopped", "drives": ON}, False),
        ("on", {"state": "on", "drives": ON}, False),
        ("booting", {"state": "booting"}, False),
        ("the G474 says on", {"said": "on", "said_drives": ON}, False),
        ("an Enable on its way", {"enable_seq": 7}, False),
        ("recording", {"sent_log": []}, False),
        ("a rig's own host", {"mode": False}, False),
    ],
)
def test_the_tick_rests_only_when_nothing_can_move_or_is_written_down(why, change, rests):
    machine = Machine(World({}), until=0.0)
    host = _host()
    if "mode" in change:
        host.mode = None  # (host/cranklevel/rigengine.py Engine)
    runner = RealRunner(cast(Any, host), cast(Any, machine), cast(Any, machine.world))
    machine.link.enable_seq, runner.sent_log = change.get("enable_seq"), change.get("sent_log")
    st = Status(np.zeros(6), np.zeros(6), state=change.get("state", "off"), drives=change.get("drives", OFF))
    machine.state, machine.drives = change.get("said", st.state), change.get("said_drives", st.drives)
    assert runner.resting(st) == rests, why


def test_a_started_runner_is_woken_by_the_link_and_a_stopped_one_leaves_it_full_rate():
    machine = Machine(World({}), until=0.0)
    runner = RealRunner(cast(Any, _host()), cast(Any, machine), cast(Any, machine.world))
    machine.link.idle = True
    runner.loop = lambda: None  # (the start's own wiring is under test, not the tick)
    try:
        runner.start()
        assert machine.link.wake_tick == runner.wake.set and not machine.link.idle
        machine.link.idle = True
    finally:
        runner.stop()
    assert not machine.link.idle


@pytest.mark.parametrize("idle", [True, False])
def test_the_reader_batches_only_while_the_tick_rests(idle):
    slept: list[float] = []
    link = SimpleNamespace(
        tp=SimpleNamespace(read=lambda timeout: b""),
        idle=idle,
        clock=SimpleNamespace(sleep=slept.append),
        slow=SimpleNamespace(due=lambda: None),
        lagwatch=SimpleNamespace(act=None),
        log=SimpleNamespace(health=lambda: {}),
        _stats_lock=threading.Lock(),
        stats={},
        bad_done=0,
        dec=SimpleNamespace(bad=0),
    )
    LinkCore.pump(cast(Any, link), 0.01)
    assert slept == ([IDLE_GATHER] if idle else [])
