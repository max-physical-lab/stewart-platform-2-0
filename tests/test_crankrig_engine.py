"""The crank-level rig's engine, pure: a stub machine that follows (or refuses to follow) its commands, a fake clock, no link, no assets.

What it pins (host/cranklevel/rigengine.py, rigverbs.py; host/calrun/calwrites.py): an Enable holds where the legs lie; a move reaches its theta
along the min-jerk ramp; a leg that does not follow its command beyond the limit is braked (stop, holding) and the loop reports it; a
release is the machine's own (its refusal reaches the caller); the verb table lets a platform rig refuse the legs verbs by name."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.contract import verbs
from host.calrun.calcurrent import write as write_current
from host.calrun.calwrites import ZERO_SOURCES, zero_apply
from host.cranklevel import rigfold, stoptail
from host.cranklevel import rigverbs as crank
from host.base.refused import Refused
from host.cranklevel.rigengine import Engine
from host.link import wire
from host.link.calmodel import IDENTITY
from host.machine.absent import AbsentMachine
from host.machine.machine import MachineView
from host.machine.realmachine import RealMachine
from host.served.loopstats import LoopStats
from host.served.realrun import RealRunner
from host.session.scriptrun import ScriptRun
from host.tapes import tape
from tests.livestub import session_stub


class Clock:
    scale = 1.0

    def __init__(self):
        self.t = 0.0

    def now(self) -> float:
        return self.t


class Log:
    def __init__(self):
        self.rows: list[tuple] = []

    def add(self, kind: str, **fields) -> dict:
        self.rows.append((kind, fields))
        return fields


class Machine:
    """The G474 as the engine sees it: `state`, `q` (rad, what it reads), `send` (what the host commands), `power` (recorded). `follow`
    False: the legs do not move whatever is sent (a leg that cannot follow). Besides MachineView (host/machine/machine.py), it carries
    the served link facts the crank rig and its runner read (`msg`, `holds`, `reader_failed`), as a live link with every reading
    valid (qok all, nothing lost: what RealMachine says while its link is up) that holds no STATUS message and no reader failure;
    test_the_stub_has_what_the_rig_reads pins the names against the real served machines."""

    msg = None  # the newest STATUS message: none kept (the engine reads q, not the message)
    link = None  # no device (ServedMachine.link: the runner's stall watch reads it)
    qok = wire.QOK_ALL
    lost = None
    hold_enable = None
    has_firmware = False
    reader_failed = None

    def host_silence(self):
        return None  # no HEALTH tail: nothing said about the host's silence

    def __init__(self, state: str = "on", follow: bool = True):
        self.state, self.follow = state, follow
        self.q = np.zeros(6)
        self.t = np.zeros(6)
        self.drives = ["on"] * 6 if state == "on" else ["off"] * 6
        self.fault = ""
        self.sent: list[np.ndarray] = []
        self.powers: list[tuple] = []
        self.calib = None
        self.expect = 0

    def holds(self, cfg: int) -> bool:
        return False

    def health(self) -> list:
        return []

    def status(self):
        return SimpleNamespace(state=self.state, drives=list(self.drives), fault=self.fault, q=self.q.copy(), t=self.t.copy(), clearable=False)

    def send(self, q, t: float) -> None:
        self.sent.append(np.asarray(q, float).copy())
        if self.follow:
            self.q = np.asarray(q, float).copy()

    def power(self, action: str, leg: int | None = None) -> None:
        self.powers.append((action, leg))
        if action == "enable":
            self.state, self.drives = "on", ["on"] * 6
        elif action in ("release", "stop"):
            self.state, self.drives = ("off" if action == "release" else "stopped"), ["off"] * 6

    def motor_power(self, level: int):  # the crank rig never switches the motor supply (the power motor verb does): a call is a bug
        raise AssertionError("the crank-level rig does not switch the motor supply")

    def motor_supply(self) -> None:  # no switch on the stub: None, as AbsentMachine answers
        return None


def session(machine: Machine, rev: int | None = 3):
    calib = SimpleNamespace(zero_error=np.zeros(6), turns=(0,) * 6, current_ma=(1000,) * 6, rev=rev)
    runner = SimpleNamespace(
        stop=lambda: None, lock=_NoLock(), attach=lambda host: None, period=LoopStats(800.0), rate=500.0, failed=None
    )  # (RealRunner.failed)
    return session_stub(machine=machine, calib=calib, clock=Clock(), log=Log(), runner=runner)


class _NoLock:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def engine(machine: Machine) -> Engine:
    return Engine(session(machine), runs_dir="/nonexistent", machine="stub")


def tick(eng: Engine, n: int = 1, dt: float = 0.005) -> None:
    """One loop iteration: the status in, the host's angles out (what the runner does at its tick)."""
    for _ in range(n):
        eng.clock.t += dt
        t = eng.clock.now()
        eng.m.send(eng.tick(t, eng.m.status()), t)


