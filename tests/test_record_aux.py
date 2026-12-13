"""#423 step 1: a recording keeps the ESP's AUX lines (the plate IMU's raw samples, its range answers) as the link files them, and its tape
carries them as `aux` events with the ranges in force at the start (meta.imu_cfg); bounded by AUX_MAX, whose memory is measured here."""

import sys
from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from host.machine import realesp
from host.machine.realesp import Heard
from host.served import realrecord
from host.tapes import lineio, tape


class _Meter:
    def reset(self, *a):
        pass

    def local(self, *a):
        return float("nan")

    def heard(self, *a, **k):
        pass


def _line(seq: int, text: str):
    return SimpleNamespace(seq=seq, text=text)


def _host() -> SimpleNamespace:
    """A host double with its own `tick` and `frame` (instance attributes: the tap wraps them and its detach removes them, so each recording takes its own)."""
    return SimpleNamespace(
        tick=lambda t, st: np.zeros(6), frame=lambda f: None, setpoint=np.zeros(6), sync=SimpleNamespace(theta=0.0), t=10.0, trim=None, legs_geom=None
    )


def _recording(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(tape, "calibration_identity", lambda: {"calibration_sha": "cafe"})
    heard = Heard(_Meter())
    host = _host()
    # (the recording starts the ESP's stream: tests/test_imu_stream.py tests that)
    monkeypatch.setattr(realesp, "send", lambda link, text, wait=0.0: {"lines": []})
    machine = SimpleNamespace(msg=None, link=SimpleNamespace(on_aux=heard, clock=SimpleNamespace(now=lambda: 0.0)), has_firmware=False, health=lambda: [])
    return heard, host, machine, realrecord.ServedRecording("aux1", "aux test", {"kind": "script", "machine": "real"})


def test_the_lines_while_tapped_are_kept_with_the_ranges_in_force_and_none_after(monkeypatch, tmp_path):
    heard, host, machine, rec = _recording(monkeypatch, tmp_path)
    heard(9.0, _line(1, "ok imu accel=4g gyro=500dps dlpf=3"), 0)  # (before the recording: its ranges are kept, the line is not)
    heard(9.1, _line(2, "ok imu rate=200"), 0)  # (a rate answer is not the ranges)
    rec.attach(host, cast(Any, machine))
    assert rec.meta["imu_cfg"] == "ok imu accel=4g gyro=500dps dlpf=3" and heard.tap is not None
    heard(10.1, _line(2, "imu -123 456 16384 -12 34 -56 2345 1234567"), 0)
    heard(10.2, _line(3, "imu -120 450 16380 -10 30 -50 2345 1234667"), 0)
    rec.detach()
    heard(10.3, _line(4, "imu 0 0 0 0 0 0 0 1234767"), 0)  # (after: not kept)
    assert heard.tap is None and [x[1] for x in rec.aux] == [2, 3]


def test_the_tape_carries_them_as_aux_events_and_counts_them(monkeypatch, tmp_path):
    heard, host, machine, rec = _recording(monkeypatch, tmp_path)
    rec.attach(host, cast(Any, machine))
    for k in range(3):
        host.tick(10.0 + k * 1e-3, SimpleNamespace(t=np.zeros(6), q=np.zeros(6)))
        heard(10.0 + k * 1e-3, _line(k, f"imu {k} 0 16384 0 0 0 2345 {1234567 + k}"), 0)
    rec.detach()
    events = [*rec.events, *({"t": t, "kind": "aux", "seq": q, "text": x} for t, q, x in rec.aux)]
    from host.tapes.tapeout import write_run

    hdr = tape.header(
        "script",
        channels=realrecord.SCRIPT_CHANNELS,
        machine="real",
        scale=None,
        hz=800.0,
        fw=None,
        cfg=None,
        calibration_sha="cafe",
        name="aux1",
        label="x",
        meta={},
    )
    p = write_run(tmp_path / "aux1.tape.mcap", hdr, rec.run(), trim=None, loop=None, ended="done", events=events)
    lines = list(lineio.lines(p))
    aux = [x for x in lines if x.get("type") == "aux"]
    assert [a["seq"] for a in aux] == [0, 1, 2] and aux[1]["text"].startswith("imu 1 ") and abs(aux[2]["t"] - 10.002) < 1e-9
    end = lines[-1]
    assert end["kind"] == "end" and end["aux"] == 3 and end["log_events"] == 0


def test_past_aux_max_the_lines_are_counted_not_kept(monkeypatch, tmp_path):
    heard, host, machine, rec = _recording(monkeypatch, tmp_path)
    monkeypatch.setattr(realrecord, "AUX_MAX", 2)
    rec.attach(host, cast(Any, machine))
    for k in range(5):
        heard(10.0, _line(k, "imu 0 0 0 0 0 0 0 1234567"), 0)
    assert len(rec.aux) == 2 and rec.meta["aux_dropped"] == 3


def test_a_kept_line_costs_what_aux_bytes_says():
    """AUX_BYTES (the reserve AUX_MAX of them take, on top of TAP_BUDGET) is the measured size of one kept tuple, rounded up."""
    t = (1234.5678, 12345, "imu -12345 -12345 -12345 -12345 -12345 -12345 23456 1234567")  # (the longest an imu line is)
    size = sum(sys.getsizeof(x) for x in (t, *t)) + 8  # (and the list's pointer)
    assert size <= realrecord.AUX_BYTES <= 1.3 * size, size


def test_a_second_recording_is_refused_the_lines_and_never_unhooks_the_first(monkeypatch, tmp_path):
    """One recording holds the AUX tap: a second attach is refused (all or nothing: it leaves nothing behind), and an undo or detach clears
    the tap only when it is its own (review of 070341f0: a second's detach used to unhook the first)."""
    heard, host, machine, first = _recording(monkeypatch, tmp_path)
    first.attach(host, cast(Any, machine))
    second = realrecord.ServedRecording("aux2", "aux test", {"kind": "script", "machine": "real"})
    host2 = _host()
    try:
        second.attach(host2, cast(Any, machine))
        raise AssertionError("a second recording took the AUX tap")
    except RuntimeError as e:
        assert "another recording" in str(e)
    heard(10.1, _line(2, "imu 0 0 0 0 0 0 0 1234567"), 0)
    assert [x[1] for x in first.aux] == [2]  # (the tap is still the first's: it took the line the second's refusal left it)
    heard.tap = lambda now, m: None  # (a hook that is not this recording's: its detach leaves it)
    other = heard.tap
    first.detach()
    assert heard.tap is other
    heard.tap = None
    third = realrecord.ServedRecording("aux3", "aux test", {"kind": "script", "machine": "real"})
    third.attach(_host(), cast(Any, machine))
    assert heard.tap is not None
    third.detach()
    assert heard.tap is None  # (its own tap is cleared)


def test_the_heartbeat_is_not_kept_and_130_s_of_imu_fits_aux_max(monkeypatch, tmp_path):
    """The ESP beats every 20 ms (50 lines a second) beside the IMU's 200 Hz: a recording keeps the samples only. 130 s (the longest recording)
    is 26,000 IMU lines, AUX_MAX's budget; with the beats kept it was 32,500 and the last 10 s were dropped (#423)."""
    heard, host, machine, rec = _recording(monkeypatch, tmp_path)
    rec.attach(host, cast(Any, machine))
    n = 0
    for k in range(130 * 200):
        t = 10.0 + k / 200
        if k % 4 == 0:  # the beat, 50 a second
            n += 1
            heard(t, _line(n, f"ESP,{n},{int(t * 1000)}"), 0)
        n += 1
        heard(t, _line(n, f"imu 1 2 3 4 5 6 2345 {(1234567 + k) % 10_000_000:07d}"), 0)
    rec.detach()
    assert len(rec.aux) == 26_000 and rec.meta.get("aux_dropped", 0) == 0
    assert all(text.startswith("imu ") for _, _, text in rec.aux)
