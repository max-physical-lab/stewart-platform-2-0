"""stopScript holds every mode that drives the served host, at every point of its start: in the certification's gap before the install
(the start is voided by its epoch), right after the install (before the start's Watch is cleared), and at steady state. A Stop answered
'no script is running' while a Go, a Balance trial or a Stream drives is the bug this pins (the model check)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from host.served import realmodes, realmove
from tests.livestub import CommandEpoch, double_live, session_stub
from host.rules import streambudget
from host.session import streamverb
from host.session.host import Hold
from tests.test_real_stop_epoch import GO, admit_and_serve, balance_fakes, make_live, stop_and_wait
from host.served.realmodes import Plan, Request

BALANCE = {"type": "mode", "mode": "balance", "secs": 1.0}
STREAM = {"type": "stream", "target": [0.0] * 6}


def _setup(monkeypatch, which):
    live, said = make_live(monkeypatch, lambda live_: None)
    live.session.require_on = lambda *a, **k: None
    if which == "balance":
        balance_fakes(monkeypatch, live)
        monkeypatch.setattr(
            realmodes,
            "plan",
            lambda snap, msg: Plan(Request("balance", 1.0, 0.25, None, "home"), "S1", 0.25),
        )
        monkeypatch.setattr(realmodes, "finish", lambda *a, **k: None)  # (no evidence file in a test)
        live.spec = SimpleNamespace(kind="emu")
        msg = BALANCE
    elif which == "stream":
        monkeypatch.setattr(
            streambudget,
            "stream_filter",
            lambda rig, rate, since: SimpleNamespace(budget=SimpleNamespace(at=lambda s: 0.0)),
        )
        monkeypatch.setattr(
            streamverb, "Stream", type("FakeStream", (), {"label": "stream", "__init__": lambda self, *a: None})
        )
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
                stop_and_wait(live)
            return real_add(name, *a, **k)

        monkeypatch.setattr(log, "add", add_then_stop)
        return
    real_drive = live.drive

    def drive_then_stop(*a, **k):
        real_drive(*a, **k)
        stop_and_wait(live)

    monkeypatch.setattr(live, "drive", drive_then_stop)


@pytest.mark.parametrize("which", ["go", "balance", "stream"])
def test_a_stop_at_steady_state_holds_the_driving_mode(monkeypatch, which):
    live, said, msg = _setup(monkeypatch, which)
    admit_and_serve(live, msg, 1)
    assert not [m for m in said if "why" in m], (
        f"the start was refused: {said}"
    )  # (a refused start leaves a non-Hold fake mode too)
    assert not isinstance(live.session.host.mode, Hold), "the start installed its drive"
    stop_and_wait(live)
    assert isinstance(live.session.host.mode, Hold), "stopScript held it"
    assert not _refusals_to(said, 2), "the Stop is answered as done, not 'no script is running'"


@pytest.mark.parametrize("which", ["go", "balance", "stream"])
def test_a_stop_just_after_the_install_holds_the_driving_mode(monkeypatch, which):
    """The window between the install and the Watch's clearing (planning still set)."""
    live, said, msg = _setup(monkeypatch, which)
    _after_install_hook(live, which, monkeypatch)
    admit_and_serve(live, msg, 1)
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
            stop_and_wait(live)
            return way

        monkeypatch.setattr(live.session, "way_home", way_then_stop)
    else:
        real_drive = live.drive

        def stop_then_drive(*a, **k):
            stop_and_wait(live)
            real_drive(*a, **k)

        monkeypatch.setattr(live, "drive", stop_then_drive)
    admit_and_serve(live, msg, 1)
    refusals = _refusals_to(said, 1)
    assert refusals and "a Stop came" in refusals[0]["why"], refusals
    assert live.session.host.mode is None or isinstance(live.session.host.mode, Hold)


def test_a_stop_holds_a_mode_installed_without_a_trial(monkeypatch):
    """Pins the Stop on what any driving mode is: a stand-in mode that is not a Hold is held, not refused."""
    live, said, _ = _setup(monkeypatch, "go")
    live.session.host.mode = SimpleNamespace(name="balance", label="balance")
    stop_and_wait(live)
    assert isinstance(live.session.host.mode, Hold)
    assert not _refusals_to(said, 2)


def test_a_stop_while_the_balance_mode_is_built_cancels_its_start(monkeypatch):
    """The Watch covers the span from the way home to the install (automodes.build sits in it): a Stop there is a cancel, answered as one,
    and the start is refused with the Stop's words; not 'no script is running' to the Stop's page."""
    from host.session import automodes

    live, said, msg = _setup(monkeypatch, "balance")
    real_build = automodes.build

    def build_then_stop(ctx, mode, way):
        stop_and_wait(live)
        return real_build(ctx, mode, way)

    monkeypatch.setattr(automodes, "build", build_then_stop)
    admit_and_serve(live, msg, 1)
    assert not _refusals_to(said, 2), "the Stop is a cancel, not refused"
    refusals = _refusals_to(said, 1)
    assert refusals and "a Stop came" in refusals[0]["why"], refusals
    assert isinstance(live.session.host.mode, (type(None), Hold))


def test_a_stream_retarget_admitted_before_a_stop_is_voided_even_while_the_stream_runs(monkeypatch):
    """A re-target of the running stream is a command too: admitted before a Stop, it is refused under the lock (the Stop wins)."""

    from host.session.streammode import Stream

    wall_stream: list = []
    stream_mode = object.__new__(Stream)
    wall = SimpleNamespace(mode=stream_mode, stream=wall_stream.append)
    host = SimpleNamespace(ticks=(), mode=stream_mode, setpoint=None)
    cmd = CommandEpoch()
    live: Any = double_live(lambda msg: None, cmd=cmd)
    live.wall, live.session = wall, session_stub(host=host)
    live.stops.epoch = 0
    cmd.epoch = 0  # the re-target was admitted at epoch 0
    live.stops.epoch = 1  # a Stop was admitted after it
    live.check_stop = lambda epoch: live.stops.check(epoch)
    live.admitted_epoch = lambda: cmd.epoch
    with pytest.raises(ValueError, match="a Stop came"):
        streamverb.stream(live, 1, {"type": "stream", "target": [0.0] * 6})
    assert wall_stream == [], "the target did not reach the running stream"


def test_the_hold_is_installed_before_the_moves_verdict_is_worked_out(monkeypatch):
    """#1117: the verdict was computed first, so a verdict that raised left the move driving after a Stop. Now it raises into the hold no more:
    the hold is in, and the verdict that could not be read is `stale` (#1166)."""
    live, _said, msg = _setup(monkeypatch, "go")
    admit_and_serve(live, msg, 1)
    monkeypatch.setattr(realmove, "ended", lambda s, go: 1 / 0)
    live.hold()
    assert isinstance(live.session.host.mode, Hold)
    assert live.idle.moved is not None and live.idle.moved["outcome"] == "stale"


@pytest.mark.parametrize("stopped", [True, False])
def test_a_moves_verdict_says_a_stop_ended_it(monkeypatch, stopped):
    live, _said, msg = _setup(monkeypatch, "go")
    admit_and_serve(live, msg, 1)
    live.hold(stopped=stopped)
    assert live.idle.moved is not None and live.idle.moved.get("stopped", False) is stopped
