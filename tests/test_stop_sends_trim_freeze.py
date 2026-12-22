"""Every Stop path sends the daemon its trim freeze before the Stop returns (#1678 round 2):
only a Stop establishes the freeze (docs/pitfalls.md#trim-freeze-rule), and the daemon is its one
owner, so a Python Stop (a power Stop, a stopScript) asks the daemon to freeze (`FreezeTrim`)
from its run, after the stop itself went out and under no lock. A freeze that cannot be sent
never refuses the Stop: the Stop still stops, and the failure is recorded on the runner and
logged (rule 13), never silent."""

from types import SimpleNamespace
from typing import Any, cast

import pytest

import numpy as np

from host.base.clock import Clock
from host.rtclient.conn import RtError, RtRpcRefused
from host.served.rtrun import RtRunner
from host.served.stopadmission import StopAdmission, TrimFreeze
from host.session.host import FreezeCell, Hold
from tests.livestub import live_stub, resting_machine, session_stub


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


def _runner(rpc, rows):
    machine = resting_machine()
    machine.client = SimpleNamespace(connected=True, rpc=rpc)
    log = SimpleNamespace(add=lambda kind, **kw: rows.append((kind, kw)))
    return RtRunner(None, machine, cast(Clock, SimpleNamespace(now=lambda: 0.0)), 400.0, log)


def test_the_runner_sends_freeze_trim_to_the_daemon():
    sent: list = []
    runner = _runner(lambda cmd, timeout_s=None: sent.append((cmd, timeout_s)) or "trim frozen", [])
    runner.freeze_trim()
    assert sent == [("freeze_trim", 1.0)]
    assert runner.trim_freeze_failed is None


def test_a_freeze_the_daemon_refuses_is_recorded_and_logged_not_silent():
    rows: list = []

    def rpc(cmd, timeout_s=None):
        raise RtRpcRefused("cmd queue full")

    runner = _runner(rpc, rows)
    with pytest.raises(RtError, match="cmd queue full"):
        runner.freeze_trim()
    assert runner.trim_freeze_failed is not None and "cmd queue full" in runner.trim_freeze_failed
    assert [k for k, _ in rows] == ["trim_freeze_failed"], "the freeze failure was not logged"


def test_a_frozen_holds_tail_sends_no_pose_target_that_would_thaw_the_daemon():
    """A stopped hold's tail settles by sending the target as pose targets; the daemon thaws its
    trim on an accepted pose target, so while the freeze stands the tail sends nothing."""

    class _Host:
        def __init__(self):
            self.power, self.setpoint, self.freeze = "on", np.zeros(6), FreezeCell()
            self.mode = Hold(np.zeros(6), "stop")

        @property
        def trim_frozen(self) -> bool:
            return self.freeze.value

    host = _Host()
    sent: list = []
    machine = resting_machine()
    machine.client = SimpleNamespace(
        connected=True,
        rpc=lambda cmd, timeout_s=None: "trim frozen",
        send_pose_target=lambda vec, ttl: sent.append(vec),
    )
    runner = RtRunner(host, machine, cast(Clock, SimpleNamespace(now=lambda: 0.0)), 400.0)
    runner.forward_mode()
    assert len(sent) == 1, "control: an unfrozen tail sends its settle target"
    host.freeze.value = True
    runner.forward_mode()
    assert len(sent) == 1, "a frozen hold's tail sent pose traffic"
    # The latch: once a freeze is on its way the tail stays silent even while the mirror still
    # reads unfrozen, or a pose target lands after the freeze and thaws it again in the daemon.
    host.freeze.value = False
    runner.freeze_trim()
    host.freeze.value = False  # the mirror has not caught up yet
    runner.forward_mode()
    assert len(sent) == 1, "the tail sent pose traffic during an unmirrored freeze"


def test_a_stop_through_the_real_trim_tells_the_runner_and_a_dead_daemon_still_stops():
    """TrimFreeze.freeze_trim reaches the session's runner; with no daemon client the send
    fails loudly on the runner (recorded), and the Stop it rode on still stops."""
    rows: list = []
    runner = _runner(lambda cmd, timeout_s=None: "trim frozen", rows)
    live = live_stub(session=session_stub(runner=runner), vision=None)
    stops = StopAdmission(
        TrimFreeze(live),
        run=lambda msg: "stopped",
        answer=lambda p, m, why: None,
        start=lambda fn: None,
    )
    stops.tokens = 1
    assert stops.run_stop({"type": "stopScript"}) == "stopped"
    assert runner.trim_freeze_failed is None

    cast(Any, runner.machine).client = None
    stops.tokens = 1
    assert stops.run_stop({"type": "stopScript"}) == "stopped", "a dead daemon refused the Stop"
    assert runner.trim_freeze_failed is not None and "trim_freeze_failed" in [k for k, _ in rows]


def test_a_freeze_that_times_out_after_the_send_keeps_the_latch_so_no_pose_target_follows():
    """A timeout after the FreezeTrim went out is ambiguous: the daemon may have applied it, so the latch stays up and the stopped
    hold's tail sends no pose target that would thaw it. Only an answered refusal (`RtRpcRefused`) puts the latch down."""

    class _Host:
        def __init__(self):
            self.power, self.setpoint, self.freeze = "on", np.zeros(6), FreezeCell()
            self.mode = Hold(np.zeros(6), "stop")

        @property
        def trim_frozen(self) -> bool:
            return self.freeze.value

    host = _Host()
    sent: list = []

    def rpc(cmd, timeout_s=None):
        raise RtError("IPC RPC 'freeze_trim' (id=1) timed out after 1.00 s")

    machine = resting_machine()
    machine.client = SimpleNamespace(
        connected=True, rpc=rpc, send_pose_target=lambda vec, ttl: sent.append(vec)
    )
    runner = RtRunner(host, machine, cast(Clock, SimpleNamespace(now=lambda: 0.0)), 400.0)
    with pytest.raises(RtError, match="timed out"):
        runner.freeze_trim()
    runner.forward_mode()
    assert sent == [], "a pose target followed an ambiguous freeze, and would thaw a freeze the daemon applied"


def test_a_pose_target_decided_before_a_freeze_never_lands_after_it():
    """The forward pass decides under the lock, then sends after it: a freeze that lands in between (a Stop's run on another
    thread) must stop that send, or the pose target thaws the trim the Stop just froze."""

    class _Host:
        def __init__(self):
            self.power, self.setpoint, self.freeze = "on", np.zeros(6), FreezeCell()
            self.mode = Hold(np.zeros(6), "stop")

        @property
        def trim_frozen(self) -> bool:
            return self.freeze.value

    host = _Host()
    sent: list = []
    machine = resting_machine()
    machine.client = SimpleNamespace(
        connected=True,
        rpc=lambda cmd, timeout_s=None: "trim frozen",
        send_pose_target=lambda vec, ttl: sent.append(vec),
    )
    runner = RtRunner(host, machine, cast(Clock, SimpleNamespace(now=lambda: 0.0)), 400.0)
    decide = runner._decide_forward_mode

    def racing():
        decided = decide()
        runner.freeze_trim()  # the Stop's freeze lands after the decision, before the send
        return decided

    runner._decide_forward_mode = racing
    runner.forward_mode()
    assert sent == [], "a pose target decided before the freeze landed after it"
