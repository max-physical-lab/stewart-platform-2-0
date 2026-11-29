"""host/scriptverb.py: the script verbs' one handler each, with the backend chosen by the machine and rig (sim, real platform, crank-level).
Stubs only: each backend is replaced by a recorder, so this is the dispatch, not the run."""

import threading
from types import SimpleNamespace

import pytest

from host import scriptverb


def sim_live(mode=None):
    return SimpleNamespace(host=SimpleNamespace(mode=mode, setpoint=None), plant=SimpleNamespace(wrench=[0.0]))


def platform_live(mode=None):
    session = SimpleNamespace(runner=SimpleNamespace(lock=threading.Lock()), host=SimpleNamespace(mode=mode))
    return SimpleNamespace(rig_kind="platform", crank=None, session=session)


def crank_live(calls):
    crank = SimpleNamespace(lock=threading.Lock(), note=None, script_stop=lambda why: calls.append(("script_stop", why)))
    return SimpleNamespace(rig_kind="crank-level", crank=crank, session=None)


def test_where_names_the_machine_and_the_rig():
    assert scriptverb.where(sim_live()) == ("sim", "platform")
    assert scriptverb.where(platform_live()) == ("real", "platform")
    assert scriptverb.where(crank_live([])) == ("real", "crank-level")


def test_a_crank_script_goes_to_the_engine_and_is_filed_there(monkeypatch):
    seen = []
    monkeypatch.setattr(scriptverb.rigverbs, "script", lambda eng, msg: seen.append(msg["name"]) or "ran")
    live = crank_live([])
    scriptverb.script(live, 1, {"type": "script", "name": "arrive"})
    assert seen == ["arrive"] and live.crank.note == "ran"


def test_a_crank_script_refuses_a_record_before_anything_runs(monkeypatch):
    monkeypatch.setattr(scriptverb.rigverbs, "script", lambda eng, msg: pytest.fail("the engine must not be told"))
    with pytest.raises(ValueError, match="record is the platform's"):
        scriptverb.script(crank_live([]), 1, {"type": "script", "name": "arrive", "record": "x"})


def test_a_platform_script_goes_to_the_real_start(monkeypatch):
    seen = []
    monkeypatch.setattr(scriptverb.realscripts, "start", lambda live, page, name, msg: seen.append((page, name)))
    scriptverb.script(platform_live(), 3, {"type": "script", "name": "sway"})
    assert seen == [(3, "sway")]


def test_a_pause_on_the_platform_with_no_run_is_refused_and_the_crank_pause_reaches_its_engine(monkeypatch):
    with pytest.raises(ValueError, match="script pause: no script is running"):
        scriptverb.script(platform_live(mode=object()), 1, {"type": "script", "action": "pause"})
    seen = []
    monkeypatch.setattr(scriptverb.rigverbs, "script_action", lambda eng, action: seen.append(action) or "held")
    live = crank_live([])
    scriptverb.script(live, 1, {"type": "script", "action": "resume"})
    assert seen == ["resume"] and live.crank.note == "held"


def test_the_sim_does_not_pause_and_refuses_a_stop_with_no_script():
    with pytest.raises(ValueError, match="does not pause"):
        scriptverb.script(sim_live(), 1, {"type": "script", "action": "pause"})
    with pytest.raises(ValueError, match="no script is running"):
        scriptverb.stop_script(sim_live(mode=object()), 1, {"type": "stopScript"})


def test_a_stop_on_each_backend(monkeypatch):
    calls = []
    monkeypatch.setattr(scriptverb.realscripts, "stop", lambda live: calls.append("platform"))
    scriptverb.stop_script(crank_live(calls), 1, {"type": "stopScript"})
    scriptverb.stop_script(platform_live(), 1, {"type": "stopScript"})
    assert calls == [("script_stop", "the script was stopped"), "platform"]
