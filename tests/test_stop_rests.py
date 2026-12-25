"""A Stop means one thing whoever asks for it (#1873): the machine comes to rest as soon as the brake safely can, and stays where it stopped.
Every Hold that replaces a running Go (a stopScript, a switch to another mode) reaches the daemon as its `hold`, whatever session mode the
Hold is labelled with, and the runner sends no pose for a Hold; a Go that runs its length ends exactly where it was going. A `hold` the daemon
did not take is sent again; only a second one in a row is the host's death."""

import contextlib
import json
import os
import signal
import threading
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from host.cal.calibrate import HOME
from host.rtclient.conn import RtError, RtRpcRefused
from host.served.realmove import Go
from host.served.rtrun import RtRunner
from host.session.basicmodes import cut
from host.session.host import Follow, Hold

from tests.livestub import host_stub, rt_runner_stub, started
from tests.machinestub import Answer, DaemonStub
from tests.test_real_stop_epoch import plan_stub
from tests.realws import claimed_ws, emu_server, enable_on, home_on, next_msg, run, until

RISE = 12.0  # mm above home the Go climbs
SPEED = 0.05  # of the fastest move: ~2 link s, so the way left at mid-Go is far more than a brake's
BRAKE = 2200.0  # deg/s²: just under what the daemon's crank brake takes (tag_grid.rs a_cap_at at 800 Hz: 2254)
REACT_S = 0.1  # link s from the command to the daemon's brake (0.4 wall s at the emulator's scale)
STANDS = 1e-3  # mm and deg: a setpoint at rest, solved from the brake's cranks
AFTER_S = 0.5  # link s past the Go's own end: what a late target or a trajectory left running would show
SPAN = 20  # ticks a speed is read over (the ticks' own spacing jitters)


