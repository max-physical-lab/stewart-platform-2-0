"""The calibrated zeros the host tells the realtime daemon (host/served/rtrun.py `cal_late`, #1961). A `set_cal_zero` the daemon did not answer in
time is said once and sent again; until it is taken no motion reaches the daemon, a new one and an Enable are refused, and a hold still goes out. The
second in a row is the host's death, as two lost holds are (tests/test_stop_rests.py). An Enable is refused as well while a calibration is on its way
(`enable_late`): zeros that arrive on a machine that is on turn its cranks."""

import json
import os
import signal
import threading
import time
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import psutil
import pytest

from host.base.clock import Clock
from host.base.refused import CAL_LATE, Refused, refused_for
from host.cal import zerogate
from host.cal.calibrate import HOME
from host.link.calmodel import COUNT, same_zeros
from host.rtclient.conn import RtError, RtRpcRefused
from host.served.realmove import Go
from host.served.rtrun import RtRunner
from host.session.host import Follow, Hold
from kin.lash import LashIK
from tests.livestub import host_stub, live_stub, resting_machine, session_stub
from tests.realws import claimed_ws, emu_server, enable_on, home_on, next_msg, run, until
from tests.rtstub import sp2_daemon_binary
from tests.waiting import wait_until

LATE = RtError("IPC RPC 'set_cal_zero' (id=7) timed out after 1.00 s")
FULL = RtRpcRefused("cmd queue full")
ZERO, NEW = 0.01, 0.02  # rad, leg 0
BACKLASH = np.radians([0.8, 2.3, 1.1, 1.6, 0.9, 2.0])  # rad, one a leg: the size the real drives' has


class _Daemon:
    """The daemon's client as the runner drives it: `sent`, what it was sent, in order, a zero as its leg 0. `zeros`: what its zeros meet in turn, a
    call that raises or returns (then each one is taken); `holds`: the same of its holds."""

    connected = True

    def __init__(self, *zeros: Any) -> None:
        self.sent: list[str | float] = []
        self.zeros, self.holds = list(zeros), []

    def rpc(self, cmd: str, params: dict | None = None, timeout_s: float = 2.0) -> str:
        if cmd in ("hold", "set_cal_zero"):
            assert timeout_s == 1.0  # (as long as a Stop's hold may have to wait for the loop)
        if cmd != "set_cal_zero":
            self.sent.append(cmd)
            if cmd == "hold" and self.holds:
                self.holds.pop(0)()
            return "ok"
        assert params is not None
        self.sent.append(round(params["cal"][0], 6))
        if self.zeros:
            self.zeros.pop(0)()
        return "ok"

    def begin_rpc(self, cmd: str, params: dict | None = None, timeout_s: float = 2.0) -> Any:
        self.sent.append(cmd)
        return SimpleNamespace(wait=lambda: "ok")

    def load_trajectory(self, *a: Any, **kw: Any) -> None:
        self.sent.append("load_trajectory")

    def send_pose_target(self, *a: Any) -> None:
        self.sent.append("pose")


def _raises(e: Exception) -> Any:
    def call() -> None:
        raise e

    return call


class _Plan:
    T, end = 0.05, np.zeros(6)

    def __call__(self, t: float) -> np.ndarray:
        return self.end


def _recovery_home() -> Go:
    """A Home bound to the camera's whole-turn proof (host/cal/zerogate.py arm_home_recovery), with the evidence at hand."""
    go = Go(_Plan())
    go.recovery_epoch, go.recovery_check = 0, lambda: None
    go.recovery_deadline = lambda: time.monotonic() + 60.0
    return go


