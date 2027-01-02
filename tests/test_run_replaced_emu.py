"""What takes a trial's place ends it (host/served/realhold.py `make_way`, `close`; #1955): on the emulated hub, a Move, a second trial or a park started
while a recorded trial's plate stands still, or its session gone. Its verdict is said and its tape is on disk, both with why it ended, and the next
recorded trial starts."""

from __future__ import annotations

from typing import cast

import pytest

from host import client as hc
from hwc.client.envelope import Fail
from host.client.trials import run_trial
from host.machine.absent import AbsentMachine
from host.served import realrecord, runbundle
from hwc.serve.machine.modes import Hold
from host.tapes import tape

from tests import built
from tests.realws import emu_server, run, until
from tests.test_real_client import client_url, enable_when_allowed, off_loop


@pytest.fixture(autouse=True)
def _own_state(monkeypatch, tmp_path):
    built.ball_lag_path()  # (Balance is refused without it)
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))


async def _leader(c, live) -> hc.Client:
    cl = await off_loop(hc.Client, client_url(c))
    await off_loop(cl.claim)
    await enable_when_allowed(cl)
    await until(lambda: live.session.report()["camera"]["state"] == "live", 60)
    return cl


async def _trial(cl, live, name: str) -> None:
    """A recorded trial of a minute whose plate stands still: there is no ball on it."""
    before = live.trials.trial
    msg = {"type": "mode", "mode": "balance", "secs": 60, "record": name}
    await off_loop(cl.command, msg, lambda: live.trials.trial is not None and live.trials.trial is not before, 120.0)
    assert live.trials.trial.record == name and live.recs.recording.name == name
    host, t0 = live.session.host, live.trials.trial.t0
    await until(lambda: host.t > t0 + 3.0 and host.mode.approach is None, 120)


def _tape_end(name: str) -> str:
    end = tape.read(str(runbundle.tape_file(name))).end
    assert end is not None
    return end["ended"]


async def _ended(cl, name: str, why: str) -> None:
    got = await off_loop(cl.wait_recorded, name, 180.0)
    assert got["ended"] == why, got
    assert _tape_end(name) == why
    (said,) = [t for t in cl.trials if t["run"] == name]
    assert said["ended"] == why and not said["ok"]


def test_what_takes_a_trials_place_ends_it_and_its_tape_says_so():
    async def go():
        async with emu_server(booted=True, camera="emu") as (c, _, live):
            cl = await _leader(c, live)
            try:
                await _trial(cl, live, "one")
                home = live.session.ready()[0].home.tolist()
                await off_loop(cl.command, {"type": "move", "target": home, "legs": None})
                await _ended(cl, "one", "a move took its place")
                await until(lambda: isinstance(live.session.host.mode, Hold), 60)
                await _trial(cl, live, "two")
                await _trial(cl, live, "three")
                await _ended(cl, "two", "a balance trial took its place")
                await off_loop(cl.command, {"type": "park"})
                await _ended(cl, "three", "a park took its place")
                assert live.trials.trial is None and live.recs.recording is None
            finally:
                await off_loop(cl.close)

    run(go(), 900)


def test_the_client_of_the_second_trial_gets_its_own_verdict_and_keeps_the_lease_until_then():
    async def go():
        async with emu_server(booted=True, camera="emu") as (c, _, live):
            cl = await _leader(c, live)
            try:
                await _trial(cl, live, "one")
                msg = {"type": "mode", "mode": "balance", "secs": 10, "record": "two"}
                try:
                    got = await off_loop(run_trial, cl, msg, 60.0)
                except Fail as e:  # (no ball was held)
                    got = cast(dict, e.result)
                assert (got["trial"]["run"], got["trial"]["ended"]) == ("two", "done")
                assert got["recorded"]["name"] == "two" and got["recorded"]["ended"] == "done"
                await _ended(cl, "one", "a balance trial took its place")
            finally:
                await off_loop(cl.close)

    run(go(), 900)


def test_a_start_that_fails_half_way_leaves_no_recording_on_and_the_next_one_starts(monkeypatch):
    attach = realrecord.ServedRecording.attach

    def fails(self, *a, **k) -> None:
        if self.name == "fails":
            raise RuntimeError("no tap")
        attach(self, *a, **k)

    monkeypatch.setattr(realrecord.ServedRecording, "attach", fails)

    async def go():
        async with emu_server(booted=True, camera="emu") as (c, _, live):
            cl = await _leader(c, live)
            try:
                await _trial(cl, live, "one")
                with pytest.raises(hc.Refused, match="no tap"):
                    await _trial(cl, live, "fails")
                await _ended(cl, "one", "a balance trial took its place")
                assert isinstance(live.session.host.mode, Hold) and live.trials.trial is None
                await _trial(cl, live, "two")
                await off_loop(cl.command, {"type": "mode", "mode": "idle"})
                await _ended(cl, "two", "stopped")
            finally:
                await off_loop(cl.close)

    run(go(), 900)


def test_a_session_that_goes_ends_its_trial_and_the_tape_is_written():
    async def go():
        async with emu_server(booted=True, camera="emu") as (c, _, live):
            cl = await _leader(c, live)
            try:
                await _trial(cl, live, "reset")
                await off_loop(cl.command, {"type": "sim", "action": "reset"})
                await _ended(cl, "reset", "closed")
                assert live.trials.trial is None and live.recs.recording is None
                # (a hub left while its next emulator still starts leaves that process running)
                await until(lambda: not isinstance(live.session.machine, AbsentMachine), 120)
            finally:
                await off_loop(cl.close)

    run(go(), 600)


def test_a_hub_that_shuts_down_writes_the_tape_of_its_trial():
    async def go():
        async with emu_server(booted=True, camera="emu") as (c, _, live):
            cl = await _leader(c, live)
            await _trial(cl, live, "last")
        await off_loop(cl.close)

    run(go(), 600)
    assert _tape_end("last") == "closed"
