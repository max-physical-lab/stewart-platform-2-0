"""The routines through the served (emulated) machine: compile, save and get answered to the asking page; a saved routine run (`script` name routine):
recorded under its own name, the manifest and the tape saying which routine and amp, the ladder untouched, a run that would need the crank past its
limits refused (never slowed), the same routine run twice filed under one id."""

import json

import pytest

from host import client as hc
from host.served import runbundle
from host.session.scriptrun import ScriptRun

from tests.realws import emu_server, run, until
from tests.test_real_client import client_url, off_loop

LIFT = {"points": [{"z": 3.0, "move": 1.0, "dwell": 0.2}, {"z": 0.0, "move": 1.0, "dwell": 0.0}]}
FAST = {"components": [{"axis": "z", "amp": 8.0, "f0": 12.0, "f1": 12.0}], "secs": 4.0, "ramp": 1.0}


def compile_msg(gen, params):
    return {"type": "routines", "action": "compile", "gen": gen, "params": params, "req": 1}


def test_a_routine_is_compiled_saved_run_recorded_and_filed_under_one_id(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_ROUTINES_DIR", str(tmp_path / "routines"))

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            cl = await off_loop(hc.Client, client_url(c))
            try:
                hello = cl.hello()
                assert [g["name"] for g in hello["generators"]] == ["sweep", "waypoints", "brown"] and hello["routinesDir"] == str(tmp_path / "routines")
                await off_loop(cl.claim)
                done = await off_loop(lambda: cl.ask(compile_msg("waypoints", LIFT), 120.0))
                assert done["check"]["bad"] is None and done["check"]["k"] == 1.0 and done["check"]["ampMax"] == 1.0 and done["n"] > 100
                with pytest.raises(hc.Refused, match="points"):
                    await off_loop(lambda: cl.ask(compile_msg("waypoints", {"points": []}), 60.0))  # (a compile that fails is an answer, raised by ask)
                await off_loop(lambda: cl.ask({"type": "routines", "action": "save", "name": "lift", "compiled": done["id"]}))
                with pytest.raises(hc.Refused, match="already saved"):
                    await off_loop(lambda: cl.ask({"type": "routines", "action": "save", "name": "lift2", "compiled": done["id"]}))
                got = await off_loop(lambda: cl.ask({"type": "routines", "action": "get", "name": "lift"}))
                assert got["routine"]["id"] == done["id"] and got["routine"]["recipe"]["gen"] == "waypoints"
                await off_loop(cl.power, "enable", 30.0)
                for bad, why in (({"amp": 0}, "amp"), ({"routine": "nothing"}, "no such routine"), ({"routine": None}, "routine name")):
                    with pytest.raises(hc.Refused, match=why):
                        await off_loop(lambda b=bad: cl.command({"type": "script", "name": "routine", "routine": "lift", **b}))
                await off_loop(lambda: cl.command({"type": "script", "name": "routine", "routine": "lift", "amp": 0.5, "record": "lift-a"}))
                first = await off_loop(cl.wait_recorded, "lift-a", 180.0)
                assert first["ended"] == "done" and live.completed == 0.0  # (a routine is not a rung: the ladder did not move)
                await off_loop(lambda: cl.command({"type": "script", "name": "routine", "routine": "lift"}))
                await until(lambda: len(cl.recorded) == 2, 180)  # (the second one, unnamed: filed under <routine>-<stamp>)
            finally:
                await off_loop(cl.close)

    run(go(), 500)
    runs = {e["name"]: e for e in runbundle.listing()}
    assert "lift-a" in runs and len(runs) == 2
    a = runs["lift-a"]
    other = next(e for n, e in runs.items() if n != "lift-a")
    assert a["routine"]["name"] == "lift" and a["amp"] == 0.5 and other["amp"] == 1.0 and a["routine"]["id"] == other["routine"]["id"]
    assert other["name"].startswith("lift-") and a["kind"] == "script"
    header = json.loads((tmp_path / "state" / "runs" / "lift-a.json").read_text())["meta"]
    assert header["routine"] == a["routine"] and header["amp"] == 0.5 and "name" not in header["params"] and "samples" not in header["params"]


def test_a_routine_that_needs_the_crank_past_its_limits_is_reported_by_the_compile_and_refused_by_the_run_not_slowed(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_ROUTINES_DIR", str(tmp_path / "routines"))

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            cl = await off_loop(hc.Client, client_url(c))
            try:
                await off_loop(cl.claim)
                done = await off_loop(lambda: cl.ask(compile_msg("sweep", FAST), 120.0))
                assert done["check"]["k"] > 1.0 and done["check"]["ampMax"] < 1.0  # (the page is told, and by how much to lower amp)
                await off_loop(lambda: cl.ask({"type": "routines", "action": "save", "name": "buzz", "compiled": done["id"]}))
                await off_loop(cl.power, "enable", 30.0)
                mode = live.session.host.mode
                with pytest.raises(hc.Refused, match="lower amp"):
                    await off_loop(lambda: cl.command({"type": "script", "name": "routine", "routine": "buzz"}, until=lambda: False, timeout=120.0))
                assert live.session.host.mode is mode and not isinstance(mode, ScriptRun)  # nothing started
            finally:
                await off_loop(cl.close)

    run(go(), 400)
