"""host/realstream.py and the platform branch of host/streamverb.py: the real platform's stream follows its target through the one stream filter on
the budget it is given, and refuses (before anything changes) a missing table, a target the table does not hold, or a machine not on.
The table itself is a build product (host/budgettable.py, the assets stage): these tests stub its load, and use CrankBudget as the budget."""

import threading
from types import SimpleNamespace

import numpy as np
import pytest

from host import budgettable, streamverb
from host.realstream import Stream
from host.streamparts import CrankBudget


class Everywhere:
    """A table stub that holds every pose (its at() is a Local-like object; the filter only reads it through the budget, not through this)."""

    def at(self, pose):
        return object()


def test_the_stream_follows_its_target_within_the_budget_and_never_overshoots():
    mode = Stream(CrankBudget(30.0, 5000.0), start=np.zeros(6), t0=0.0)
    target = np.array([0.05, 0, 0, 0, 0, 0.0])
    mode.set(target)
    t, prev, seen = 0.0, 0.0, []
    for _ in range(3000):
        t += 0.001
        x = mode.pose(t, None)[0]
        assert x <= target[0] + 1e-9 and x >= prev - 1e-9  # monotone, never past the target
        prev = x
        seen.append(x)
    assert abs(seen[-1] - target[0]) < 1e-3


def test_a_missing_table_is_refused_with_the_command_that_builds_it(monkeypatch):
    def missing():
        raise RuntimeError("no budget_table.npz: run `uv run python -m host.budgettable`")

    monkeypatch.setattr(budgettable, "load", missing)
    live = SimpleNamespace(session=None, _stop_epoch=0)
    with pytest.raises(ValueError, match="budget_table.npz"):
        streamverb._platform(live, 1, {"type": "stream", "target": [0.0] * 6})


def test_a_target_the_table_does_not_hold_is_refused_before_the_machine_is_touched(monkeypatch):
    class Nowhere:
        def at(self, pose):
            return None

    monkeypatch.setattr(budgettable, "load", lambda: Nowhere())
    live = SimpleNamespace(session=None, _stop_epoch=0)
    with pytest.raises(ValueError, match="outside the certified budget table"):
        streamverb._platform(live, 1, {"type": "stream", "target": [0.0] * 6})


def test_the_machine_must_be_on_before_a_stream_is_installed(monkeypatch):
    monkeypatch.setattr(budgettable, "load", lambda: Everywhere())

    def not_on():
        raise ValueError("not on: enable it first")

    session = SimpleNamespace(host=SimpleNamespace(mode=object(), setpoint=np.zeros(6)), runner=SimpleNamespace(lock=threading.Lock()),
                              require_on=not_on)
    live = SimpleNamespace(session=session, wall=SimpleNamespace(mode=None), _stop_epoch=0, drive=lambda *a: pytest.fail("nothing must be installed"))
    with pytest.raises(ValueError, match="enable it first"):
        streamverb._platform(live, 1, {"type": "stream", "target": [0.0] * 6})


def test_a_running_stream_sends_a_retarget_to_the_wall_not_to_the_host(monkeypatch):
    """The host follows only what the wall certified (host/realwall.py): a new target is walked, never set on the mode directly."""
    monkeypatch.setattr(budgettable, "load", lambda: Everywhere())
    mode = Stream(CrankBudget(30.0, 5000.0), start=np.zeros(6), t0=0.0)
    session = SimpleNamespace(host=SimpleNamespace(mode=mode), runner=SimpleNamespace(lock=threading.Lock()))
    walked = []
    wall = SimpleNamespace(mode=mode, stream=lambda t: walked.append(np.asarray(t).tolist()))
    live = SimpleNamespace(session=session, wall=wall, _stop_epoch=0, drive=lambda *a: pytest.fail("a running stream is re-targeted, not reinstalled"))
    streamverb._platform(live, 1, {"type": "stream", "target": [0.1, 0, 0, 0, 0, 0]})
    assert walked == [[0.1, 0, 0, 0, 0, 0]] and np.allclose(mode.filter.target, 0)  # (the mode moves when the wall answers)
