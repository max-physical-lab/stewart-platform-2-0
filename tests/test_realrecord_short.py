"""A recording with no sample period is no file, whatever kind it is (a session's, a script's or a trial's): runfiles.save_soon, the one owner
of saving a recording, says it to the page and writes nothing. No sample period = fewer than two ticks, or two ticks at one host time. Before
this rule the script's save ran anyway: the tape was written and the export raised `ValueError: cannot convert float NaN to integer` (the
median of no tick intervals, rounded in tape_export.script_document; #554)."""

from __future__ import annotations

import concurrent.futures
import time
from types import SimpleNamespace

import numpy as np
import pytest

from core import paths
from host.base.refused import Refused
from host.cal.calhist import LockBusy, flock
from host.client.api import Client
from host.served import realrecord, runfiles
from host.served.livestate import RecordingState
from tests.livestub import host_stub


class _Live:
    """The part of the served machine save_soon touches: the names being saved and the page's output."""

    def __init__(self) -> None:
        self.recs = RecordingState()
        self.out: list[dict] = []
        self.rig_kind = "platform"

    def _out(self, msg: dict) -> None:
        self.out.append(msg)


class _Worker:
    """The run-files worker, answering at once with the made files' summary."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def call(self, name: str, *args) -> concurrent.futures.Future:
        self.calls.append(name)
        self.meta = args[4]
        f: concurrent.futures.Future = concurrent.futures.Future()
        f.set_result({"name": args[2], "path": "made.json", "samples": 2})
        return f

    def retire(self) -> None:
        try:
            with flock(paths.state_dir() / "export.lock", 0.05, "a probe"):
                self.calls.append("retire, lock free")
        except LockBusy:
            self.calls.append("retire, lock held")


def _recording(ticks: list[float]) -> realrecord.ServedRecording:
    """A script recording of a real-named machine that tapped one tick at each host time of `ticks` (the tap's own wrappers, as attach installs them)."""
    host = host_stub()
    machine = SimpleNamespace(msg=None, link=None, has_firmware=False)
    rec = realrecord.ServedRecording("short554", "short", {"kind": "script", "machine": "real:/dev/x"})
    rec.attach(host, machine)
    for t in ticks:
        host.tick(
            t, SimpleNamespace(t=np.full(6, t), q=np.full(6, 0.1))
        )  # (a status: six per leg, as the Recorder's stamp column takes them)
    return rec


def _wait_for_output(live: _Live, timeout: float = 120.0) -> None:
    """Until the page has been told the outcome: a refusal at once, a save when its child answers (`ended` comes before it)."""
    deadline = time.monotonic() + timeout
    while not any(m["type"] != "ended" for m in live.out) and time.monotonic() < deadline:
        time.sleep(0.05)


def _heard(live) -> Client:
    """A client that has heard what the hub said to its page (no socket)."""
    c = Client.offline()
    for m in live.out:
        c.hear(m)
    return c


@pytest.mark.parametrize("ticks", [[], [0.5], [0.5, 0.5]], ids=["no-tick", "one-tick", "two-ticks-at-one-time"])
def test_a_recording_with_no_sample_period_is_refused_and_nothing_is_written(tmp_path, monkeypatch, ticks):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(realrecord.tape, "calibration_identity", lambda: {"calibration_sha": "x"})
    live = _Live()
    runfiles.save_soon(live, _recording(ticks), "stopped")
    _wait_for_output(live)
    assert [m["type"] for m in live.out] == ["error"], live.out
    assert "fewer than two ticks" in live.out[0]["message"] and "nothing written" in live.out[0]["message"], live.out
    assert not live.recs.saving
    with pytest.raises(
        Refused, match="fewer than two ticks"
    ):  # (the client's wait ends with the hub's words at once, #890)
        _heard(live).wait_recorded("short554", 1.0)
    assert not any(tmp_path.rglob("*.gz")) and not any(tmp_path.rglob("*.json")), "a tape or a document was written"


def test_a_recording_with_two_ticks_at_distinct_times_is_saved(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(realrecord.tape, "calibration_identity", lambda: {"calibration_sha": "x"})
    worker = _Worker()
    monkeypatch.setattr(runfiles, "runfiles_worker", lambda: worker)
    live = _Live()
    runfiles.save_soon(live, _recording([0.5, 0.505]), "stopped")
    _wait_for_output(live)
    assert worker.calls == ["make", "retire, lock held"]  # the child is gone before the next export may start
    assert (
        worker.meta["rig"] == "platform"
    )  # the hub's rig goes into the tape, not an environment variable read in the child (#861)
    assert live.out == [
        {"type": "ended", "name": "short554", "ended": "stopped"},  # told before the file is made
        {"type": "recorded", "name": "short554", "path": "made.json", "samples": 2, "ended": "stopped"},
    ], live.out
    assert _heard(live).wait_recorded("short554", 1.0)["path"] == "made.json"
    assert not live.recs.saving


def test_a_save_waits_for_the_export_in_progress(tmp_path, monkeypatch):
    """The two hubs share the state folder: one writer child at a time on the machine (#621)."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(realrecord.tape, "calibration_identity", lambda: {"calibration_sha": "x"})
    worker = _Worker()
    monkeypatch.setattr(runfiles, "runfiles_worker", lambda: worker)
    live = _Live()
    with flock(tmp_path / "export.lock", 1.0, "the other hub"):
        runfiles.save_soon(live, _recording([0.5, 0.505]), "stopped")
        time.sleep(0.2)
        assert worker.calls == [] and live.recs.saving == {"short554"}
        assert [m["type"] for m in live.out] == ["ended"]
    _wait_for_output(live)
    assert worker.calls == ["make", "retire, lock held"] and [m["type"] for m in live.out] == ["ended", "recorded"], (
        live.out
    )


def test_a_lock_held_too_long_does_not_lose_the_recording(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(realrecord.tape, "calibration_identity", lambda: {"calibration_sha": "x"})
    monkeypatch.setattr(runfiles, "EXPORT_WAIT_S", 0.05)
    worker = _Worker()
    monkeypatch.setattr(runfiles, "runfiles_worker", lambda: worker)
    live = _Live()
    with flock(tmp_path / "export.lock", 1.0, "a stuck export"):
        runfiles.save_soon(live, _recording([0.5, 0.505]), "stopped")
        _wait_for_output(live)
        assert worker.calls == ["make", "retire, lock held"] and [m["type"] for m in live.out] == [
            "ended",
            "recorded",
        ], live.out  # (held by the stuck one)


def test_the_shutdown_waits_for_a_run_export_in_flight():
    """A recording is not a daemon's to lose: the hub's end joins the export threads (a deploy restarts the hub; a save may be waiting behind
    the other hub's export for up to EXPORT_WAIT_S)."""
    import threading

    done = threading.Event()
    t = threading.Thread(target=lambda: (time.sleep(0.3), done.set()), daemon=True)
    t.start()
    runfiles.join_saves(SimpleNamespace(recs=RecordingState(savers=[t])))
    assert done.is_set()
