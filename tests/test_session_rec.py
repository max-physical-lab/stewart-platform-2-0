"""host/served/realsessionrec.py: the session recording on the emulated served machine: rec start, a move, rec stop -> a tape (kind session, with the
event log's lines) and its hwc.run/1 document; the second tap refused; the length limit measured."""

import sys
from typing import Any, cast

import json

import numpy as np
import pytest
from hwc import run as hwcrun

from host import client as hc
from host.rules import robotjson
from host.served import realrecord, realsessionrec, runbundle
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

    from host.served.realrun import HOST_HZ
    from host.served.realrecord import EVENTS_MAX
    from host.tapes.runlog import Recorder, SentLog

    host = SimpleNamespace(tick=lambda t, st: np.zeros(6), frame=lambda f: None, setpoint=np.zeros(6), sync=SimpleNamespace(theta=0.0))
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
    assert realrecord.TICK_BYTES >= per_tick and realrecord.EVENT_BYTES >= event and realrecord.EVENT_BYTES <= 1.5 * event
    assert realsessionrec.MAX_S * HOST_HZ * realrecord.TICK_BYTES + EVENTS_MAX * realrecord.EVENT_BYTES <= realrecord.TAP_BUDGET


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
                assert kinds[0] == "rec_start" and kinds[-1] == "rec_end" and "script" in kinds  # the run between them is in the log
                # (between the recording's start and the run's end: an event can land a millisecond before the first tick, after rec_start)
                assert all(doc["meta"]["events"][0]["t"] <= e["t"] <= doc["t"][-1] + 1 for e in doc["meta"]["events"][1:-1])
                rec = tape.read(str(tmp_path / "tapes" / "s1.tape.mcap"))
                assert rec.header["run_kind"] == "session" and (rec.end or {})["log_events"] == len(doc["meta"]["events"])
                assert live.recs.session_rec is None and live.session.log.observer is None  # the tap is gone
                (m,) = runbundle.listing()  # the bundle's manifest, written beside the tape by the export
                assert m["name"] == "s1" and m["kind"] == "session" and m["ended"] == "ended" and m["events"] == len(doc["meta"]["events"])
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
    doc = {"name": "new", "label": "L", "t": [0.0, 2.5], "meta": {"kind": "session", "machine": "emu", "ended": "stopped", "events": [{}, {}]}}
    runbundle.write_manifest(tapes / "new.tape.jsonl.gz", runs / "new.json", doc, {"ticks": 9})
    got = {e["name"]: e for e in runbundle.listing()}
    assert got["new"]["duration_s"] == 2.5 and got["new"]["events"] == 2 and got["new"]["ticks"] == 9 and got["new"]["tape_present"]
    assert got["old"]["legacy"] and got["old"]["tape_present"] is False and got["old"]["duration_s"] is None
    assert sorted(runbundle.trash("new")) == ["new.json", "new.manifest.json", "new.tape.jsonl.gz"]
    assert [e["name"] for e in runbundle.listing()] == ["old"] and not (tapes / "new.tape.jsonl.gz").exists()
    for bad in ("new", "../x", "a/b"):
        with pytest.raises(FileNotFoundError):
            runbundle.trash(bad)


def test_a_trash_that_cannot_finish_puts_the_bundle_back_and_a_tape_under_another_stem_goes_with_its_run(tmp_path, monkeypatch):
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
    assert (runs / "r.json").exists() and (tapes / "other-stem.tape.jsonl.gz").exists() and (tapes / "r.manifest.json").exists()  # all back
    assert sorted(runbundle.trash("r")) == ["other-stem.tape.jsonl.gz", "r.json", "r.manifest.json"]  # the stem the manifest names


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
            assert not (tapes / "a.tape.jsonl.gz").exists() and list((tmp_path / "trash").glob("*-a"))  # moved, not unlinked
            await ws.close()  # (the lease goes with its page)
            await until(lambda: hub.lease.holder is None)
            cl = await off_loop(hc.Client, client_url(c))  # the command line's ask (#739: the broadcast alone left it to time out)
            try:
                await off_loop(cl.claim)
                assert await off_loop(cl.ask, {"type": "runs", "action": "delete", "name": "b"}) == {"name": "b"}
            finally:
                await off_loop(cl.close)

    run(go(), 300)
