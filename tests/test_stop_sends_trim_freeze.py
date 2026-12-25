"""Every Stop path sends the daemon its trim freeze before the Stop returns (#1678 round 2):
a Stop establishes the freeze (docs/pitfalls.md#trim-freeze-rule), and the daemon is its one
owner, so a Python Stop (a power Stop, a stopScript) asks the daemon to freeze (`FreezeTrim`)
from its run, after the stop itself went out and under no lock. A freeze that cannot be sent
never refuses the Stop: the Stop still stops, and the failure is recorded (host/served/orders.py) and
logged (rule 13), never silent."""

import contextlib
import threading
from types import SimpleNamespace
from typing import Any, cast

import pytest

import numpy as np

from host.rtclient.conn import RtError, RtRpcRefused
from host.served.rtrun import RtRunner
from host.served.stopadmission import StopAdmission, TrimFreeze
from host.session.host import Follow
from tests.livestub import host_stub, live_stub, rt_runner_stub, session_stub, started
from tests.machinestub import Answer, DaemonStub


class _Trim:
    """The stopadmission.Trim collaborator, recording the order its calls land in."""

    def __init__(self, events, fail=False):
        self.events, self.fail = events, fail

    def close_follow(self) -> None:
        self.events.append("close_follow")

    def frozen(self) -> bool:
        return False

    def freeze_trim(self) -> None:
        self.events.append("freeze_trim")
        if self.fail:
            raise RtError("probe: the daemon did not answer")


def _stops(events, run, fail=False):
    return StopAdmission(
        _Trim(events, fail),
        run=run,
        answer=lambda p, m, why: None,
        start=lambda fn: None,
    )


def test_a_stop_tells_the_daemon_to_freeze_the_trim_before_it_returns():
    events: list = []

    def run(msg):
        events.append("run")
        return "stopped"

    stops = _stops(events, run)
    stops.tokens = 1  # the admitted Stop's token, as admit took it
    assert stops.run_stop({"type": "stopScript"}) == "stopped"
    assert events == ["run", "freeze_trim"], "the daemon was not told to freeze the trim before the Stop returned"
    assert stops.pending() is False, "the Stop's token was not given back"


def test_a_stop_whose_run_raises_still_tells_the_daemon_to_freeze():
    """A stopScript with nothing running is refused by its run, but it was admitted as a Stop
    (its epoch bumped, Follow closed): the freeze it establishes is still sent, and the refusal
    still reaches the queue."""
    events: list = []

    def run(msg):
        events.append("run")
        raise ValueError("Stop: no script is running")

    stops = _stops(events, run)
    stops.tokens = 1
    with pytest.raises(ValueError, match="no script is running"):
        stops.run_stop({"type": "stopScript"})
    assert events == ["run", "freeze_trim"], "a refused Stop sent no trim freeze"
    assert stops.pending() is False, "the refused Stop's token was not given back"


def test_a_failed_trim_freeze_never_refuses_the_stop():
    events: list = []
    stops = _stops(events, lambda msg: "stopped", fail=True)
    stops.tokens = 1
    assert stops.run_stop({"type": "power", "action": "stop"}) == "stopped", "a freeze failure refused the Stop"
    assert events == ["freeze_trim"]
    assert stops.pending() is False


def _runner(rows: list, *freezes: Exception, **fields: Any) -> RtRunner:
    """A runner whose daemon answers its trim freezes with `freezes` in turn (then takes each)."""
    runner = rt_runner_stub(log=SimpleNamespace(add=lambda kind, **kw: rows.append((kind, kw))), **fields)
    runner.machine.client = DaemonStub(freeze_trim=[Answer(e) for e in freezes])
    return runner


def test_the_runner_sends_freeze_trim_to_the_daemon():
    runner = _runner([])
    runner.orders.freeze_trim()
    client = cast(DaemonStub, runner.machine.client)
    assert client.sent == ["freeze_trim"] and client.within["freeze_trim"] == 1.0
    assert runner.orders.trim_freeze_failed is None


def test_a_freeze_the_daemon_refuses_is_recorded_and_logged_not_silent():
    rows: list = []
    runner = _runner(rows, RtRpcRefused("cmd queue full"))
    with pytest.raises(RtError, match="cmd queue full"):
        runner.orders.freeze_trim()
    assert runner.orders.trim_freeze_failed is not None and "cmd queue full" in runner.orders.trim_freeze_failed
    assert [k for k, _ in rows] == ["trim_freeze_failed"], "the freeze failure was not logged"


@pytest.mark.parametrize(
    "failure",
    [None, RtError("IPC RPC 'freeze_trim' (id=1) timed out after 1.00 s"), RtRpcRefused("cmd queue full")],
    ids=["taken", "timed out", "refused"],
)
def test_no_pose_target_follows_a_stops_hold_and_its_freeze(failure):
    """The daemon thaws its trim at a pose target. The Stop's run comes on another thread, at the worst moment: a pass of the runner's loop has seen no Stop and
    is about to send a stream's target."""
    runner = _runner([], *([] if failure is None else [failure]), host=host_stub(power="on"))

    def stop() -> None:
        with runner.lock:
            runner.orders.hold()
        with contextlib.suppress(RtError):  # (what a freeze that failed raises is the Stop's to record: run_stop)
            runner.orders.freeze_trim()

    run = threading.Thread(target=stop, daemon=True)

    def at(cmd: str) -> None:
        if cmd == "target" and run.ident is None:
            run.start()
            run.join(0.2)

    client = cast(DaemonStub, runner.machine.client)
    client.on = at
    started(runner, Follow(lambda t: np.zeros(6)))
    runner.orders.step()
    run.join(5.0)
    for frozen in (False, True):  # (whether the freeze is mirrored yet or not)
        runner.host.freeze.value = frozen
        runner.orders.step()
    assert client.sent == ["target", "hold", "freeze_trim"]


def test_a_stop_through_the_real_trim_tells_the_runner_and_a_dead_daemon_still_stops():
    """TrimFreeze.freeze_trim reaches the session's runner; with no daemon client the send
    fails loudly on the runner (recorded), and the Stop it rode on still stops."""
    rows: list = []
    runner = _runner(rows)
    live = live_stub(session=session_stub(runner=runner), vision=None)
    stops = StopAdmission(
        TrimFreeze(live),
        run=lambda msg: "stopped",
        answer=lambda p, m, why: None,
        start=lambda fn: None,
    )
    stops.tokens = 1
    assert stops.run_stop({"type": "stopScript"}) == "stopped"
    assert runner.orders.trim_freeze_failed is None

    cast(Any, runner.machine).client = None
    stops.tokens = 1
    assert stops.run_stop({"type": "stopScript"}) == "stopped", "a dead daemon refused the Stop"
    assert runner.orders.trim_freeze_failed is not None and "trim_freeze_failed" in [k for k, _ in rows]
