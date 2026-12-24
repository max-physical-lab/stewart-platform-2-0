"""host/served/realsessionrec.py: the session recording on the emulated served machine: rec start, a move, rec stop -> a tape (kind session, with the
event log's lines) and its hwc.run/1 document; the second tap refused; the length limit measured."""

import sys
from typing import Any, cast

import json
import re

import numpy as np
import pytest
from hwc import run as hwcrun

from host import client as hc
from host.base import rigdata
from host.rules import robotjson
from host.served import autorecord, realrecord, realsessionrec, runbundle, runfiles
from tests.livestub import live_stub
from host.tapes import tape

from tests.realws import emu_server, next_msg, run, until
from tests.test_real_client import client_url, enable_when_allowed, move_home, off_loop
from tests.helpers import routine_cmd
from tests.test_real_scripts import realrecord_rig


def test_the_length_limit_is_what_the_memory_holds():
    """MAX_S x the host rate x the bytes a tick costs the tap stays under 150 MB: the bytes measured on the tap's own rows (a Recorder driven
    through its wrappers, and the runner's sent-log tuple), with the event log's lines at their cap added."""
    import tracemalloc
    from types import SimpleNamespace

    from host.base.rate import HOST_HZ
    from host.served.realrecord import EVENTS_MAX
    from host.tapes.runlog import Recorder, SentLog

    host = SimpleNamespace(
        tick=lambda t, st: np.zeros(6), frame=lambda f: None, setpoint=np.zeros(6), sync=SimpleNamespace(theta=0.0)
    )
    Recorder().attach(host, cast(Any, SimpleNamespace()))
    n, sent = 5000, SentLog()
    status = SimpleNamespace(t=np.zeros(6), q=np.zeros(6))
    tracemalloc.start()
    before = tracemalloc.get_traced_memory()[0]
    for i in range(n):
        host.tick(i * 1e-3, status)
        sent.append((i * 1e-3, np.zeros(6)))
    per_tick = (tracemalloc.get_traced_memory()[0] - before) / n
    ev = {"t": 1.0, "kind": "move", "target": [0.0] * 6, "legs": None}
    event = sum(sys.getsizeof(x) for x in (ev, *ev.values())) + sys.getsizeof(ev["target"])
    tracemalloc.stop()
    assert realsessionrec.MAX_S * HOST_HZ * per_tick + EVENTS_MAX * event < 150e6, per_tick
    # the constants the limits are derived from (realrecord.tap_limit_s: the session recording's MAX_S and a routine run's ROUTINE_MAX_S) bound what is
    # measured: TICK_BYTES is a bound (the tap now costs less; the routine length limit is the user's to move, not this test's)
    assert (
        realrecord.TICK_BYTES >= per_tick and realrecord.EVENT_BYTES >= event and realrecord.EVENT_BYTES <= 1.5 * event
    )
    assert (
        realsessionrec.MAX_S * HOST_HZ * realrecord.TICK_BYTES + EVENTS_MAX * realrecord.EVENT_BYTES
        <= realrecord.TAP_BUDGET
    )


