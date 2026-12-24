"""Probes: what the record, the frame and `next` say at each end of a trial, and who may end one."""

from __future__ import annotations

import asyncio
import json

import pytest

from host import client as hc
from host.client import digest
from host.served import realrecord, runbundle
from host.session.host import Hold
from host.tapes import tape

from tests.realws import emu_server, run, until
from tests.test_balltest_emu import on_the_plate
from tests.test_real_client import client_url, off_loop
from tests.test_run_replaced_emu import _ended, _leader, _own_state, _tape_end, _trial  # noqa: F401


def say(**kw) -> None:
    print("PROBE", json.dumps(kw, default=str), flush=True)


async def view(cl) -> dict:
    await off_loop(lambda: cl.frame(fresh=True))
    f = await off_loop(lambda: cl.frame(fresh=True))
    return {**digest.digest(f, cl.hello(), cl.you, cl.who), "recording": f["host"].get("recording")}


async def follow(cl) -> list[str]:
    """Only what `next` says, first step first, until the machine is on."""
    did: list[str] = []
    for _ in range(20):
        v = await view(cl)
        if v["power"] == "on":
            return did
        if not v["next"]:
            did.append("(waits)")
            await off_loop(lambda: cl.wait_for(lambda f: f["host"]["power"].get("next") or f["host"]["power"]["state"] == "on", 20.0))
            continue
        step = v["next"][0]
        did.append(step)
        words = step.split(" (")[0].split()
        assert words[0] == "power", (step, v)
        if words[1] == "motor":
            try:
                await off_loop(cl.command, {"type": "power", "action": "motor", "state": words[2]}, None, 10.0)
            except (hc.Refused, TimeoutError) as e:
                did.append(f"refused: {e}")
            await asyncio.sleep(1.5)
        else:
            try:
                await off_loop(cl.power, words[1], 30.0)
            except (hc.Refused, TimeoutError) as e:
                did.append(f"refused: {e}")
    raise AssertionError(did)


async def _stop(cl, live):
    await off_loop(cl.power, "stop")


async def _idle(cl, live):
    await off_loop(cl.command, {"type": "mode", "mode": "idle"})


async def _release(cl, live):
    await off_loop(cl.command, {"type": "power", "action": "release"})


async def _motor_off(cl, live):
    await off_loop(cl.command, {"type": "power", "action": "motor", "state": "off"})


async def _park(cl, live):
    await off_loop(cl.command, {"type": "park"})
    await until(lambda: live.session.status().state == "off", 120)


async def _reset(cl, live):
    await off_loop(cl.command, {"type": "sim", "action": "reset"})


async def _move(cl, live):
    await off_loop(cl.command, {"type": "move", "target": live.session.ready()[0].home.tolist(), "legs": None})


async def _fails(cl, live):
    attach = realrecord.ServedRecording.attach
    realrecord.ServedRecording.attach = lambda self, *a, **k: 1 / 0
    try:
        with pytest.raises(hc.Refused):
            await off_loop(cl.command, {"type": "mode", "mode": "balance", "secs": 60, "record": "bad"}, lambda: False, 60.0)
    finally:
        realrecord.ServedRecording.attach = attach


@pytest.mark.parametrize("end", [_stop, _idle, _release, _motor_off, _park, _reset, _move, _fails])
def test_after_each_end_next_leads_back_and_the_next_recorded_trial_runs(end):
    async def go():
        async with emu_server(booted=True) as (c, _, live):
            cl = await _leader(c, live)
            try:
                await _trial(cl, live, "one")
                v = await view(cl)
                assert v["busy"] and v["recording"]["name"] == "one", v
                await end(cl, live)
                await until(lambda: live.recs.recording is None and live.trials.trial is None, 30)
                got = await off_loop(cl.wait_recorded, "one", 180.0)
                await until(lambda: isinstance(live.session.host.mode, Hold) or live.session.status().state != "on", 60)
                v = await view(cl)
                verdicts = [t["ended"] for t in cl.trials if t["run"] == "one"]
                say(end=end.__name__, ended=got["ended"], tape=_tape_end("one"), verdicts=verdicts, power=v["power"], mode=v["mode"], busy=v["busy"], next=v["next"], fault=v["fault"], waiting=v.get("waiting"))
                assert len(verdicts) == 1 and verdicts[0] == got["ended"] == _tape_end("one")
                assert not v["busy"] and v["recording"] is None, v
                did = await follow(cl)
                say(end=end.__name__, followed=did)
                for _ in range(3):
                    try:
                        await _trial(cl, live, "two")
                        break
                    except hc.Refused as e:
                        say(end=end.__name__, refused=str(e))
                        await until(lambda: isinstance(live.session.host.mode, Hold), 60)
                assert live.trials.trial.record == "two"
                await off_loop(cl.command, {"type": "mode", "mode": "idle"})
                await _ended(cl, "two", "stopped")
            finally:
                await off_loop(cl.close)

    run(go(), 900)


