"""A ball test through the real host on the emulator (`mode balance --test`): the host plays the program, points and pushes, judges it, and the tape read back says the same;
and a Balance whose page leaves in the middle puts the ball down before it lets go of the plate (#1923)."""

from __future__ import annotations

import json
import math
from typing import Any

import numpy as np
import pytest

from bench import ballrun, inputs
from control import balltests
from control.balltests import REST_MM, program
from host import client as hc
from host.client.trials import run_trial
from host.served import runbundle
from hwc.serve.machine.modes import Hold
from host.tapes import tape
from hw.ball import BALLS

from tests import built
from tests.realws import emu_server, run, until
from tests.test_real_client import client_url, enable_when_allowed, off_loop

EVEN = "tennis:relief=0"  # what is asked is the host's part of a test: main's law keeps an even ball, not the bench's
SHORT_S = 8.0  # s: two points of G1, one push of H, F1's path at its size for 2 s (a run at the emulator's quarter speed, not a level's verdict)


@pytest.fixture(autouse=True)
def _short(monkeypatch, tmp_path):
    built.ball_lag_path()
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(balltests, "SECS", SHORT_S)


async def on_the_plate(c, live) -> hc.Client:
    """A client that leads the enabled machine, a ball at rest 50 mm out."""
    cl = await off_loop(hc.Client, client_url(c))
    await off_loop(cl.claim)
    await enable_when_allowed(cl)
    await until(lambda: live.session.report()["camera"]["state"] == "live", 60)
    await off_loop(cl.command, {"type": "sim", "action": "place", "xy": [50, 0]})
    return cl


async def left(live) -> tuple[float, float]:
    """The emulator's own ball once the plate has been held for 2 s of the machine's time: how far out it is (mm) and how fast (mm/s)."""
    clock = live.session.clock
    t0 = clock.now()
    await until(lambda: clock.now() >= t0 + 2.0, 120)
    ball = live.session.emulator.world["ball"]
    return math.hypot(*ball["pos"][:2]), math.hypot(*ball["vel"][:2])


def test_the_host_plays_and_judges_a_test_and_its_tape_says_the_same():
    async def go():
        async with emu_server(booted=True, camera="emu", ball=EVEN) as (c, hub, live):
            cl = await on_the_plate(c, live)
            try:
                out: dict[str, Any] = await off_loop(
                    run_trial, cl, {"type": "mode", "mode": "balance", "test": "G1", "seed": 4, "record": "bt"}, 60.0
                )
                r, speed = await left(live)
                assert r <= 2 * REST_MM and speed < 1.0
            finally:
                await off_loop(cl.close)
        got = out["trial"]["test"]
        assert out["trial"]["ended"] == "done" and got["ok"] and got["said"] == "G1 seed 4: passed", out["trial"]
        assert 0.5 <= got["start_s"] < balltests.START_S and got["steps"]["settled"] == 2
        assert [c["ok"] for c in out["trial"]["checks"] if c["name"].startswith("tilt travelled")] == [True]

    run(go(), 500)
    file, rig, cam = inputs.of("bt")
    kept = tape.run_meta(tape.header_of(str(runbundle.tape_file("bt"))))["test"]
    p = program("G1", 4)
    assert kept["program"] == json.loads(json.dumps(p.to_dict())) and len(kept["plate"]) > 40
    read = ballrun.analyse(str(file), cam, rig, BALLS["tennis"].radius * 1000)[0].doc
    assert read["test"]["ok"] and read["test"]["hub_said"] == "G1 seed 4: passed", read["test"]
    assert read["steps"]["n"] == len(p.targets) == 2, "going home at the end is no step"


