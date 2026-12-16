"""Round 20 #229 (crank rig): an Enable admitted before a Stop never reaches the G474 once that Stop came, even when the Stop's state was
applied before the Enable got the engine's lock (the old path passed no epoch to begin_enable)."""

from types import SimpleNamespace
import threading

import pytest

from host.cranklevel.rigengine import Engine
from host.cranklevel import rigverbs
from host.session import powerverb
from host.safety import powerrules
from host.base.refused import Refused
from tests.livestub import power_live, session_stub, stops_for
from tests.waiting import wait_until
from tests.machinestub import MachineStub


class _Machine(MachineStub):
    def __init__(self):
        super().__init__()
        self.sent: list[tuple[str, object]] = []

    def power(self, action, leg=None):
        self.sent.append((action, leg))


def test_an_enable_admitted_before_a_stop_never_reaches_the_g474(monkeypatch):
    lock = threading.RLock()
    crank: Engine = object.__new__(Engine)
    crank.m, crank.lock, crank.log = _Machine(), lock, lambda *a, **k: None
    crank.clock = SimpleNamespace(now=lambda: 0.0)
    crank.stop_pending = lambda: False  # the Stop's token is given back: applied
    crank.enabling, crank.task, crank.held_deg = None, None, None
    crank.machine = "real:dev"
    live = power_live(crank)
    live.session = session_stub(host=SimpleNamespace(trim_frozen=False, cal=None))
    live.session.runner.lock = lock
    live.vision = None
    live.stops = stops_for(live)
    crank.check_stop = live.stops.check
    monkeypatch.setattr(powerverb, "rig_kind_of", lambda live_: "crank-level")
    monkeypatch.setattr(powerverb.zerogate, "gate", lambda live_: None)
    monkeypatch.setattr(
        rigverbs.powerview, "crank", lambda eng, now: None
    )  # the rule set is judged on the View: its own tests
    monkeypatch.setattr(powerrules, "check", lambda *a, **k: None)  # (this test is the Stop check, not the rule set)
    admitted_epoch = live.stops.epoch  # the Enable is admitted here
    live.admitted_epoch = lambda: admitted_epoch
    live.stops.admit(
        "stop", "stop", True, {"type": "power", "action": "stop"}, frozenset()
    )  # the Stop comes after the Enable
    live.stops.give_token()  # and its state is applied before the Enable gets the lock
    with pytest.raises(Exception, match="Stop"):
        powerverb.power(live, {"type": "power", "action": "enable"})
    assert [a for a, _ in crank.m.sent if a == "enable"] == [], (
        "the Enable reached the G474 after a Stop admitted after it (#229)"
    )


class _PlatformMachine:
    zeros_unverified = None

    def __init__(self):
        self.sent: list[tuple[str, object]] = []

    def power(self, action, leg=None):
        self.sent.append((action, leg))


class _AnnouncingLock:
    """The runner's lock as the test sees it: entering it (an energizing verb's `with runner.lock:`, before any read) sets `reached` first,
    then waits as the RLock does, so a test knows the verb is at its wait for R."""

    def __init__(self, inner, reached: threading.Event):
        self.inner, self.reached = inner, reached

    def __enter__(self):
        self.reached.set()
        self.inner.acquire()
        return self

    def __exit__(self, *exc):
        self.inner.release()

    def acquire(self, *a, **k):  # (a Stop's timed acquire: no announcement)
        return self.inner.acquire(*a, **k)

    def release(self):
        self.inner.release()


@pytest.mark.parametrize("action, leg", [("enable", None), ("reboot", 2), ("clear", None)])
def test_a_platform_energizing_verb_admitted_before_a_stop_never_reaches_the_g474(monkeypatch, action, leg):
    """#228: the Enable waits for the runner's lock while a Stop is admitted and sent (and its state applied); once the lock frees, the Enable
    is refused under it: no enable reaches the G474 after the stop. The session's own drive_power runs (bound to the stub)."""
    import types

    from host.served.realsession import Session as RealSession
    from host.safety import powerview

    lock, waiting_r = threading.RLock(), threading.Event()
    machine = _PlatformMachine()
    session = session_stub(host=SimpleNamespace(trim_frozen=False, cal=None, enc=None), machine=machine, mode="idle")
    session.runner.lock = _AnnouncingLock(lock, waiting_r)  # (the Enable's wait for R is its entry into the lock)
    monkeypatch.setattr(
        powerview, "view", lambda host, machine, failed=None, lock=None: powerview.View("off")
    )  # (the reads are not this test's)
    for name in ("drive_power", "power_rules", "send_power"):  # (the energizing verbs call the halves)
        setattr(session, name, types.MethodType(getattr(RealSession, name), session))
    monkeypatch.setattr(powerverb, "rig_kind_of", lambda live_: "platform")

    monkeypatch.setattr(powerrules, "check", lambda *a, **k: None)
    monkeypatch.setattr(powerverb.zerogate, "gate", lambda live_: None)
    live = power_live(None)
    live.session = session
    live.vision = None
    live.hold = lambda *a, **k: None
    live.stops = stops_for(live)
    admitted = live.stops.epoch
    live.admitted_epoch = lambda: admitted  # the Enable is admitted here

    hold_ev, held = threading.Event(), threading.Event()

    def zero():  # a zero or a long hold: the runner's lock is held
        with lock:
            held.set()
            hold_ev.wait(5.0)

    threading.Thread(target=zero, daemon=True).start()
    wait_until(held.is_set, 5, "the zero never took the runner's lock")
    errors: list[BaseException] = []

    def enable_body():
        try:
            powerverb.power(live, {"type": "power", "action": action, "leg": leg})
        except (Refused, ValueError) as e:  # the refusal is the fix: a Stop came since the admission
            if "Stop" not in str(e):
                errors.append(e)
        except BaseException as e:
            errors.append(e)

    enable = threading.Thread(target=enable_body, daemon=True)
    enable.start()  # the Enable is now waiting for R, inside its critical section's entry
    wait_until(lambda: waiting_r.is_set() or errors, 5, "the Enable never reached its wait for R")
    assert not errors, f"the Enable failed before its wait for R: {errors}"
    live.stops.admit(
        "stop", "stop", True, {"type": "power", "action": "stop"}, frozenset()
    )  # the Stop comes after the Enable's admission
    powerverb.power(
        live, {"type": "power", "action": "stop"}
    )  # its G474 stop goes out before any lock; its state waits for R
    hold_ev.set()
    enable.join(3.0)
    assert not enable.is_alive(), "the Enable did not finish once R freed"
    assert not errors, f"the Enable crashed: {errors}"
    assert ("stop", None) in machine.sent, "the Stop did not reach the G474"
    assert not [a for a, _ in machine.sent if a == action], (
        f"{action} reached the G474 after the Stop (#228): {machine.sent}"
    )