def test_a_legs_tape_names_the_crank_rig(tmp_path):
    """The header of a crank run's tape says the crank rig recorded it: the engine passes it, no environment variable is read (#861)."""
    eng = Engine(session(Machine(state="on")), runs_dir=str(tmp_path), machine="stub", make_run=ScriptRun.for_start)
    tick(eng)
    assert eng.c_deg is not None
    eng.start_run({"mode": "arrive", "to": float(eng.theta(eng.c_deg)[0]) + 5.0, "peak": 30}, epoch=0)
    tick(eng)  # the run's first 'on' tick opens its file
    run = eng.run
    run.end("aborted", "test", eng.clock.now())
    assert run.settle(10)  # the writer thread writes the file
    assert tape.header_of(run.file)["rig"] == "crank-level"


def test_a_stream_ends_when_a_run_takes_the_legs_and_does_not_come_back_with_the_run_s_end(tmp_path):
    """#1146: a stream target set before a run must not be read again by the tick that follows the run (the legs would go to it unasked)."""
    eng = Engine(session(Machine(state="on")), runs_dir=str(tmp_path), machine="stub", make_run=ScriptRun.for_start)
    tick(eng)
    assert eng.c_deg is not None
    eng.stream_target(np.full(6, 40.0), epoch=0)
    tick(eng, 10)
    assert eng.stream_rad is not None
    eng.start_run({"mode": "arrive", "to": float(eng.theta(eng.c_deg)[0]) + 5.0, "peak": 30}, epoch=0)
    assert eng.stream_rad is None
    tick(eng)
    run = eng.run
    run.end("aborted", "test", eng.clock.now())
    assert run.settle(10)
    before = eng.c_deg.copy()
    tick(eng, 50)  # the run is over: nothing is streaming, the legs stay where the run left them
    assert np.allclose(eng.c_deg, before)


def test_enable_holds_where_the_legs_lie():
    m = Machine(state="off")
    m.q = np.radians([10, 20, 30, 40, 50, 60.0])
    eng = engine(m)
    eng.begin_enable()
    assert m.powers == [("enable", None)] and eng.task == "enabling"
    tick(eng)
    assert eng.c_deg is not None and np.allclose(eng.c_deg, np.degrees(m.q))  # holding where it lies, not at pose 0
    assert eng.task == "holding"


def test_a_move_reaches_its_theta_and_says_so():
    m = Machine(state="on")
    eng = engine(m)
    tick(eng, 2)
    eng.start_move([0, 1], th=40.0, speed=7.0 / 15, epoch=0)
    tick(eng, 1000, dt=0.01)  # 10 s: the ramp (1.875 x its span / peak) is over
    assert eng.ramp_deg is None and eng.note.startswith("at 40")
    assert np.allclose(eng.theta(np.degrees(m.q))[[0, 1]], 40.0, atol=0.05)  # the moved legs read the theta; the others hold


def test_a_leg_that_does_not_follow_is_braked_and_held():
    m = Machine(state="on", follow=False)
    eng = engine(m)
    tick(eng, 2)
    eng.start_move([2], th=60.0, speed=7.0 / 15, epoch=0)
    for _ in range(20000):  # until the leg has lagged its command past the ramp's limit
        if eng.c_deg is None:
            break
        tick(eng, 1, dt=0.005)
    assert eng.c_deg is None and eng.task.startswith("stopped:")
    assert eng.tails is not None and eng.tails.wait(10), "the stop's I/O never ran (#269)"
    assert ("stop", None) in m.powers  # the machine was told stop (braked and holding), never released