@pytest.fixture
def driven():
    """`driven(mode, *zeros)`: a runner whose host has a zero the daemon was not told yet and runs `mode`, its loop started; stopped at the end.
    `holds`: as `_Daemon` has them."""
    runners: list[RtRunner] = []

    def start(mode: Any, *zeros: Any, holds: tuple = ()) -> tuple[RtRunner, _Daemon, list]:
        rows: list = []
        machine, client = resting_machine(turns_proven=True, turns_epoch=0), _Daemon(*zeros)
        client.holds = list(holds)
        machine.client, machine.resume_motion = client, lambda cone=None: None
        host = host_stub(power="on", mode=mode, cal=np.full(6, ZERO))
        runner = RtRunner(host, machine, cast(Clock, SimpleNamespace(now=lambda: 0.0)), 400.0)
        runner.log = SimpleNamespace(add=lambda kind, **fields: rows.append((kind, fields)))
        runners.append(runner)
        runner.start()
        return runner, client, rows

    yield start
    for runner in runners:
        runner.stop()


@pytest.mark.parametrize("error", [LATE, FULL], ids=["timed out", "queue full"])
@pytest.mark.parametrize(
    ("mode", "first"),
    [
        (lambda: Go(_Plan()), "load_trajectory"),
        (_recovery_home, "load_trajectory"),
        (lambda: Follow(lambda t: np.zeros(6)), "pose"),
    ],
    ids=["a move", "a recovery home", "a stream"],
)
def test_no_motion_reaches_the_daemon_before_it_took_the_zeros(driven, mode, first, error):
    runner, daemon, rows = driven(mode(), _raises(error))
    wait_until(lambda: first in daemon.sent or runner.failed, 5.0, "the motion")
    assert runner.failed is None and runner.cal_late is None
    assert daemon.sent[:3] == [ZERO, ZERO, first]
    assert rows == [("cal_sync_late", {"why": str(error)})]


def test_a_move_under_way_when_an_answer_is_lost_is_not_started_again(driven):
    runner, daemon, _rows = driven(Go(_Plan()), lambda: None, _raises(LATE))
    wait_until(lambda: "start_trajectory" in daemon.sent or runner.failed, 5.0, "the move's start")
    for zero, times in ((NEW, 2), (ZERO, 2)):  # (the second one: the loop has gone round with the zeros taken)
        runner.host.cal = np.full(6, zero)
        wait_until(lambda z=zero, n=times: daemon.sent.count(z) == n or runner.failed, 5.0, "the zeros")
    assert runner.failed is None
    assert daemon.sent == [ZERO, "load_trajectory", "start_trajectory", NEW, NEW, ZERO]


def test_a_stream_under_way_pauses_until_the_daemon_took_the_zeros(driven):
    runner, daemon, _rows = driven(Follow(lambda t: np.zeros(6)), lambda: None, _raises(LATE))
    wait_until(lambda: "pose" in daemon.sent or runner.failed, 5.0, "the stream")
    runner.host.cal = np.full(6, NEW)
    wait_until(
        lambda: daemon.sent.count(NEW) == 2 and daemon.sent[-1] == "pose" or runner.failed, 5.0, "the stream again"
    )
    first = daemon.sent.index(NEW)
    assert runner.failed is None and daemon.sent[first : first + 3] == [NEW, NEW, "pose"]


def test_a_lost_hold_and_lost_zeros_are_two_first_ones(driven):
    runner, daemon, rows = driven(Hold(np.zeros(6), "idle"), _raises(LATE), holds=(_raises(LATE),))
    wait_until(lambda: daemon.sent.count("hold") == 2 or runner.failed, 5.0, "both sent again")
    assert runner.failed is None and daemon.sent == [ZERO, "hold", ZERO, "hold"]
    assert [kind for kind, _ in rows] == ["cal_sync_late", "hold_unanswered"]


def test_a_hold_does_not_wait_for_the_zeros(driven):
    runner, daemon, _rows = driven(Hold(np.zeros(6), "idle"), _raises(LATE))
    wait_until(lambda: len(daemon.sent) >= 3 or runner.failed, 5.0, "the zeros sent again")
    assert runner.failed is None and daemon.sent == [ZERO, "hold", ZERO]


