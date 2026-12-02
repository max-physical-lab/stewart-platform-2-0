"""stopScript holds every mode that drives the served host, at every point of its start: in the certification's gap before the install
(the start is voided by its epoch), right after the install (before the start's Watch is cleared), and at steady state. A Stop answered
'no script is running' while a Go, a Balance trial or a Stream drives is the bug this pins (the model check: rr2d/model.py)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from host.served import realmodes
from tests.livestub import real_live
from host.session import streamverb
from host.session.host import Hold
from tests.test_real_stop_epoch import GO, _admit_and_serve, _balance_fakes, _live, _stop_and_wait

BALANCE = {"type": "mode", "mode": "balance", "secs": 1.0}
STREAM = {"type": "stream", "target": [0.0] * 6}


def _setup(monkeypatch, which):
    live, said = _live(monkeypatch, lambda live_: None)
    live.session.require_on = lambda *a, **k: None
    if which == "balance":
        _balance_fakes(monkeypatch, live)
        monkeypatch.setattr(realmodes, "plan", lambda snap, msg: SimpleNamespace(
            request=SimpleNamespace(mode="balance", record=None, secs=1.0), stage="S1", tier="t", scale=0.25))
        monkeypatch.setattr(realmodes, "plate_radius_mm", lambda plant: 50.0)
        monkeypatch.setattr(realmodes, "finish", lambda *a, **k: None)  # (no evidence file in a test)
        live.spec = SimpleNamespace(kind="emu")
        msg = BALANCE
    elif which == "stream":
        monkeypatch.setattr(streamverb, "_filter", lambda session, since: None)
        monkeypatch.setattr(streamverb, "Stream", type("FakeStream", (), {"__init__": lambda self, *a: None}))
        msg = STREAM
    else:
        msg = GO
    return live, said, msg


def _refusals_to(said, page):
    return [m for m in said if m.get("to") == page]


def _after_install_hook(live, which, monkeypatch):
    """Runs a Stop in the window after the install and before the Watch is cleared. A Go or a Stream installs in `drive` (its lock is released
    when it returns); a Balance installs under the runner's lock and its trial, so its window is the log line that follows the install."""
    if which == "balance":
        log = live.session.log
        real_add = log.add

        def add_then_stop(name, *a, **k):
            if name == "mode":
                _stop_and_wait(live)
            return real_add(name, *a, **k)

        monkeypatch.setattr(log, "add", add_then_stop)
        return
    real_drive = live.drive

    def drive_then_stop(*a, **k):
        real_drive(*a, **k)
        _stop_and_wait(live)

    monkeypatch.setattr(live, "drive", drive_then_stop)


@pytest.mark.parametrize("which", ["go", "balance", "stream"])
def test_a_stop_at_steady_state_holds_the_driving_mode(monkeypatch, which):
    live, said, msg = _setup(monkeypatch, which)
    _admit_and_serve(live, msg, 1)
    assert not isinstance(live.session.host.mode, Hold), "the start installed its drive"
    _stop_and_wait(live)
    assert isinstance(live.session.host.mode, Hold), "stopScript held it"
    assert not _refusals_to(said, 2), "the Stop is answered as done, not 'no script is running'"


@pytest.mark.parametrize("which", ["go", "balance", "stream"])
def test_a_stop_just_after_the_install_holds_the_driving_mode(monkeypatch, which):
    """The window between the install and the Watch's clearing (planning still set)."""
    live, said, msg = _setup(monkeypatch, which)
    _after_install_hook(live, which, monkeypatch)
    _admit_and_serve(live, msg, 1)
    assert isinstance(live.session.host.mode, Hold), "the mode installed in that window is held"
    assert not _refusals_to(said, 2)


@pytest.mark.parametrize("which", ["go", "balance", "stream"])
def test_a_stop_in_the_gap_before_the_install_voids_the_start(monkeypatch, which):
    """The certification is done, the drive not yet installed: the Stop cancels the start, and the start is refused with the Stop's words."""
    live, said, msg = _setup(monkeypatch, which)
    if which == "balance":
        real_way = live.session.way_home

        def way_then_stop(plan=None):
            way = real_way(plan)
            _stop_and_wait(live)
            return way

        monkeypatch.setattr(live.session, "way_home", way_then_stop)
    else:
        real_drive = live.drive

        def stop_then_drive(*a, **k):
            _stop_and_wait(live)
            real_drive(*a, **k)

        monkeypatch.setattr(live, "drive", stop_then_drive)
    _admit_and_serve(live, msg, 1)
    refusals = _refusals_to(said, 1)
    assert refusals and "a Stop came" in refusals[0]["why"], refusals
    assert live.session.host.mode is None or isinstance(live.session.host.mode, Hold)


def test_a_stop_holds_a_mode_installed_without_a_trial(monkeypatch):
    """Pins the Stop on what any driving mode is: a stand-in mode that is not a Hold is held, not refused."""
    live, said, _ = _setup(monkeypatch, "go")
    live.session.host.mode = SimpleNamespace(name="balance")
    _stop_and_wait(live)
    assert isinstance(live.session.host.mode, Hold)
    assert not _refusals_to(said, 2)


def test_a_stop_while_the_balance_mode_is_built_cancels_its_start(monkeypatch):
    """The Watch covers the span from the way home to the install (automodes.build sits in it): a Stop there is a cancel, answered as one,
    and the start is refused with the Stop's words; not 'no script is running' to the Stop's page."""
    from host.session import automodes

    live, said, msg = _setup(monkeypatch, "balance")
    real_build = automodes.build

    def build_then_stop(ctx, mode, way):
        _stop_and_wait(live)
        return real_build(ctx, mode, way)

    monkeypatch.setattr(automodes, "build", build_then_stop)
    _admit_and_serve(live, msg, 1)
    assert not _refusals_to(said, 2), "the Stop is a cancel, not refused"
    refusals = _refusals_to(said, 1)
    assert refusals and "a Stop came" in refusals[0]["why"], refusals
    assert isinstance(live.session.host.mode, (type(None), Hold))


def test_a_stream_retarget_admitted_before_a_stop_is_voided_even_while_the_stream_runs(monkeypatch):
    """A re-target of the running stream is a command too: admitted before a Stop, it is refused under the lock (the Stop wins)."""
    import threading

    from host.served import reallive
    from host.session.streammode import Stream

    wall_stream: list = []
    stream_mode = object.__new__(Stream)
    wall = SimpleNamespace(mode=stream_mode, stream=wall_stream.append)
    host = SimpleNamespace(mode=stream_mode, setpoint=None)
    live: Any = real_live(None, lambda msg: None)
    live.wall, live.session = wall, SimpleNamespace(host=host, runner=SimpleNamespace(lock=threading.RLock()))
    live._stop_epoch = 0
    live._cmd = threading.local()
    live._cmd.epoch = 0  # the re-target was admitted at epoch 0
    live._stop_epoch = 1  # a Stop was admitted after it
    live.check_stop = lambda epoch: reallive.RealLive.check_stop(live, epoch)
    live.admitted_epoch = lambda: live._cmd.epoch
    with pytest.raises(ValueError, match="a Stop came"):
        streamverb._platform(live, 1, {"type": "stream", "target": [0.0] * 6})
    assert wall_stream == [], "the target did not reach the running stream"
