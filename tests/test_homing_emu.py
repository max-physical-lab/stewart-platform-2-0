"""Homing on the emulator (camera emu-marks): the plate released to its blocks (drives off), the landing read for the homing tap's 3 s
(host/calrun/calhoming.py), and homing JSON written with the encoders' crank angles and the board's corners that ident/step_homing.py reads.
The emulator loads the simulator (Plant: the stale-assets gate, run after the stamp)."""

import json
import asyncio
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from host.calrun import calhoming, calrecord
from host.calrun import calmarks
from core import paths
from host.calrun.calmarks import MIN_FRAMES
from host.sense.marker import N_IDS
from host.served import realcmd, realrecord
from host.served import realsessionrec
from host.session import powerverb
from host.base.linkvocab import Status
from tests.livestub import host_stub, live_stub, runner_stub, session_stub, stops_for
from tests.realws import emu_server, run
from tests.test_real_client import off_loop


def test_the_landing_state_is_written_as_homing_json(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "calibration_path", lambda: tmp_path / "calibration.json")

    async def go():
        async with emu_server(booted=True, camera="emu-marks") as (c, hub, live):
            # the drives off: the plate falls to its blocks, as after H5; asked again while the platform still settles from the stop at
            # connect (the firmware's at_rest)
            await off_loop(lambda: live.session.drive_power("release", patience=10.0))
            assert await off_loop(lambda: live.session.wait(("off", "fault"), 10.0))
            got = await off_loop(calrecord.start, live, None, {"step": "homing"}, realcmd.RECORD_HUB)
            assert got["frames"] >= MIN_FRAMES
            doc = json.loads((tmp_path / "runs" / "homing.json").read_text())
            assert len(doc["q_read_rad"]) == 6 and np.asarray(doc["px"]).shape == (N_IDS, 2)
            assert np.isfinite(np.asarray(doc["px"], float)).any()  # the board's corners were seen at the landing

    run(go(), 240)


def test_homing_refuses_an_existing_recording_and_empty_capture(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "calibration_path", lambda: tmp_path / "calibration.json")
    monkeypatch.setattr(calhoming, "HOMING_S", 0.2)

    async def go():
        async with emu_server(booted=True, camera="emu-marks") as (c, hub, live):
            await off_loop(lambda: live.session.drive_power("release", patience=10.0))
            assert await off_loop(lambda: live.session.wait(("off", "fault"), 10.0))
            existing = SimpleNamespace(meta={}, name="existing", t0=live.session.host.t)
            with live.session.runner.lock:
                live.recs.session_rec = existing
            try:
                with pytest.raises(ValueError, match="another recording"):
                    await off_loop(calhoming.homing, live, None, {}, realrecord.capture_homing)
                assert live.recs.session_rec is existing
            finally:
                with live.session.runner.lock:
                    live.recs.session_rec = None
            monkeypatch.setattr(realrecord.ServedRecording, "ticks", lambda self: 0)
            with pytest.raises(ValueError, match="no encoder samples"):
                await off_loop(calhoming.homing, live, None, {}, realrecord.capture_homing)
            assert live.recs.session_rec is None
            assert not (tmp_path / "runs" / "homing.json").exists()

    run(go(), 240)


def test_internal_teardown_reports_errors_without_saving(monkeypatch):
    out, saved = [], []
    monkeypatch.setattr(realsessionrec.runfiles, "save_soon", lambda *args: saved.append(args))

    def fail(follows):
        raise RuntimeError("detach failed")

    rec = SimpleNamespace(meta={"homing_capture": True}, name="homing", detach=fail)
    session = session_stub()
    live = live_stub(session=session, _out=out.append)
    live.recs.session_rec = rec
    assert realsessionrec.finish(live, "closed")
    assert not saved and "detach failed" in out[0]["message"]


def test_capture_excludes_enable_and_end_and_is_cancelled_by_close(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "calibration_path", lambda: tmp_path / "calibration.json")
    entered, resume = threading.Event(), threading.Event()
    monkeypatch.setattr(calhoming, "HOMING_S", 0.4321)

    async def go():
        async with emu_server(booted=True, camera="emu-marks") as (c, hub, live):
            await off_loop(lambda: live.session.drive_power("release", patience=10.0))
            assert await off_loop(lambda: live.session.wait(("off", "fault"), 10.0))
            clock = live.session.clock
            original = clock.sleep

            def sleep(seconds):
                if seconds == calhoming.HOMING_S:
                    entered.set()
                    assert resume.wait(20)
                else:
                    original(seconds)

            monkeypatch.setattr(clock, "sleep", sleep)
            task = asyncio.create_task(off_loop(calhoming.homing, live, None, {}, realrecord.capture_homing))
            try:
                assert await off_loop(entered.wait, 20)
                with pytest.raises(ValueError, match="homing capture"):
                    await off_loop(powerverb.energize_locked, live, "enable", None, live.admitted_epoch())
                with pytest.raises(ValueError, match="homing capture"):
                    await off_loop(realsessionrec.verb, live, None, {"action": "end"})
                assert await off_loop(realsessionrec.finish, live, "closed")
            finally:
                resume.set()
            with pytest.raises(ValueError, match="recording ended"):
                await task
            assert not (tmp_path / "runs" / "homing.json").exists()

    run(go(), 240)


@pytest.mark.parametrize("stop_at", ["sampling", "document"])
def test_stop_before_publication_refuses_homing_without_writing(tmp_path, monkeypatch, stop_at):
    class Recording:
        def __init__(self, name, label, meta):
            self.meta = meta

        def attach(self, *args, **kwargs):
            pass

        def detach(self):
            pass

        def ticks(self):
            return 1

        def run(self):
            return SimpleNamespace(read_q=[1], frame_px=[1])

    live = live_stub()
    stops = stops_for(live)
    clock = SimpleNamespace(
        now=lambda: 0.0, sleep=lambda _: setattr(stops, "epoch", 1) if stop_at == "sampling" else None
    )
    session = session_stub(
        clock=clock,
        runner=runner_stub(sensor=object()),
        host=host_stub(),
        ball=None,
        status=lambda: Status(np.zeros(6), np.zeros(6), state="off"),
    )
    live.session = session
    live.stops = stops
    monkeypatch.setattr(realrecord, "ServedRecording", Recording)
    monkeypatch.setattr(realrecord, "camera_of", lambda _: None)
    monkeypatch.setattr(
        calmarks, "homing_doc", lambda *_: (setattr(stops, "epoch", 1), {})[1] if stop_at == "document" else {}
    )
    written = []
    monkeypatch.setattr(calhoming, "write_run", lambda *args: written.append(args))
    with pytest.raises(ValueError, match="Stop came"):
        calhoming.homing(live, None, {}, realrecord.capture_homing)
    assert written == [] and live.recs.session_rec is None
