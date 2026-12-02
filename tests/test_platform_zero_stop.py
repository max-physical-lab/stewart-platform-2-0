"""calrun.zero.apply on the platform rig is checked against the Stop count the command was admitted under, as the crank rig's is
(host/calrun/calwrites.crank_write): a zero admitted before a Stop writes nothing; one admitted after it writes."""

from types import SimpleNamespace

import pytest

from host.calrun import calwrites
from tests.livestub import session_stub, stops_for
from tests.lockorder import Recorder


def _platform(admitted: int):
    """A platform live (no crank engine) whose zero.apply was admitted under Stop count `admitted`."""
    live = SimpleNamespace(crank=None, session=session_stub(machine=None, host=None), admitted_epoch=lambda: admitted)
    live.stops = stops_for(live)
    return live


MSG = {"type": "calrun", "legs": [0], "source": "manual", "truth_deg": [0.0] * 6, "expect_rev": 1}


def test_a_platform_zero_admitted_before_a_stop_writes_nothing(monkeypatch):
    wrote: list = []
    monkeypatch.setattr(calwrites, "zero_from_truth", lambda *a, **k: wrote.append(a) or {"turns": [0] * 6, "rev": 2})
    live = _platform(admitted=0)
    live.stops.epoch += 1  # a Stop came after the zero.apply was admitted (epoch 0)
    with pytest.raises(ValueError, match="Stop came"):
        calwrites.crank_write(live, "zero.apply", dict(MSG), None, None, None)
    assert wrote == [], "a platform zero a Stop voided was written"


def test_a_platform_zero_admitted_after_a_stop_writes(monkeypatch):
    wrote: list = []
    monkeypatch.setattr(calwrites, "zero_from_truth", lambda *a, **k: wrote.append(a) or {"turns": [0] * 6, "rev": 2})
    live = _platform(admitted=0)
    live.stops.epoch += 1
    live.admitted_epoch = lambda: live.stops.epoch  # admitted after the Stop
    calwrites.crank_write(live, "zero.apply", dict(MSG), None, None, None)
    assert len(wrote) == 1


def test_the_platform_zero_check_and_its_write_both_run_under_the_runner_lock(monkeypatch):
    """#200: the Stop check and the write are one step under the runner's lock (the check moved outside it would pass the other tests)."""
    seen: list = []
    live = _platform(admitted=0)
    rec = Recorder()
    live.session.runner.lock = rec.wrap("R", live.session.runner.lock)  # (the recorder's per-thread stack: is the runner's lock held here)
    check = live.stops.check
    live.stops.check = lambda epoch: seen.append(("check", "R" in rec.stack())) or check(epoch)
    monkeypatch.setattr(calwrites, "zero_from_truth", lambda *a, **k: seen.append(("write", "R" in rec.stack())) or {"turns": [0] * 6, "rev": 2})
    calwrites.crank_write(live, "zero.apply", dict(MSG), None, None, None)
    assert seen == [("check", True), ("write", True)], f"the check or the write ran outside the runner's lock: {seen}"
