"""host/served/realsessionrec.py: the session recording on the emulated served machine: rec start, a move, rec stop -> a tape (kind session, with the
event log's lines) and its hwc.run/1 document; the second tap refused; the length limit measured."""


import numpy as np
import pytest
from hwc import run as hwcrun

from host import client as hc
from host.rules import robotjson
from host.served import realsessionrec, runbundle
from host.tapes import tape

from tests.realws import emu_server, run, until
from tests.test_real_client import _url, off_loop
from tests.test_real_scripts import realrecord_rig


def test_the_length_limit_is_what_the_memory_holds():
    """MAX_S x the tick rate x the bytes a tick keeps stays under 150 MB (measured on the tap's own row)."""
    from host.served.realrun import HOST_HZ

    row = (0.0, np.zeros(6), np.zeros(6), np.zeros(6), 0.0, np.zeros(6))  # what Recorder.tick appends a tick
    nbytes = sum(a.nbytes + a.__sizeof__() if isinstance(a, np.ndarray) else 24 for a in row) + 8 * len(row) + 56  # arrays, floats, the tuple
    sent = 24 + 8 + 56 + np.zeros(6).nbytes + 112  # the sent log's (t, angles) tuple
    assert realsessionrec.MAX_S * HOST_HZ * (nbytes + sent) < 150e6


def test_a_session_recording_holds_a_run_the_event_log_and_refuses_a_second_tap(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            cl = await off_loop(hc.Client, _url(c))
            try:
                await off_loop(cl.claim)
                await off_loop(cl.power, "enable", 30.0)
                with pytest.raises(hc.Refused, match="no session recording is on"):
                    await off_loop(lambda: cl.command({"type": "rec", "action": "stop"}))
                await off_loop(lambda: cl.command({"type": "rec", "action": "start", "name": "s1"}))
                with pytest.raises(hc.Refused, match="is on"):
                    await off_loop(lambda: cl.command({"type": "rec", "action": "start", "name": "s2"}))
                with pytest.raises(hc.Refused, match="stop it first"):
                    await off_loop(lambda: cl.record("e2", "excite", scale=0.25, secs=1.5, taper=0.5))
                await off_loop(lambda: cl.command({"type": "script", "name": "excite", "scale": 0.25, "secs": 1.5, "taper": 0.5}))
                await until(lambda: live.started_by is None and live.session.mode == "script", 120)
                await off_loop(lambda: cl.command({"type": "rec", "action": "stop"}))
                got = await off_loop(cl.wait_recorded, "s1", 180.0)
                assert got["ended"] == "stopped" and got["samples"] > 100
                doc = hwcrun.read(tmp_path / "runs" / "s1.json", robotjson.robot_of(realrecord_rig()))
                assert doc["meta"]["kind"] == "session"
                kinds = [e["kind"] for e in doc["meta"]["events"]]
                assert kinds[0] == "rec_start" and kinds[-1] == "rec_stop" and "script" in kinds  # the run between them is in the log
                assert all(0 <= e["t"] <= doc["t"][-1] + 1 for e in doc["meta"]["events"][1:-1])
                rec = tape.read(str(tmp_path / "tapes" / "s1.tape.jsonl.gz"))
                assert rec.header["run_kind"] == "session" and (rec.end or {})["log_events"] == len(doc["meta"]["events"])
                assert live.session_rec is None and live.session.log.observer is None  # the tap is gone
                (m,) = runbundle.listing()  # the bundle's manifest, written beside the tape by the export
                assert m["name"] == "s1" and m["kind"] == "session" and m["ended"] == "stopped" and m["events"] == len(doc["meta"]["events"])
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
    dest = runbundle.trash("new")
    assert sorted(p.name for p in dest.iterdir()) == ["new.json", "new.manifest.json", "new.tape.jsonl.gz"]
    assert [e["name"] for e in runbundle.listing()] == ["old"] and not (tapes / "new.tape.jsonl.gz").exists()
    for bad in ("new", "../x", "a/b"):
        with pytest.raises(FileNotFoundError):
            runbundle.trash(bad)