def test_the_host_pushes_the_ball_itself_and_the_tape_has_the_push():
    async def go():
        async with emu_server(booted=True, camera="emu", ball=EVEN) as (c, hub, live):
            cl = await on_the_plate(c, live)
            try:
                out: dict[str, Any] = await off_loop(
                    run_trial, cl, {"type": "mode", "mode": "balance", "test": "H2", "seed": 1, "record": "push"}, 60.0
                )
                r, speed = await left(live)
                assert r <= 2 * REST_MM and speed < 1.0
            finally:
                await off_loop(cl.close)
        got = out["trial"]["test"]
        assert out["trial"]["ended"] == "done" and got["said"] == "H2 seed 1: passed", out["trial"]

    run(go(), 500)
    file, rig, cam = inputs.of("push")
    ((when, vx, vy),) = program("H2", 1).pushes
    read, data = ballrun.analyse(str(file), cam, rig, BALLS["tennis"].radius * 1000)
    (one,) = read.doc["test"]["pushes"]
    assert read.doc["test"]["ok"] and 75 <= one["mm_s"] <= 150, one
    assert 0.9 <= one["at_s"] - when <= 2.1, "let go of after its 90 mm at 100 mm/s"
    ((_, speed),) = data.pushed
    assert speed == pytest.approx(math.hypot(vx, vy)) and "steps" not in read.doc


def test_the_host_leads_the_ball_along_a_path_and_refuses_one_the_plate_cannot_give(monkeypatch):
    slow = balltests.LEVELS["F"][0]
    assert isinstance(slow, balltests.Follow)
    monkeypatch.setitem(balltests.LEVELS, "F", (slow, balltests.Follow("circle", 60.0, 1.0)))

    async def go():
        async with emu_server(booted=True, camera="emu", ball=EVEN) as (c, hub, live):
            cl = await on_the_plate(c, live)
            try:
                at = live.session.host.setpoint.copy()
                with pytest.raises(
                    hc.Refused, match=r"test F2: the path asks \d+ mm/s² of acceleration, more than the tilt"
                ):
                    await off_loop(run_trial, cl, {"type": "mode", "mode": "balance", "test": "F2"}, 60.0)
                assert live.trials.trial is None and np.array_equal(live.session.host.setpoint, at)
                out: dict[str, Any] = await off_loop(
                    run_trial, cl, {"type": "mode", "mode": "balance", "test": "F1", "seed": 1, "record": "ft"}, 60.0
                )
            finally:
                await off_loop(cl.close)
        got = out["trial"]["test"]
        assert out["trial"]["ended"] == "done" and got["ok"] and got["path"]["rms_mm"] < 10, out["trial"]
        assert got["said"].startswith("F1 seed 1: passed (") and "rms off the path" in got["said"]

    run(go(), 500)
    file, rig, cam = inputs.of("ft")
    p = program("F1", 1)
    kept = tape.run_meta(tape.header_of(str(runbundle.tape_file("ft"))))["test"]
    assert balltests.Program.from_dict(kept["program"]) == p
    read, data = ballrun.analyse(str(file), cam, rig, BALLS["tennis"].radius * 1000)
    path = read.doc["test"]["path"]
    assert read.doc["test"]["ok"] and path["rms_mm"] == pytest.approx(kept["verdict"]["path"]["rms_mm"], abs=1.0)
    assert np.hypot(*data.goals.T).max() == pytest.approx(slow.size, abs=0.5), (
        "the report reads the ball against the path"
    )


def test_a_page_that_leaves_in_the_middle_leaves_the_ball_at_rest():
    async def go():
        async with emu_server(booted=True, camera="emu", ball=EVEN) as (c, hub, live):
            cl = await on_the_plate(c, live)
            await off_loop(cl.command, {"type": "mode", "mode": "balance", "test": "G1", "seed": 4, "record": "gone"})
            await until(lambda: (tr := live.trials.trial) is not None and tr.start_s is not None, 120)
            t0 = live.trials.trial.t0
            await until(lambda: live.session.clock.now() >= t0 + 0.4, 60)  # (the ball is on its way to the first point)
            await off_loop(cl.close)
            await until(lambda: isinstance(live.session.host.mode, Hold) and live.trials.trial is None, 120)
            r, speed = await left(live)
            assert r <= 2 * REST_MM and speed < 1.0
            await until(lambda: runbundle.tape_file("gone") is not None, 60)

    run(go(), 500)
    kept = tape.run_meta(tape.header_of(str(runbundle.tape_file("gone"))))["test"]
    assert not kept["verdict"]["ok"] and "no longer leads" in kept["verdict"]["void"], kept["verdict"]
