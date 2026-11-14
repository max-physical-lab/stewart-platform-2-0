"""Adversarial ordering of stop and device ownership without hardware."""
from bench.lab_state import LabState


def test_preparation_can_dispatch_but_stop_rejects_it():
    lab = LabState()
    ticket = lab.begin("experiment")
    assert ticket is not None
    assert lab.dispatch(ticket, lambda: "synchronized") == "synchronized"
    lab.stop()
    assert lab.dispatch(ticket, lambda: "too late") is None
from bench.jog import Rig


def test_stop_during_preparation_prevents_start_and_reentry():
    lab = LabState()
    ticket = lab.begin("experiment")
    assert ticket is not None
    lab.stop()
    assert ticket.cancelled.is_set()
    assert not lab.running(ticket)
    assert lab.begin("manual") is None
    lab.finish(ticket)
    assert lab.begin("manual") is None  # Stop has not yet been sent.
    lab.stopped()
    assert lab.begin("manual") is not None


def test_multiple_stops_and_fault_do_not_open_the_gate_early():
    lab = LabState()
    ticket = lab.begin("manual")
    assert ticket is not None
    lab.stop()
    lab.stop()
    lab.finish(ticket)
    lab.stopped()
    assert lab.begin("scan") is None
    lab.stopped()
    ticket = lab.begin("scan")
    assert ticket is not None
    lab.finish(ticket, "link lost")
    assert lab.begin("manual") is None
    assert lab.snapshot()["reason"] == "link lost"
    assert lab.clear_fault()
    assert lab.begin("scan") is not None


def test_missing_usb_still_reports_offline_without_fabricating_drive():
    rig = Rig("", 16)
    state = rig.snapshot()
    assert state["lab"]["state"] == "offline"
    assert state["device"]["error"]
    assert not state["motors"]
    assert "not sent" in rig.stop_all()
    assert rig.lab.snapshot()["state"] == "offline"
