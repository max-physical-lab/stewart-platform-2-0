"""Round 10 BLOCK: a Stop's admission never waits for the engine's lock (the runner's lock, which a zero or rezero holds for seconds). The page
path (RealLive.command) admits the Stop, and the G474 stop request goes out, while the engine's lock is held: pinned through the real
command(), StopQueue and powerverb.power, not a direct call (tests/test_power_stop_bypass.py calls powerverb.power alone)."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Any, cast


from tests.livestub import live_stub
from host.served.realmodes import Plan, Request
from tests.machinestub import MachineStub


class _Machine(MachineStub):
    def __init__(self, sent: list):
        super().__init__()
        self.sent = sent

    def power(self, action: str, leg: int | None = None):
        self.sent.append((action, time.monotonic()))


def test_a_stop_script_holds_a_pending_token_until_its_state_is_applied_so_a_drive_is_refused_meanwhile(monkeypatch):
    """Round 10 (d): stopScript takes the same pending token as a power Stop (every Stop does). A drive admitted after it and before its state
    applies is refused (the trim's thaw would otherwise run before the trailing hold re-freezes); the token is given back once applied."""
    from host.contract import verbs
    from host.served import realcmd
    from tests.livestub import double_live

    gate = threading.Event()
    said: list[dict] = []
    live = double_live(
        said.append, body={"run_command": lambda self, page, msg, epoch=None: (gate.wait(2.0), None)[1]}
    )  # the Stop's state: applied when the test sets the gate
    live.policy = verbs.policy_for("real")
    live.vision = None
    monkeypatch.setattr(realcmd, "admit", lambda live_, msg, page: True)
    assert live.command({"type": "stopScript"}, page=1) is True
    assert live.stops.pending() is True, "a stopScript took no pending token"
    assert live.command({"type": "script", "action": "run"}, page=2) is False, (
        "a drive was admitted while the stopScript's state was pending"
    )
    gate.set()
    deadline = time.monotonic() + 2.0
    while live.stops.pending() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert live.stops.pending() is False, "the stopScript's token was not given back once its state was applied"


def test_a_thaw_is_refused_once_a_stop_came_since_the_start_or_while_a_stop_is_pending():
    """Round 10: the drive's (and start_trial's) thaw is kept only if no Stop was admitted since the epoch the start took and none is pending:
    the freeze a Stop wrote is never cleared by a start that began before that Stop (the thaw is ordered by the admission lock)."""
    from tests.livestub import stops_for

    host = SimpleNamespace(trim_frozen=True)
    live = live_stub(session=SimpleNamespace(host=host))
    live.stops = stops_for(live)
    live.stops.epoch = 1
    live.stops.thaw_if_no_stop(0)  # a Stop came after the start's epoch
    assert host.trim_frozen is True, "a start that began before a Stop thawed its freeze"
    live.stops.tokens = 1
    live.stops.thaw_if_no_stop(1)  # no Stop since, but one is pending
    assert host.trim_frozen is True, "a start thawed while a Stop was pending"
    live.stops.tokens = 0
    live.stops.thaw_if_no_stop(1)
    assert host.trim_frozen is False, "a start with no Stop since did not thaw the freeze"


def test_a_stop_admitted_while_a_start_is_building_keeps_the_freeze(monkeypatch):
    """Round 10: a Stop admitted after start_trial's check and before its thaw (here inside `ready()`, a step before the thaw) keeps the
    freeze: the thaw is skipped (thaw_if_no_stop), and the Stop's trailing hold ends the trial, not a thaw that clears the Stop's freeze."""
    from typing import Any

    import numpy as np

    from host.served import reallive
    from tests.test_stop_trim_freeze import make_live

    h = SimpleNamespace(trim_frozen=True, t=0.0, mode=None, setpoint=np.zeros(6), trim=None, cal=None)
    holder: dict[str, Any] = {}

    def ready():  # a step before the thaw: a Stop is admitted here (its freeze and epoch bump; the admission lock is free)
        holder["live"].stops.epoch += 1
        h.trim_frozen = True
        return (SimpleNamespace(home=np.zeros(6)),)

    live = make_live(cast(Any, h), ready=ready)
    holder["live"] = live
    p = Plan(Request("balance", 1.0, 1.0, None, "home"), "S1", 1.0)
    reallive.RealLive.start_trial(cast(Any, live), "page", p, None, "sig", None)
    assert live.trials.trial is not None, "the trial did not start"
    assert h.trim_frozen is True, "a start that began before a Stop thawed the Stop's freeze"


def test_a_stop_admitted_while_a_drive_installs_keeps_the_freeze():
    """Round 10: the same for drive: a Stop admitted between the drive's check and its thaw (here inside the recording's attach, a step before
    the thaw) keeps the freeze."""
    from typing import Any

    from host.served import reallive
    from tests.test_stop_trim_freeze import make_live

    h = SimpleNamespace(trim_frozen=True, mode=None, setpoint=None, trim=None, cal=None)
    holder: dict[str, Any] = {}

    class _Rec:
        def attach(
            self, host, machine, runner, camera=None, *, ball=None
        ):  # a step before the thaw: a Stop is admitted here
            holder["live"].stops.epoch += 1
            host.trim_frozen = True

    live = make_live(cast(Any, h))
    holder["live"] = live
    live.session.require_on = lambda *a, **k: None
    reallive.RealLive.drive(cast(Any, live), "page", object(), cast(Any, _Rec()), None, None)
    assert h.trim_frozen is True, "a drive that began before a Stop thawed the Stop's freeze"
