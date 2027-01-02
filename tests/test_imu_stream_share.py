"""The plate IMU's stream as its readers see it (#1065): the daemon keeps it on, the tilt watch reads a window of it and sends nothing, and `esp send`
switches nothing. The ESP here is a real `espaux.Heard` on a link whose stream flows while link time passes: `espaux.flowing` and the listener are the
production ones."""

from __future__ import annotations

from kin.crank import ZERO
from host.session.policy import new_lease
import dataclasses
import json
from types import SimpleNamespace

import numpy as np
import pytest

from hwc.serve.refused import Refused
from host.cal import imucal
from host.calrun import tiltwatch
from host.sense import imumount as IM

from host.served import realcmd, realsense
from hwc.serve.machine.modes import Hold
from kin.crank import CrankIK
from tests.built import fresh_rig
from tests.espstub import Esp, sends_to
from tests.livestub import live_stub, real_live, resting_machine, session_stub


@pytest.fixture
def rig():
    r = fresh_rig()
    return CrankIK(r), dataclasses.replace(
        imucal.ideal(r), r_mm=np.zeros(3)
    )  # the lever arm is stored (the look needs it)


def counts_at(rig, q):
    """What the plate IMU reads (sensor counts) when the plate is at the crank pose `q`."""
    ik, cal = rig
    return np.round(np.linalg.inv(cal.A) @ imucal.plate_vertical(ik, cal.up, q) / IM.RANGE.g_per_count).astype(int)


def world(monkeypatch, rig, esp, q_reported, *, mode="idle", fault="", powered=False):
    """A session whose encoders read `q_reported` and whose machine talks to `esp`: (live, session, status, owed, held)."""
    ik, cal = rig
    status = SimpleNamespace(
        q=np.asarray(q_reported, float), state="stopped", drives=("on" if powered else "off",) * 6, fault=fault
    )
    machine = SimpleNamespace(
        status=lambda: status,
        link=esp,
        esp=esp.esp,
        zeros_unverified=None,
        lost=None,
        motor_supply=lambda: "on" if powered else "off",
    )
    session = SimpleNamespace(
        mode=mode,
        machine=machine,
        calib=SimpleNamespace(zero_error=np.zeros(6)),
        host=SimpleNamespace(ik=ik, cad=ik, mode=SimpleNamespace() if mode == "run" else Hold(ZERO, label=mode)),
    )
    held: list[str] = []
    live = live_stub(session=session, hold=held.append)
    stored = SimpleNamespace(read=lambda: {}, history=lambda: [])
    monkeypatch.setattr(tiltwatch, "store", lambda s: stored)
    monkeypatch.setattr(imucal, "of", lambda doc: cal)
    monkeypatch.setattr(imucal, "stale", lambda history: False)
    owed: list[str] = []

    def owe(s, why, hold=None):
        owed.append(why)
        s.machine.zeros_unverified = why
        if hold is not None:
            hold(why)

    monkeypatch.setattr(tiltwatch.zerocheck, "owe", owe)
    sends_to(monkeypatch, esp)
    return live, session, status, owed, held


def ten_degrees_off(rig):
    """The encoders read zero; the plate sits 10° of crank away: (encoder reads, the sensor's counts)."""
    q_plate = np.zeros(6)
    q_plate[0] = np.radians(10.0)
    return np.zeros(6), counts_at(rig, q_plate)


def test_the_tilt_watch_sees_a_slip_through_the_open_stream(monkeypatch, rig, tmp_path):
    """A slip (the plate 10° of crank from where the encoders read it) is doubted in CONFIRM_HOLDS looks through the stream that is on, and the stream
    is left as it was: nothing sent, still running."""
    q_enc, counts = ten_degrees_off(rig)
    esp = Esp(counts)
    esp.run_for(0.5)
    live, session, _, owed, held = world(monkeypatch, rig, esp, q_enc, powered=True)
    w = tiltwatch.TiltWatch(live, tmp_path)
    assert [w.sample() for _ in range(3)] == ["suspect", "suspect", "doubt"], w.last
    assert (
        len(owed) == 1 and "tilt watch" in owed[0] and len(held) == 1
    )  # (doubted once; powered: the plate holds where it is)
    assert esp.sent == []  # (a reader of the stream: no cfg, no rate, no stop)


def test_a_healthy_plate_reads_ok_through_the_open_stream(monkeypatch, rig, tmp_path):
    q = np.zeros(6)
    esp = Esp(counts_at(rig, q))
    esp.run_for(0.5)
    live, _, _, owed, held = world(monkeypatch, rig, esp, q)
    w = tiltwatch.TiltWatch(live, tmp_path)
    assert [w.sample() for _ in range(4)] == ["ok"] * 4 and owed == [] and held == []
    logged = [json.loads(ln) for ln in (tmp_path / tiltwatch.LOG).read_text().splitlines()]
    assert len(logged) == 4 and logged[0]["residual_deg"] < 0.1 and esp.sent == []