def test_release_is_the_machines_and_its_refusal_reaches_the_caller():
    class Refusing(Machine):
        def power(self, action, leg=None):
            if action == "release":
                raise ValueError("release: leg 3 has no valid position")
            super().power(action, leg)

    m = Refusing(state="on")
    eng = engine(m)
    tick(eng, 2)
    tail = crank.crank_power(eng, "release")  # the state under the lock; its G474 release is the tail
    assert tail is not None
    with pytest.raises(ValueError, match="no valid position"):
        eng.run_after_lock(tail)  # the refusal reaches the caller, after the lock is released (#274)
    assert eng.release_pending is False, "the refused release left its flag set"


def test_a_blocked_stop_worker_fails_the_waiting_caller_instead_of_hanging_it(monkeypatch):
    """#1126: one I/O that never returns on the stop worker must not hang every release and enable queued behind it."""
    monkeypatch.setattr(stoptail, "TAIL_WAIT", 0.3)
    eng = engine(Machine(state="on"))
    tick(eng, 2)
    assert eng.tails is not None
    stuck = threading.Event()

    def blocked() -> None:  # (a Stop's I/O that blocks)
        stuck.wait(5.0)

    eng.tails.submit(blocked)
    try:
        with pytest.raises(TimeoutError, match="did not finish"):
            eng.run_after_lock(lambda: None)
    finally:
        stuck.set()
    assert eng.tails.wait(5.0)


def test_a_fold_whose_stop_io_never_finishes_ends_stopped_and_says_so(monkeypatch):
    monkeypatch.setattr(stoptail, "TAIL_WAIT", 0.3)
    m = Machine(state="on")
    eng = engine(m)
    tick(eng, 2)
    assert eng.tails is not None
    stuck = threading.Event()

    def blocked() -> None:  # (the fold's own Stop I/O queues behind it)
        stuck.wait(5.0)

    eng.tails.submit(blocked)
    try:
        rigfold.fold_zero(eng, [0])
        rigfold.wait(eng, 2.0)
        assert eng.task.startswith("fold failed (stopped)") and "did not finish" in eng.task
    finally:
        stuck.set()
    assert eng.tails.wait(5.0)


def test_move_is_refused_out_of_range_and_by_state():
    m = Machine(state="off")
    eng = engine(m)
    with pytest.raises(Refused):
        crank.move(eng, {"legs": "all", "target": 40.0}, 0)  # not on: refused by the state (start_move)
    m2 = Machine(state="on")
    eng2 = engine(m2)
    tick(eng2, 2)
    with pytest.raises(Refused, match="theta"):
        crank.move(eng2, {"legs": "all", "target": 120.0}, 0)
    with pytest.raises(Refused, match="legs"):
        crank.legs_of([6])


def test_legs_of_parses_all_one_and_lists():
    assert crank.legs_of("all") == [0, 1, 2, 3, 4, 5]
    assert crank.legs_of("2,4") == [2, 4]
    assert crank.legs_of(3) == [3]
    with pytest.raises(Refused):
        crank.legs_of("7")


def test_the_companion_stop_brakes_a_machine_that_is_on():
    m = Machine(state="on")
    eng = engine(m)
    tick(eng, 2)
    eng.stop()  # the session closing: braked and holding, never released
    assert ("stop", None) in m.powers and eng.c_deg is None


def test_a_failed_tick_of_the_crank_rig_ends_the_one_tick_and_brakes():
    m = Machine(state="on")
    eng = engine(m)
    tick(eng, 2)

    def boom():
        raise RuntimeError("the status broke")

    m.status = boom  # every tick now raises
    from host.link.linkio import Clock as LinkClock  # the runner waits on wall time: the link's clock

    runner = RealRunner(eng, m, LinkClock(), rate=500.0)  # pyright: ignore[reportArgumentType]: the crank rig's engine is the runner's host (the one tick's protocol)
    runner.start()
    assert runner.thread is not None
    runner.thread.join(2.0)
    assert runner.failed and "the status broke" in runner.failed
    assert ("stop", None) in m.powers


