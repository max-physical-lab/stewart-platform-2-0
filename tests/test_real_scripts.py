"""host/served/realscripts.py and host/served/realrecord.py: a saved routine (the excite multisine, a wave) run on the served (emulated) machine through the ws and
the lease, the same trajectory on the simulated machine offline, and a recording that is an hwc.run/1 file whichever machine made it."""

import hashlib
import json
import time

import numpy as np
import pytest
from hwc import run as hwcrun

from host import client as hc
from host.routines.generators import excite
from host.served import realrecord
from host.served import realscripts
from host.served import tape_export
from host.rules import robotjson
from host.cal.calibrate import HOME
from host.emu.board import FW_ID
from host.tapes.runlog import RunLog
from host.session.host import Follow, Hold
from host.session.scriptrun import ScriptRun
from ident.sim import World, stream

from tests.helpers import routine_cmd
from tests.realws import away, claimed_ws, emu_server, enable_on, frame_where, home_on, next_msg, run, until
from tests.test_real_client import client_url, enable_when_allowed, move_home, off_loop


def test_excite_is_one_trajectory_and_the_simulated_machine_runs_it_offline():
    s = excite.build({"secs": 3.0, "taper": 1.0, "scale": 1.0})
    assert np.allclose(s.trajectory(0.0), 0) and np.allclose(s.trajectory(3.0), 0)  # from home, back to home
    assert np.abs(s.trajectory(1.2)).max() > 0.2
    w = World()
    log = stream(
        w, Follow(lambda t: HOME + s.trajectory(t), s.duration).f, 3.5
    )  # the host's Follow on the simulated machine
    t = log.tick_t - log.tick_t[0]
    assert np.abs(log.setpoint - (HOME + np.array([s.trajectory(min(x, 3.0)) for x in t]))).max() < 1e-6
    rig = realrecord_rig()
    doc = tape_export.script_document(
        rig, log, None, "sim-excite", "sim", {"script": "routine"}
    )  # the recording's code, on the sim's run
    assert hwcrun.check(doc, robotjson.robot_of(rig)) == [] and doc["fps"] == pytest.approx(200, rel=0.05)
    assert np.allclose(np.array(doc["extra"]["setpoint"])[0], HOME, atol=1e-3)


def test_a_routine_is_refused_cold_and_out_of_range_then_runs_to_a_hold_at_home():
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a, me = await claimed_ws(c, hub)
            cmd = routine_cmd(params={"secs": 1.5, "taper": 0.5})
            await a.send_str(json.dumps(cmd))
            assert "Enable it first" in (await next_msg(a, "refused", re="script"))["message"]
            await enable_on(a, live, 30)
            assert away(live.session) is not None  # (a booted machine rests at pose 0: the run takes it home itself)
            await a.send_str(json.dumps({"type": "script", "name": "nope"}))
            assert "saved routine" in (await next_msg(a, "refused", re="script"))["message"]
            await a.send_str(json.dumps({**cmd, "routine": "nothing-saved"}))
            assert "no such routine" in (await next_msg(a, "refused", re="script"))["message"]
            await a.send_str(json.dumps(cmd))
            f = await next_msg(a, "frame", timeout=60, mode="script")
            assert f["host"]["script"]["name"] == "routine" and f["host"]["script"]["T"] == pytest.approx(1.5, abs=0.02)
            assert f["host"]["script"]["elapsed"] < 0, f["host"]["script"]  # (on its way home: s before the routine)
            await a.send_str(json.dumps(cmd))
            assert "running" in (await next_msg(a, "refused", re="script"))["message"]
            await until(
                lambda: isinstance(live.session.host.mode, Hold) and live.started_by is None, 120
            )  # it ran its length: held
            f = await frame_where(
                a, lambda m: m.get("mode") == "script" and m["host"]["script"] is None
            )  # the label stays (a finished script is still Script)
            assert f["host"]["script"] is None and np.allclose(f["host"]["setpoint"], HOME, atol=0.2)
            await a.send_str(json.dumps({"type": "stopScript"}))
            assert "no script" in (await next_msg(a, "refused", re="stopScript"))["message"]
            await a.close()

    run(go(), 300)


