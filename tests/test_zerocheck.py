"""The zeros check (D74): a re-zero leaves the zeros unverified in the file and on the machine; a still taken after it, within the
threshold on every leg, verifies them; a restart reads the state back. Enable and driving are refused meanwhile, naming what is missing."""

from types import SimpleNamespace

import numpy as np

from host import machsel
from host.cal import calib as C, rezero, zerocheck
from host.cal.calstore import CalStore
from host.cal.rezero import TURN
from host.served.realsession import Session
from host.cal.skiprule import LIMIT


def _session():
    return Session.open(machsel.parse("emu"), scale=0.25, emu={"plant": "crude", "seed": 3}, prepare=False)


def _rezero_once(tmp_path, monkeypatch):
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    s = _session()
    s.clock.sleep(5.0)
    C.save(s.calib, path)
    q0 = s.machine.status().q.copy()
    rezero.rezero(s, q0 + np.array([1, 0, 0, 0, 0, 0]) * TURN, [0])
    return s, path


def test_threshold_is_the_skip_rules_limit_and_reason_names_it():
    assert zerocheck.threshold() == LIMIT
    assert f"{LIMIT:g}°" in zerocheck.reason({"rev": 7})


def test_rezero_leaves_zeros_unverified_in_file_and_machine(tmp_path, monkeypatch):
    s, path = _rezero_once(tmp_path, monkeypatch)
    try:
        doc = CalStore(path).read()
        assert doc["zeros"] == {"rev": doc["rev"], "checked": False}
        assert s.machine.zeros_unverified == zerocheck.reason(doc["zeros"])
        # a restart reads the same state back from the file
        assert zerocheck.pending_reason(CalStore(path)) == s.machine.zeros_unverified
    finally:
        s.close()


def test_gate_names_camd_when_it_is_not_running(tmp_path, monkeypatch):
    s, _ = _rezero_once(tmp_path, monkeypatch)
    try:
        live = SimpleNamespace(session=s, vision=None)
        why = zerocheck.gate(live)
        assert why and "camd is not running" in why
        s.machine.zeros_unverified = None
        assert zerocheck.gate(live) is None
    finally:
        s.close()


def _vc(s, e_deg):
    row = {"e_deg": list(e_deg), "ok": True, "trusted": True}
    vc = SimpleNamespace(live=SimpleNamespace(session=s))
    return vc, row


def test_a_still_within_the_threshold_verifies_the_zeros(tmp_path, monkeypatch):
    s, path = _rezero_once(tmp_path, monkeypatch)
    try:
        from host.camera import visionzero
        vc, row = _vc(s, [0.05, -0.1, 0.0, 0.02, 0.0, -0.08])
        monkeypatch.setattr(visionzero, "_still", lambda vc_, label: row)
        out = zerocheck.run(vc)
        assert out["ok"] and s.machine.zeros_unverified is None
        z = CalStore(path).read()["zeros"]
        assert z["checked"] is True and z["rev"] == out["rev"]
        assert zerocheck.pending_reason(CalStore(path)) is None
    finally:
        s.close()


def test_a_leg_past_the_threshold_keeps_the_zeros_unverified(tmp_path, monkeypatch):
    s, path = _rezero_once(tmp_path, monkeypatch)
    try:
        from host.camera import visionzero
        vc, row = _vc(s, [0.05, LIMIT + 0.1, 0.0, 0.0, 0.0, 0.0])
        monkeypatch.setattr(visionzero, "_still", lambda vc_, label: row)
        out = zerocheck.run(vc)
        assert not out["ok"] and out["legs"] == [1]
        assert s.machine.zeros_unverified is not None
        assert CalStore(path).read()["zeros"]["checked"] is False
    finally:
        s.close()