def test_what_is_refused_during_a_trial_changes_neither_it_nor_its_record():
    async def go():
        async with emu_server(booted=True) as (c, _, live):
            cl = await _leader(c, live)
            other = await off_loop(hc.Client, client_url(c))
            try:
                await _trial(cl, live, "one")
                tr, rec, mode, by = live.trials.trial, live.recs.recording, live.session.host.mode, live.started_by
                home = live.session.ready()[0].home.tolist()
                far = [home[0] + 400.0, *home[1:]]
                routine = {"type": "script", "name": "routine", "routine": "nothing-of-that-name"}
                asks = [
                    (other, {"type": "move", "target": home, "legs": None}),
                    (other, {"type": "park"}),
                    (other, {"type": "mode", "mode": "balance", "secs": 60, "record": "x"}),
                    (other, {"type": "mode", "mode": "idle"}),
                    (other, {"type": "power", "action": "release"}),
                    (other, {"type": "stream", "target": home}),
                    (cl, {"type": "move", "target": far, "legs": None}),
                    (cl, {"type": "mode", "mode": "balance", "secs": 1000, "record": "x"}),
                    (cl, {"type": "mode", "mode": "balance", "secs": 60, "record": "no/name"}),
                    (cl, {"type": "mode", "mode": "balance", "secs": 60, "at": [900, 0], "record": "x"}),
                    (cl, {"type": "rec", "action": "start", "name": "x"}),
                    (cl, {"type": "runs", "action": "delete", "name": "one"}),
                    (cl, routine),
                ]
                for who, msg in asks:
                    try:
                        await off_loop(who.command, msg, lambda: live.trials.trial is not tr, 30.0)
                        said = "TAKEN"
                    except hc.Refused as e:
                        said = f"refused: {e}"
                    except TimeoutError:
                        said = "no answer"
                    say(by="other" if who is other else "leader", msg=msg, said=said)
                    now = live.trials.trial, live.recs.recording, live.session.host.mode, live.started_by
                    assert now[0] is tr and now[1] is rec and now[2] is mode and now[3] == by, (msg, said)
                assert not [t for t in cl.trials if t["run"] == "one"] and not runbundle.tape_file("one").exists()
                await off_loop(cl.command, {"type": "mode", "mode": "idle"})
                await _ended(cl, "one", "stopped")
            finally:
                await off_loop(other.close)
                await off_loop(cl.close)

    run(go(), 900)


@pytest.mark.parametrize("late", [-0.05, 0.0, 0.05, 0.3])
def test_a_move_at_the_moment_the_time_is_up_ends_the_trial_once(late):
    async def go():
        async with emu_server(booted=True) as (c, _, live):
            cl = await _leader(c, live)
            try:
                before = live.trials.trial
                msg = {"type": "mode", "mode": "balance", "secs": 12, "record": "one"}
                await off_loop(cl.command, msg, lambda: live.trials.trial is not before, 120.0)
                tr, host = live.trials.trial, live.session.host
                home = live.session.ready()[0].home.tolist()
                plan = await off_loop(cl.move, home, None, True)
                say(plan=plan)
                await until(lambda: host.t >= tr.t0 + tr.secs + late, 120)
                try:
                    await off_loop(cl.command, {"type": "move", "target": home, "legs": None})
                    said = "sent"
                except hc.Refused as e:
                    said = str(e)
                got = await off_loop(cl.wait_recorded, "one", 180.0)
                await off_loop(cl.wait_for, lambda f: f["host"]["mode"] != "balance", 30.0)
                verdicts = [t["ended"] for t in cl.trials if t["run"] == "one"]
                recorded = [r for r in cl.recorded if r["name"] == "one"]
                say(late=late, move=said, ended=got["ended"], verdicts=verdicts, tape=_tape_end("one"))
                assert len(verdicts) == len(recorded) == 1 and verdicts[0] == got["ended"] == _tape_end("one")
            finally:
                await off_loop(cl.close)

    run(go(), 600)