def test_a_routine_started_from_a_setpoint_a_hair_off_home_eases_in_and_runs_to_its_end_untripped():
    """#575: an Enable seeds the hold from the read (0.1 mm from home here); a routine that began at home's own pose from there stepped the command by 0.04
    deg in one tick, past the acceleration guard (5,000 deg/s²), which stopped the machine 0.4 s into the run."""

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a, me = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            await home_on(a, live)
            await a.send_str(json.dumps({"type": "power", "action": "stop"}))
            await until(lambda: live.session.status().state == "stopped", 30)
            await enable_on(a, live, 30)  # (the hold is re-seeded from the read: not exactly home)
            assert not np.array_equal(live.session.host.setpoint, HOME)
            await a.send_str(json.dumps(routine_cmd(params={"secs": 1.5, "taper": 0.5})))
            await next_msg(a, "frame", timeout=60, mode="script")
            await until(lambda: isinstance(live.session.host.mode, Hold) and live.started_by is None, 120)
            assert (
                live.session.runner.trips == 0 and live.session.status().state == "on"
            )  # no guard trip: the run came to its end held, the drives on
            await a.close()

    run(go(), 300)


def test_a_run_starts_where_the_plate_stands_and_a_stop_on_its_way_home_ends_it_all(monkeypatch):
    """The way home is the run's own (#1811): its first pose is where the plate stands however long the run took to build, a Stop during it leaves
    nothing that starts the routine later, and the recording says stopped."""
    asks, first = ScriptRun.pose, []

    class BuiltSlowly(ScriptRun):
        def __init__(self, *args, **kw):
            super().__init__(*args, **kw)
            time.sleep(0.6)  # (a first import, a busy machine)

    def asked(self, t, host):
        first.append(asks(self, t, host)) if not first else None
        return asks(self, t, host)

    monkeypatch.setattr(ScriptRun, "pose", asked)
    monkeypatch.setattr(realscripts, "ScriptRun", BuiltSlowly)

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a, me = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            rest = live.session.host.setpoint.copy()
            await a.send_str(json.dumps({**routine_cmd(params={"secs": 1.5, "taper": 0.5}), "record": "cut"}))
            await frame_where(a, lambda m: (m["host"]["script"] or {}).get("elapsed", 0) < 0, 60)
            await until(lambda: np.abs(live.session.host.setpoint - rest).max() > 1.0, 60)  # (moving: 1 mm or 1 deg on)
            assert np.allclose(first[0], rest, atol=0.01), (first[0], rest)
            await a.send_str(json.dumps({"type": "stopScript"}))
            assert (await next_msg(a, "recorded", timeout=120))["ended"] == "stopped"
            assert isinstance(live.session.host.mode, Hold) and away(live.session) is not None
            await a.close()

    run(go(), 300)


def test_a_run_the_machine_core_did_not_follow_is_recorded_as_off_its_path(monkeypatch):
    """The recording's word is the machine's, not the run's clock (#1811): the core commands one pose while the run asks for the way home and the routine."""
    asks = ScriptRun.pose

    def stands(self, t, host):
        asks(self, t, host)  # (asked for, and never commanded)
        return self.home(0.0)

    monkeypatch.setattr(ScriptRun, "pose", stands)

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a, me = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            off = away(live.session)
            await a.send_str(json.dumps({**routine_cmd(params={"secs": 1.5, "taper": 0.5}), "record": "stood"}))
            ended = (await next_msg(a, "recorded", timeout=120))["ended"]
            assert ended.startswith("off its path by ") and ended.endswith("first on the way home"), ended
            assert away(live.session) == pytest.approx(off, abs=0.05)  # (it did stand still)
            assert live.session.runner.trips == 0
            await a.close()

    run(go(), 300)


def test_a_stop_ends_a_script_in_a_hold_and_a_page_that_leaves_has_it_run_to_its_end_held():
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a, me = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            await home_on(a, live)
            await a.send_str(json.dumps(routine_cmd()))
            await next_msg(a, "frame", timeout=60, mode="script")
            await a.send_str(json.dumps({"type": "stopScript"}))  # the lease holder's
            await frame_where(
                a, lambda m: m.get("mode") == "script" and m["host"]["script"] is None, 10
            )  # held, the label kept
            # (the Stop is applied: a run sent while its token is pending is refused, "send it again once it has stopped" (#502))
            await until(
                lambda: (
                    isinstance(live.session.host.mode, Hold) and live.started_by is None and not live.stops.pending()
                ),
                10,
            )
            await a.send_str(json.dumps(routine_cmd()))
            await frame_where(
                a, lambda m: m["host"]["script"] is not None, 60
            )  # running (the label is still the first run's)
            await (
                a.close()
            )  # the leader leaves: the certified run goes on to its end and is held there (held mid-way, the setpoint's
            #   speed fell to 0 in one tick): its length and the way home, not the old 10 s
            await until(lambda: live.session.mode == "idle" and live.started_by is None, 60)

    run(go(), 300)


