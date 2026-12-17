"""host/served/realbuild.py build: a G474 that is plugged in but not ready (the motor power off: no encoder reads, Session.opened's
LinkError) is served absent with the reason, and its port claim is let go, so host/served/relink.py opens it again until it is ready (#379).
Any other refusal still raises. Pure: the open is a fake."""

from __future__ import annotations

import pytest

from core import owner
from host.base.linkvocab import LinkError
from host.rules.opening import Opening
from host.served import realbuild
from host.served.realsession import Session
from host.session import machsel

REAL = machsel.MachineSpec("real", "/dev/cu.usbmodem9", "D6B0C1")
WHY = "not ready after 15 s: missing legs [0, 1, 2, 3, 4, 5] (no valid encoder read: is the motor power on?)"


@pytest.fixture(autouse=True)
def fakes(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    monkeypatch.setattr(machsel, "resolve", lambda spec, ports=None: REAL)
    monkeypatch.setattr(realbuild, "rig_of", lambda: {})
    monkeypatch.setattr(realbuild.realwarm, "models", lambda rig, rate: None)
    monkeypatch.setattr(realbuild, "absent", lambda spec, opening, emit, lease, e, twin=None: ("absent", spec, str(e)))


def _opens_with(monkeypatch, err):
    def refuse(cls, *a, **kw):
        assert owner.read() is not None  # the port is claimed during the open
        raise err

    monkeypatch.setattr(Session, "open", classmethod(refuse))


@pytest.mark.usefixtures("real_start_check_off")
def test_a_device_not_ready_is_served_absent_and_its_port_let_go(monkeypatch):
    _opens_with(monkeypatch, LinkError(WHY))
    got = realbuild.build(machsel.MachineSpec("real", None, "D6B0C1"), Opening(), lambda m: None, None)
    assert got == ("absent", REAL, WHY)
    assert owner.read() is None  # the claim is let go: the relink's try claims it again


@pytest.mark.usefixtures("real_start_check_off")
def test_another_refusal_still_raises(monkeypatch):
    _opens_with(monkeypatch, machsel.MachineRefused("no calibration for this rig"))
    with pytest.raises(machsel.MachineRefused):
        realbuild.build(machsel.MachineSpec("real", None, "D6B0C1"), Opening(), lambda m: None, None)
    assert owner.read() is None