def test_a_move_while_the_ball_is_put_down():
    async def go():
        async with emu_server(booted=True, camera="emu") as (c, _, live):
            cl = await on_the_plate(c, live)
            try:
                msg = {"type": "mode", "mode": "balance", "secs": 12, "record": "one"}
                await off_loop(cl.command, msg, lambda: live.trials.trial is not None, 120.0)
                mode = live.session.host.mode
                await off_loop(cl.command, {"type": "sim", "action": "place", "xy": [50, 0]})
                await until(lambda: mode.ending or live.session.host.mode is not mode, 200)
                home = live.session.ready()[0].home.tolist()
                try:
                    await off_loop(cl.command, {"type": "move", "target": home, "legs": None})
                    said = "sent"
                except hc.Refused as e:
                    said = str(e)
                got = await off_loop(cl.wait_recorded, "one", 180.0)
                (told,) = [t for t in cl.trials if t["run"] == "one"]
                kinds = [e.get("type") for e in tape.read(str(runbundle.tape_file("one"))).events]
                say(putdown=said, ended=got["ended"], told={k: v for k, v in told.items() if k != "score"}, put_down="put_down" in kinds, tape=_tape_end("one"))
                assert told["ended"] == got["ended"] == _tape_end("one")
            finally:
                await off_loop(cl.close)

    run(go(), 600)


@pytest.mark.parametrize("when", ["running", "written"])
def test_one_name_for_two_trials(when):
    """What becomes of the two tapes when the second trial is given the first one's name."""

    async def go():
        async with emu_server(booted=True) as (c, _, live):
            cl = await _leader(c, live)
            try:
                await _trial(cl, live, "one")
                if when == "written":
                    await off_loop(cl.command, {"type": "mode", "mode": "idle"}, lambda: "one" in live.recs.saving, 10.0)
                try:
                    await _trial(cl, live, "one")
                    said = "taken"
                except hc.Refused as e:
                    said = f"refused: {e}"
                await off_loop(cl.command, {"type": "mode", "mode": "idle"})
                await until(lambda: live.recs.recording is None and not live.recs.saving, 120)
                await off_loop(cl.wait_recorded, "one", 60.0)
                await until(lambda: len(cl.recorded) >= (2 if said == "taken" else 1), 60)
                heard = [{k: r.get(k) for k in ("type", "name", "ended", "message")} for r in cl.recorded]
                say(when=when, second=said, heard=heard, tape=_tape_end("one"))
            finally:
                await off_loop(cl.close)

    run(go(), 900)


def test_a_trial_whose_page_goes_ends_once_and_the_next_page_drives():
    async def go():
        async with emu_server(booted=True) as (c, _, live):
            cl = await _leader(c, live)
            other = await off_loop(hc.Client, client_url(c))
            try:
                await _trial(cl, live, "one")
                v = await view(other)
                assert v["busy"] and v["recording"]["name"] == "one", v
                await off_loop(cl.close)
                got = await off_loop(other.wait_recorded, "one", 180.0)
                await until(lambda: isinstance(live.session.host.mode, Hold), 60)
                verdicts = [t["ended"] for t in other.trials if t["run"] == "one"]
                v = await view(other)
                say(end="page gone", ended=got["ended"], tape=_tape_end("one"), verdicts=verdicts, power=v["power"], mode=v["mode"], busy=v["busy"], next=v["next"])
                assert len(verdicts) == 1 and verdicts[0] == got["ended"] == _tape_end("one")
                assert live.trials.trial is None and live.recs.recording is None and not v["busy"] and v["recording"] is None
                await off_loop(other.claim)
                say(end="page gone", followed=await follow(other))
                await _trial(other, live, "two")
                await off_loop(other.command, {"type": "mode", "mode": "idle"})
                await _ended(other, "two", "stopped")
            finally:
                await off_loop(other.close)

    run(go(), 900)