@pytest.mark.usefixtures("patient_emulator")
def test_a_session_recording_holds_a_run_the_event_log_and_refuses_a_second_tap(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            cl = await off_loop(hc.Client, client_url(c))
            try:
                await off_loop(cl.claim)
                await enable_when_allowed(cl)
                await move_home(cl, live)  # (a routine starts from home)
                with pytest.raises(hc.Refused, match="no session recording is on"):
                    await off_loop(lambda: cl.command({"type": "rec", "action": "end"}))
                await off_loop(lambda: cl.command({"type": "rec", "action": "start", "name": "s1"}))
                with pytest.raises(hc.Refused, match="is on"):
                    await off_loop(lambda: cl.command({"type": "rec", "action": "start", "name": "s2"}))
                cmd = routine_cmd(params={"secs": 1.5, "taper": 0.5})
                with pytest.raises(hc.Refused, match="stop it first"):
                    await off_loop(lambda: cl.record("e2", "routine", routine=cmd["routine"]))
                await off_loop(lambda: cl.command(cmd))
                await until(lambda: live.started_by is None and live.session.mode == "script", 120)
                await off_loop(lambda: cl.command({"type": "rec", "action": "end"}))
                got = await off_loop(cl.wait_recorded, "s1", 180.0)
                assert got["ended"] == "ended" and got["samples"] > 100
                doc = hwcrun.read(tmp_path / "runs" / "s1.json", robotjson.robot_of(realrecord_rig()))
                assert doc["meta"]["kind"] == "session"
                kinds = [e["kind"] for e in doc["meta"]["events"]]
                assert (
                    kinds[0] == "rec_start" and kinds[-1] == "rec_end" and "script" in kinds
                )  # the run between them is in the log
                # (between the recording's start and the run's end: an event can land a millisecond before the first tick, after rec_start)
                assert all(
                    doc["meta"]["events"][0]["t"] <= e["t"] <= doc["t"][-1] + 1 for e in doc["meta"]["events"][1:-1]
                )
                rec = tape.read(str(tmp_path / "tapes" / "s1.tape.mcap"))
                assert rec.header["run_kind"] == "session" and (rec.end or {})["log_events"] == len(
                    doc["meta"]["events"]
                )
                assert live.recs.session_rec is None and live.session.log.observer is None  # the tap is gone
                (m,) = runbundle.listing()  # the bundle's manifest, written beside the tape by the export
                assert (
                    m["name"] == "s1"
                    and m["kind"] == "session"
                    and m["ended"] == "ended"
                    and m["events"] == len(doc["meta"]["events"])
                )
                assert m["tape"]["sha256"] == doc["meta"]["tape"]["sha256"] and not m.get("legacy")
            finally:
                await off_loop(cl.close)

    run(go(), 400)


def test_the_catalogue_lists_a_bundle_and_a_legacy_run_and_a_delete_moves_to_the_trash(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    runs, tapes = tmp_path / "runs", tmp_path / "tapes"
    runs.mkdir()
    tapes.mkdir()
    (runs / "old.json").write_text("{}")  # a run recorded before the manifest: listed from its files
    (runs / "new.json").write_text("{}")
    (tapes / "new.tape.jsonl.gz").write_bytes(b"x")
    doc = {
        "name": "new",
        "label": "L",
        "t": [0.0, 2.5],
        "meta": {"kind": "session", "machine": "emu", "ended": "stopped", "events": [{}, {}]},
    }
    runbundle.write_manifest(tapes / "new.tape.jsonl.gz", runs / "new.json", doc, {"ticks": 9})
    got = {e["name"]: e for e in runbundle.listing()}
    assert (
        got["new"]["duration_s"] == 2.5
        and got["new"]["events"] == 2
        and got["new"]["ticks"] == 9
        and got["new"]["tape_present"]
    )
    assert got["old"]["legacy"] and got["old"]["tape_present"] is False and got["old"]["duration_s"] is None
    assert sorted(runbundle.trash("new")) == ["new.json", "new.manifest.json", "new.tape.jsonl.gz"]
    assert [e["name"] for e in runbundle.listing()] == ["old"] and not (tapes / "new.tape.jsonl.gz").exists()
    for bad in ("new", "../x", "a/b"):
        with pytest.raises(FileNotFoundError):
            runbundle.trash(bad)


@pytest.mark.parametrize(
    ("entry", "title", "auto"),
    [
        ({"name": "real-3-abc-1222-090500", "label": "x", "routine": {"name": "wobble", "id": "i"}}, "wobble", False),
        ({"name": "real-3-auto-1222-090500", "label": "real machine: powered"}, "Automatic", True),
        (
            {"name": "real-3-auto-1222-090500"},
            "Automatic",
            True,
        ),  # a run recorded before the manifest: its name is all it has
        ({"name": "real-3-session-1222-090500", "label": "real machine: session"}, "Recording", False),
        ({"name": "drop-test", "label": "real machine: session"}, "drop-test", False),  # the name a person typed
        ({"name": "real-3-abc-1222-090500", "label": "first ball drop"}, "first ball drop", False),
    ],
)
def test_a_recording_is_called_what_a_person_calls_it_never_its_file_or_its_board(entry, title, auto):
    assert runbundle.titled(entry) == {"title": title, "auto": auto}


def test_a_trash_that_cannot_finish_puts_the_bundle_back_and_a_tape_under_another_stem_goes_with_its_run(
    tmp_path, monkeypatch
):
    import os

    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    runs, tapes = tmp_path / "runs", tmp_path / "tapes"
    runs.mkdir()
    tapes.mkdir()
    (runs / "r.json").write_text("{}")
    (tapes / "other-stem.tape.jsonl.gz").write_bytes(b"x")
    doc = {"name": "r", "label": "r", "t": [0.0, 1.0], "meta": {}}
    runbundle.write_manifest(tapes / "other-stem.tape.jsonl.gz", runs / "r.json", doc, None)
    real, calls = os.replace, []

    def flaky(a, b):
        calls.append(a)
        if len(calls) == 3:  # the document, the last: the tape and the manifest are already in the trash
            raise OSError("another volume")
        real(a, b)

    monkeypatch.setattr(os, "replace", flaky)
    with pytest.raises(OSError, match="another volume"):
        runbundle.trash("r")
    monkeypatch.undo()
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    assert (
        (runs / "r.json").exists()
        and (tapes / "other-stem.tape.jsonl.gz").exists()
        and (tapes / "r.manifest.json").exists()
    )  # all back
    assert sorted(runbundle.trash("r")) == [
        "other-stem.tape.jsonl.gz",
        "r.json",
        "r.manifest.json",
    ]  # the stem the manifest names


def test_the_runs_verbs_list_and_delete_through_the_hub_and_refuse_what_is_being_written(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    runs, tapes = tmp_path / "runs", tmp_path / "tapes"
    runs.mkdir()
    tapes.mkdir()
    for n in ("a", "b"):
        (runs / f"{n}.json").write_text("{}")
        (tapes / f"{n}.tape.jsonl.gz").write_bytes(b"x")

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            ws = await c.ws_connect("/ws")
            me = (await next_msg(ws, "hello"))["you"]
            await ws.send_str(json.dumps({"type": "claim"}))
            await until(lambda: hub.lease.holder == me)
            await ws.send_str(json.dumps({"type": "runs", "action": "list"}))
            assert {r["name"] for r in (await next_msg(ws, "runs"))["runs"]} == {"a", "b"}
            live.recs.saving.add("a")  # a recording whose files are being written
            await ws.send_str(json.dumps({"type": "runs", "action": "delete", "name": "a"}))
            assert "being recorded or written" in (await next_msg(ws, "refused", re="runs"))["message"]
            live.recs.saving.discard("a")
            await ws.send_str(json.dumps({"type": "runs", "action": "delete", "name": "../x"}))
            assert "a recording's name" in (await next_msg(ws, "refused", re="runs"))["message"]
            await ws.send_str(json.dumps({"type": "runs", "action": "delete", "name": "a"}))
            got = await next_msg(ws, "runs", timeout=120)
            assert got["deleted"] == "a" and [r["name"] for r in got["runs"]] == ["b"]
            assert not (tapes / "a.tape.jsonl.gz").exists() and list(
                (tmp_path / "trash").glob("*-a")
            )  # moved, not unlinked
            await ws.close()  # (the lease goes with its page)
            await until(lambda: hub.lease.holder is None)
            cl = await off_loop(
                hc.Client, client_url(c)
            )  # the command line's ask (#739: the broadcast alone left it to time out)
            try:
                await off_loop(cl.claim)
                assert await off_loop(cl.ask, {"type": "runs", "action": "delete", "name": "b"}) == {"name": "b"}
            finally:
                await off_loop(cl.close)

    run(go(), 300)


def _ticks(tmp_path, name: str) -> np.ndarray:
    return np.array([d["t"] for d in tape.read(str(tmp_path / "tapes" / f"{name}.tape.mcap"), frames=False).ticks])


def _auto_name(live) -> str | None:
    rec = live.recs.session_rec
    return rec.name if realsessionrec.auto(rec) else None


def _shown(live) -> str | None:
    return (realsessionrec.state(live, live.session.host.t) or {}).get("kind")


async def _at_rest(live) -> None:
    """The Go is over and its last setpoint is out: a move certified from here starts where it was certified."""
    import asyncio

    await until(lambda: type(live.session.host.mode).__name__ != "Go", 240)
    was = None
    while was is None or not np.allclose(was, live.session.host.setpoint):
        was = np.array(live.session.host.setpoint)
        await asyncio.sleep(0.3)


async def _auto_rolls(cl, live, monkeypatch) -> tuple[str, str, str]:
    """The drives on: it waits, and nothing is said to record; a move is recorded, `rec end` does not end it, stillness does; a move under
    way at MAX_S rolls on: (the still one, the one at the limit, the one after it)."""
    await enable_when_allowed(cl)
    await until(lambda: _auto_name(live) is not None, 30)
    assert _shown(live) is None
    home = list(live.session.ready()[0].home)
    await off_loop(cl.move, home, 1.0)
    await until(lambda: _shown(live) == "auto", 60)
    still = live.recs.session_rec.name
    with pytest.raises(hc.Refused, match="rec auto --no-on"):
        await off_loop(lambda: cl.command({"type": "rec", "action": "end"}))
    await until(lambda: _auto_name(live) not in (None, still) and _shown(live) is None, 240)
    # from here a hand-over ends each stretch: a first routine is certified while its kernels compile, longer than the still time
    monkeypatch.setattr(autorecord, "STILL_S", 1e6)
    await off_loop(cl.move, [home[0], home[1], home[2] + 20.0, *home[3:]], 0.1)
    await until(lambda: _shown(live) == "auto", 60)
    first = live.recs.session_rec.name
    monkeypatch.setattr(realsessionrec, "MAX_S", 0.0)
    await until(lambda: _auto_name(live) not in (None, first), 60)
    monkeypatch.setattr(realsessionrec, "MAX_S", 120.0)
    await until(lambda: _shown(live) == "auto", 60)
    second = live.recs.session_rec.name
    await _at_rest(live)
    return still, first, second


def test_an_immediate_auto_handover_has_no_file_or_error(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    messages = []
    live = live_stub(_out=messages.append)
    rec = realrecord.ServedRecording("brief", "brief", {"kind": "session", "auto": True})
    assert not rec.writable()
    runfiles.save_soon(live, rec, "yielded")
    assert messages == [] and not runbundle.doc_file(rec.name).exists()
    runfiles.save_soon(live, rec, "ended")
    assert messages[0]["type"] == "error" and messages[0]["record"] == rec.name


async def _auto_yields(cl, live) -> tuple[str, str]:
    """A Go records nothing of its own (the automatic recording holds it); a routine run and a session recording each take the tap, and the
    automatic one waits for motion again after each: (the one a move after the run made, the one after the session recording `s1`)."""
    second = live.recs.session_rec.name
    await move_home(cl, live)
    assert _shown(live) == "auto" and live.recs.session_rec.name == second
    await off_loop(lambda: cl.command(routine_cmd(params={"secs": 1.5, "taper": 0.5})))
    await until(lambda: live.started_by is None and live.session.mode == "script", 120)
    await until(lambda: _auto_name(live) is not None and live.recs.session_rec.writable(), 30)
    assert _shown(live) is None  # (it waits again)
    await off_loop(cl.mode, "idle")
    p = live.session.ready()[0]
    await off_loop(cl.move, [p.home[0], p.home[1], p.home[2] + 20.0, *p.home[3:]], 0.1)
    await until(lambda: _shown(live) == "auto", 60)
    third = live.recs.session_rec.name
    await off_loop(lambda: cl.command({"type": "rec", "action": "start", "name": "s1"}))
    assert live.recs.session_rec.name == "s1" and live.recs.session_rec.meta.get("auto") is None
    await until(lambda: live.recs.session_rec.writable(), 30)
    await off_loop(lambda: cl.command({"type": "rec", "action": "end"}))
    await until(lambda: _auto_name(live) is not None and live.recs.session_rec.writable(), 30)
    return third, live.recs.session_rec.name


def _ticks_that_come(live) -> list[float]:
    """Every tick the daemon's tape brings from now on, host s, recorded or not."""
    machine, came = live.session.machine, []
    on_tape = machine.on_tape_cb

    def seen(samples) -> None:
        came.extend(machine.host_time(s.link_s) for s in samples)
        on_tape(samples)

    machine.on_tape_cb = seen
    return came


def _no_tick_between(tmp_path, came: list[float], pairs) -> None:
    """One tap handed on in one switch: the two tapes hold every tick that `came` from the first's start to the second's end, each once."""
    robot = robotjson.robot_of(realrecord_rig())
    loop = {n: hwcrun.read(tmp_path / "runs" / f"{n}.json", robot)["meta"]["loop"] for pair in pairs for n in pair}
    every = np.array(came)
    for a, b in pairs:
        ta, tb = _ticks(tmp_path, a), _ticks(tmp_path, b)
        assert len(ta) == loop[a]["ticks"] and loop[a]["skipped"] is None, (
            a,
            len(ta),
            loop[a],
        )  # every tick of its span is in its tape (skipped None: #1725, the daemon counts none)
        held = np.concatenate([ta, tb])
        span = every[(every >= held[0] - 1e-6) & (every <= held[-1] + 1e-6)]  # (a tape keeps its times to the ns)
        assert len(span) == len(held), (a, b, len(span), len(ta), len(tb))
        assert np.allclose(span, held, rtol=0, atol=1e-6), (a, b)


@pytest.mark.usefixtures("patient_emulator")
def test_the_powered_time_records_itself_rolls_on_and_gives_the_tap_to_a_recording_asked_for(tmp_path, monkeypatch):
    """#1004 on the emulated served machine (AUTO_MACHINES widened to it): the drives on start the automatic recording; `rec end` does not
    end it; it ends once the machine is still, and rolls on at MAX_S with no tick lost or held twice between its segments; a routine run without `record` gets its own recording
    (the automatic one gives it the tap, again with no tick between, and starts again after it), and so does a session recording; the drives
    off end it."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(realsessionrec, "AUTO_MACHINES", ("emu",))
    monkeypatch.setattr(autorecord, "LEAD_S", 1e6)  # (all of a stretch's ticks: the hand-over is compared tick by tick)
    monkeypatch.setattr(autorecord, "TAIL_S", 1e6)

    async def go():
        async with emu_server(booted=True) as (c, _hub, live):
            cl = await off_loop(hc.Client, client_url(c))
            try:
                await off_loop(cl.claim)
                came = _ticks_that_come(live)
                still, first, second = await _auto_rolls(cl, live, monkeypatch)
                third, fourth = await _auto_yields(cl, live)
                await off_loop(cl.power, "release", 30.0)
                await until(lambda: live.recs.session_rec is None, 30)
                got = {n: await off_loop(cl.wait_recorded, n, 240.0) for n in (still, first, second, third, "s1")}
                assert {n: g["ended"] for n, g in got.items()} == {
                    still: "still",
                    first: "limit",
                    second: "yielded",
                    third: "yielded",
                    "s1": "ended",
                }
                (script,) = [
                    m["name"] for m in cl.recorded if m.get("type") == "recorded" and m["name"] not in (*got, fourth)
                ]  # the routine run's own
            finally:
                await off_loop(cl.close)
        _no_tick_between(tmp_path, came, ((first, second), (second, script)))
        doc = hwcrun.read(tmp_path / "runs" / f"{second}.json", robotjson.robot_of(realrecord_rig()))
        assert doc["meta"]["kind"] == "session" and doc["meta"]["auto"] is True
        kinds = [e["kind"] for e in doc["meta"]["events"]]
        assert kinds[0] == "rec_start" and kinds[-1] == "rec_end"

    run(go(), 600)


def test_retention_splits_a_bundle_and_trash_preserves_the_archive(tmp_path, monkeypatch):
    state, disk = tmp_path / "state", tmp_path / "disk"
    monkeypatch.setenv("SP2_STATE_DIR", str(state))
    monkeypatch.setenv("SP2_BACKUP_DEST", str(disk))
    (state / "tapes").mkdir(parents=True)
    (disk / "runs").mkdir(parents=True)
    (disk / "tapes").mkdir()
    tape = disk / "tapes/other.tape.jsonl.gz"
    tape.write_bytes(b"original")
    doc = disk / "runs/r.json"
    doc.write_text("{}")
    manifest = runbundle.write_manifest(tape, doc, {"name": "r", "label": "split"}, None, into=state / "tapes")
    (row,) = runbundle.listing()
    (shown,) = runbundle.replay_index(state / "runs")
    assert re.fullmatch(
        r"split · \d\d/\d\d \d\d:\d\d", shown["label"]
    )  # the replay page's list: the same title, and when
    assert row["label"] == "split" and row["tape_present"]
    with pytest.raises(ValueError, match="choose another"):
        realrecord.ServedRecording("r", "new", {})
    assert sorted(runbundle.trash("r")) == ["other.tape.jsonl.gz", "r.json", "r.manifest.json"]
    assert not manifest.exists() and tape.read_bytes() == b"original" and doc.read_text() == "{}"
    assert runbundle.listing() == [] and not runbundle.doc_file("r").exists()
    assert not runbundle.tape_file("other").exists()
    assert runbundle.replay_index(state / "runs") == []


def test_sim_retention_uses_its_own_subdirectory_and_a_hot_delete_hides_the_mirror(tmp_path, monkeypatch):
    state, disk = tmp_path / "state/sim", tmp_path / "disk"
    monkeypatch.setenv("SP2_STATE_DIR", str(state))
    monkeypatch.setenv("SP2_BACKUP_DEST", str(disk))
    for folder in (state, disk, disk / "sim"):
        (folder / "runs").mkdir(parents=True)
    (disk / "runs/real.json").write_text("{}")
    (disk / "sim/runs/both.json").write_text("{}")
    (state / "runs/both.json").write_text('{"hot":1}')
    (disk / "sim/runs/sim.json").write_text("{}")
    assert sorted(r["name"] for r in runbundle.listing()) == ["both", "sim"]
    assert runbundle.doc_file("both").parent == state / "runs"
    disk.rename(tmp_path / "away")
    runbundle.trash("both")
    (tmp_path / "away").rename(disk)
    assert [r["name"] for r in runbundle.listing()] == ["sim"]
    assert (disk / "sim/runs/both.json").read_text() == "{}"


def test_the_tape_begins_at_its_start_marker():
    """A line another thread logged while the recording attached is not the tape's first: the tape begins at rec_start (#557)."""
    rec = realrecord.ServedRecording("s1", "label", {"kind": "session"})
    rec.await_kind = "rec_start"
    rec.tee({"t": 0.1, "kind": "esp"})
    rec.tee({"t": 0.2, "kind": "rec_start"})
    rec.tee({"t": 0.3, "kind": "move"})
    assert [e["kind"] for e in rec.events] == ["rec_start", "move"]


def _watch_live(state: str, host_t: float):
    """A live stand-in for `realsessionrec.watch`/`powered`: one automatic recording under way, the machine in `state`
    (its session, machine, host and status built by tests.livestub's builders and linkvocab.Status)."""
    from types import SimpleNamespace

    from host.base.linkvocab import Status
    from tests.livestub import host_stub, resting_machine, session_stub

    machine = resting_machine(status=lambda: Status(np.zeros(6), np.zeros(6), state))
    session = session_stub(machine=machine, host=host_stub(t=host_t))
    recs = SimpleNamespace(
        session_rec=SimpleNamespace(name="a", t0=0.0, meta={"auto": True}, motion=autorecord.Motion()),
        recording=None,
        auto_retry_t=0.0,
        auto=SimpleNamespace(on=True),
    )
    return SimpleNamespace(absent=False, spec="real:/dev/x", recs=recs, session=session, _out=lambda m: None)


def test_powered_is_a_powered_hold_on_fault_and_stopped_too():
    """#1696: `fault` (the other legs hold), `stopped` (braked and holding) and the `enabling`/`clearing` transients between the
    powered holds (host/safety/boardstate.py, fw_power.c) count as powered like `on`: the automatic recording ends only when the
    drives leave them (`off` at a release, a park)."""
    for state, powered in (
        ("on", True),
        ("fault", True),
        ("stopped", True),
        ("enabling", True),
        ("clearing", True),
        ("off", False),
        ("booting", False),
        ("disconnected", False),
    ):
        assert realsessionrec.powered(_watch_live(state, 0.0)) is powered, state


def test_watch_rolls_the_automatic_recording_on_through_a_fault(monkeypatch):
    """#1696: in `fault`/`stopped` (and the `enabling`/`clearing` between powered holds) the watchdog neither ends the automatic
    recording (`off`) nor waits past the limit: at MAX_S the segment rolls on under the same lock, as it does `on`; only `off` ends it."""
    calls: list[tuple] = []
    monkeypatch.setattr(realsessionrec, "finish", lambda live, ended, **kw: calls.append(("finish", ended)))
    monkeypatch.setattr(realsessionrec, "roll_auto", lambda live, last: calls.append(("auto", last.name)))
    for state in ("on", "fault", "stopped", "enabling", "clearing"):
        calls.clear()
        realsessionrec.watch(_watch_live(state, 10.0))
        assert calls == [], state  # (under the limit: still recording)
        calls.clear()
        realsessionrec.watch(_watch_live(state, realsessionrec.MAX_S + 1.0))
        assert calls == [("auto", "a")], state  # (past it: rolled on, not ended)
    calls.clear()
    realsessionrec.watch(_watch_live("off", 10.0))
    assert calls == [("finish", realsessionrec.OFF)]


def _fault_rows(events: list) -> list:
    """The diagnosis rows in a tape's events: what names the fault (its `state`/`fault_text` rows, a hold's why)."""
    return [
        e
        for e in events
        if e.get("state") == "fault" or "fault" in e["kind"] or e.get("fault") or "fault" in str(e.get("why") or "")
    ]


async def _faults_mid_move_then_parks(cl, live, auto_name: str, hold_link_s: float) -> dict:
    """#1696: a follow fault (`frozen_f5`: leg 1 stops following F5, the firmware faults the board) mid-move, the
    powered hold at the fault pose, then the fault taken away, Enable again and a park to `off`. The automatic
    recording of the move goes on past the fault, until the hold has been still for STILL_S."""
    import asyncio

    moving = asyncio.create_task(off_loop(cl.move, list(rigdata.PARK_POSE), 0.1))
    await until(lambda: type(live.session.host.mode).__name__ == "Go", 60)
    live.session.emulator.command("fault 1 frozen_f5")  # (the follow fault: leg 1 stops following)
    await until(lambda: live.session.machine.status().state == "fault", 120)
    try:
        await moving  # (the move ended at the fault: refused, or answered with the fault)
    except hc.Refused:
        pass
    fault_at = live.session.clock.now()
    await until(lambda: live.session.clock.now() >= fault_at + hold_link_s, 180)
    assert live.recs.session_rec is not None, "the automatic recording ended at the fault"
    live.session.emulator.command("fault 1 frozen_f5 off")
    await enable_when_allowed(cl)
    await until(lambda: (st := live.session.machine.status()).state == "on" and not st.fault, 120)
    await off_loop(cl.park)
    await until(lambda: live.recs.session_rec is None, 60)
    return await off_loop(cl.wait_recorded, auto_name, 240.0)


@pytest.mark.usefixtures("patient_emulator")
def test_the_automatic_recording_holds_through_a_fault_until_park(tmp_path, monkeypatch):
    """#1696 on the emulated served machine (AUTO_MACHINES widened to it): a follow fault mid-move leaves the
    machine powered at the fault pose. The automatic recording of the move holds the fault, its diagnosis rows and TAIL_S after the last
    motion, and ends `still`, not at the fault; the park that follows is a stretch of its own."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(realsessionrec, "AUTO_MACHINES", ("emu",))
    hold_link_s = autorecord.STILL_S + 2.0  # link s held at the fault pose before the fault is taken away

    async def go():
        async with emu_server(booted=True) as (c, _hub, live):
            cl = await off_loop(hc.Client, client_url(c))
            try:
                await off_loop(cl.claim)
                await enable_when_allowed(cl)
                await move_home(cl, live)
                await until(lambda: _auto_name(live) is not None and _shown(live) is None, 60)
                auto_name = live.recs.session_rec.name
                got = await _faults_mid_move_then_parks(cl, live, auto_name, hold_link_s)
                assert got["ended"] == "still"
                await until(lambda: any(m.get("ended") == "off" for m in cl.recorded), 240)
            finally:
                await off_loop(cl.close)
        doc = hwcrun.read(tmp_path / "runs" / f"{auto_name}.json", robotjson.robot_of(realrecord_rig()))
        events = doc["meta"]["events"]
        fault_rows = _fault_rows(events)
        assert fault_rows, [e["kind"] for e in events]  # (the diagnosis rows are in the tape)
        after = doc["t"][-1] - fault_rows[0]["t"]
        assert 0.8 * autorecord.TAIL_S <= after < hold_link_s  # (the hold's first seconds, not all of it)
        assert events[0]["kind"] == "rec_start" and events[-1]["kind"] == "rec_end"
        assert events[-1].get("ended") == "still"

    run(go(), 900)
