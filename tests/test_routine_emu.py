"""The routines through the served (emulated) machine: compile, save and get answered to the asking page; a saved routine run (`script` name routine):
recorded under its own name, the manifest and the tape saying which routine, the ladder untouched, a run that would need the crank past its
limits refused (never slowed), the same routine run twice filed under one id. A Run takes the routine and nothing else."""

import json
import time

import numpy as np
import pytest

from host import client as hc
from core import paths
from core.rig import rig_of
from host.client import cli
from host.routines import compiled, store
from host.rules.dynamics import model_for
from host.safety import certify
from host.served import realscripts, runbundle
from host.session.scriptrun import ScriptRun
from host.tapes.runlog import RunLog

from tests.realws import emu_server, run, until
from tests.test_real_client import client_url, enable_when_allowed, move_home, off_loop

LIFT = {"points": [{"z": 3.0, "move": 1.0, "dwell": 0.2}, {"z": 0.0, "move": 1.0, "dwell": 0.0}]}
FAST = {"components": [{"axis": "z", "amp": 8.0, "f0": 12.0, "f1": 12.0}], "secs": 4.0, "ramp": 1.0}


def compile_msg(gen, params):
    return {"type": "routines", "action": "compile", "gen": gen, "params": params, "req": 1}


@pytest.mark.timing  # a latency claim: a run walks and plans nothing, a refusal walks nothing (a speed)
def test_a_routine_is_compiled_saved_run_recorded_and_filed_under_one_id(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_ROUTINES_DIR", str(tmp_path / "routines"))

    seen: dict = {}

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            cl = await off_loop(hc.Client, client_url(c))
            try:
                hello = cl.hello()
                assert [g["name"] for g in hello["generators"]] == [
                    "sweep",
                    "waypoints",
                    "brown",
                    "wave",
                    "excite",
                ] and hello["routinesDir"] == str(tmp_path / "routines")
                await off_loop(cl.claim)
                done = await off_loop(lambda: cl.ask(compile_msg("waypoints", LIFT), 120.0))
                assert (
                    done["check"]["bad"] is None
                    and done["check"]["k"] == 1.0
                    and done["check"]["ampMax"] == 1.0
                    and done["n"] > 100
                )
                assert done["compiled"]["conditions"]["space"] == live.session.ready()[0].signature and done[
                    "conditions"
                ].startswith("space ")  # (stamped, in a line)
                assert done["id"] != done["table"]  # (the compiled routine's id covers the stamp, not the table alone)
                with pytest.raises(hc.Refused, match="points"):
                    await off_loop(
                        lambda: cl.ask(compile_msg("waypoints", {"points": []}), 60.0)
                    )  # (a compile that fails is an answer, raised by ask)
                await off_loop(
                    lambda: cl.ask({"type": "routines", "action": "save", "name": "lift", "compiled": done["id"]})
                )
                with pytest.raises(hc.Refused, match="already saved"):
                    await off_loop(
                        lambda: cl.ask({"type": "routines", "action": "save", "name": "lift2", "compiled": done["id"]})
                    )
                got = await off_loop(lambda: cl.ask({"type": "routines", "action": "get", "name": "lift"}))
                assert (
                    got["routine"]["id"] == done["id"]
                    and got["routine"]["recipe"]["gen"] == "waypoints"
                    and got["routine"]["conditions"] == done["conditions"]
                )
                await enable_when_allowed(cl)
                with pytest.raises(
                    hc.Refused, match="not at home: Move home first: `move --target home`"
                ):  # (a booted machine rests at pose 0: a Run plans no way home)
                    await off_loop(lambda: cl.command({"type": "script", "name": "routine", "routine": "lift"}))
                assert not isinstance(live.session.host.mode, ScriptRun)
                await move_home(cl, live)
                for bad, why in (({"routine": "nothing"}, "no such routine"), ({"routine": None}, "routine name")):
                    with pytest.raises(hc.Refused, match=why):
                        await off_loop(
                            lambda b=bad: cl.command({"type": "script", "name": "routine", "routine": "lift", **b})
                        )
                seen["home"] = np.asarray(live.session.ready()[0].home, float)
                began = time.monotonic()  # (the press to the host's first tick of it: nothing is walked or planned, so it is the ws and the install)
                await off_loop(
                    lambda: cl.command(
                        {"type": "script", "name": "routine", "routine": "lift", "record": "lift-a"},
                        until=lambda: isinstance(live.session.host.mode, ScriptRun),
                        timeout=5.0,
                    )
                )
                seen["run_s"] = time.monotonic() - began
                first = await off_loop(cl.wait_recorded, "lift-a", 180.0)
                assert (
                    first["ended"] == "done"
                    and len(parts := first["tracking"]["track_mm_by_segment"]) == 2
                    and max(parts) == first["tracking"]["track_mm"]["max"]
                ), first
                await off_loop(lambda: cl.command({"type": "script", "name": "routine", "routine": "lift"}))
                await until(
                    lambda: len(cl.recorded) == 2, 180
                )  # (the second one, unnamed: filed under <routine>-<stamp>)
            finally:
                await off_loop(cl.close)

    run(go(), 500)
    runs = {e["name"]: e for e in runbundle.listing()}
    assert "lift-a" in runs and len(runs) == 2
    a = runs["lift-a"]
    other = next(e for n, e in runs.items() if n != "lift-a")
    assert (
        a["routine"]["name"] == "lift"
        and a["amp"] is None
        and other["amp"] is None
        and a["routine"]["id"] == other["routine"]["id"]
    )
    assert other["name"].startswith("lift-") and a["kind"] == "script"
    header = json.loads((tmp_path / "state" / "runs" / "lift-a.json").read_text())["meta"]
    assert (
        header["routine"] == a["routine"]
        and "amp" not in header
        and "name" not in header["params"]
        and "samples" not in header["params"]
    )
    assert seen["run_s"] < 1.0, (
        f"a Run walks and plans nothing, yet took {seen['run_s']:.2f} s to start"
    )  # (a walk is seconds: this is the regression guard)
    print(f"RUN-LATENCY press to ScriptRun installed: {seen['run_s'] * 1000:.0f} ms")
    _ticks_are_the_compile_walks(tmp_path, seen["home"])


def _ticks_are_the_compile_walks(tmp_path, home):
    """Per tick, what the host commanded is what the compile walked: the tick's pose is the table at the tick's time about home, bit for bit, and its crank
    angles are the walk's IK of that pose (host.ik is the walk's `dyn.crank_many`, the same closed form on the same rig) less the drives' trim, which is the
    calibration's and constant here: sent = q - trim is one subtraction per angle, so within 1e-12 rad (the rounding of that subtraction, ~1e-16), not a
    tolerance of the IK. Not stored with the routine: the table is the artifact, and this test is what keeps the host's IK and the walk's one."""
    log = RunLog.from_tape(tmp_path / "state" / "tapes" / "lift-a.tape.mcap")
    _, r = store.load(paths.routines_dir(), "lift")
    script = r.script()
    t0 = log.meta["meta"]["script_t0"]
    u = log.tick_t - t0
    on = (u >= 0) & (u <= script.duration)
    assert on.sum() > 0.9 * script.duration * 200  # (the whole table was commanded, at the host's tick)
    pose = np.array([home + script.trajectory(float(x)) for x in u[on]])
    assert np.array_equal(log.setpoint[on], pose), "the commanded pose per tick is the table's, bit for bit"
    q, ok = model_for(rig_of()).crank_many(pose)
    assert ok.all()
    assert np.abs(log.sent[on] - (q - log.trim)).max() < 1e-12


@pytest.mark.timing  # a latency claim: a run walks and plans nothing, a refusal walks nothing (a speed)
def test_a_routine_compiled_for_another_machine_is_refused_at_once_and_a_recompile_is_a_new_routine_beside_it(
    tmp_path, monkeypatch
):
    """The stamp is the whole check at a Run: a machine whose stamped conditions differ (here the rig and drive fit) is refused in words, at once, with no walk
    (the certify worker is not asked: it would raise) and nothing changed; compiling again on that machine makes a new routine (another id, the same table)
    and the old one is as it was; the new one runs."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_ROUTINES_DIR", str(tmp_path / "routines"))
    seen: dict = {}

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            cl = await off_loop(hc.Client, client_url(c))
            try:
                await off_loop(cl.claim)
                old = await off_loop(lambda: cl.ask(compile_msg("waypoints", LIFT), 120.0))
                await off_loop(
                    lambda: cl.ask({"type": "routines", "action": "save", "name": "lift", "compiled": old["id"]})
                )
                files = {f.name: f.read_bytes() for f in (tmp_path / "routines").iterdir() if f.name != ".lock"}
                await enable_when_allowed(
                    cl
                )  # (asked from away from home: a routine that cannot run says so before anyone would move for it)
                monkeypatch.setattr(
                    compiled, "rig_hash", lambda: "f" * 64
                )  # this machine's rig or drive fit is not the one the routine was stamped under
                real_worker = certify.planner

                def no_walk(sig):
                    raise AssertionError("a Run must walk and plan nothing: the certify worker was asked")

                monkeypatch.setattr(certify, "planner", no_walk)
                mode = live.session.host.mode
                began = time.monotonic()
                with pytest.raises(
                    hc.Refused,
                    match=r"compiled for another machine \(rig or drive fit: stamped .*, this machine ffffffff\): recompile",
                ) as refused:
                    await off_loop(
                        lambda: cl.command(
                            {"type": "script", "name": "routine", "routine": "lift"}, until=lambda: False, timeout=5.0
                        )
                    )
                seen["refuse_s"] = time.monotonic() - began
                assert live.session.host.mode is mode and not isinstance(mode, ScriptRun), refused  # nothing started
                monkeypatch.setattr(certify, "planner", real_worker)  # (a compile is the one walker)
                await move_home(cl, live)
                new = await off_loop(
                    lambda: cl.ask(compile_msg("waypoints", LIFT), 120.0)
                )  # (the recompile on this machine, whose conditions are now different)
                monkeypatch.setattr(certify, "planner", no_walk)
                assert (
                    new["table"] == old["table"] and new["id"] != old["id"] and new["conditions"] != old["conditions"]
                )
                await off_loop(
                    lambda: cl.ask({"type": "routines", "action": "save", "name": "lift-b", "compiled": new["id"]})
                )
                assert (
                    files.items() <= {f.name: f.read_bytes() for f in (tmp_path / "routines").iterdir()}.items()
                )  # the old one, byte for byte
                listing = {
                    d["name"]: d["conditions"]
                    for d in (await off_loop(lambda: cl.ask({"type": "routines", "action": "list"})))["routines"]
                }
                assert listing == {
                    "lift": old["conditions"],
                    "lift-b": new["conditions"],
                }  # (each says what it was compiled for)
                await off_loop(
                    lambda: cl.command(
                        {"type": "script", "name": "routine", "routine": "lift-b", "record": "lift-b-run"},
                        until=lambda: isinstance(live.session.host.mode, ScriptRun),
                        timeout=5.0,
                    )
                )
                monkeypatch.setattr(
                    certify, "planner", real_worker
                )  # (the run's file is written by that worker, after the run: not part of a start)
                assert (await off_loop(cl.wait_recorded, "lift-b-run", 180.0))["ended"] == "done"
                with pytest.raises(
                    hc.Refused, match="compiled for another machine"
                ):  # the old one is still the old machine's
                    await off_loop(lambda: cl.command({"type": "script", "name": "routine", "routine": "lift"}))
            finally:
                await off_loop(cl.close)

    run(go(), 500)
    assert seen["refuse_s"] < 1.0, f"a refusal walks nothing, yet took {seen['refuse_s']:.2f} s"
    print(f"REFUSE-LATENCY press to the host's refusal: {seen['refuse_s'] * 1000:.0f} ms")


def test_a_routine_that_needs_the_crank_past_its_limits_is_reported_by_the_compile_and_refused_by_the_run_not_slowed(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_ROUTINES_DIR", str(tmp_path / "routines"))

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            cl = await off_loop(hc.Client, client_url(c))
            try:
                await off_loop(cl.claim)
                done = await off_loop(lambda: cl.ask(compile_msg("sweep", FAST), 120.0))
                assert (
                    done["check"]["k"] > 1.0 and done["check"]["ampMax"] < 1.0
                )  # (the page is told, and by how much to scale the amplitudes)
                await off_loop(
                    lambda: cl.ask({"type": "routines", "action": "save", "name": "buzz", "compiled": done["id"]})
                )
                await enable_when_allowed(cl)
                await move_home(cl, live)
                mode = live.session.host.mode
                with pytest.raises(hc.Refused, match="gentler"):
                    await off_loop(
                        lambda: cl.command(
                            {"type": "script", "name": "routine", "routine": "buzz"}, until=lambda: False, timeout=120.0
                        )
                    )
                assert live.session.host.mode is mode and not isinstance(mode, ScriptRun)  # nothing started
            finally:
                await off_loop(cl.close)

    run(go(), 400)


def test_run_takes_the_plate_home_first_by_the_move_home_path(tmp_path, monkeypatch, capsys):
    """User 12-14, a start goes home: `run` with the plate elsewhere sends `move --target home`, then the routine; it used to be refused."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_ROUTINES_DIR", str(tmp_path / "routines"))

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            cl = await off_loop(hc.Client, client_url(c))
            try:
                await off_loop(cl.claim)
                done = await off_loop(lambda: cl.ask(compile_msg("waypoints", LIFT), 120.0))
                await off_loop(
                    lambda: cl.ask({"type": "routines", "action": "save", "name": "lift", "compiled": done["id"]})
                )
                await enable_when_allowed(cl)
            finally:
                await off_loop(cl.close)
            assert realscripts.at_home(live.session) is not None  # (a booted machine rests at pose 0)
            capsys.readouterr()
            await off_loop(cli.main, ["--hub", client_url(c), "run", "lift"])

    run(go(), 500)
    said = json.loads(capsys.readouterr().out)
    assert (
        said["ok"] and said["result"]["done"] == "lift" and said["result"]["moved_home_first"]["outcome"] == "done"
    ), said
