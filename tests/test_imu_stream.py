"""#423: a recording starts the ESP's IMU stream when none runs, its tape holds the samples without anyone calling imurec, and it restores the
stream at its end (host/served/recimu.py). The ESP is the emulated one (host/emu/espwire.py: its answers and its samples); the link's send is
the G474's REPLY, delayed, so the test shows the tick's lock is not held over it: attach and detach return before the answer comes."""

import threading
import time
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.emu import espwire as E
from host.machine import espaux
from host.machine.espaux import Heard
from host.served import realrecord, recimu
from host.tapes import imutape, tape
from host.tapes.runlog import Health, RunLog
from host.tapes.tapeout import SCRIPT_CHANNELS, write_run
from tests.manualclock import ManualClock
from tests.livestub import host_stub

REPLY_S = 0.3  # the G474's REPLY for a line the link queued (the send waits this long)
CFG, CFG_OK = (
    "imu cfg 1 1 3",
    "ok imu accel=4g gyro=500dps dlpf=3",
)  # the ranges a recording sets (#490) and the ESP's answer


class _Meter:
    def reset(self, *a):
        pass

    def local(self, *a):
        return float("nan")

    def heard(self, *a, **k):
        pass


def _esp():
    """An emulated ESP with no stream on: its samples at rest on gravity; the link it is heard through; the machine a recording attaches to."""
    clock = ManualClock(10.0)
    pose = np.zeros(6)
    p = SimpleNamespace(t=clock.t, plant=SimpleNamespace(pose=lambda: pose))
    wire = E.EspWire(SimpleNamespace(world=SimpleNamespace(p=p)), axes=np.eye(3), lever=np.array([10.0, 0.0, 5.0]))
    heard = Heard(_Meter())
    link = SimpleNamespace(on_aux=heard, clock=clock, log=SimpleNamespace(add=lambda *a, **k: None))
    machine = SimpleNamespace(msg=None, link=link, has_firmware=False, health=lambda: [])
    return SimpleNamespace(clock=clock, wire=wire, heard=heard, link=link, machine=machine, p=p)


def _send(esp, sent: list, delay: float = REPLY_S, fail: Exception | None = None):
    """espaux.send as the link does it: the line answered by the emulated ESP, after `delay` (the REPLY), its answer heard on the AUX tap."""

    def send(link, text, wait):
        sent.append(text)
        time.sleep(delay)
        if fail is not None:
            raise fail
        ans = esp.wire.answer(text)
        esp.heard(esp.clock.now(), SimpleNamespace(seq=len(sent), text=ans), 0)
        return {"sent": text, "lines": [{"t": 0.0, "seq": len(sent), "text": ans}], "lost": 0}

    return send


def _stream(esp, t0: float, secs: float) -> int:
    """The ESP's own loop while its stream is on: a sample at each 5 ms it is rated for (and a heartbeat every 20 ms); the samples heard."""
    n, seq = 0, 1000
    for k in range(int(secs * 200)):
        t = t0 + k / 200
        esp.clock.t, esp.p.t = t, t
        if k % 4 == 0:
            seq += 1
            esp.heard(t, SimpleNamespace(seq=seq, text=f"ESP,{seq},{int(t * 1000)}"), 0)
        if esp.wire.rate:
            seq += 1
            esp.heard(t, SimpleNamespace(seq=seq, text=esp.wire.sample(t)), 0)
            n += 1
    return n


