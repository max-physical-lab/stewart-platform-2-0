"""What a Stop makes of a move that it ends: the Hold first, then the move's verdict."""

import pytest

from host.served import realmove
from hwc.serve.machine.modes import Hold
from tests.test_real_stop_epoch import GO, admit_and_serve, make_live


def _driving(monkeypatch):
    live, _said = make_live(monkeypatch, lambda live_: None)
    live.session.require_on = lambda *a, **k: None
    admit_and_serve(live, GO, 1)
    return live


def test_the_hold_is_installed_before_the_moves_verdict_is_worked_out(monkeypatch):
    """#1117: the verdict was computed first, so a verdict that raised left the move driving after a Stop. Now it raises into the hold no more:
    the hold is in, and the verdict that could not be read is `stale` (#1166)."""
    live = _driving(monkeypatch)
    monkeypatch.setattr(realmove, "ended", lambda s, go: 1 / 0)
    live.hold()
    assert isinstance(live.session.host.mode, Hold)
    assert live.idle.moved is not None and live.idle.moved["outcome"] == "stale"


@pytest.mark.parametrize("stopped", [True, False])
def test_a_moves_verdict_says_a_stop_ended_it(monkeypatch, stopped):
    live = _driving(monkeypatch)
    live.hold(stopped=stopped)
    assert live.idle.moved is not None and live.idle.moved.get("stopped", False) is stopped
