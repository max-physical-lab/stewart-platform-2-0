"""host/session/scriptverb.py: the script verbs' one handler each, with the backend chosen by the machine and rig (sim, real platform, crank-level).
Stubs only: each backend is replaced by a recorder, so this is the dispatch, not the run."""

import threading
from types import SimpleNamespace

import pytest

from host.served import realcmd
from host.session import scriptverb
from tests.helpers import routine_cmd


def platform_live(mode=None):
    session = SimpleNamespace(runner=SimpleNamespace(lock=threading.Lock()), host=SimpleNamespace(mode=mode))
    return SimpleNamespace(rig_kind="platform", crank=None, session=session)


def crank_live(calls):
    crank = SimpleNamespace(lock=threading.Lock(), note=None, script_stop_state=lambda why: (calls.append(("script_stop", why)) or True, lambda: None))
    crank.settle_trim = lambda: False  # (the Engine's Stop writer: no trim ramp in these stubs)
    crank.settle_refusal = lambda: None  # (a zero not saved: never in these stubs)
    return SimpleNamespace(
        rig_kind="crank-level",
        crank=crank,
        stops=SimpleNamespace(check=lambda epoch: None),
        session=None,
        admitted_epoch=lambda: 0,
        check_stop=lambda epoch: None,
    )


def test_a_crank_script_goes_to_the_engine_and_is_filed_there(monkeypatch):
    seen = []
    monkeypatch.setattr(scriptverb.rigverbs, "script", lambda eng, msg, epoch=None: seen.append(msg["name"]) or "ran")
    live = crank_live([])
    scriptverb.script(live, 1, {"type": "script", "name": "arrive"})
    assert seen == ["arrive"] and live.crank.note == "ran"


def test_a_crank_script_refuses_a_record_before_anything_runs(monkeypatch):
    monkeypatch.setattr(scriptverb.rigverbs, "script", lambda eng, msg, epoch=None: pytest.fail("the engine must not be told"))
    with pytest.raises(ValueError, match="record is the platform's"):
        scriptverb.script(crank_live([]), 1, {"type": "script", "name": "arrive", "record": "x"})


def test_a_platform_script_runs_a_saved_routine_recorded_and_names_nothing_else(monkeypatch):
    seen = []
    monkeypatch.setattr(realcmd.realscripts, "start", lambda live, page, loaded, rec: seen.append((page, loaded.name, rec.name)))
    monkeypatch.setattr(realcmd.realmodes, "refuse_second_tap", lambda live, rec: None)
    live = platform_live()
    live.spec = "emu"
    cmd = routine_cmd(record="r1")
    realcmd.script(live, 3, cmd)
    assert seen == [(3, cmd["routine"], "r1")]
    with pytest.raises(ValueError, match="saved routine"):
        realcmd.script(live, 3, {"type": "script", "name": "sway"})  # (a name that is not a routine is not a platform script)


def test_a_pause_on_the_platform_with_no_run_is_refused_and_the_crank_pause_reaches_its_engine(monkeypatch):
    with pytest.raises(ValueError, match="script pause: no script is running"):
        scriptverb.script(platform_live(mode=object()), 1, {"type": "script", "action": "pause"})
    seen = []
    monkeypatch.setattr(scriptverb.rigverbs, "script_action", lambda eng, action: seen.append(action) or "held")
    live = crank_live([])
    scriptverb.script(live, 1, {"type": "script", "action": "resume"})
    assert seen == ["resume"] and live.crank.note == "held"


def test_a_stop_on_each_backend(monkeypatch):
    calls = []
    monkeypatch.setattr(realcmd.realscripts, "stop", lambda live: calls.append("platform"))
    scriptverb.stop_script(crank_live(calls), 1, {"type": "stopScript"})
    realcmd.stop_script(platform_live(), 1, {"type": "stopScript"})
    assert calls == [("script_stop", "the script was stopped"), "platform"]
