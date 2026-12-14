"""SC9 (#1110): a verb that continues a drive on the platform (a script's resume, a running stream's re-target) asks `require_on` as every verb that
starts one does: the machine on and the pose known. Refused, and the run or the stream is left as it was."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from host.session import scriptverb, streamverb
from host.session.scriptrun import Progress, ScriptRun
from host.session.streammode import Stream
from tests.livestub import live_stub, resting_machine, session_stub

LOST = "no camera pose for 3 s"
STATES = {
    "machine off": ("off", None, "off"),
    "pose lost": ("on", LOST, LOST),
}


def _session(state: str, lost: str | None, mode: Any):
    machine = resting_machine(status=lambda: SimpleNamespace(state=state))
    host = SimpleNamespace(mode=mode, power="on", lost=lost, setpoint=np.zeros(6), t=1.0)
    return session_stub(machine=machine, host=host)


@pytest.mark.parametrize("case", STATES)
def test_a_paused_script_is_not_resumed_when_the_machine_cannot_be_driven(case):
    state, lost, said = STATES[case]
    run: Any = object.__new__(ScriptRun)
    run.progress = Progress(5.0)
    run.progress.want = False
    live = live_stub(session=_session(state, lost, run), spec=SimpleNamespace(kind="emu"))
    with pytest.raises(ValueError, match=said):
        scriptverb.script(live, 1, {"type": "script", "action": "resume"})
    assert run.progress.want is False, "the run was resumed"


@pytest.mark.parametrize("case", STATES)
def test_a_running_stream_is_not_re_targeted_when_the_machine_cannot_be_driven(case):
    state, lost, said = STATES[case]
    mode = object.__new__(Stream)
    targets: list[Any] = []
    wall = SimpleNamespace(mode=mode, stream=targets.append)
    live = live_stub(session=_session(state, lost, mode), spec=SimpleNamespace(kind="emu"), wall=wall)
    with pytest.raises(ValueError, match=said):
        streamverb.stream(live, 1, {"type": "stream", "target": [0, 0, 0, 0, 0, 0]})
    assert targets == [], "the stream took the new target"
