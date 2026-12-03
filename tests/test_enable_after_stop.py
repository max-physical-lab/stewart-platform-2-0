"""Round 20 #229 (crank rig): an Enable admitted before a Stop never reaches the G474 once that Stop came, even when the Stop's state was
applied before the Enable got the engine's lock (the old path passed no epoch to begin_enable)."""

from types import SimpleNamespace
import threading
import time

import pytest

from host.cranklevel.rigengine import Engine
from host.cranklevel import rigverbs
from host.session import powerverb
from host.safety import powerrules
from host.base.refused import Refused
from tests.livestub import power_live, stops_for


class _Machine:
    def __init__(self):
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
    live.session = SimpleNamespace(runner=SimpleNamespace(lock=lock), host=SimpleNamespace(trim_frozen=False, cal=None))
    live.vision = None
    live.stops = stops_for(live)
    crank.check_stop = live.stops.check
    monkeypatch.setattr(powerverb, "rig_kind_of", lambda live_: "crank-level")
    monkeypatch.setattr(powerverb.zerogate, "gate", lambda live_: None)
    monkeypatch.setattr(rigverbs.powerview, "crank", lambda eng, now: None)  # the rule set is judged on the View: its own tests
    monkeypatch.setattr(powerrules, "check", lambda *a, **k: None)  # (this test is the Stop check, not the rule set)
    admitted_epoch = live.stops.epoch  # the Enable is admitted here
    live.admitted_epoch = lambda: admitted_epoch
    live.stops.admit("stop", "stop", True, {"type": "power", "action": "stop"}, frozenset())  # the Stop comes after the Enable
    live.stops.give_token()  # and its state is applied before the Enable gets the lock
    with pytest.raises(Exception, match="Stop"):
        powerverb.power(live, {"type": "power", "action": "enable"})
    assert [a for a, _ in crank.m.sent if a == "enable"] == [], "the Enable reached the G474 after a Stop admitted after it (#229)"


class _PlatformMachine:
    zeros_unverified = None

    def __init__(self):
        self.sent: list[tuple[str, object]] = []

    def power(self, action, leg=None):
        self.sent.append((action, leg))


@pytest.mark.parametrize("action, leg", [("enable", None), ("reboot", 2), ("clear", None)])
def test_a_platform_energizing_verb_admitted_before_a_stop_never_reaches_the_g474(monkeypatch, action, leg):
    """#228: the Enable waits for the runner's lock while a Stop is admitted and sent (and its state applied); once the lock frees, the Enable
    is refused under it: no enable reaches the G474 after the stop. The session's own drive_power runs (bound to the stub)."""
    import types

    from host.served.realsession import Session as RealSession
    from host.safety import powerview

    lock = threading.RLock()
    machine = _PlatformMachine()
    session = SimpleNamespace(runner=SimpleNamespace(lock=lock, failed=None), host=SimpleNamespace(trim_frozen=False, cal=None, enc=None),
                              machine=machine, mode="idle")
    for name in ("drive_power", "power_rules", "send_power"):  # (the energizing verbs call the halves)
        setattr(session, name, types.MethodType(getattr(RealSession, name), session))
    monkeypatch.setattr(powerverb, "rig_kind_of", lambda live_: "platform")
    def view(host, machine, failed=None, lock=None):  # the real view reads under the runner's lock: an Enable waits for R here, as it does
        if lock is not None:
            with lock:
                pass
        return None
    monkeypatch.setattr(powerview, "view", view)
    monkeypatch.setattr(powerrules, "check", lambda *a, **k: None)
    monkeypatch.setattr(powerverb.zerogate, "gate", lambda live_: None)
    live = power_live(None)
    live.session = session
    live.vision = None
    live.hold = lambda *a, **k: None
    live.stops = stops_for(live)
    admitted = live.stops.epoch
    live.admitted_epoch = lambda: admitted  # the Enable is admitted here

    hold_ev = threading.Event()

    def zero():  # a zero or a long hold: the runner's lock is held
        with lock:
            hold_ev.wait(5.0)

    threading.Thread(target=zero, daemon=True).start()
    time.sleep(0.05)
    enable = threading.Thread(target=lambda: powerverb.power(live, {"type": "power", "action": "enable"}), daemon=True)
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
    time.sleep(0.05)
    live.stops.admit("stop", "stop", True, {"type": "power", "action": "stop"}, frozenset())  # the Stop comes after the Enable's admission
    powerverb.power(live, {"type": "power", "action": "stop"})  # its G474 stop goes out before any lock; its state waits for R
    hold_ev.set()
    enable.join(3.0)
    time.sleep(0.1)
    assert not errors, f"the Enable crashed: {errors}"
    assert ("stop", None) in machine.sent, "the Stop did not reach the G474"
    assert not [a for a, _ in machine.sent if a == action], f"{action} reached the G474 after the Stop (#228): {machine.sent}"