def _tape(path, rec, machine: str) -> Any:
    """The recording's tape as the certify worker writes it (aux events, the header's meta carrying imu_stream)."""
    events = [*rec.events, *({"t": t, "kind": "aux", "seq": q, "text": x} for t, q, x in rec.aux)]
    t = 10.0 + np.arange(200) / 200
    z = np.zeros((len(t), 6))
    run = RunLog(t, z, z, z + t[:, None], np.zeros(len(t)), z, np.zeros(0), [], health=Health.absent())
    hdr = tape.header(
        "script",
        channels=SCRIPT_CHANNELS,
        machine=machine,
        scale=None,
        hz=200.0,
        fw=None,
        cfg=None,
        calibration_sha="cafe",
        name="imu",
        label="imu",
        meta=realrecord.json_safe({k: v for k, v in rec.meta.items() if k not in realrecord.TAPE_OWNED}),
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    return write_run(path, hdr, run, trim=None, loop=None, ended="done", events=events)


def _setup(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(tape, "calibration_identity", lambda: {"calibration_sha": "cafe"})


def test_a_recording_starts_the_stream_off_the_tick_and_its_tape_holds_the_samples(monkeypatch, tmp_path):
    """No stream runs: the recording's attach starts one at 200 Hz (the answer is the ESP's, after its REPLY), its samples go into the tape, and its
    detach turns it off again. attach and detach return before the REPLY: the tick's lock (held over them) is not waited on for the ESP."""
    _setup(monkeypatch, tmp_path)
    esp, sent = _esp(), []
    monkeypatch.setattr(espaux, "send", _send(esp, sent))
    rec = realrecord.ServedRecording("imu-start", "imu", {"kind": "script", "machine": "real:/dev/x"})
    runner_lock = threading.Lock()
    t0 = time.monotonic()
    with runner_lock:  # (the record verbs attach under the tick's lock: host/served/realmodes.py, realsessionrec.py)
        rec.attach(host_stub(), cast(Any, esp.machine))
    assert time.monotonic() - t0 < REPLY_S / 2, "attach waited on the ESP's answer under the tick's lock"
    cast(Any, rec.imu).starter.join()  # (the start's answer, for the sample loop below: a test's wait, not the tick's)
    assert rec.meta["imu_stream"] == {"was": "off", "started": True, "cfg": CFG_OK, "answer": "ok imu rate=200"}
    n = _stream(esp, 10.0, 1.0)
    t1 = time.monotonic()
    rec.detach()
    assert time.monotonic() - t1 < REPLY_S / 2, "detach waited on the ESP's answer"
    cast(Any, rec.imu).settle()
    assert sent == [CFG, "imu 200", "imu 0"] and esp.wire.rate == 0  # the stream is off again after the recording
    assert rec.meta["imu_stream"]["stopped"] is True
    path = _tape(tmp_path / "tapes" / "imu-start.tape.mcap", rec, "real:/dev/x")
    back = imutape.read(path)
    assert len(back) == n > 0 and not back.simulated
    assert (
        np.abs(back.f[:, 2] - 1.0).max() < 0.01 and not back.assumed
    )  # gravity on z: read at the ranges the recording set and holds


def test_a_stream_that_is_on_is_left_on(monkeypatch, tmp_path):
    """A campaign's stream (imurec: it sets its ranges first) is running: the recording sends nothing, and its end turns nothing off."""
    _setup(monkeypatch, tmp_path)
    esp, sent = _esp(), []
    monkeypatch.setattr(espaux, "send", _send(esp, sent))
    esp.heard(9.0, SimpleNamespace(seq=1, text=esp.wire.answer(CFG)), 0)
    esp.wire.answer("imu 200")  # (the campaign's own stream)
    _stream(esp, 9.0, 0.2)  # samples heard just now
    esp.clock.t = 9.2
    rec = realrecord.ServedRecording("imu-on", "imu", {"kind": "script", "machine": "real:/dev/x"})
    rec.attach(host_stub(), cast(Any, esp.machine))
    rec.detach()
    cast(Any, rec.imu).settle()
    assert rec.meta["imu_stream"] == {"was": "on", "started": False}
    assert sent == [] and esp.wire.rate == 200


def test_a_stream_on_whose_ranges_were_never_heard_is_told_them_and_left_on(monkeypatch, tmp_path):
    """The stream outlived the hub that started it: no answer was heard, so the recording says the ranges (the tape then holds them) and leaves
    the stream as it was. A reboot of the ESP forgets what was heard: it is at its reset ranges again (#490)."""
    _setup(monkeypatch, tmp_path)
    esp, sent = _esp(), []
    monkeypatch.setattr(espaux, "send", _send(esp, sent))
    esp.wire.answer("imu 200")
    _stream(esp, 9.0, 0.2)
    esp.clock.t = 9.2
    rec = realrecord.ServedRecording("imu-unheard", "imu", {"kind": "script", "machine": "real:/dev/x"})
    rec.attach(host_stub(), cast(Any, esp.machine))
    cast(Any, rec.imu).starter.join()
    rec.detach()
    cast(Any, rec.imu).settle()
    assert (
        sent == [CFG]
        and esp.wire.rate == 200
        and rec.meta["imu_stream"] == {"was": "on", "started": False, "cfg": CFG_OK}
    )
    assert [x for _, _, x in rec.aux] == [CFG_OK] and esp.heard.cfg == CFG_OK
    esp.heard(9.5, SimpleNamespace(seq=9, text="boot"), 0)
    assert esp.heard.cfg is None


def test_a_refused_start_records_with_no_samples_and_says_why(monkeypatch, tmp_path):
    """The link refuses the line (no room, not sent): the recording goes on, its meta says so, and nothing is turned off at its end."""
    _setup(monkeypatch, tmp_path)
    esp, sent = _esp(), []
    monkeypatch.setattr(espaux, "send", _send(esp, sent, fail=espaux.Full("esp: transmit buffer is full")))
    rec = realrecord.ServedRecording("imu-refused", "imu", {"kind": "script", "machine": "real:/dev/x"})
    rec.attach(host_stub(), cast(Any, esp.machine))
    cast(Any, rec.imu).settle()
    assert esp.heard.share.n == 0  # (#1698: the refused start holds no share, before detach ever stops it)
    rec.detach()
    cast(Any, rec.imu).settle()
    assert (
        rec.meta["imu_stream"]["refused"].startswith("esp: transmit buffer is full")
        and "cfg_refused" in rec.meta["imu_stream"]
    )
    assert "started" in rec.meta["imu_stream"] and not rec.meta["imu_stream"]["started"]
    assert sent == [CFG, "imu 200"]  # (no `imu 0`: nothing was started)
    assert esp.heard.share.n == 0


def test_a_machine_with_no_esp_link_starts_nothing(monkeypatch, tmp_path):
    """The in-process simulator has no link (machine.link None): no stream to start, and the meta says nothing about one."""
    _setup(monkeypatch, tmp_path)
    sent: list = []
    monkeypatch.setattr(espaux, "send", _send(_esp(), sent))
    rec = realrecord.ServedRecording("imu-none", "imu", {"kind": "script", "machine": "emu"})
    rec.attach(host_stub(), cast(Any, SimpleNamespace(msg=None, link=None, has_firmware=False, health=lambda: [])))
    rec.detach()
    assert "imu_stream" not in rec.meta and sent == []


@pytest.mark.timing  # a latency claim: attach does not wait for the tilt watch's gate on the tick (a speed)
def test_a_recording_that_begins_inside_a_tilt_watch_read_starts_the_stream_after_it(monkeypatch, tmp_path):
    """#541: the tilt watch's gravity read holds the stream's gate. A recording attaching meanwhile does not block the tick, reads the stream
    as off (it is the tilt watch's), and starts its own once the tilt watch is done, so the tilt watch's `imu 0` cannot land after the start."""
    _setup(monkeypatch, tmp_path)
    esp, sent = _esp(), []
    monkeypatch.setattr(espaux, "send", _send(esp, sent, delay=0.01))
    gate = cast(Any, esp.heard).gate
    gate.acquire()  # (the tilt watch's read in progress)
    rec = realrecord.ServedRecording("imu-gate", "imu", {"kind": "script", "machine": "real:/dev/x"})
    t0 = time.monotonic()
    rec.attach(host_stub(), cast(Any, esp.machine))
    assert time.monotonic() - t0 < 0.2, "attach waited for the tilt watch's gate on the tick"
    time.sleep(0.1)
    assert sent == [], "the start went in while the tilt watch held the stream"
    gate.release()  # (the tilt watch's read ends: its `imu 0` is already sent)
    cast(Any, rec.imu).starter.join(2.0)
    assert sent == [CFG, "imu 200"] and rec.meta["imu_stream"]["started"] is True
    assert gate.acquire(blocking=False), "the gate was not given back after the start"
    gate.release()
    rec.detach()
    cast(Any, rec.imu).settle()


def _started(esp, sent, name: str) -> Any:
    """A recording that turned the stream on, its start answered and samples heard (the stream is a recording's)."""
    rec = realrecord.ServedRecording(name, "imu", {"kind": "session", "machine": "real:/dev/x"})
    rec.attach(host_stub(), cast(Any, esp.machine))
    cast(Any, rec.imu).starter.join()
    _stream(esp, esp.clock.t, 0.2)
    assert sent[-1] == "imu 200" and esp.wire.rate == 200
    return rec


def test_a_recording_that_takes_over_with_no_tick_between_keeps_the_stream_on_and_the_last_one_out_turns_it_off(
    monkeypatch, tmp_path
):
    """#1004: the automatic recording's next segment, or the explicit one it gives the tap to, attaches under the same lock as the last one
    detaches (host/served/realsessionrec.py handover pins the stream over it): nothing is sent between them, the stream stays on, the one
    that follows says it shares it, and the last one out turns it off."""
    _setup(monkeypatch, tmp_path)
    esp, sent = _esp(), []
    monkeypatch.setattr(espaux, "send", _send(esp, sent))
    a = _started(esp, sent, "imu-a")
    b = realrecord.ServedRecording("imu-b", "imu", {"kind": "session", "machine": "real:/dev/x"})
    with recimu.pinned(esp.machine):  # (the hand-over: the runner's lock is held over these two)
        a.detach()
        b.attach(host_stub(), cast(Any, esp.machine))
    cast(Any, a.imu).settle()
    time.sleep(REPLY_S)  # (a stop, had one been sent, would have been answered by now)
    assert sent == [CFG, "imu 200"] and esp.wire.rate == 200, "the stream was turned off between two recordings"
    assert (
        b.meta["imu_stream"] == {"was": "on", "started": False, "shared": True}
        and "stopped" not in a.meta["imu_stream"]
    )
    b.detach()
    cast(Any, b.imu).settle()
    assert sent == [CFG, "imu 200", "imu 0"] and esp.wire.rate == 0 and b.meta["imu_stream"]["stopped"] is True


def test_a_stop_waiting_for_the_gate_looks_again_and_leaves_the_stream_to_a_recording_that_began(monkeypatch, tmp_path):
    """The last one out's stop waits for the stream's gate (a tilt watch reading): a recording that attaches meanwhile shares the stream, and
    the stop, once it has the gate, sends nothing."""
    _setup(monkeypatch, tmp_path)
    esp, sent = _esp(), []
    monkeypatch.setattr(espaux, "send", _send(esp, sent, delay=0.01))
    a = _started(esp, sent, "imu-a")
    gate = cast(Any, esp.heard).gate
    gate.acquire()  # (a tilt watch's read in progress)
    a.detach()  # (its stop waits for the gate)
    b = realrecord.ServedRecording("imu-b", "imu", {"kind": "session", "machine": "real:/dev/x"})
    b.attach(host_stub(), cast(Any, esp.machine))
    gate.release()
    cast(Any, a.imu).settle()
    assert sent == [CFG, "imu 200"] and esp.wire.rate == 200 and b.meta["imu_stream"]["shared"] is True
    b.detach()
    cast(Any, b.imu).settle()
    assert sent[-1] == "imu 0" and esp.wire.rate == 0


def test_a_recording_that_begins_while_the_stop_is_sent_turns_the_stream_on_again_after_it(monkeypatch, tmp_path):
    """The stop is on the wire when the next recording attaches (a script's recording ended at its hold, the automatic one begins a
    watchdog pass later): the new one's start waits for the stop's answer and then turns the stream on again; it is the new one's to stop."""
    _setup(monkeypatch, tmp_path)
    esp, sent = _esp(), []
    monkeypatch.setattr(espaux, "send", _send(esp, sent))
    a = _started(esp, sent, "imu-a")
    a.detach()
    deadline = time.monotonic() + 5.0
    while sent[-1] != "imu 0":  # (the stop is being sent: its REPLY takes REPLY_S)
        assert time.monotonic() < deadline, "no stop was sent"
        time.sleep(0.005)
    b = realrecord.ServedRecording("imu-b", "imu", {"kind": "session", "machine": "real:/dev/x"})
    b.attach(host_stub(), cast(Any, esp.machine))
    cast(Any, a.imu).settle()
    cast(Any, b.imu).starter.join(5.0)
    assert sent == [CFG, "imu 200", "imu 0", CFG, "imu 200"] and esp.wire.rate == 200
    assert a.meta["imu_stream"]["stopped"] is True and b.meta["imu_stream"]["started"] is True
    b.detach()
    cast(Any, b.imu).settle()
    assert sent[-1] == "imu 0" and esp.wire.rate == 0


def test_a_recording_that_begins_just_after_another_ended_starts_the_stream_again(monkeypatch, tmp_path):
    """#1069 (REAL 12-14): an explicit recording ended (its `imu 0` answered) and the watchdog's automatic one took over at once. The stream's last
    samples were heard a moment ago, so it read as someone else's, still on: the automatic recording started none (52 s, 0 IMU rows). The ESP's own answer
    (`ok imu rate=0`) says it is off: the next recording starts it."""
    _setup(monkeypatch, tmp_path)
    esp, sent = _esp(), []
    monkeypatch.setattr(espaux, "send", _send(esp, sent, delay=0.0))
    first = realrecord.ServedRecording("tour", "imu", {"kind": "script", "machine": "real:/dev/x"})
    first.attach(host_stub(), cast(Any, esp.machine))
    cast(Any, first.imu).starter.join()
    _stream(esp, 10.0, 1.0)
    first.detach()
    cast(Any, first.imu).settle()
    assert (
        sent == [CFG, "imu 200", "imu 0"] and esp.wire.rate == 0 and espaux.streaming(esp.machine) is False
    )  # (the answer heard: off, whatever the tail says)
    auto = realrecord.ServedRecording("auto", "imu", {"kind": "session", "machine": "real:/dev/x"})
    auto.attach(host_stub(), cast(Any, esp.machine))  # (at once: the clock has not moved since the last sample)
    cast(Any, auto.imu).starter.join()
    assert auto.meta["imu_stream"]["started"] is True and sent[3:] == [CFG, "imu 200"] and esp.wire.rate == 200
    assert _stream(esp, 11.5, 0.5) > 0  # (and its samples come)
    auto.detach()
    cast(Any, auto.imu).settle()
    assert sent[-1] == "imu 0" and esp.wire.rate == 0
