"""SC9 (#1110) on the crank-level rig: a verb that drives the legs asks the one driving gate (host/cal/zerogate.py drive_gate) as the platform's do, so an
Enable hold, a doubted zero or a stalled host stops a move, a stream, a run and a resume there too, and the legs are left as they were."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from host.served import realcmd
from host.session.scriptrun import ScriptRun
from host.session import scriptverb, streamverb
from tests.livestub import live_stub, session_stub
from tests.test_crankrig_engine import Machine, engine, tick

MARK = "SC9-crank"


def _live(machine_fields: dict):
    """A served crank-level rig that is on, its session's machine carrying the unsafe state `machine_fields` says."""
    m = Machine(state="on")
    for name, value in {"zeros_unverified": None, "zeros_injected": None, **machine_fields}.items():
        setattr(m, name, value)
    eng = engine(m)
    eng.make_run = ScriptRun.for_start
    tick(eng, 2)
    live = live_stub(crank=eng, session=session_stub(machine=m), spec=SimpleNamespace(kind="emu"))
    return live, eng


UNSAFE = {
    "enable held": {"hold_enable": f"turn_doubt: {MARK}"},
    "zeros doubted": {"zeros_injected": f"zeros are doubted: {MARK}"},
}
COMMANDS = {
    "move": lambda live: realcmd.move(live, 1, {"type": "move", "target": 30.0}),
    "stream": lambda live: streamverb.stream(live, 1, {"type": "stream", "target": 30.0}),
    "script": lambda live: scriptverb.script(live, 1, {"type": "script", "name": "arrive", "to": 30.0, "peak": 5.0}),
}


def _untouched(eng: Any) -> None:
    assert eng.ramp_deg is None and eng.stream_rad is None and eng.run is None, "the refused verb drove the legs"


@pytest.mark.parametrize("unsafe", UNSAFE)
@pytest.mark.parametrize("verb", COMMANDS)
def test_a_driving_verb_is_refused_on_the_crank_rig_in_an_unsafe_state(verb, unsafe):
    live, eng = _live(UNSAFE[unsafe])
    with pytest.raises(ValueError, match=MARK):
        COMMANDS[verb](live)
    _untouched(eng)


def test_a_dry_move_is_planned_in_an_unsafe_state():
    """Nothing is driven by a dry move: it answers, as the platform's does."""
    live, eng = _live(UNSAFE["enable held"])
    realcmd.move(live, 1, {"type": "move", "target": 30.0, "dry": True})
    _untouched(eng)
    assert "planned" in live.crank.note


def test_a_paused_crank_run_is_not_resumed_in_an_unsafe_state(tmp_path):
    live, eng = _live({})
    eng.runs_dir = str(tmp_path)
    scriptverb.script(live, 1, {"type": "script", "name": "arrive", "to": 30.0, "peak": 5.0})
    tick(eng, 3)
    scriptverb.script(live, 1, {"type": "script", "action": "pause"})
    assert eng.run is not None and eng.run.want is False
    live.session.machine.hold_enable = f"turn_doubt: {MARK}"
    with pytest.raises(ValueError, match=MARK):
        scriptverb.script(live, 1, {"type": "script", "action": "resume"})
    assert eng.run.want is False, "the run was resumed"


def test_a_safe_crank_rig_still_drives():
    live, eng = _live({})
    realcmd.move(live, 1, {"type": "move", "target": 30.0})
    assert eng.ramp_deg is not None
