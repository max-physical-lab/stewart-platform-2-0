"""Round 10 BLOCK: a Stop's admission never waits for the engine's lock (the runner's lock, which a zero or rezero holds for seconds). The page
path (RealLive.command) admits the Stop, and the G474 stop request goes out, while the engine's lock is held: pinned through the real
command(), StopQueue and powerverb.power, not a direct call (tests/test_power_stop_bypass.py calls powerverb.power alone)."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Any, cast

import pytest

from host.session import powerverb
from tests.livestub import power_live


class _Machine:
    def __init__(self, sent: list):
        self.sent = sent

    def power(self, action: str):
        self.sent.append((action, time.monotonic()))


@pytest.mark.timing  # a latency claim (oscar's clock)
def test_a_page_stop_is_admitted_and_sent_while_the_engine_lock_is_held(monkeypatch):
    from host.cranklevel.rigengine import Engine
    from host.served import realcmd

    lock = threading.RLock()
    sent: list[tuple[str, float]] = []
    applied: list[str] = []
    crank: Any = object.__new__(Engine)  # the real Engine's stop methods, on the attributes they read
    crank.m, crank.lock, crank.log, crank.settle, crank.s = _Machine(sent), lock, lambda *a, **k: None, None, None
    crank.c_deg, crank.ramp_deg = None, None
    live = power_live(crank)
    live.session = SimpleNamespace(runner=SimpleNamespace(lock=lock), host=SimpleNamespace(trim_frozen=False, cal=None))
    live.vision = None  # (no Follow in this test: the Stop's close is a no-op)
    live._run = lambda page, msg, epoch=None: powerverb.power(live, msg)  # the StopQueue's run: the real power path
    monkeypatch.setattr(realcmd, "admit", lambda live_, msg, page: True)
    monkeypatch.setattr(powerverb, "rig_kind_of", lambda live_: "crank-level")
    monkeypatch.setattr(powerverb.rigverbs, "crank_power", lambda eng, action, leg: applied.append(action))

    release = threading.Event()

    def zero_apply():  # a zero or rezero: the engine's lock held through seconds of I/O
        with lock:
            release.wait(5.0)

    holder = threading.Thread(target=zero_apply, daemon=True)
    holder.start()
    time.sleep(0.05)  # the zero holds the lock now
    done = threading.Event()
    t0 = time.monotonic()

    def page_stop():
        live.command({"type": "power", "action": "stop"}, page=1)
        done.set()

    threading.Thread(target=page_stop, daemon=True).start()
    deadline = time.monotonic() + 0.2
    while live._stop_epoch != 1 and time.monotonic() < deadline:
        time.sleep(0.005)
    admitted_in = time.monotonic() - t0
    assert live._stop_epoch == 1, f"the Stop was not admitted within 0.2 s with the engine lock held (admitted_in={admitted_in:.3f})"
    assert live.session.host.trim_frozen is True, "the Stop's freeze was not written while the engine's lock was held"
    assert live.stop_pending() is True, "the Stop's token was not taken at admission"
    assert done.wait(0.2), "command() did not return promptly while the engine lock was held"
    deadline = time.monotonic() + 0.2
    while not sent and time.monotonic() < deadline:
        time.sleep(0.005)
    assert sent and sent[0][0] == "stop", "the G474 stop request was not sent while the engine lock was held"
    assert sent[0][1] - t0 < 0.2, f"the G474 stop went out {sent[0][1] - t0:.3f} s after the page's Stop"
    release.set()
    holder.join(2.0)
    deadline = time.monotonic() + 2.0
    while not applied and time.monotonic() < deadline:
        time.sleep(0.01)
    assert applied == ["stop"], "the engine's stop was not applied once the zero released the lock"


def test_a_stop_script_holds_a_pending_token_until_its_state_is_applied_so_a_drive_is_refused_meanwhile(monkeypatch):
    """Round 10 (d): stopScript takes the same pending token as a power Stop (every Stop does). A drive admitted after it and before its state
    applies is refused (the trim's thaw would otherwise run before the trailing hold re-freezes); the token is given back once applied."""
    from host.contract import verbs
    from host.served import realcmd
    from host.served.realstops import StopQueue
    from tests.livestub import real_live

    gate = threading.Event()
    said: list[dict] = []
    live = real_live(None, said.append)
    live.policy = verbs.policy_for("real")
    live.vision = None
    live._stop_queue = StopQueue(run=lambda msg: live._run_stop(msg), answer=lambda p, m, why: None, start=lambda fn: threading.Thread(target=fn, daemon=True).start())
    live._run = lambda page, msg, epoch=None: (gate.wait(2.0), None)[1]  # the Stop's state: applied when the test sets the gate
    monkeypatch.setattr(realcmd, "admit", lambda live_, msg, page: True)
    assert live.command({"type": "stopScript"}, page=1) is True
    assert live.stop_pending() is True, "a stopScript took no pending token"
    assert live.command({"type": "script", "action": "run"}, page=2) is False, "a drive was admitted while the stopScript's state was pending"
    gate.set()
    deadline = time.monotonic() + 2.0
    while live.stop_pending() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert live.stop_pending() is False, "the stopScript's token was not given back once its state was applied"


def test_a_thaw_is_refused_once_a_stop_came_since_the_start_or_while_a_stop_is_pending():
    """Round 10: the drive's (and start_trial's) thaw is kept only if no Stop was admitted since the epoch the start took and none is pending:
    the freeze a Stop wrote is never cleared by a start that began before that Stop (the thaw is ordered by the admission lock)."""
    from host.served.realstopgate import StopGate

    host = SimpleNamespace(trim_frozen=True)
    live = SimpleNamespace(session=SimpleNamespace(host=host), _stops=threading.Lock(), _stop_epoch=1, _stop_tokens=0)
    StopGate.thaw_if_no_stop(cast(Any, live), 0)  # a Stop came after the start's epoch
    assert host.trim_frozen is True, "a start that began before a Stop thawed its freeze"
    live._stop_tokens = 1
    StopGate.thaw_if_no_stop(cast(Any, live), 1)  # no Stop since, but one is pending
    assert host.trim_frozen is True, "a start thawed while a Stop was pending"
    live._stop_tokens = 0
    StopGate.thaw_if_no_stop(cast(Any, live), 1)
    assert host.trim_frozen is False, "a start with no Stop since did not thaw the freeze"



def test_a_stop_admitted_while_a_start_is_building_keeps_the_freeze(monkeypatch):
    """Round 10: a Stop admitted after start_trial's check and before its thaw (here inside `ready()`, a step before the thaw) keeps the
    freeze: the thaw is skipped (thaw_if_no_stop), and the Stop's trailing hold ends the trial, not a thaw that clears the Stop's freeze."""
    from typing import Any, cast

    import numpy as np

    from host.served import reallive
    from tests.test_stop_trim_freeze import _live

    h = SimpleNamespace(trim_frozen=True, t=0.0, setpoint=np.zeros(6), trim=None, cal=None)
    holder: dict[str, Any] = {}

    def ready():  # a step before the thaw: a Stop is admitted here (its freeze and epoch bump; the admission lock is free)
        holder["live"]._stop_epoch += 1
        h.trim_frozen = True
        return (SimpleNamespace(home=np.zeros(6)),)

    live = _live(cast(Any, h), ready=ready)
    holder["live"] = live
    monkeypatch.setattr(reallive, "Trial", lambda *a, **k: SimpleNamespace(record=None, over=lambda t: False))
    monkeypatch.setattr(reallive, "Meter", lambda *a, **k: None)
    monkeypatch.setattr(reallive.realmodes, "plate_radius_mm", lambda plant: 1.0)
    p = SimpleNamespace(request=SimpleNamespace(mode="balance", secs=1.0, record=None), stage="S1", tier="t", scale=1.0)
    reallive.RealLive.start_trial(cast(Any, live), "page", p, None, "sig", None)
    assert live.trial is not None, "the trial did not start"
    assert h.trim_frozen is True, "a start that began before a Stop thawed the Stop's freeze"


def test_a_stop_admitted_while_a_drive_installs_keeps_the_freeze():
    """Round 10: the same for drive: a Stop admitted between the drive's check and its thaw (here inside the recording's attach, a step before
    the thaw) keeps the freeze."""
    from typing import Any, cast

    from host.served import reallive
    from tests.test_stop_trim_freeze import _live

    h = SimpleNamespace(trim_frozen=True, mode=None, setpoint=None, trim=None, cal=None)
    holder: dict[str, Any] = {}

    class _Rec:
        def attach(self, host, machine, runner):  # a step before the thaw: a Stop is admitted here
            holder["live"]._stop_epoch += 1
            host.trim_frozen = True

    live = _live(cast(Any, h))
    holder["live"] = live
    live.session.require_on = lambda: None
    reallive.RealLive.drive(cast(Any, live), "page", object(), cast(Any, _Rec()), None, None)
    assert h.trim_frozen is True, "a drive that began before a Stop thawed the Stop's freeze"
