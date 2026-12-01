"""host/served/realbuild.attach: one judge child for Measure, Live and the skip monitor (both rigs' vision users); it is closed once, by the
session's last companion, after the users have stopped. The child is a recorder here: no camera, no process."""

from types import SimpleNamespace

import pytest

from host import verbs
from host.cal import calib
from host.served import realbuild


class _Recorder:
    def __init__(self, factory, rig, qos=None):
        self.factory, self.closed = factory, 0

    def close(self):
        self.closed += 1


class _Stub:
    def __init__(self, *args, **kwargs):
        pass

    def start(self):
        pass

    def stop(self):
        pass


@pytest.mark.parametrize("rig_kind", [verbs.PLATFORM, verbs.CRANK])
def test_one_judge_is_shared_and_closed_last(monkeypatch, tmp_path, rig_kind):
    made = []
    monkeypatch.setattr(realbuild, "Worker", lambda factory, rig, qos=None: made.append(_Recorder(factory, rig)) or made[-1])
    monkeypatch.setattr(realbuild, "rig_of", lambda: {})
    monkeypatch.setattr(calib, "default_path", lambda: tmp_path / "calibration.json")
    monkeypatch.setattr("host.served.realwall.RealWall", _Stub)
    monkeypatch.setattr("host.cranklevel.rigengine.Engine", _Stub)
    live = SimpleNamespace(companions=[], session=None, spec=None)
    realbuild.attach(live, rig_kind, str(tmp_path))
    assert len(made) == 1 and made[0].factory == "host.camera.visionwork:VisionWork"
    judge = made[0]
    assert live.vision._worker is judge and not live.vision._own_worker
    if rig_kind == verbs.CRANK:
        assert live.skip._worker is judge and not live.skip._own_worker
    owner = live.companions[-1]
    assert isinstance(owner, realbuild._Judge)
    for c in live.companions[:-1]:
        c.stop()
    assert judge.closed == 0  # the users stopped; the judge is not closed by them
    owner.stop()
    assert judge.closed == 1
