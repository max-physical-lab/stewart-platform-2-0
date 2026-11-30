"""host/powerverb.py: the power verb's one handler, backend by machine and rig (host/backends.py). Stubs only: each backend is a recorder, so this
is the dispatch, the holds, and the refusals before any machine action."""

import threading
from types import SimpleNamespace

import pytest

from host import powerverb


def platform_live(calls):
    session = SimpleNamespace(drive_power=lambda action, force=False, leg=None: calls.append(("session", action, force, leg)))
    return SimpleNamespace(rig_kind="platform", crank=None, session=session, hold=lambda: calls.append(("hold",)))


def crank_live(calls):
    crank = SimpleNamespace(lock=threading.Lock(), note=None)
    return SimpleNamespace(rig_kind="crank-level", crank=crank, session=None, hold=lambda: calls.append(("hold",)))


def test_a_platform_action_goes_to_the_session_and_the_run_holds_after_it_unless_enable():
    calls = []
    live = platform_live(calls)
    powerverb.power(live, {"type": "power", "action": "release"})
    powerverb.power(live, {"type": "power", "action": "enable"})
    assert calls == [("session", "release", False, None), ("hold",), ("session", "enable", False, None)]


def test_an_unknown_action_is_refused_before_the_machine():
    calls = []
    with pytest.raises(ValueError, match="power: 'jump'"):
        powerverb.power(platform_live(calls), {"type": "power", "action": "jump"})
    assert calls == []


def test_a_crank_action_goes_to_the_rig_under_its_lock_with_force_and_leg(monkeypatch):
    seen = []
    monkeypatch.setattr(powerverb.rigverbs, "crank_power", lambda eng, action, leg, force=False: seen.append((action, leg, force)))
    calls = []
    powerverb.power(crank_live(calls), {"type": "power", "action": "reboot", "leg": 3})
    powerverb.power(crank_live(calls), {"type": "power", "action": "release", "force": True})
    assert seen == [("reboot", 3, False), ("release", None, True)] and calls == []  # the crank holds nothing: its engine does


def test_recover_is_the_crank_rigs_ladder_and_refused_elsewhere(monkeypatch):
    with pytest.raises(ValueError, match="not a crank-level rig"):
        powerverb.power(platform_live([]), {"type": "power", "action": "recover"})
    live = crank_live([])
    monkeypatch.setattr(powerverb.rigverbs, "run", lambda eng, action, msg: f"{action} begun")
    powerverb.power(live, {"type": "power", "action": "recover"})
    assert live.crank.note == "recover begun"


