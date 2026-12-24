"""A Stop means one thing whoever asks for it (#1873): the machine comes to rest as soon as the brake safely can, and stays where it stopped.
Every Hold that replaces a running Go (a stopScript, a switch to another mode) reaches the daemon as its `hold`, whatever session mode the
Hold is labelled with, and the runner sends no pose for a Hold; a Go that runs its length ends exactly where it was going. A `hold` the daemon
did not take is sent again; only a second one in a row is the host's death."""

import contextlib
import json
import os
import signal
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.base.clock import Clock
from host.cal.calibrate import HOME
from host.rtclient.conn import RtError, RtRpcRefused
from host.served.realmove import Go
from host.served.rtrun import RtRunner
from host.session.basicmodes import cut
from host.session.host import Follow, Hold

from tests.livestub import host_stub, resting_machine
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
    await next_msg(a, "planned", timeout=90)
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


class _Client:
    """The daemon's client as the runner drives it: the commands it sent, in order; `on` runs at a command, as a Stop lands during it."""

    connected = True

    def __init__(self, on) -> None:
        self.sent: list[str] = []
        self.on = on

    def load_trajectory(self, *a: Any, **kw: Any) -> None:
        self.sent.append("load_trajectory")

    def rpc(self, cmd: str, *a: Any, **kw: Any) -> None:
        self.sent.append(cmd)
        self.on(cmd)

    def send_pose_target(self, *a: Any) -> None:
        self.sent.append("pose")


def _runner(host, on=lambda cmd: None) -> tuple[RtRunner, _Client]:
    machine, client = resting_machine(), _Client(on)
    machine.client, machine.resume_motion = client, lambda cone=None: None
    return RtRunner(host, machine, cast(Clock, SimpleNamespace(now=lambda: 0.0)), 400.0), client


class _Plan:
    T, end = 0.05, np.zeros(6)

    def __call__(self, t: float) -> np.ndarray:
        return self.end


@pytest.mark.parametrize("label", ["move", "script", "idle"])
def test_the_daemon_is_told_to_hold_once_whatever_the_hold_is_labelled(label):
    host = host_stub(power="on", mode=Go(_Plan()))
    runner, client = _runner(host)
    runner.forward_mode()
    host.mode = Hold(np.ones(6), label)  # (a pose off the setpoint: where the host thought its brake would end)
    for _ in range(20):
        runner.forward_mode()
    assert client.sent == ["load_trajectory", "start_trajectory", "hold"]


def test_a_hold_that_ends_a_move_is_logged_once_with_what_ended_it_before_the_daemon_hears_it():
    """#1891: a recovery move that a person stopped read in the log like one that lost its camera evidence: no row said the host asked, or why."""
    host = host_stub(power="on", mode=Go(_Plan()))
    rows: list = []
    runner, client = _runner(host, lambda cmd: rows.append(cmd))
    runner.log = SimpleNamespace(add=lambda kind, **fields: rows.append((kind, fields)))
    runner.forward_mode()
    cut(host, "recalibrate: stopped: job stop by page #3")
    host.mode = Hold(np.zeros(6), "idle")
    for _ in range(3):
        runner.forward_mode()
    host.mode = Hold(np.zeros(6), "move")  # (a hold over a hold ends no move)
    runner.forward_mode()
    assert rows == ["start_trajectory", ("hold", {"why": "recalibrate: stopped: job stop by page #3"}), "hold", "hold"]
    assert client.sent == ["load_trajectory", "start_trajectory", "hold", "hold"]


def test_a_stop_that_lands_while_the_trajectory_is_being_started_is_held_at_the_next_pass():
    host = host_stub(power="on", mode=Go(_Plan()))

    def stop(cmd: str) -> None:
        if cmd == "start_trajectory":
            host.mode = Hold(np.zeros(6), "move")

    runner, client = _runner(host, stop)
    runner.forward_mode()
    runner.forward_mode()
    assert client.sent == ["load_trajectory", "start_trajectory", "hold"]


