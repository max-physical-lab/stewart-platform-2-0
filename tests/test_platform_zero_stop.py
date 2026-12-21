"""A Stop voids camera zero transactions before their first write."""

from types import SimpleNamespace

import pytest

from host.calrun import calwrites, rezero
from tests.livestub import live_stub, resting_machine, session_stub, stops_for
from tests.lockorder import Recorder


def _platform(admitted):
    machine = resting_machine()
    live = live_stub(
        session=session_stub(machine=machine, calib=SimpleNamespace(rev=1)), admitted_epoch=lambda: admitted
    )
    live.stops = stops_for(live)
    return live


def _apply(live, epoch):
    return calwrites.zero_from_truth(
        live.session, [0], [0.0] * 6, 1, 10.0, stops=live.stops, epoch=epoch, camera=True, keep_fraction=False
    )


def test_camera_zero_admitted_before_stop_writes_nothing(monkeypatch):
    wrote = []

    def fake(_s, _truth, _legs, **kw):
        rezero.admitted(kw["stops"], kw["epoch"])
        wrote.append(True)

    monkeypatch.setattr(rezero, "rezero", fake)
    live = _platform(0)
    live.stops.epoch += 1
    with pytest.raises(ValueError, match="Stop came"):
        _apply(live, 0)
    assert not wrote


def test_camera_zero_admitted_after_stop_writes(monkeypatch):
    wrote = []

    def fake(_s, _truth, _legs, **kw):
        rezero.admitted(kw["stops"], kw["epoch"])
        wrote.append(True)

    monkeypatch.setattr(rezero, "rezero", fake)
    live = _platform(0)
    live.stops.epoch += 1
    _apply(live, live.stops.epoch)
    assert wrote == [True]


def test_camera_zero_precheck_precedes_staging_outside_runner_lock(monkeypatch):
    seen = []
    live = _platform(0)
    rec = Recorder()
    live.session.runner.lock = rec.wrap("R", live.session.runner.lock)
    check = live.stops.check
    live.stops.check = lambda epoch: seen.append(("check", "R" in rec.stack())) or check(epoch)

    def fake(_s, _truth, _legs, **kw):
        rezero.admitted(kw["stops"], kw["epoch"])
        seen.append(("write", "R" in rec.stack()))

    monkeypatch.setattr(rezero, "rezero", fake)
    _apply(live, 0)
    assert seen == [("check", False), ("write", False)]
