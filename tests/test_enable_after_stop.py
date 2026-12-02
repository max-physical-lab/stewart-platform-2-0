"""Round 20 #229 (crank rig): an Enable admitted before a Stop never reaches the G474 once that Stop came, even when the Stop's state was
applied before the Enable got the engine's lock (the old path passed no epoch to begin_enable)."""

from types import SimpleNamespace
import threading

import pytest

from host.cranklevel.rigengine import Engine
from host.cranklevel import rigverbs
from host.session import powerverb
from host.safety import powerrules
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
