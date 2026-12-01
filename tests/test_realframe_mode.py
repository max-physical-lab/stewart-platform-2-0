"""host/served/realframe.py mode_of: the frame's mode is what runs. A Stream says stream (it said script, and the page switched Pose control to
the script menu while the user streamed, 11-30); a Go move, a ScriptRun script; another running mode the session's own; a Hold the label
the last mode left."""

from types import SimpleNamespace

from host.session.host import Hold
from host.served.realframe import mode_of
from host.served.realmove import Go
from host.session.streammode import Stream
from host.session.scriptrun import ScriptRun


def _s(mode, label="idle"):
    return SimpleNamespace(host=SimpleNamespace(mode=mode), mode=label)


def test_the_frame_says_the_mode_that_runs():
    stream, go, run = Stream.__new__(Stream), Go.__new__(Go), ScriptRun.__new__(ScriptRun)
    assert mode_of(_s(stream, "move")) == "stream"  # (a Stream after a Move: the label the Move left does not name it)
    assert mode_of(_s(go)) == "move" and mode_of(_s(run)) == "script"
    assert mode_of(_s(object(), "balance")) == "balance"
    assert mode_of(_s(Hold.__new__(Hold), "stream")) == "stream" and mode_of(_s(Hold.__new__(Hold), "idle")) == "idle"
    assert mode_of(_s(Hold.__new__(Hold), "balance")) == "idle"  # (a trial's label on a Hold: not a run mode, so idle)
