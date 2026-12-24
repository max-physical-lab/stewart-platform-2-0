"""The calibrated zeros the host tells the realtime daemon (host/served/rtrun.py `cal_late`, #1961). A `set_cal_zero` the daemon did not answer in
time is said once and sent again; until it is taken no motion reaches the daemon, a new one and an Enable are refused, and a hold still goes out. The
second in a row is the host's death, as two lost holds are (tests/test_stop_rests.py)."""

import json
import os
import signal
import threading
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import psutil
import pytest

from host.base.clock import Clock
from host.base.refused import CAL_LATE, Refused, refused_for
from host.cal import zerogate
from host.cal.calibrate import HOME
from host.rtclient.conn import RtError, RtRpcRefused
from host.served.realmove import Go
from host.served.rtrun import RtRunner
from host.session.host import Follow, Hold
from tests.livestub import host_stub, live_stub, resting_machine, session_stub
from tests.realws import claimed_ws, emu_server, enable_on, home_on, next_msg, run, until
from tests.rtstub import sp2_daemon_binary
from tests.waiting import wait_until

LATE = RtError("IPC RPC 'set_cal_zero' (id=7) timed out after 1.00 s")
FULL = RtRpcRefused("cmd queue full")
ZERO, NEW = 0.01, 0.02  # rad, leg 0


class _Daemon:
    """The daemon's client as the runner drives it: `sent`, what it was sent, in order, a zero as its leg 0. `zeros`: what its zeros meet in turn, a
    call that raises or returns (then each one is taken)."""

    connected = True

    def __init__(self, *zeros: Any) -> None:
        self.sent: list[str | float] = []
        self.zeros = list(zeros)

    def rpc(self, cmd: str, params: dict | None = None, timeout_s: float = 2.0) -> str:
        if cmd != "set_cal_zero":
            self.sent.append(cmd)
            return "ok"
        assert params is not None
        self.sent.append(round(params["cal"][0], 6))
        if self.zeros:
            self.zeros.pop(0)()
        return "ok"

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


@pytest.fixture
def driven():
    """`driven(mode, *zeros)`: a runner whose host has a zero the daemon was not told yet and runs `mode`, its loop started; stopped at the end."""
    runners: list[RtRunner] = []

    def start(mode: Any, *zeros: Any) -> tuple[RtRunner, _Daemon, list]:
        rows: list = []
        machine, client = resting_machine(), _Daemon(*zeros)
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
    [(Go(_Plan()), "load_trajectory"), (Follow(lambda t: np.zeros(6)), "pose")],
    ids=["a move", "a stream"],
)
def test_no_motion_reaches_the_daemon_before_it_took_the_zeros(driven, mode, first, error):
    runner, daemon, rows = driven(mode, _raises(error))
    wait_until(lambda: first in daemon.sent or runner.failed, 5.0, "the motion")
    assert runner.failed is None and runner.cal_late is None
    assert daemon.sent[:3] == [ZERO, ZERO, first]
    assert rows == [("cal_sync_late", {"why": str(error)})]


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
        for installing in (False, True):
            why = zerogate.drive_gate(live, installing=installing)
            assert why is not None and "not confirmed" in why and refused_for("move", why).code == CAL_LATE
        with pytest.raises(Refused, match="enable: .*not confirmed") as e:
            session.power_rules("enable")
        assert e.value.code == CAL_LATE
        assert session.power_rules("stop") is False and session.power_rules("release") is True  # (off already)
    finally:
        answer.set()
    wait_until(lambda: runner.cal_late is None, 5.0, "the zeros taken")
    assert zerogate.drive_gate(live) is None and session.power_rules("enable") is False


def test_a_daemon_that_is_still_for_a_second_during_a_move_does_not_end_the_hub():
    """REAL 2026-12-24 (`quiet-daemon`): the daemon's process stopped for longer than the host waits for its answer, with the zeros to be told. The
    daemon takes its own pause for a lost link and tells the board to stop; the same hub enables again and moves."""

    async def body():
        async with emu_server(booted=True) as (c, hub, live):
            a, _me = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            await home_on(a, live)
            await next_msg(a, "planned", timeout=90)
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
            await next_msg(a, "planned", timeout=90)
            await until(lambda: isinstance(s.host.mode, Hold) and (live.idle.moved or {}).get("outcome") == "done", 60)
            assert s.runner.failed is None and s.status().state == "on", live.idle.moved
            await a.close()

    run(body(), 300)