def test_a_window_is_refused_not_guessed_when_the_stream_is_not_in_the_ranges_the_reads_are_scaled_for(
    monkeypatch, rig, tmp_path
):
    """The samples are scaled by IM.RANGE: a stream running at other ranges is not read, and its ranges are not changed."""
    q = np.zeros(6)
    esp = Esp(counts_at(rig, q), cfg="ok imu accel=2g gyro=250dps dlpf=0")
    esp.run_for(0.5)
    live, *_ = world(monkeypatch, rig, esp, q)
    with pytest.raises(Refused, match="ranges"):
        tiltwatch.read_texts(live.session.machine)
    assert esp.sent == []


def test_a_stream_whose_ranges_were_never_heard_is_asked_once_and_read(monkeypatch, rig, tmp_path):
    """The daemon asks no more while the stream runs, so a look that only waited would skip for ever, and no motion be let through (consistency.py)."""
    q = np.zeros(6)
    esp = Esp(counts_at(rig, q), cfg=None)
    esp.run_for(0.5)
    live, *_ = world(monkeypatch, rig, esp, q)
    w = tiltwatch.TiltWatch(live, tmp_path)
    assert [w.sample(), w.sample()] == ["ok", "ok"], w.last
    assert esp.sent == [IM.RANGE.command]


def test_a_stream_that_ends_inside_the_window_gives_no_verdict(monkeypatch, rig, tmp_path):
    """The ESP restarts while the watch listens: the short window is refused, not judged."""
    q_enc, counts = ten_degrees_off(rig)
    esp = Esp(counts)
    esp.run_for(0.5)
    esp.dies_at = esp.t + 0.1  # (20 samples: under MIN_SAMPLES)
    live, _, _, owed, held = world(monkeypatch, rig, esp, q_enc)
    with pytest.raises(ValueError, match="IMU samples"):
        tiltwatch.TiltWatch(live, tmp_path).sample()
    assert owed == [] and held == []
    assert set(realsense.imu(live.session)) == {"why"}  # (nor does `sense` show the last sample as the present)


def test_a_refused_window_is_a_skipped_look_with_its_reason_not_an_error(monkeypatch, rig, tmp_path):
    """Review of #1065: `Refused` (a stream in other ranges) came out of the look as the watch's `error`, invisible in the skipped counts."""
    q = np.zeros(6)
    esp = Esp(counts_at(rig, q), cfg="ok imu accel=2g gyro=250dps dlpf=0")
    esp.run_for(0.5)
    live, *_ = world(monkeypatch, rig, esp, q)
    w = tiltwatch.TiltWatch(live, tmp_path)
    assert (
        w.sample() == tiltwatch.SKIPPED
        and w.last is not None
        and "ranges" in w.last["skipped"]
        and w.error is None
        and esp.sent == []
    )


def _esp_live(esp):
    """The live `realcmd.esp` reads (tests/livestub.py's factories): its session's machine; and its answers."""
    machine = resting_machine(link=esp, esp=esp.esp)
    out: list[dict] = []
    live = real_live(session_stub(machine=machine), out.append, new_lease())
    return live, out


@pytest.mark.parametrize(
    "text",
    [
        "imu 0",
        "imu 200",
        "imu 1",  # (the plain forms)
        "imu  0",
        " imu 0",
        "imu 0 ",
        "imu\t0",  # (whitespace: any amount, anywhere)
        "IMU 0",
        "Imu 200",  # (case)
        "imu -1",
        "imu +5",
        "imu -0",  # (signed: the ESP's %lu takes the sign)
        "imu 200Hz",
        "imu 0x10",  # (a non-digit tail: the ESP's %lu parses the leading digits and stops)
        "imu 0 junk",  # (extra words after the rate)
        "imu200",
        "imu0",
        "imu-1",  # (no space: the ESP's sscanf format space takes none)
    ],
)
def test_esp_send_refuses_to_switch_the_stream(monkeypatch, text):
    """#1686: `esp send` lets no client switch the stream (the gyro alarm reads it, and the
    daemon keeps it on): refused before anything reaches the ESP. Every form
    the ESP's own parse (`sscanf(c, "imu %lu", &hz)`) would switch on is refused, in any case
    and spacing — a digits-only match let `imu -1`, `imu 0 junk` and `IMU 0` through."""
    esp = Esp([0, 0, 8192])
    live, _ = _esp_live(esp)
    sends_to(monkeypatch, esp)
    with pytest.raises(ValueError, match="the daemon keeps"):
        realcmd.esp(live, 7, {"type": "esp", "action": "send", "text": text})
    assert esp.sent == []


@pytest.mark.parametrize(
    "text",
    ["imu", "imu id", "imu cfg 1 1 3", "imu rate 0123abcd", "imu avg 5", "imu abc", "ping"],
)
def test_esp_send_still_sends_a_non_stream_imu_line(monkeypatch, text):
    """The refusal is the stream switch only: a single sample, `imu id`, the ranges, a rate
    query, the oversample average and lines the ESP does not switch on go through."""
    esp = Esp([0, 0, 8192])
    live, out = _esp_live(esp)
    sends_to(monkeypatch, esp)
    realcmd.esp(live, 7, {"type": "esp", "action": "send", "text": text})
    assert out[-1]["ok"] and esp.sent == [text]
