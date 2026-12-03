"""host/session/powerverb.py: the power verb's one handler, backend by machine and rig (host/session/backends.py). Stubs only: each backend is a recorder, so this
is the dispatch, the holds, and the refusals before any machine action."""

import threading
from types import SimpleNamespace

import pytest

from host.session import powerverb
from tests.livestub import live_stub, stops_for


def platform_live(calls):
    write = lambda action, leg=None: calls.append(("session", action, leg))
    session = SimpleNamespace(drive_power=write, power_rules=lambda action, leg=None: None, send_power=write, machine=SimpleNamespace(zeros_unverified=None),
                              runner=SimpleNamespace(lock=threading.RLock()))
    live = live_stub(rig_kind="platform", crank=None, session=session, hold=lambda: calls.append(("hold",)))
    live.stops = stops_for(live)
    return live


def crank_live(calls):
    crank = SimpleNamespace(lock=threading.Lock(), note=None)
    live = live_stub(rig_kind="crank-level", crank=crank, session=None, hold=lambda: calls.append(("hold",)))
    live.stops = stops_for(live)
    return live


def test_a_platform_action_goes_to_the_session_and_the_run_holds_after_it_unless_enable():
    calls = []
    live = platform_live(calls)
    powerverb.power(live, {"type": "power", "action": "release"})
    powerverb.power(live, {"type": "power", "action": "enable"})
    assert calls == [("session", "release", None), ("hold",), ("session", "enable", None)]


def test_an_unknown_action_is_refused_before_the_machine():
    calls = []
    with pytest.raises(ValueError, match="power: 'jump'"):
        powerverb.power(platform_live(calls), {"type": "power", "action": "jump"})
    assert calls == []


def test_a_crank_action_goes_to_the_rig_under_its_lock_with_its_leg(monkeypatch):
    seen = []
    monkeypatch.setattr(powerverb.rigverbs, "crank_power", lambda eng, action, leg, epoch=None: seen.append((action, leg)))
    calls = []
    powerverb.power(crank_live(calls), {"type": "power", "action": "reboot", "leg": 3})
    powerverb.power(crank_live(calls), {"type": "power", "action": "release"})
    assert seen == [("reboot", 3), ("release", None)] and calls == []  # the crank holds nothing: its engine does


def test_recover_is_the_crank_rigs_ladder_and_refused_elsewhere(monkeypatch):
    with pytest.raises(ValueError, match="not a crank-level rig"):
        powerverb.power(platform_live([]), {"type": "power", "action": "recover"})
    live = crank_live([])
    monkeypatch.setattr(powerverb.rigverbs, "run", lambda eng, action, msg, epoch=None: f"{action} begun")
    powerverb.power(live, {"type": "power", "action": "recover"})
    assert live.crank.note == "recover begun"
