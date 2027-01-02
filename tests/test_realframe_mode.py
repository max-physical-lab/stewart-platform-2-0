"""host/served/realframe.py mode_of: the frame's mode is what runs. A Stream says stream (it said script, and the page switched Pose control to
the script menu while the user streamed, 11-30); a Go move, a ScriptRun script; another running mode the session's own; a Hold the label
the last mode left."""

from types import SimpleNamespace

from kin.crank import ZERO
from hwc.serve.machine.modes import Hold
from host.served.realframe import mode_of
from host.served.realmove import Go
from host.session.modes import Balance
from hwc.serve.machine.modes import Stream
from host.session.scriptrun import ScriptRun


def _s(mode):
    return SimpleNamespace(host=SimpleNamespace(mode=mode))


def test_the_frame_says_the_mode_that_runs():
    stream, go, run = Stream.__new__(Stream), Go.__new__(Go), ScriptRun.__new__(ScriptRun)
    assert mode_of(_s(stream)) == "stream"  # (a Stream after a Move: its own label, not the Move's)
    assert mode_of(_s(go)) == "move" and mode_of(_s(run)) == "script"
    assert mode_of(_s(SimpleNamespace(label="balance"))) == "balance"
    assert mode_of(_s(Hold(ZERO, label="stream"))) == "stream" and mode_of(_s(Hold(ZERO))) == "idle"
    assert mode_of(_s(Hold(ZERO, label="balance"))) == "idle"  # (a trial's label on a Hold: not a run mode, so idle)


def test_the_frame_carries_the_running_modes_own_state_and_none_for_the_others():
    """realframe's `host.script` / `host.move` / `host.stream`: the running mode's state(t), the others None (#390: the stream's omega and
    target are read there)."""
    import numpy as np

    from host.rules.setpoint import StreamFilter
    from host.rules.streamparts import CrankBudget
    from host.served.realframe import mode_states

    stream = Stream(StreamFilter(CrankBudget(1e6, 1e9), np.zeros(6), omega=120.0), t0=0.0)
    states = mode_states(SimpleNamespace(mode=stream, t=0.0))
    assert (
        states["script"] is None and states["move"] is None and states["est"] is None and states["stream"] is not None
    )
    assert states["stream"]["omega"] == 120.0
    assert mode_states(SimpleNamespace(mode=object(), t=0.0)) == {
        "script": None,
        "move": None,
        "stream": None,
        "est": None,
    }
    for kind, key in (
        (Go, "move"),
        (ScriptRun, "script"),
        (Balance, "est"),
    ):  # (each mode under its own key: a swapped pair fails here, not only in the rig runs)
        mode = type(kind.__name__, (kind,), {"state": lambda self, t: {"t": t}})
        assert mode_states(SimpleNamespace(mode=mode.__new__(mode), t=1.5)) == {
            "script": None,
            "move": None,
            "stream": None,
            "est": None,
            key: {"t": 1.5},
        }