def test_the_second_in_a_row_ends_the_host(driven):
    runner, daemon, rows = driven(Go(_Plan()), _raises(LATE), _raises(LATE))
    wait_until(lambda: "stop" in daemon.sent, 5.0, "the stop to the drives")
    assert daemon.sent == [ZERO, ZERO, "stop"] and str(LATE) in str(runner.failed)
    assert [kind for kind, _ in rows][:2] == ["cal_sync_late", "host_died"]


def test_a_zero_that_was_taken_between_two_lost_ones_starts_the_count_over(driven):
    taken = threading.Event()
    runner, daemon, rows = driven(Hold(np.zeros(6), "idle"), _raises(LATE), taken.set, _raises(LATE))
    assert taken.wait(5.0)
    runner.host.cal = np.full(6, NEW)
    wait_until(lambda: daemon.sent.count(NEW) == 2 or runner.failed, 5.0, "the new zeros sent again")
    assert runner.failed is None and [kind for kind, _ in rows] == ["cal_sync_late"] * 2


def test_a_zero_back_at_what_the_daemon_last_took_is_sent_after_a_lost_one(driven):
    """A lost answer does not say whether the daemon took the zero: what it holds is known again only once it takes another."""

    def lost() -> None:
        runner.host.cal = np.full(6, ZERO)
        raise LATE

    taken = threading.Event()
    runner, daemon, _rows = driven(Hold(np.zeros(6), "idle"), taken.set, lost)
    assert taken.wait(5.0)
    runner.host.cal = np.full(6, NEW)
    wait_until(lambda: daemon.sent.count(ZERO) == 2 or runner.failed, 5.0, "the zeros sent again")
    assert runner.failed is None and [x for x in daemon.sent if x != "hold"] == [ZERO, NEW, ZERO]


def test_nothing_starts_and_no_drive_is_enabled_while_the_zeros_are_not_confirmed(driven):
    asked, answer = threading.Event(), threading.Event()

    def slow() -> None:
        asked.set()
        assert answer.wait(10.0)

    runner, _daemon, _rows = driven(Hold(np.zeros(6), "idle"), _raises(LATE), slow)
    session = session_stub(host=runner.host, runner=runner, machine=resting_machine())
    live = live_stub(session=session, spec=SimpleNamespace(kind="emu"))
    assert asked.wait(5.0)
    try:
        for action in ("move", "move_home"):
            for installing in (False, True):
                why = zerogate.drive_gate(live, installing=installing, action=action)
                assert why is not None and "not confirmed" in why and refused_for(action, why).code == CAL_LATE
        with pytest.raises(Refused, match="enable: .*not confirmed") as e:
            session.power_rules("enable")
        assert e.value.code == CAL_LATE
        assert session.power_rules("stop") is False and session.power_rules("release") is True  # (off already)
    finally:
        answer.set()
    wait_until(lambda: runner.cal_late is None, 5.0, "the zeros taken")
    assert zerogate.drive_gate(live) is None and session.power_rules("enable") is False


class _Slow:
    """The daemon's answer to one `set_cal_zero`, that comes when the test says so."""

    def __init__(self) -> None:
        self.asked, self.answer = threading.Event(), threading.Event()

    def __call__(self) -> None:
        self.asked.set()
        assert self.answer.wait(10.0)


def _enable(runner: RtRunner) -> str | None:
    """The code an Enable is refused with now (None: it goes)."""
    try:
        session_stub(host=runner.host, runner=runner, machine=resting_machine()).power_rules("enable")
    except Refused as e:
        return e.code
    return None