class _Setpoints:
    """The runner's tape sink (`set_recording`): the daemon's setpoint and the cranks sent, each tick."""

    def __init__(self) -> None:
        self.t: list[float] = []
        self.pose: list[np.ndarray] = []
        self.q: list[np.ndarray] = []

    def record_tick(
        self, t: float, theta: float, q: Any, setpoint: Any, stamp: Any, read_q: Any, aim_age_ms: float
    ) -> None:
        self.q.append(np.degrees(np.asarray(q, float)))
        self.pose.append(np.asarray(setpoint, float))
        self.t.append(t)

    def past(self, t: float) -> bool:
        return bool(self.t) and self.t[-1] >= t

    def arrays(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        n = len(self.t)
        return np.array(self.t[:n]), np.array(self.pose[:n]), np.array(self.q[:n])


@contextlib.contextmanager
def setpoints(runner: RtRunner) -> Iterator[_Setpoints]:
    tape = _Setpoints()
    runner.set_recording(None, tape)
    try:
        yield tape
    finally:
        runner.set_recording(None)


def _stands(session) -> bool:
    """The setpoint the same for the last 40 ms of its ticks: a Go certified from one that still moves is refused at its install (#1833)."""
    with session.runner.lock:
        ticks = list(session.host.ticks)
    last = [x for t, x in ticks if t >= ticks[-1][0] - 0.04]
    return len(last) > 2 and all(np.array_equal(x, last[-1]) for x in last)


async def _go_up(a, live) -> Go:
    """A slow Go from home to RISE above it, under way."""
    await home_on(a, live)
    await until(lambda: _stands(live.session), 30)
    target = [*map(float, HOME[:2]), float(HOME[2]) + RISE, *map(float, HOME[3:])]
    await a.send_str(json.dumps({"type": "move", "target": target, "speed": SPEED}))
    await next_msg(a, "planned", timeout=90)
    go = live.session.host.mode
    assert isinstance(go, Go)
    await until(lambda: go.t0 is not None, 60)
    return go


def _speed(t: np.ndarray, x: np.ndarray) -> float:
    """The fastest column of `x` goes, per s, over SPAN ticks."""
    return float((np.abs(x[SPAN:] - x[:-SPAN]).max(axis=1) / (t[SPAN:] - t[:-SPAN])).max())


@pytest.mark.parametrize(
    "stop",
    [{"type": "stopScript"}, {"type": "mode", "mode": "move"}, {"type": "mode", "mode": "idle"}],
    ids=["stopScript", "mode-move", "mode-idle"],
)
def test_a_go_stopped_half_way_brakes_there_and_stays(stop):
    async def body():
        async with emu_server(booted=True) as (c, hub, live):
            a, _me = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            go = await _go_up(a, live)
            assert go.t0 is not None
            with setpoints(live.session.runner) as tape:
                await until(lambda: tape.past(go.t0 + go.plan.T / 2), 60)
                at = live.session.clock.now()
                await a.send_str(json.dumps(stop))
                await until(lambda: isinstance(live.session.host.mode, Hold), 30)
                await until(lambda: tape.past(go.t0 + go.plan.T + AFTER_S), 120)
            assert live.session.status().state == "on" and live.session.runner.trips == 0
            await a.close()
        return tape.arrays(), at, float(go.plan.end[2])

    (t, pose, q), at, end = run(body(), 300)
    z, going = pose[:, 2], t <= at
    began, after, rest = z[going][-1], z[~going], z[-1]
    v, v_q = _speed(t[going], pose[going]), _speed(t[going], q[going])
    stopping = v * (REACT_S + v_q / BRAKE / 2)
    said = f"{v:.1f} mm/s, stopping way {stopping:.2f} mm, {end - began:.2f} left; ran on {after.max() - began:.3f}, came back {after.max() - rest:.4f}"
    print(said)
    assert end - began > 3 * stopping, f"a run to the Go's end would pass for a stop: {said}"
    assert after.max() - began <= stopping, f"the Go ran on past the Stop: {said}"
    assert after.max() - rest <= STANDS, f"the plate was pulled back after it stopped: {said}"


def test_a_go_that_runs_its_length_ends_at_its_target_and_its_hold_moves_nothing():
    async def body():
        async with emu_server(booted=True) as (c, hub, live):
            a, _me = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            go = await _go_up(a, live)
            assert go.t0 is not None
            with setpoints(live.session.runner) as tape:
                await until(lambda: isinstance(live.session.host.mode, Hold) and live.started_by is None, 120)
                held = live.session.clock.now()
                await until(lambda: tape.past(held + AFTER_S), 60)
            assert live.session.mode == "move" and (live.idle.moved or {}).get("outcome") == "done", live.idle.moved
            await a.close()
        return tape.arrays(), go.t0 + go.plan.T, go.plan.end

    (t, pose, _q), over, end = run(body(), 300)
    off = np.abs(pose[t >= over] - end).max()
    assert off <= STANDS, off


def test_a_stop_while_the_machine_answers_nothing_for_a_second_is_sent_again_and_the_hub_goes_on():
    """The daemon answers no command while the link's time stands still (here: the emulator's process stopped until the first `hold` went
    unanswered). Before, that ended the hub's session: its page lost the machine over one late answer."""
    times: list[float] = []

    def stands_still(clock) -> bool:
        """The link's time the same over 5 polls: it runs on past a stopped emulator by up to AHEAD (host/base/clock.py) first, and the daemon
        still answers meanwhile."""
        times.append(clock.now())
        return len(times) > 5 and times[-1] == times[-6]

    async def body():
        async with emu_server(booted=True) as (c, hub, live):
            a, _me = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            go = await _go_up(a, live)
            s = live.session
            await until(lambda: s.clock.now() > go.t0 + go.plan.T / 4, 60)
            assert s.emulator is not None
            pid = s.emulator.proc.pid
            os.kill(pid, signal.SIGSTOP)
            try:
                await until(lambda: stands_still(s.clock), 5)
                await a.send_str(json.dumps({"type": "stopScript"}))
                await until(lambda: s.runner.failed or s.log.events("hold_unanswered"), 10)
            finally:
                os.kill(pid, signal.SIGCONT)
            assert s.runner.failed is None, s.runner.failed
            await until(lambda: s.clock.now() > go.t0 + go.plan.T + AFTER_S, 120)
            assert isinstance(s.host.mode, Hold) and _stands(s) and s.host.setpoint[2] < go.plan.end[2] - RISE / 4
            assert s.runner.failed is None and not live.fatal and s.status().state == "on" and s.runner.trips == 0
            assert len(s.log.events("hold_unanswered")) == 1 and s.log.events("host_died") == []
            await a.close()

    run(body(), 300)


MOVE = ["load_trajectory", "start_trajectory"]


def _runner(on=lambda cmd: None, **answers: list[Answer]) -> tuple[RtRunner, DaemonStub, list]:
    """(a runner whose host is on and holds, its daemon, the rows it logs)."""
    rows: list = []
    runner = rt_runner_stub(
        host=host_stub(power="on"), log=SimpleNamespace(add=lambda kind, **fields: rows.append((kind, fields)))
    )
    runner.machine.client = daemon = DaemonStub(on, **answers)
    return runner, daemon, rows


def _hold(runner: RtRunner, label: str = "move", passes: int = 0) -> None:
    with runner.lock:
        runner.orders.hold(label)
    for _ in range(passes):
        runner.orders.step()


@pytest.mark.parametrize("label", ["move", "script", "idle"])
def test_the_daemon_is_told_to_hold_once_and_sent_no_pose_whatever_the_hold_is_labelled(label):
    runner, daemon, _rows = _runner()
    started(runner, Go(plan_stub()))
    runner.host.setpoint = np.ones(6)  # (where the host thinks its brake ends)
    _hold(runner, label, passes=20)
    assert daemon.sent == [*MOVE, "hold"] and runner.host.mode.label == label


def test_a_hold_that_ends_a_move_is_logged_once_with_what_ended_it_before_the_daemon_hears_it():
    """#1891: a recovery move that a person stopped read in the log like one that lost its camera evidence: no row said the host asked, or why."""
    runner, _daemon, rows = _runner(lambda cmd: rows.append(cmd))
    started(runner, Go(plan_stub()))
    cut(runner.host, "recalibrate: stopped: job stop by page #3")
    _hold(runner, "idle", passes=3)
    _hold(runner, passes=1)  # (a hold over a hold ends no move)
    assert rows == [*MOVE, ("hold", {"why": "recalibrate: stopped: job stop by page #3"}), "hold", "hold"]


@pytest.mark.parametrize("mode", [Go(plan_stub()), Follow(lambda t: np.zeros(6))], ids=["a move", "a stream"])
def test_no_motion_is_told_once_a_stop_is_admitted(mode):
    """Its Hold may still be waiting for the runner's lock: the motion it is about to end is not started meanwhile, and a stream already under way is
    sent no further target. Nor is a machine that is not on."""
    runner, daemon, _rows = _runner()
    runner.stop_pending = lambda: True
    with pytest.raises(ValueError, match="a Stop is still being applied"):
        started(runner, mode)
    runner.orders.step()
    assert isinstance(runner.host.mode, Hold) and daemon.sent in ([], ["load_trajectory"])
    runner.stop_pending = lambda: False
    started(runner, mode)
    runner.orders.step()
    assert daemon.sent[-1] == ("start_trajectory" if isinstance(mode, Go) else "target")
    runner.stop_pending, sent = lambda: True, list(daemon.sent)
    runner.orders.step()
    assert daemon.sent == sent
    runner.stop_pending, runner.host.power = lambda: False, "off"
    runner.orders.step()
    assert daemon.sent == sent


UNHEARD = {
    "timed out": RtError("IPC RPC 'hold' (id=7) timed out after 1.00 s"),
    "queue full": RtRpcRefused("cmd queue full"),
}


@pytest.mark.parametrize("error", UNHEARD.values(), ids=UNHEARD)
def test_a_hold_the_daemon_did_not_take_is_sent_again_in_the_next_round(error):
    runner, daemon, rows = _runner(hold=[Answer(error)])
    _hold(runner, passes=5)
    assert daemon.sent == ["hold", "hold"]
    assert rows == [("hold_unanswered", {"why": str(error)})]


@pytest.mark.parametrize("error", UNHEARD.values(), ids=UNHEARD)
@pytest.mark.parametrize("another", [False, True], ids=["the same hold", "another hold"])
def test_a_second_hold_in_a_row_the_daemon_did_not_take_ends_the_host(error, another):
    runner, daemon, _rows = _runner(hold=[Answer(error), Answer(error)])
    _hold(runner, passes=1)
    if another:
        _hold(runner, "idle")
    with pytest.raises(RtError, match=str(error).split("(")[0]):
        runner.orders.step()
    assert daemon.sent == ["hold", "hold"]


def test_a_hold_that_was_taken_or_a_motion_between_two_lost_ones_starts_the_count_over():
    """A hold after a motion is told whether or not the answer to the one before it has come."""
    lost = Answer(UNHEARD["timed out"])
    runner, daemon, rows = _runner(hold=[lost, Answer(), lost, Answer(comes=threading.Event()), lost])
    _hold(runner, passes=2)  # (sent again, and taken)
    _hold(runner, passes=2)
    started(runner, Go(plan_stub()))
    _hold(runner, passes=2)
    assert daemon.sent == ["hold", "hold", "hold", "hold", *MOVE, "hold", "hold"]
    assert [kind for kind, _ in rows] == ["hold_unanswered"] * 3
