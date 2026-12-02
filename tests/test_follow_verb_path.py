"""calrun.vision.follow through the REAL verb path: the command's row (host/contract/verbs.py find), the registry's handler
(host/calrun/calhandlers.py REAL via verbs.handler_for), and the real VisionCal.set_follow -> VisionTrim, on the platform rig and the
crank-level rig, on and off. Only the camera thread (VisionCal.set_live) is stubbed. A signature mismatch between the handler and
VisionCal (the round-6 finding: set_follow took no issuer) fails here, on either rig."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any

import pytest

from host.camera import visioncal
from host.calrun import calhandlers
from host.contract import verbs


def _live(crank: Any) -> Any:
    live: Any = object.__new__(visioncal.VisionCal)
    session = SimpleNamespace(runner=SimpleNamespace(lock=threading.Lock()), host=SimpleNamespace(cal=None, trim_frozen=False),
                              calib=SimpleNamespace(rev=None))
    live.live = SimpleNamespace(crank=crank, session=session, admitted_epoch=lambda: 0, check_stop=lambda e: None)
    live.issuer = (None, None)
    live.on = False
    live.stream = None
    from host.camera.visiontrim import VisionTrim

    live.follow = VisionTrim(live.live)
    return live


@pytest.fixture
def _stubs(monkeypatch):
    monkeypatch.setattr(visioncal.VisionCal, "set_live", lambda self, on: setattr(self, "on", bool(on)))  # the camera thread: stubbed
    monkeypatch.setattr(calhandlers.calreads, "answer", lambda *a, **k: None)
    monkeypatch.setattr(visioncal, "verb", lambda live, msg: {})


def _dispatch(vision: Any, msg: dict, *, crank: Any = None) -> None:
    """The verb path, as the served machine runs a page's command: the row, then realcmd.run (the lease's look, the registry's handler), which
    reaches the vision calibration through live.vision. The issuer is the real one (calhandlers.issuer), not a stub (round 7 review, item i)."""
    row = verbs.find(msg)
    assert row is not None and row.name == "calrun.vision.follow", "the command is not the calrun.vision.follow row"
    assert verbs.handler_for(calhandlers.REAL, msg) is calhandlers.vision_follow
    from host.served import realcmd
    from host.served.reallive import RealLive

    live: Any = object.__new__(RealLive)  # the served machine's own admission methods (admitted_epoch, check_stop, admission_guard)
    live.vision, live.crank, live.session = vision, crank, vision.live.session
    live._stop_epoch, live._stops, live._cmd = 0, threading.Lock(), threading.local()
    live.lease, live.policy = None, verbs.policy_for("real")
    realcmd.run(live, 1, msg)


def test_platform_rig_follow_on_then_off_through_the_verb_path(_stubs):
    vc = _live(crank=None)
    _dispatch(vc, {"type": "calrun", "action": "vision.follow", "on": True})
    assert vc.follow.on is True and vc.on is True, "Follow did not turn on through the verb path"
    assert vc.follow.issuer == (None, "page #1"), "the page that turned Follow on did not reach VisionCal (set_follow dropped the issuer)"
    _dispatch(vc, {"type": "calrun", "action": "vision.follow", "on": False})
    assert vc.follow.on is False, "Follow did not turn off through the verb path"


def test_crank_rig_refuses_follow_on_and_takes_follow_off_through_the_verb_path(_stubs):
    vc = _live(crank=SimpleNamespace())
    with pytest.raises(ValueError, match="crank-level"):
        _dispatch(vc, {"type": "calrun", "action": "vision.follow", "on": True}, crank=SimpleNamespace())
    assert vc.follow.on is False, "Follow turned on on the crank rig"
    vc.follow.on = True  # (a follow left on by a platform session: a crank off still turns it off)
    _dispatch(vc, {"type": "calrun", "action": "vision.follow", "on": False}, crank=SimpleNamespace())
    assert vc.follow.on is False


def test_a_platform_trim_admitted_before_a_stop_is_refused_through_the_verb_path(monkeypatch):
    """Gap K: the platform calrun.trim through the real row and handler (write("trim") -> crank_write -> caltrim.trim with its check): a
    trim whose Stop came after it was admitted changes no zero (the check runs under the runner's lock, before the zero moves)."""
    import threading as _t

    from host.cal import zerogate
    from host.served.reallive import RealLive

    monkeypatch.setattr(calhandlers.calreads, "answer", lambda *a, **k: None)
    monkeypatch.setattr(calhandlers, "issuer", lambda live, page: (None, "page #1"))
    monkeypatch.setattr(zerogate, "kick", lambda live: None)
    live: Any = object.__new__(RealLive)
    live.vision, live.crank = None, None
    live.session = SimpleNamespace(runner=SimpleNamespace(lock=_t.Lock()), host=SimpleNamespace(cal=None, trim_frozen=False),
                                   calib=SimpleNamespace(rev=None), geom=None)
    live._stop_epoch, live._stops, live._cmd = 0, _t.Lock(), _t.local()
    msg = {"type": "calrun", "action": "trim", "leg": 0, "deg": 2.0}
    handler = verbs.handler_for(calhandlers.REAL, msg)
    row = verbs.find(msg)
    assert handler is not None and row is not None and row.name == "calrun.trim"
    # the command is admitted at stop count 0 (its _run sets the thread's epoch); a Stop lands before the write takes the lock
    live._cmd.epoch = 0
    live._stop_epoch = 1
    with pytest.raises(ValueError, match="Stop"):
        handler(live, 1, msg)
    assert live.session.host.cal is None, "a trim a Stop voided changed the zero"
