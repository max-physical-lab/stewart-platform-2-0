"""Round 11 #135: a stopScript that lands in a start's last window (inside the runner's lock, after its last look for a Stop and before the daemon is told)
holds what was started. The Stop reads the host's mode under the runner's lock, so it runs after the start and the daemon hears them in that order: it
never answers ok while a motion it did not stop is running. The Stop runs through `run_stop`, whose trim freeze the daemon takes behind the hold and
the host mirrors."""

from __future__ import annotations

import threading

import pytest

from host.served.realmove import Go
from host.served.realstops import StopQueue
from host.session.host import Follow, Hold
from tests.livestub import double_live, host_stub, rt_runner_stub, session_stub
from tests.test_real_stop_epoch import plan_stub


@pytest.mark.parametrize("kind", ["a move", "a stream"])
def test_a_stop_in_a_starts_last_window_holds_what_was_started(kind):
    runner = rt_runner_stub(host=host_stub())
    live = double_live(lambda m: None, session=session_stub(runner=runner, host=runner.host))
    live.consistency.look("camera", True)
    live.stops.queue = StopQueue(
        run=live.stops.run_stop, answer=lambda p, m, why: None, start=lambda fn: None
    )  # the Stop runs on the test's thread below
    answers: list = []
    stop = threading.Thread(target=lambda: answers.append(live.stops.run_stop({"type": "stopScript"})))

    def a_stop_comes() -> None:  # (what goes in with a trial's mode: after the start's last look, under its lock)
        live.stops.admit("stop-key", "stop", True, {"type": "power", "action": "stop"}, frozenset())
        stop.start()  # (not joined here: it waits for the runner's lock)

    mode = Go(plan_stub()) if kind == "a move" else Follow(lambda t: runner.host.setpoint)
    live.drive(1, mode, trial=a_stop_comes)
    stop.join(5)
    assert answers == [None], "the Stop never finished, or was refused"
    for _ in range(3):
        runner.orders.step()
    path = ["load_trajectory", "start_trajectory"] if kind == "a move" else []
    assert runner.machine.client.sent == [*path, "hold", "freeze_trim"]
    assert isinstance(runner.host.mode, Hold) and runner.host.freeze.value and live.stops.tokens == 0
