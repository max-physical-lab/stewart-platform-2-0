"""host/served/realmodes.py install_trial: a step that fails after the recording is attached (before live.recording holds it) detaches it,
so no tick wrapper or AUX tap is left on the host with no one to save or undo it (review of 070341f0)."""

import threading
from types import SimpleNamespace
from typing import Any, cast

import pytest

from host.served import realmodes
from host.session import holdtap


class _Rec:
    def __init__(self):
        self.attached = self.detached = 0

    def attach(self, host, machine, runner=None):
        self.attached += 1

    def detach(self):
        self.detached += 1


def test_a_failed_step_after_the_attach_detaches_the_recording(monkeypatch):
    class Boom:
        def attach(self, host):
            raise RuntimeError("the hold tap would not attach")

    monkeypatch.setattr(holdtap, "HoldTap", Boom)
    monkeypatch.setattr(realmodes, "Meter", lambda *a: object())
    monkeypatch.setattr(realmodes, "plate_radius_mm", lambda plant: 100.0)
    monkeypatch.setattr(realmodes, "refuse_second_tap", lambda live, rec: None)
    runner = SimpleNamespace(lock=threading.RLock(), mark=lambda: 0)
    s = SimpleNamespace(runner=runner, host=SimpleNamespace(t=1.0), machine=object(), ready=lambda: [SimpleNamespace(home=[0.0] * 6)])
    live = SimpleNamespace(session=s, stops=SimpleNamespace(check=lambda e: None, epoch=0, thaw_if_no_stop=lambda seen: None), recording=None)
    p = SimpleNamespace(request=SimpleNamespace(mode="balance", record="hold_x", secs=20.0), stage="S1", tier="t", scale=1.0)
    rec = _Rec()
    with pytest.raises(RuntimeError, match="hold tap"):
        realmodes.install_trial(cast(Any, live), "page", p, rec, "sig")
    assert rec.attached == 1 and rec.detached == 1 and live.recording is None