def test_no_drive_is_enabled_on_a_calibration_that_is_still_on_its_way(driven):
    slow = [_Slow(), _Slow(), _Slow()]
    runner, daemon, _rows = driven(Hold(np.zeros(6), "idle"), *slow)
    try:
        assert slow[0].asked.wait(5.0) and _enable(runner) == CAL_LATE  # (the session's first one)
        slow[0].answer.set()
        wait_until(lambda: _enable(runner) is None, 5.0, "the zeros taken")
        runner.host.cal = np.full(6, NEW)
        assert _enable(runner) == CAL_LATE  # (no round of the loop has seen it, or its answer is awaited)
        assert slow[1].asked.wait(5.0) and _enable(runner) == CAL_LATE
        runner.host.cal = np.full(6, ZERO)  # what the daemon took before, with NEW on its way
        assert _enable(runner) == CAL_LATE and runner.cal_late is None
        slow[1].answer.set()  # (it has taken NEW, which is not the host's any more)
        assert slow[2].asked.wait(5.0) and _enable(runner) == CAL_LATE
    finally:
        for one in slow:
            one.answer.set()
    wait_until(lambda: _enable(runner) is None or runner.failed, 5.0, "the zeros taken")
    assert runner.failed is None and [x for x in daemon.sent if x != "hold"] == [ZERO, NEW, ZERO]


def test_an_enable_does_not_wait_for_the_trim_of_the_backlash(driven):
    """With the drives off that trim changes with each count of the encoders: the calibration is the daemon's already."""
    slow = _Slow()
    runner, daemon, _rows = driven(Hold(np.zeros(6), "idle"), lambda: None, slow)
    wait_until(lambda: _enable(runner) is None, 5.0, "the zeros taken")
    trim = runner.host.trim_target
    runner.host.trim_target = lambda: trim() + 1e-4
    try:
        assert slow.asked.wait(5.0) and _enable(runner) is None
    finally:
        slow.answer.set()
    wait_until(lambda: "hold" in daemon.sent, 5.0, "the hold")
    assert runner.failed is None


def test_a_calibration_that_leaves_the_zeros_as_they_were_told_is_the_daemons(driven):
    """One changed by less than the sum with the trim can show: nothing is sent for it."""
    runner, daemon, _rows = driven(Hold(np.zeros(6), "idle"))
    wait_until(lambda: _enable(runner) is None, 5.0, "the zeros taken")
    runner.host.trim_target = lambda: np.full(6, ZERO)
    runner.host.cal = np.full(6, NEW)
    wait_until(lambda: _enable(runner) is None or runner.failed, 5.0, "the Enable")
    assert runner.failed is None and [x for x in daemon.sent if x != "hold"] == [ZERO]


def _told(daemon: _Daemon) -> list[float]:
    return [x for x in daemon.sent if isinstance(x, float)]


def test_a_plate_in_motion_does_not_tell_the_daemon_its_zeros_again(driven):
    """#2035: the backlash's offset comes out with other last bits at each setpoint. It was told each time, 50 times a second on a moving plate, and
    no target went out before the daemon had answered."""
    runner, daemon, _rows = driven(Follow(lambda t: np.zeros(6)))

    def rounds() -> None:
        n = daemon.sent.count("pose") + 2  # (the first may be of the round under way)
        wait_until(lambda: daemon.sent.count("pose") >= n or runner.failed, 5.0, "two more targets")

    rounds()
    runner.host.lash = LashIK(runner.host.ik, BACKLASH)
    rounds()
    told, offsets = len(_told(daemon)), set()
    for i in range(30):
        with runner.lock:
            runner.host.setpoint = np.array([2 * np.sin(i), np.cos(i), 0.0, 4 * np.sin(i / 3), 3 * np.cos(i / 5), 0.0])
            offsets.add(runner.host.trim_target().tobytes())
        rounds()
    assert runner.failed is None and len(offsets) == 30  # (the premise: no two are bit for bit the same)
    assert len(_told(daemon)) == told == 2  # (the calibration, and with the backlash)


