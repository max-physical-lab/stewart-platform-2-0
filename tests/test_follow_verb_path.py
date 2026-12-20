"""The platform Follow command reaches its handler; trim is not public."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any

import pytest

from host.camera import visioncal
from tests.livestub import double_live, live_stub, session_stub
from host.calrun import calhandlers
from host.contract import verbs


def _live() -> Any:
    live: Any = object.__new__(visioncal.VisionCal)
    session = session_stub(host=SimpleNamespace(cal=None, trim_frozen=False), calib=SimpleNamespace(rev=None))
    live.live = live_stub(session=session, admitted_epoch=lambda: 0)
    live.issuer = (None, None)
    live.on = False
    live.stream = None
    from host.camera.visiontrim import VisionTrim

    live.follow = VisionTrim(live.live)
    return live


@pytest.fixture
def _stubs(monkeypatch):
    monkeypatch.setattr(
        visioncal.VisionCal, "set_live", lambda self, on: setattr(self, "on", bool(on))
    )  # the camera thread: stubbed
    monkeypatch.setattr(calhandlers.calreads, "answer", lambda *a, **k: None)
    monkeypatch.setattr(visioncal, "verb", lambda live, msg: {})


def _dispatch(vision: Any, msg: dict) -> None:
    """The verb path, as the served machine runs a page's command: the row, then realcmd.run (the lease's look, the registry's handler), which
    reaches the vision calibration through live.vision. The issuer is the real one (calhandlers.issuer), not a stub (round 7 review, item i)."""
    row = verbs.find(msg)
    assert row is not None and row.name == "calrun.vision.follow", "the command is not the calrun.vision.follow row"
    assert verbs.handler_for(calhandlers.REAL, msg) is calhandlers.vision_follow
    from host.served import realcmd

    live: Any = double_live(
        lambda msg: None
    )  # the served machine's own admission methods (admitted_epoch, check_stop, admission_guard)
    live.vision, live.session = vision, vision.live.session
    live.stops.epoch, live.stops.lock = 0, threading.Lock()
    live.lease, live.policy = None, verbs.policy_for("real")
    realcmd.run(live, 1, msg)


def test_platform_rig_follow_on_then_off_through_the_verb_path(_stubs):
    vc = _live()
    _dispatch(vc, {"type": "calrun", "action": "vision.follow", "on": True})
    assert vc.follow.on is True and vc.on is True, "Follow did not turn on through the verb path"
    assert vc.follow.issuer == (None, "page #1"), (
        "the page that turned Follow on did not reach VisionCal (set_follow dropped the issuer)"
    )
    _dispatch(vc, {"type": "calrun", "action": "vision.follow", "on": False})
    assert vc.follow.on is False, "Follow did not turn off through the verb path"


def test_follow_trim_admitted_before_stop_is_refused_and_public_trim_is_absent(monkeypatch):
    """The retained trim core rejects an earlier epoch, while direct trim has no public route."""
    import threading as _t

    from host.calrun import caltrim

    monkeypatch.setattr(calhandlers.calreads, "answer", lambda *a, **k: None)
    monkeypatch.setattr(calhandlers, "issuer", lambda live, page: (None, "page #1"))
    cmd = _t.local()
    live: Any = double_live(lambda msg: None, cmd=cmd)
    live.vision = None
    live.session = session_stub(
        host=SimpleNamespace(cal=None, trim_frozen=False), calib=SimpleNamespace(rev=None), geom=None
    )
    live.stops.epoch, live.stops.lock = 0, _t.Lock()
    msg = {"type": "calrun", "action": "trim", "leg": 0, "deg": 2.0}
    assert verbs.find(msg) is None and verbs.handler_for(calhandlers.REAL, msg) is None
    cmd.epoch = 0
    live.stops.epoch = 1
    with pytest.raises(ValueError, match="Stop"):
        caltrim.trim(live, 0, 2.0, epoch=cmd.epoch)
    assert live.session.host.cal is None, "a trim a Stop voided changed the zero"
