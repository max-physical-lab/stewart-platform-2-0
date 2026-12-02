"""The readiness document is pushed when it changes (host/served/realframe.py readiness_push, the frame loop in host/served/reallive.py).

A page's Balance lock reads hello.readiness and the pushed messages; before this, the host sent the document only in hello and on a
request, so a power-on (or any later change) left the page's lock reasons frozen until a reconnect. The snapshot is monkeypatched: the
document is a pure function of it (host/session/modegate.py missing), so the test drives the rules, not the plant."""

import threading
import time
from types import SimpleNamespace
from typing import Any

from host.served import realframe, reallive
from host.session import modegate


def _snap(power: str) -> modegate.Snapshot:
    """A real machine, ready for S1 (balance, no camera), its power as given."""
    return modegate.Snapshot(kind="real", rig="platform", power=power, tilt_cap=2.4, planner=True, stage_max="S1", sig="abc")


def _live(snap_of) -> SimpleNamespace:
    """A stand-in for the served live: only what realframe.readiness_push and RealLive._frames read."""
    return SimpleNamespace(ready_rev=None, late_frames=0)


def test_readiness_push_sends_only_a_changed_document(monkeypatch):
    state = {"power": "off"}
    monkeypatch.setattr(modegate, "snapshot", lambda _live: _snap(state["power"]))
    live = _live(None)
    first = realframe.readiness_push(live)
    assert first is not None and first["type"] == "readiness"
    assert first["modes"]["balance"]["ok"] is False and first["modes"]["balance"]["missing"][0]["code"] == "power"
    assert realframe.readiness_push(live) is None  # unchanged: nothing sent
    state["power"] = "on"  # the power comes on: the document changes
    second = realframe.readiness_push(live)
    assert second is not None and second["rev"] > first["rev"]
    assert second["modes"]["balance"]["ok"] is True and second["modes"]["balance"]["missing"] == []
    assert set(second) == {"type", "rev", "kind", "rig", "modes"}  # the hello's readiness and its type


def test_the_frame_loop_pushes_the_change_and_nothing_between(monkeypatch):
    """RealLive._frames: a frame, then the readiness when it changed. Power comes on after a few frames; the push follows it, and none
    comes for the frames in between."""
    state = {"power": "off"}
    monkeypatch.setattr(modegate, "snapshot", lambda _live: _snap(state["power"]))
    monkeypatch.setattr(realframe, "frame", lambda _live: {"type": "frame"})
    out: list[dict] = []
    live: Any = object.__new__(reallive.RealLive)  # the loop's own attributes only (no session, no plant)
    live._stop, live._out, live.late_frames, live.ready_rev = threading.Event(), out.append, 0, None
    live.gate = SimpleNamespace(watched=True)
    live.session = SimpleNamespace(runner=SimpleNamespace(failed=None))
    live._die = lambda why: out.append({"type": "fatal", "why": why})
    thread = threading.Thread(target=live._frames, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while sum(m["type"] == "frame" for m in out) < 5 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert [m["type"] for m in out].count("readiness") == 1  # the first document, once
        state["power"] = "on"
        while sum(m.get("type") == "readiness" for m in out) < 2 and time.monotonic() < deadline + 5:
            time.sleep(0.01)
    finally:
        live._stop.set()
        thread.join(5)
    readiness = [m for m in out if m["type"] == "readiness"]
    assert len(readiness) == 2, [m["type"] for m in out]  # no repeat for the frames between the change
    assert readiness[0]["modes"]["balance"]["ok"] is False and readiness[1]["modes"]["balance"]["ok"] is True
    assert readiness[1]["rev"] > readiness[0]["rev"]
    assert not any(m["type"] == "fatal" for m in out)


def test_the_document_revision_moves_with_its_content_only():
    """report() carries a revision that changes when the content does, and stays when it does not: the page's `newer` takes the larger."""
    snap = {"s": _snap("on")}
    orig = modegate.snapshot
    modegate.snapshot = lambda _live: snap["s"]
    nolive: Any = None
    try:
        a = modegate.report(nolive)
        b = modegate.report(nolive)
        assert a["rev"] == b["rev"]
        snap["s"] = _snap("off")
        c = modegate.report(nolive)
        assert c["rev"] > b["rev"]
    finally:
        modegate.snapshot = orig