def test_zeros_that_creep_are_told_before_they_are_a_count_off(driven):
    runner, daemon, _rows = driven(Hold(np.zeros(6), "idle"))
    wait_until(lambda: _enable(runner) is None, 5.0, "the zeros taken")
    for i in range(1, 13):
        runner.host.cal = np.full(6, ZERO + i * COUNT / 5)
        wait_until(lambda: _enable(runner) is None or runner.failed, 5.0, "the loop's look at them")
        assert abs(_told(daemon)[-1] - runner.host.cal[0]) <= COUNT / 2 + 1e-6  # (`sent` has six decimals)
    assert runner.failed is None and len(_told(daemon)) == 5  # (each third step is 0.6 of a count on)


def test_a_calibration_a_single_count_away_is_told_and_waited_for(driven):
    slow = _Slow()
    runner, daemon, _rows = driven(Follow(lambda t: np.zeros(6)), lambda: None, slow)
    wait_until(lambda: "pose" in daemon.sent or runner.failed, 5.0, "the stream")
    runner.host.cal = np.full(6, ZERO + COUNT)
    try:
        assert slow.asked.wait(5.0) and _enable(runner) == CAL_LATE
        assert daemon.sent[-1] == round(ZERO + COUNT, 6)  # (no target after it)
    finally:
        slow.answer.set()
    wait_until(lambda: daemon.sent[-1] == "pose" or runner.failed, 5.0, "the stream again")
    assert runner.failed is None and _enable(runner) is None and len(_told(daemon)) == 2


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [
        (None, None, True),
        (None, (0.0,) * 6, False),
        ((0.0,) * 6, None, False),
        ((ZERO,) * 6, (ZERO,) * 5 + (ZERO + 0.4 * COUNT,), True),
        ((ZERO,) * 6, (ZERO,) * 5 + (ZERO - 0.6 * COUNT,), False),
        ((float("nan"),) * 6, (float("nan"),) * 6, False),
    ],
)
def test_zeros_are_the_same_within_half_a_count_of_every_leg(a, b, same):
    assert same_zeros(a, b) is same


def test_a_daemon_that_is_still_for_a_second_during_a_move_does_not_end_the_hub():
    """REAL 2026-12-24 (`quiet-daemon`): the daemon's process stopped for longer than the host waits for its answer, with the zeros to be told. The
    daemon takes its own pause for a lost link and tells the board to stop; the same hub enables again and moves."""

    async def body():
        async with emu_server(booted=True) as (c, hub, live):
            a, _me = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            await home_on(a, live)
            await until(lambda: isinstance(live.session.host.mode, Hold), 60)
            s = live.session
            path = str(sp2_daemon_binary())
            (daemon,) = [p.pid for p in psutil.Process().children(recursive=True) if p.cmdline()[:1] == [path]]
            up = [*map(float, HOME[:2]), float(HOME[2]) + 12.0, *map(float, HOME[3:])]
            await a.send_str(json.dumps({"type": "move", "target": up, "speed": 0.05}))
            await next_msg(a, "planned", timeout=90)
            go = s.host.mode
            assert isinstance(go, Go)
            await until(lambda: go.t0 is not None, 60)
            os.kill(daemon, signal.SIGSTOP)
            try:
                with s.runner.lock:
                    s.host.cal = np.full(6, 1e-3) + (0.0 if s.host.cal is None else np.asarray(s.host.cal, float))
                await until(lambda: s.runner.failed or s.log.events("cal_sync_late"), 10)
            finally:
                os.kill(daemon, signal.SIGCONT)
            assert s.runner.failed is None, s.runner.failed
            await until(lambda: s.machine.lost is None and s.status().state == "stopped", 60)
            await until(lambda: s.runner.cal_late is None, 10)
            assert s.runner.failed is None and not live.fatal and s.log.events("host_died") == []
            await enable_on(a, live, 60)
            await home_on(a, live)
            await until(lambda: isinstance(s.host.mode, Hold) and (live.idle.moved or {}).get("outcome") == "done", 60)
            assert s.runner.failed is None and s.status().state == "on", live.idle.moved
            await a.close()

    run(body(), 300)
