"""The routines through the served (emulated) machine: compile, save and get answered to the asking page; a saved routine run (`script` name routine):
recorded under its own name, the manifest and the tape saying which routine, a run that would need the crank past its
limits refused (never slowed), the same routine run twice filed under one id. A Run takes the routine and nothing else."""

import json
import time

import numpy as np
import pytest
from hwc.serve.machine.modes import POSE_TTL_S
from hwc.serve.routines.store import Shelf

from core import paths
from core.rig import rig_of
from host import client as hc
from host import routines
from host.client import cli
from host.routines import compiled
from host.rules.dynamics import model_for
from host.served import realscripts, runbundle
from host.session.scriptrun import FOLLOW_S, ScriptRun
from host.tapes.runlog import RunLog
from tests.poses import HOME
from tests.realws import away, emu_server, run, until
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


STREAM_OMEGA = 135.0  # rad/s: the daemon's pose filter (rtcore/hwc/core/src/engine/pose_filter.rs)
CLOCK_S = 0.05  # s: the tape's tick times against the run's clock (RtMachine.host_time); up to 20 ms early with three emulated runs at once on 4 cores


def _ticks_are_the_compile_walks(tmp_path, home):
    """Per tick, what the machine was commanded is what the compile walked. The host asks for the table's poses (to the bit: tests/test_script_pause.py)
    and the daemon's pose filter follows them. That filter does not overshoot, so each axis lies between the least and the greatest the table had from
    FOLLOW_S before to CLOCK_S after, but for what is left of older asks: a critically damped filter keeps (1 + wt) e^-wt of one t old, and the asks are
    at most POSE_TTL_S late, or the stream ends. The crank angles are the walk's IK of the commanded pose (the same closed form on the same rig) less
    the drives' trim, which is the calibration's and constant here, sent as a TARGET's 32-bit float. Not stored with the routine: the table is the
    artifact, and this test is what keeps the daemon's IK and the walk's one."""
    log = RunLog.from_tape(tmp_path / "state" / "tapes" / "lift-a.tape.mcap")
    _, r = Shelf(paths.routines_dir(), routines.kind()).load("lift")
    script = r.script()
    t0 = log.meta["meta"]["script_t0"]
    u = log.tick_t - t0
    on = (u >= 0) & (u <= script.duration)
    assert on.sum() > 0.9 * script.duration * 200  # (the whole table was commanded, at the host's tick)
    pose, dt = log.setpoint[on], 1e-3
    back, ahead = round(FOLLOW_S / dt), round(CLOCK_S / dt)
    at = dt * np.arange(-back, round(script.duration / dt) + ahead + 1)
    table = np.array([home + script.trajectory(min(max(float(x), 0.0), script.duration)) for x in at])
    # row k: the table from FOLLOW_S before k dt to CLOCK_S after it
    span = np.lib.stride_tricks.sliding_window_view(table, back + ahead + 1, axis=0)
    k = (u[on] / dt).astype(int)
    late = STREAM_OMEGA * (FOLLOW_S - POSE_TTL_S)
    left = np.ptp(table, axis=0) * (1 + late) * np.exp(-late) + 1e-9
    off = np.maximum(span[k].min(axis=2) - pose, pose - span[k].max(axis=2)).max(axis=0)
    assert (off <= left).all(), f"the commanded pose left the table's by {off} mm/deg, past {left}"
    q, ok = model_for(rig_of()).crank_many(pose)
    assert ok.all()
    wire = np.spacing(np.abs(log.sent[on]).astype(np.float32)).astype(float) / 2
    assert (np.abs(log.sent[on] - (q - log.trim)) <= wire + 1e-12).all()


def test_a_routine_judged_under_another_setup_is_judged_again_at_its_run_and_keeps_its_name_and_id(
    tmp_path, monkeypatch
):
    """#1812: a deploy or a new fit changes the conditions; the saved routine still runs, judged again by the host, once, and its files stay."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_ROUTINES_DIR", str(tmp_path / "routines"))
    asked: list = []
    ask = realscripts.ask
    monkeypatch.setattr(
        realscripts, "ask", lambda walks, name, *a, **k: (asked.append(name), ask(walks, name, *a, **k))[1]
    )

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
                await enable_when_allowed(cl)
                monkeypatch.setattr(compiled, "rig_hash", lambda: "f" * 64)  # (a new fit since the compile)
                for name in ("lift-a", "lift-b"):
                    await off_loop(
                        lambda n=name: cl.command(
                            {"type": "script", "name": "routine", "routine": "lift", "record": n},
                            until=lambda: isinstance(live.session.host.mode, ScriptRun),
                            timeout=120.0,
                        )
                    )
                    assert (await off_loop(cl.wait_recorded, name, 180.0))["ended"] == "done"
                assert asked.count("script_check") == 1 and asked[0] == "script_check", asked
                now = {f.name: f.read_bytes() for f in (tmp_path / "routines").iterdir() if f.name != ".lock"}
                assert now == files
            finally:
                await off_loop(cl.close)

    run(go(), 500)
    runs = {e["name"]: e["routine"]["name"] for e in runbundle.listing()}
    assert runs == {"lift-a": "lift", "lift-b": "lift"}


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


def test_a_run_from_elsewhere_goes_home_first_as_one_run(tmp_path, monkeypatch, capsys):
    """User 12-14, a start goes home: the host plays the certified way home, then the routine, in one recorded run (#1811)."""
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
            assert away(live.session) is not None  # (a booted machine rests at pose 0)
            capsys.readouterr()
            await off_loop(cli.main, ["--hub", client_url(c), "run", "lift", "--record", "from-away"])

    run(go(), 500)
    said = json.loads(capsys.readouterr().out)
    assert said["ok"] and said["result"]["done"] == "lift" and said["result"]["recorded"]["ended"] == "done", said
    doc = json.loads((tmp_path / "state" / "runs" / "from-away.json").read_text())
    t, command, t0 = np.array(doc["t"]), np.array(doc["extra"]["setpoint"]), doc["meta"]["script_t"]
    assert t0 > 0.1 and np.abs(command[0]).max() < 0.1, "the recording begins where the plate stood, before the routine"
    assert np.allclose(command[np.searchsorted(t, t0)], HOME, atol=0.2), "the routine begins at home"
