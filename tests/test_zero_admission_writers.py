"""The calibration writers that had no Stop count (restore, current: #197) and the vision job that never saw an operator Stop (#195): each
write is admitted under the command's Stop count and goes through the one admission helper, so a Stop admitted before it writes nothing."""

import threading
from types import SimpleNamespace

import pytest

from host.calrun import calcurrent, calwrites
from host.camera import visionzero as vz
from tests.livestub import live_stub, session_stub, stops_for

STOP = {"type": "power", "action": "stop"}


def _admit_stop(live) -> None:
    assert live.stops.admit("stop", "stop", True, STOP, frozenset()) is None
    live.stops.give_token()


def test_a_restore_admitted_before_a_stop_writes_nothing(monkeypatch):
    wrote: list = []

    class FakeStore:
        def rev(self):
            return 7

        def restore(self, rev, actor, reason, expect_rev, origin):
            wrote.append(rev)
            return {"rev": 8}

    monkeypatch.setattr(calwrites, "store", lambda: FakeStore())
    live = live_stub(
        session=session_stub(
            machine=SimpleNamespace(status=lambda: SimpleNamespace(state="off")),
            host=SimpleNamespace(trim_frozen=False),
        ),
        vision=None,
    )
    live.stops = stops_for(live)
    live.admitted_epoch = lambda: 0  # the restore's command, admitted under Stop count 0
    _admit_stop(live)
    with pytest.raises(ValueError, match="Stop came"):
        calwrites.restore(live, {"rev": 6, "expect_rev": 7})
    assert wrote == [], "a restore a Stop voided was written"


def test_a_current_admitted_before_a_stop_writes_nothing(monkeypatch):
    written: list = []
    monkeypatch.setattr(calwrites.calibio, "store_write", lambda *a, **k: written.append(a) or {"rev": 8})
    monkeypatch.setattr(calwrites.calibio, "adopt", lambda *a, **k: SimpleNamespace(rev=8, zero=None))
    machine = SimpleNamespace(status=lambda: SimpleNamespace(state="off"), set_calib=lambda c: None)
    session = SimpleNamespace(calib=SimpleNamespace(rev=7, zero=None))
    eng = SimpleNamespace(s=session, m=machine, lock=threading.RLock(), task=None, log=lambda *a: None)
    live = live_stub(session=None, vision=None)
    live.stops = stops_for(live)
    epoch = live.stops.admitted_epoch(None)  # the current's command
    _admit_stop(live)
    with pytest.raises(ValueError, match="Stop came"):
        calcurrent.write(session, machine, eng.lock, [1000.0] * 6, stops=live.stops, epoch=epoch)  # (minimal stubs)
    assert written == [], "a current a Stop voided was written"


def test_a_vision_job_stopped_during_its_stills_writes_no_zero(monkeypatch):
    """The operator's Stop lands during the second still: the job ends before its re-zero (nothing written), as #195 requires."""
    calib = SimpleNamespace(rev=7, legmap=list(range(6)), sign=[1] * 6, turns=[0] * 6, zero=[0.0] * 6)
    machine = SimpleNamespace(
        status=lambda: SimpleNamespace(state="off", q=[0.0] * 6)
    )  # (every leg read: the job's stills need it)
    live = live_stub(
        session=session_stub(host=SimpleNamespace(trim_frozen=False), calib=calib, machine=machine),
        crank=None,
        vision=None,
    )
    live.stops = stops_for(live)
    epoch = live.stops.admitted_epoch(None)  # the job's command: admitted before the Stop
    stills = iter([0, 1])
    wrote: list = []

    def fake_still(vc, label):
        n = next(stills)
        if n == 1:  # the Stop lands while the second still is taken
            _admit_stop(live)
        return {"e_deg": [6.0, 0, 0, 0, 0, 0] if n == 0 else [6.0, 0, 0, 0, 0, 0], "read_deg": [0.0] * 6}

    def fake_zero(*a, **k):
        wrote.append(a)
        return {"turns": [0] * 6, "rev": 8}

    vc = SimpleNamespace(live=live, stopping=lambda: False, step=lambda *a: None)
    monkeypatch.setattr(vz, "trusted_still", fake_still)
    monkeypatch.setattr(vz.calwrites, "zero_from_truth", fake_zero)
    monkeypatch.setattr(vz, "camera_model", lambda s: {})
    out = vz.calibrate(vc, ("who", "client"), epoch)
    assert wrote == [], "the vision job wrote a zero after a Stop was admitted"
    assert out["ok"] is False and "Stop came" in out["msg"]
