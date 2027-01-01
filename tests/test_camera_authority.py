"""Retired calibration commands cannot reach a writer; camera calibration remains exposed."""

from types import SimpleNamespace

import numpy as np
import pytest

from host.calrun import calhandlers
from host.contract.verbtable import VERBS as verbs
from host.served import realcmd
from host.base.linkvocab import Status
from tests.livestub import double_live, host_stub, live_stub, resting_machine, session_stub, LeaseStub


@pytest.mark.parametrize(
    "action,source",
    [
        ("zero.apply", "manual"),
        ("zero.apply", "landing"),
        ("zero.apply", "vision"),
        ("zero.apply", "imu"),
        ("zero.apply", "slip"),
        ("trim", None),
    ],
)
def test_retired_raw_commands_are_rejected_before_any_writer(action, source):
    live = double_live(lambda msg: None, lease=LeaseStub(holder=1))  # (the sender leads: only its verb is retired)
    live.policy = verbs.policy_for("real")
    live.session = session_stub(host=host_stub(cal=np.zeros(6)))
    msg = {
        "type": "calrun",
        "action": action,
        "source": source,
        "legs": "all",
        "truth_deg": [9.0] * 6,
        "leg": 0,
        "deg": 1.0,
    }
    assert verbs.find(msg) is None
    assert verbs.handler_for(realcmd.REAL_HANDLERS, msg) is None
    with pytest.raises(ValueError, match="not on the real machine"):
        realcmd.run(live, 1, msg)
    assert np.array_equal(live.session.host.cal, np.zeros(6))


def test_camera_apply_remains_a_registered_command(monkeypatch):
    seen = []
    vc = SimpleNamespace(calibrate=lambda *a, **kw: seen.append((a, kw)), snapshot=lambda: {})
    live = live_stub(vision=vc, admitted_epoch=lambda: 7, session=session_stub(machine=resting_machine()))
    monkeypatch.setattr(calhandlers, "issuer", lambda *_: ("person", "page"))
    monkeypatch.setattr(calhandlers.calreads, "answer", lambda *_: None)
    monkeypatch.setattr("host.camera.visioncal.verb", lambda *_: {})
    msg = {"type": "calrun", "action": "vision.apply"}
    assert verbs.handler_for(calhandlers.REAL, msg) is calhandlers.vision_apply
    calhandlers.vision_apply(live, 1, msg)
    assert seen == [(("person", "page"), {"epoch": 7})]
    on = resting_machine(status=lambda: Status(np.zeros(6), np.zeros(6), state="on"))
    live.session = session_stub(machine=on)
    with pytest.raises(ValueError, match="calibrate off or stopped"):
        calhandlers.vision_apply(live, 1, msg)
    assert seen == [(("person", "page"), {"epoch": 7})]  # (refused before the job queued: nothing calibrated)


def test_camera_writer_has_no_client_source_override():
    import inspect

    from host.calrun import calwrites

    assert "source" not in inspect.signature(calwrites.zero_from_truth).parameters
