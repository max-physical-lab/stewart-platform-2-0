"""host/session/scriptverb.py: the script verbs' one handler each, with the backend chosen by the machine and rig (sim, real platform, crank-level).
Stubs only: each backend is replaced by a recorder, so this is the dispatch, not the run."""

import threading
from types import SimpleNamespace

import pytest

from host.served import realcmd
from host.served.realrecord import ServedRecording
from host.session import scriptverb
from tests.helpers import routine_cmd
from tests.livestub import live_stub, session_stub


def platform_live(mode=None):
    session = session_stub(host=SimpleNamespace(mode=mode))
    return live_stub(rig_kind="platform", crank=None, session=session)  # (session_rec: a session recording that is on)


def crank_live(calls):
    crank = SimpleNamespace(
        lock=threading.Lock(),
        note=None,
        script_stop_state=lambda why: (calls.append(("script_stop", why)) or True, lambda: None),
    )
    crank.settle_trim = lambda: False  # (the Engine's Stop writer: no trim ramp in these stubs)
    crank.settle_refusal = lambda: None  # (a zero not saved: never in these stubs)
    return live_stub(
        rig_kind="crank-level",
        crank=crank,
        stops=SimpleNamespace(check=lambda epoch: None),
        session=session_stub(),  # (a served crank rig has a session: the driving gate reads its machine)
        admitted_epoch=lambda: 0,
    )


def test_a_crank_script_goes_to_the_engine_and_is_filed_there(monkeypatch):
    seen = []
    monkeypatch.setattr(scriptverb.rigverbs, "script", lambda eng, msg, epoch=None: seen.append(msg["name"]) or "ran")
    live = crank_live([])
    scriptverb.script(live, 1, {"type": "script", "name": "arrive"})
    assert seen == ["arrive"] and live.crank.note == "ran"


def test_a_crank_script_refuses_a_record_before_anything_runs(monkeypatch):
    monkeypatch.setattr(
        scriptverb.rigverbs, "script", lambda eng, msg, epoch=None: pytest.fail("the engine must not be told")
    )
    with pytest.raises(ValueError, match="record is the platform's"):
        scriptverb.script(crank_live([]), 1, {"type": "script", "name": "arrive", "record": "x"})


def test_a_platform_script_runs_a_saved_routine_recorded_and_names_nothing_else(monkeypatch):
    seen = []
    monkeypatch.setattr(
        realcmd.realscripts, "start", lambda live, page, loaded, rec: seen.append((page, loaded.name, rec and rec.name))
    )
    monkeypatch.setattr(realcmd.realmodes, "refuse_second_tap", lambda live, rec: None)
    live = platform_live()
    live.spec = "emu"
    cmd = routine_cmd(record="r1")
    realcmd.script(live, 3, cmd)
    assert seen == [(3, cmd["routine"], "r1")]
    with pytest.raises(ValueError, match=r"saved routine.*`run --routine sway`"):
        realcmd.script(
            live, 3, {"type": "script", "name": "sway"}
        )  # (a name that is not a routine is not a platform script)
    with pytest.raises(ValueError, match="saved routine"):
        realcmd.script(live, 3, {"type": "script"})  # (neither a name nor a routine)
    seen.clear()
    bare = {
        k: v for k, v in routine_cmd(record="r2").items() if k != "name"
    }  # `run --routine NAME`: the routine says what runs
    realcmd.script(live, 3, bare)
    assert seen == [(3, bare["routine"], "r2")]
    # a session recording is on: its tape holds an unnamed run (one bundle, no second tap); `record` still asks for a bundle of its own
    live.recs.session_rec = ServedRecording("session-on", "emu machine: page", {"kind": "session"})
    seen.clear()
    realcmd.script(live, 3, {k: v for k, v in bare.items() if k != "record"})
    assert seen == [(3, bare["routine"], None)]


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