def test_a_stops_hold_is_told_while_the_stop_is_still_being_run():
    """A Stop installs its Hold, freezes the trim and only then gives its token back (host/served/stopadmission.py run_stop): neither the freeze nor
    the token keeps the hold from the daemon, which plays the Go on until it is told."""
    host = host_stub(power="on", mode=Go(_Plan()))
    runner, client = _runner(host)
    runner.forward_mode()
    runner.stop_pending = lambda: True
    host.mode = Hold(np.zeros(6), "move")
    runner.freeze_trim()
    runner.forward_mode()
    assert client.sent == ["load_trajectory", "start_trajectory", "freeze_trim", "hold"]


@pytest.mark.parametrize("mode", [Go(_Plan()), Follow(lambda t: np.zeros(6))], ids=["a move", "a stream"])
def test_no_motion_is_told_once_a_stop_is_admitted(mode):
    """Its Hold may still be waiting for the runner's lock: the motion it is about to end is not started meanwhile."""
    runner, client = _runner(host_stub(power="on", mode=mode))
    runner.stop_pending = lambda: True
    runner.forward_mode()
    assert client.sent == []
    runner.stop_pending = lambda: False
    runner.forward_mode()
    assert client.sent == (["load_trajectory", "start_trajectory"] if isinstance(mode, Go) else ["pose"])


UNHEARD = {
    "timed out": RtError("IPC RPC 'hold' (id=7) timed out after 1.00 s"),
    "queue full": RtRpcRefused("cmd queue full"),
}


def _holds_answered(*answers: Exception | None) -> tuple[RtRunner, _Client, list]:
    """A runner in a Hold whose daemon answers its `hold`s in turn (None: taken; then each one taken), and the rows it logs."""
    left, rows = list(answers), []

    def answer(cmd: str) -> None:
        if cmd == "hold" and left and (e := left.pop(0)) is not None:
            raise e

    runner, client = _runner(host_stub(power="on", mode=Hold(np.zeros(6), "move")), answer)
    runner.log = SimpleNamespace(add=lambda kind, **fields: rows.append((kind, fields)))
    return runner, client, rows


@pytest.mark.parametrize("error", UNHEARD.values(), ids=UNHEARD)
def test_a_hold_the_daemon_did_not_take_is_sent_again_in_the_next_round(error):
    runner, client, rows = _holds_answered(error)
    for _ in range(5):
        runner.forward_mode()
    assert client.sent == ["hold", "hold"]
    assert rows == [("hold_unanswered", {"why": str(error)})]


@pytest.mark.parametrize("error", UNHEARD.values(), ids=UNHEARD)
@pytest.mark.parametrize("another", [False, True], ids=["the same hold", "another hold"])
def test_a_second_hold_in_a_row_the_daemon_did_not_take_ends_the_host(error, another):
    runner, client, _rows = _holds_answered(error, error)
    runner.forward_mode()
    if another:
        runner.host.mode = Hold(np.zeros(6), "idle")
    with pytest.raises(RtError, match=str(error).split("(")[0]):
        runner.forward_mode()
    assert client.sent == ["hold", "hold"]


def test_a_hold_that_was_taken_or_a_motion_between_two_lost_ones_starts_the_count_over():
    lost = UNHEARD["timed out"]
    runner, client, rows = _holds_answered(lost, None, lost, lost)
    runner.forward_mode()
    runner.forward_mode()  # (the first one, taken)
    runner.host.mode = Hold(np.zeros(6), "idle")
    runner.forward_mode()
    runner.host.mode = Go(_Plan())  # (the daemon answered its start)
    runner.forward_mode()
    runner.host.mode = Hold(np.zeros(6), "move")
    runner.forward_mode()
    runner.forward_mode()
    assert client.sent == ["hold", "hold", "hold", "load_trajectory", "start_trajectory", "hold", "hold"]
    assert [kind for kind, _ in rows] == ["hold_unanswered"] * 3