def test_a_client_records_a_script_into_an_hwc_run_file(tmp_path, monkeypatch):
    monkeypatch.setenv(
        "SP2_STATE_DIR", str(tmp_path)
    )  # the tapes and the runs dir are read at call time (core/paths.py)

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            cl = await off_loop(hc.Client, client_url(c))
            try:
                await off_loop(cl.claim)
                await enable_when_allowed(cl)
                await move_home(cl, live)
                cmd = routine_cmd(params={"secs": 1.5, "taper": 0.5})
                with pytest.raises(hc.Refused, match="record name"):
                    await off_loop(lambda: cl.record("bad/name", "routine", routine=cmd["routine"]))
                await off_loop(lambda: cl.record("e1", "routine", routine=cmd["routine"]))
                got = await off_loop(cl.wait_recorded, "e1", 180.0)
                assert got["ended"] == "done" and got["samples"] > 100
                doc = hwcrun.read(
                    tmp_path / "runs" / "e1.json", robotjson.robot_of(realrecord_rig())
                )  # hwc's own check: a playable run
                assert (
                    doc["meta"]["kind"] == "script"
                    and doc["meta"]["params"]["routine"] == cmd["routine"]
                    and "amp" not in doc["meta"]
                )
                assert np.allclose(doc["extra"]["setpoint"][-1], HOME, atol=0.3)  # it ends at home
                assert [e["name"] for e in json.loads((tmp_path / "runs" / "index.json").read_text())] == ["e1"]
                tp = tmp_path / "tapes" / "e1.tape.mcap"  # the record: the tape, the document is derived from it
                assert tp.exists() and doc["meta"]["tape"]["sha256"] == hashlib.sha256(tp.read_bytes()).hexdigest()
                assert len(RunLog.from_tape(tp).tick_t) > 100  # the tape reads back as the run it was written from
                m = doc[
                    "meta"
                ]  # the provenance and the loop the run was made on (realrecord.py make, ServedRecording.attach/detach)
                assert {"git", "fw", "cfg", "calibration_sha", "rate", "loop"} <= set(m)
                assert m["fw"] is not None and m["cfg"] is not None and m["rate"] > 0
                assert m["fw"] == FW_ID  # the id the emulated board reports (#1860)
                assert (
                    set(m["loop"]) >= {"ticks", "overruns", "skipped", "mean_ms", "max_ms"} and m["loop"]["ticks"] > 0
                )
                assert len(doc["extra"]["sent"]) == len(doc["t"]) and np.asarray(doc["extra"]["sent"]).shape[1] == 6
            finally:
                await off_loop(cl.close)

    run(go(), 400)


def test_record_name_refused_if_either_file_exists(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    (tmp_path / "tapes").mkdir()
    (tmp_path / "tapes" / "t1.tape.jsonl.gz").write_bytes(b"")
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "d1.json").write_text("{}")
    for taken in ("t1", "d1"):  # the tape alone, or the document alone: refused the same way
        with pytest.raises(ValueError, match="a recording of that name is there"):
            realrecord.ServedRecording(taken, "label", {})
    realrecord.ServedRecording("fresh", "label", {})


def realrecord_rig() -> dict:
    from core.rig import rig_of

    return rig_of()


@pytest.mark.usefixtures("patient_emulator")
def test_a_wave_routine_runs_on_the_served_machine_to_a_hold_at_home():
    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            a, _ = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            await home_on(a, live)
            await a.send_str(
                json.dumps(routine_cmd("wave", {"amp": [2, 2, 4, 1, 1, 1], "hz": 0.5, "secs": 3, "ramp": 1}))
            )
            f = await next_msg(a, "frame", timeout=60, mode="script")
            assert f["host"]["script"]["name"] == "routine"
            await until(lambda: isinstance(live.session.host.mode, Hold) and live.started_by is None, 120)
            f = await frame_where(a, lambda m: m.get("mode") == "script" and m["host"]["script"] is None)
            assert f["host"]["script"] is None and np.allclose(f["host"]["setpoint"], HOME, atol=0.2)
            await a.close()

    run(go(), 300)
