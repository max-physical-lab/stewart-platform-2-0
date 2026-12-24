"""Who can end, interrupt or replace the ending of a Balance (host/session/modes.py `end`), through the real hub on the emulator: each leaves the
machine in a Hold with no trial, and the trial's verdict says what happened (#1923)."""

from __future__ import annotations

import contextlib
from typing import Any, cast

import numpy as np
import pytest

from control.balltests import REST_MM
from control.estimator import BallKF
from host import client as hc
from host.session.host import Hold
from host.session.modes import Balance

from tests import built
from tests.realws import emu_server, run, until
from tests.test_balltest_emu import left, on_the_plate
from tests.test_real_client import client_url, off_loop


@pytest.fixture(autouse=True)
def _here(monkeypatch, tmp_path):
    built.ball_lag_path()
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))


@pytest.fixture
def restless(monkeypatch):
    """A ball that never comes to rest, to the law: the ending lasts its whole END_S, so what comes in it comes in it."""
    state = BallKF.state
    monkeypatch.setattr(BallKF, "state", lambda self: {**state(self), "lies": False, "holds": True})


@contextlib.asynccontextmanager
async def balancing(secs: float, **more):
    """(live, the page that leads the running trial, a page that watches, the trial's Balance)."""
    async with emu_server(booted=True, camera="emu") as (c, _hub, live):
        a = await on_the_plate(c, live)
        b = await off_loop(hc.Client, client_url(c))
        try:
            await off_loop(a.command, {"type": "mode", "mode": "balance", "secs": secs, **more})
            await until(lambda: live.trials.trial is not None, 120)
            yield live, a, b, cast(Balance, live.session.host.mode)
        finally:
            await off_loop(a.close)
            await off_loop(b.close)


async def at(live, before_end: float) -> None:
    """Until `before_end` s before the trial's time is up."""
    tr = live.trials.trial
    await until(lambda: live.session.host.t >= tr.t0 + tr.secs - before_end, 200)


async def verdict(live, b) -> dict[str, Any]:
    """The trial's message, once the machine holds and no trial is left."""
    await until(lambda: isinstance(live.session.host.mode, Hold) and live.trials.trial is None, 120)
    await until(lambda: bool(b.trials), 30)
    assert len(b.trials) == 1 and live.started_by is None and live.trials.meter is None
    return b.trials[0]


def test_a_target_told_in_the_ending_does_not_send_the_ball_away_again():
    async def go():
        async with balancing(6.0, at=[90, 0]) as (live, a, b, mode):
            await until(lambda: mode.ending, 120)
            assert not mode.levelling  # (the ball is on its way home)
            with pytest.raises(hc.Refused, match="ending"):
                await off_loop(a.command, {"type": "target", "x": -100, "y": 0})
            assert (await verdict(live, b))["ended"] == "done"
            r, speed = await left(live)
            assert r <= 2 * REST_MM and speed < 1.0, (r, speed)

    run(go(), 500)


def test_a_release_in_the_ending_lets_the_drives_go():
    async def go():
        async with balancing(6.0, at=[90, 0]) as (live, a, b, mode):
            await until(lambda: mode.ending, 120)
            assert not mode.levelling  # (the plate moves: the ball is on its way home)
            await off_loop(a.power, "release")
            await until(lambda: set(live.session.status().drives) == {"off"}, 10)
            assert (await verdict(live, b))["ended"] == "done"

    run(go(), 500)


def test_a_lease_that_comes_back_in_the_ending_does_not_bring_the_trial_back():
    async def go():
        async with balancing(40.0) as (live, a, b, mode):
            await until(lambda: live.session.host.t >= live.trials.trial.t0 + 12.0, 200)
            live.lease.hand(b.you)  # (a takeover, and the page before it back: `claim.take`)
            await until(lambda: mode.ending, 30)
            live.lease.hand(a.you)
            t0 = live.session.host.t
            told = await verdict(live, b)
            assert live.session.host.t - t0 < 10.0, "it went on as a trial that balances nothing"
            assert told["ended"] != "done" and not told["ok"], told

    run(go(), 500)


@pytest.mark.usefixtures("restless")
def test_a_page_that_leaves_in_the_ending_does_not_undo_a_finished_trial():
    async def go():
        async with balancing(10.0) as (live, a, b, mode):
            await until(lambda: mode.ending, 200)
            await off_loop(a.close)
            told = await verdict(live, b)
            assert told["ended"] == "done", told

    run(go(), 500)


@pytest.mark.usefixtures("restless")
def test_a_stop_after_the_clock_does_not_finish_a_trial_its_page_had_left():
    async def go():
        async with balancing(12.0) as (live, a, b, mode):
            await at(live, 1.0)
            await off_loop(a.close)
            await until(lambda: mode.ending, 30)
            await at(live, -1.0)
            assert live.session.host.mode is mode
            await off_loop(b.power, "stop")
            told = await verdict(live, b)
            assert told["ended"] != "done" and not told["ok"], told

    run(go(), 500)