def test_calibration_verbs_refuse_before_they_touch_the_store():
    on = Machine(state="on")
    eng = engine(on)
    tick(eng, 2)
    with pytest.raises(Refused, match="takes a current only while off"):
        write_current(eng.s, eng.m, eng.lock, [1000.0] * 6)
    with pytest.raises(Refused, match="zero it off or stopped"):
        zero_apply(eng, [0], [0.0] * 6, expect_rev=3)
    off = Machine(state="off")
    eng2 = engine(off)
    with pytest.raises(Refused, match="rev"):
        zero_apply(eng2, [0], [0.0] * 6, expect_rev=9)
    assert ZERO_SOURCES == ("manual", "landing")


def test_the_legs_verbs_on_each_rig():
    v = verbs.find({"type": "move"})
    assert v is not None and v.rigs == frozenset({verbs.CRANK, verbs.PLATFORM})  # one move row, typed by rig
    assert verbs.allowed(v, "real", verbs.CRANK) is None and verbs.allowed(v, "real", verbs.PLATFORM) is None
    assert verbs.allowed(verbs.find({"type": "calrun", "action": "current"}), "real", verbs.PLATFORM) is None  # both rigs set the current
    assert verbs.allowed(verbs.find({"type": "calrun", "action": "trim"}), "real", verbs.PLATFORM) is None  # an increment on either (host/calrun/caltrim.py)
    assert str(verbs.allowed(verbs.find({"type": "power", "action": "recover"}), "real", verbs.PLATFORM)).startswith("not_on_rig")


def test_theta_is_not_folded_when_a_leg_crosses_a_turn_boundary():
    """r_deg is the G474's absolute crank angle in the calibrated frame: its residue plus its whole turns, kept continuous across the
    residue's wrap (firmware/g474/core/fw_turn.c; host/link/wire.py ORIGIN). So a leg that crosses a turn boundary arrives without a jump, and the
    engine must read it as it comes: no fold to the residue. The ramp below takes leg 0 from theta 20 to 40, q from -4 to -24 deg,
    across the boundary at q = -22.5: theta follows the command within 0.05 deg, and no tick jumps by a turn (22.5 deg)."""
    m = Machine(state="on")
    eng = engine(m)
    m.q = np.radians([16.0 - 20.0, 0, 0, 0, 0, 0])
    tick(eng, 2)
    eng.start_move([0], th=40.0, speed=7.0 / 15, epoch=0)
    steps, last = [], float(eng.theta(np.degrees(m.q))[0])
    for _ in range(2000):
        tick(eng, 1, dt=0.01)
        now = float(eng.theta(np.degrees(m.q))[0])
        steps.append(abs(now - last))
        last = now
        if eng.ramp_deg is None:
            break
    assert eng.ramp_deg is None
    assert max(steps) < 1.0  # no jump of a turn at the boundary
    assert abs(last - 40.0) < 0.05


def test_the_stub_has_what_the_rig_reads():
    """The stub carries every MachineView member and the served link facts the crank rig reads on its machine (`msg`, `holds`,
    `reader_failed`) and its runner (`failed`), and the real served machines (RealMachine, AbsentMachine) carry the same names. A stub that
    falls behind the machines fails here, not as an AttributeError inside a tick."""
    names = [n for n in vars(MachineView) if not n.startswith("_")] + ["msg", "holds", "reader_failed"]
    real = RealMachine(cast(Any, lambda: None), IDENTITY)  # (no pipe is opened: nothing here connects)
    for obj in (Machine(), AbsentMachine("no device"), real):
        assert [n for n in names if not hasattr(obj, n)] == [], type(obj).__name__
    assert hasattr(session(Machine()).runner, "failed")


def test_zero_sources_are_one_table_and_each_machine_names_what_it_takes():
    """#855: both machines' checks and their messages come from SOURCE_ON; both take manual and landing."""
    from host.calrun import calwrites

    assert set(calwrites.ZERO_SOURCES) == set(calwrites.SOURCE_ON) and all(on and set(on) <= {"platform", "crank"} for on in calwrites.SOURCE_ON.values())
    for machine, said in (("platform", "manual or landing"), ("crank", "manual or landing")):
        taken = [s for s in calwrites.ZERO_SOURCES if machine in calwrites.SOURCE_ON[s]]
        for source in taken:
            calwrites.source_ok({"source": source}, machine)
        with pytest.raises(ValueError, match=said):
            calwrites.source_ok({"source": "fold"}, machine)
