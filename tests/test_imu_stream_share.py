"""The plate IMU's stream has many readers and one owner (#1065). A recording keeps the 200 Hz stream open for the whole powered time (#1004); the tilt
watch, the slip guard's IMU veto, the whole-turn judge and the slip flow read a window of it. They listen to a stream that is running and change
nothing about it (no `imu N`, no `imu 0`, no ranges); with none running they take the share's hold and give it back after, never a rate of their own.

The ESP here is a real `espaux.Heard` on a link whose stream flows while link time passes: `espaux.streaming`, the gate and the listener are the
production ones (the earlier tests stubbed `streaming`, which is how a stream that never closed went unseen)."""

from __future__ import annotations

import dataclasses
import json
import threading
from collections import deque
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.base.refused import Refused
from host.cal import imucal
from host.calrun import imuturn, imuwindow, restwindow, slipsolve, tiltwatch
from host.link import wire
from host.machine import espaux
from host.machine.machine import AuxLink
from host.sense import imumount as IM
from hwc.serve.lease import Lease
from host.served import driveimu, realcmd, recimu
from host.session import leasing
from host.session.basicmodes import Hold
from kin.crank import CrankIK
from tests.built import fresh_rig
from tests.livestub import host_stub, live_stub, real_live, resting_machine, session_stub

CFG = "ok imu accel=4g gyro=500dps dlpf=3"  # (what the ESP answers `imu cfg 1 1 3` with: IM.RANGE)


class _Meter:
    """The latency meter Heard files stamps in: none of it matters to the readers."""

    def reset(self, *a) -> None: ...

    def local(self, *a) -> float:
        return float("nan")

    def heard(self, *a, **k) -> float:
        return float("nan")


class Esp:
    """The link's AUX side (the AuxLink the daemon's machine exposes) with the real Heard on it, and the ESP behind it: its plate IMU stream flows at `rate` Hz while link time passes (the clock's
    `wall`, which `espaux.listen` waits on), `esp` answers a command as the ESP does and `sent` keeps what was sent."""

    def __init__(self, counts, *, stream: bool = True, rate: int = 200, cfg: str | None = CFG):
        self.cond = threading.Condition()
        self.aux_rx: deque = deque(maxlen=16384)
        self.t, self._next, self._seq = 100.0, 100.0, 0
        self.counts, self.rate, self.stream = counts, rate, stream
        self.query_supported = True
        self.dies_at: float | None = None  # link s the stream ends at (a recording's `imu 0`)
        self.sent: list[str] = []
        self.clock = SimpleNamespace(now=lambda: self.t, wall=self._pass)
        self.on_aux = espaux.Heard(_Meter())
        if cfg is not None:
            self.say(cfg)

    def stats_snapshot(self) -> dict:
        return {}

    def say(self, text: str) -> None:
        """A line from the ESP, filed as the link's reader does (host/rtclient/machine.py on_aux): into the buffer under the lock, then Heard."""
        self._seq = (self._seq + 1) & 0xFFFF
        m = wire.AuxLine(self._seq, text)
        with self.cond:
            self.aux_rx.append((self.t, m))
            self.cond.notify_all()
        self.on_aux(self.t, m, 0)

    def _pass(self, s: float) -> float:
        """`s` of link time pass, the stream's lines in them; nothing really waits."""
        end = self.t + s
        while self.stream and self._next <= end and (self.dies_at is None or self._next < self.dies_at):
            self.t = self._next
            x, y, z = self.counts
            self.say(f"imu {x} {y} {z} 0 0 0 0 {int((self.t % 100.0) * 1e5):07d}")
            self._next += 1.0 / self.rate
        self.t = end
        if not self.stream:
            self._next = end
        return 0.0

    def run_for(self, s: float) -> None:
        """The stream has been running for `s` (a recording's, already on)."""
        self._pass(s)

    def resume(self, s: float) -> None:
        """A stalled stream (`stream` false, nothing sent) comes back and runs for `s`."""
        self.stream, self._next = True, self.t
        self._pass(s)

    def esp(self, text: str, wait: float = 0.5) -> dict:
        """the machine's esp(): `text` to the ESP, its lines for up to `wait`."""
        self.sent.append(text)
        t0, w = self.t, text.split()
        if w[:2] == ["imu", "cfg"]:
            self.say(CFG)
        elif w[:2] == ["imu", "rate"] and len(w) == 3:
            self.say(
                f"ok imu rate={self.rate if self.stream else 0} query={w[2]}" if self.query_supported else "? imu rate"
            )
        elif w[0] == "imu" and len(w) == 2 and w[1].isdigit():
            self.stream, self._next = int(w[1]) > 0, self.t
            self.rate = int(w[1]) or self.rate
            self.say(f"ok imu rate={w[1]}")
        return {"lines": espaux.listen(cast(AuxLink, self), t0, wait), "lost": 0}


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
        zeros_injected=None,
        lost=None,
        motor_supply=lambda: "on" if powered else "off",
    )
    session = SimpleNamespace(
        mode=mode,
        machine=machine,
        calib=SimpleNamespace(zero_error=np.zeros(6)),
        host=SimpleNamespace(ik=ik, cad=ik, mode=SimpleNamespace() if mode == "run" else Hold(label=mode)),
    )
    held: list[str] = []
    live = live_stub(session=session, hold=held.append)
    stored = SimpleNamespace(read=lambda: {}, history=lambda: [])
    for mod in (tiltwatch, restwindow):
        monkeypatch.setattr(mod, "store", lambda s: stored)
    monkeypatch.setattr(imucal, "of", lambda doc: cal)
    monkeypatch.setattr(imucal, "stale", lambda history: False)
    owed: list[str] = []

    def owe(s, why, hold=None):
        owed.append(why)
        s.machine.zeros_unverified = why
        if hold is not None:
            hold(why)

    monkeypatch.setattr(tiltwatch.zerocheck, "owe", owe)
    sends_to(monkeypatch, esp)  # (the share starter's espaux.send goes to the fake ESP, as the machine's esp() does)
    return live, session, status, owed, held


def ten_degrees_off(rig):
    """The encoders read zero; the plate sits 10° of crank away: (encoder reads, the sensor's counts)."""
    q_plate = np.zeros(6)
    q_plate[0] = np.radians(10.0)
    return np.zeros(6), counts_at(rig, q_plate)


def test_the_tilt_watch_sees_a_slip_while_a_recording_keeps_the_stream_open(monkeypatch, rig, tmp_path):
    """#1065 on REAL: the auto-recording's stream was open for the whole powered time and the watch's five looks were all `skipped: stream`. A slip
    injected with the stream open (the plate 10° of crank from where the encoders read it) is doubted in CONFIRM_HOLDS looks, and the stream is
    left as it was: nothing sent, still running."""
    q_enc, counts = ten_degrees_off(rig)
    esp = Esp(counts)
    esp.run_for(0.5)  # (the recording's stream has been on)
    live, session, _, owed, held = world(monkeypatch, rig, esp, q_enc, powered=True)
    w = tiltwatch.TiltWatch(live, tmp_path)
    assert [w.sample() for _ in range(3)] == ["suspect", "suspect", "doubt"], w.last
    assert (
        len(owed) == 1 and "tilt watch" in owed[0] and len(held) == 1
    )  # (doubted once; powered: the plate holds where it is)
    assert esp.sent == [] and esp.stream  # (a reader of the stream: no cfg, no rate, no stop)


def test_a_healthy_plate_reads_ok_through_the_open_stream(monkeypatch, rig, tmp_path):
    q = np.zeros(6)
    esp = Esp(counts_at(rig, q))
    esp.run_for(0.5)
    live, _, _, owed, held = world(monkeypatch, rig, esp, q)
    w = tiltwatch.TiltWatch(live, tmp_path)
    assert [w.sample() for _ in range(4)] == ["ok"] * 4 and owed == [] and held == []
    logged = [json.loads(ln) for ln in (tmp_path / tiltwatch.LOG).read_text().splitlines()]
    assert len(logged) == 4 and logged[0]["residual_deg"] < 0.1 and esp.sent == [] and esp.stream


def test_with_no_stream_running_the_window_is_asked_for_and_stopped_after_as_before(monkeypatch, rig, tmp_path):
    q = np.zeros(6)
    esp = Esp(counts_at(rig, q), stream=False)
    live, _, _, owed, _ = world(monkeypatch, rig, esp, q)
    assert tiltwatch.TiltWatch(live, tmp_path).sample() == "ok" and owed == []
    assert esp.sent == [IM.RANGE.command, f"imu {imuwindow.STREAM_HZ}", "imu 0"] and not esp.stream


def test_the_busy_and_faulted_plate_and_the_missing_esp_are_still_not_read(monkeypatch, rig, tmp_path):
    q = np.zeros(6)
    for mode, fault, why in (("run", "", "busy: run"), ("idle", "x", "fault: x")):
        esp = Esp(counts_at(rig, q))
        esp.run_for(0.5)
        live, *_ = world(monkeypatch, rig, esp, q, mode=mode, fault=fault)
        w = tiltwatch.TiltWatch(live, tmp_path)
        assert w.sample() == tiltwatch.SKIPPED and w.last is not None and w.last["skipped"] == why and esp.sent == []
    esp = Esp(counts_at(rig, q))
    live, session, *_ = world(monkeypatch, rig, esp, q)
    session.machine.link = None
    assert restwindow.due(live, session.machine.status()) == "no ESP"


def test_a_recording_starting_the_stream_holds_the_gate_and_the_window_waits(monkeypatch, rig, tmp_path):
    """#541 stays: with no stream running yet, a held gate is a changeover in progress: the watch skips and turns nothing on under it."""
    q = np.zeros(6)
    esp = Esp(counts_at(rig, q), stream=False)
    live, *_ = world(monkeypatch, rig, esp, q)
    w = tiltwatch.TiltWatch(live, tmp_path)
    gate = espaux.stream_gate(live.session.machine)
    assert gate is not None
    gate.acquire()
    assert w.sample() == tiltwatch.SKIPPED and w.last is not None and w.last["skipped"] == "stream" and esp.sent == []
    gate.release()


def test_the_tail_of_a_stream_that_just_ended_is_not_listened_to_nor_asked_over(monkeypatch, rig, tmp_path):
    """A recording stopped 0.4 s ago: `streaming` still reads True (STREAM_LIVE_S) but nothing flows, and `imu N` over it would race the stop. The look
    is skipped as a stream's changeover, nothing sent; once the tail has passed the window is asked for again."""
    q = np.zeros(6)
    esp = Esp(counts_at(rig, q))
    esp.run_for(0.5)
    esp.stream = False
    esp.run_for(0.4)
    live, session, status, *_ = world(monkeypatch, rig, esp, q)
    assert espaux.streaming(session.machine) and not espaux.flowing(session.machine)
    w = tiltwatch.TiltWatch(live, tmp_path)
    assert w.sample() == tiltwatch.SKIPPED and w.last is not None and w.last["skipped"] == "stream" and esp.sent == []
    assert restwindow.gravity_window(session, status) == "stream" and esp.sent == []
    esp.run_for(espaux.STREAM_LIVE_S)
    assert w.sample() == "ok" and esp.sent == [IM.RANGE.command, f"imu {imuwindow.STREAM_HZ}", "imu 0"]


def test_a_window_is_refused_not_guessed_when_the_stream_is_not_in_the_ranges_the_reads_are_scaled_for(
    monkeypatch, rig, tmp_path
):
    """The samples are scaled by IM.RANGE: a stream running at other ranges (or none heard) is not read, and its ranges are not changed."""
    q = np.zeros(6)
    for cfg in ("ok imu accel=2g gyro=250dps dlpf=0", None):
        esp = Esp(counts_at(rig, q), cfg=cfg)
        esp.run_for(0.5)
        live, *_ = world(monkeypatch, rig, esp, q)
        with pytest.raises(Refused, match="ranges"):
            imuwindow.read_texts(live.session.machine)
        assert esp.sent == [] and esp.stream


def test_a_stream_that_ends_inside_the_window_gives_no_verdict(monkeypatch, rig, tmp_path):
    """A recording ends (its `imu 0`) while the watch listens: the short window is refused, not judged."""
    q_enc, counts = ten_degrees_off(rig)
    esp = Esp(counts)
    esp.run_for(0.5)
    esp.dies_at = esp.t + 0.1  # (20 samples: under MIN_SAMPLES)
    live, _, _, owed, held = world(monkeypatch, rig, esp, q_enc)
    with pytest.raises(ValueError, match="IMU samples"):
        tiltwatch.TiltWatch(live, tmp_path).sample()
    assert owed == [] and held == []


@pytest.mark.parametrize("mode", ["idle", "run", "move"])
def test_the_gravity_window_is_had_in_any_mode_with_the_stream_open_as_it_was_before_the_recording(
    monkeypatch, rig, mode
):
    """The whole-turn judge and the slip flow take a window wherever the plate is still; with a recording running they must still get it (no regression
    from before #1004 in any mode), and a plate that fits its reads reads level while one a crank off does not."""
    q = np.zeros(6)
    esp = Esp(counts_at(rig, q))
    esp.run_for(0.5)
    _, session, status, *_ = world(monkeypatch, rig, esp, q, mode=mode)
    fits = restwindow.rest_tilt(session)
    status.q = q + np.array([0, 0, np.radians(15.0), 0, 0, 0])
    off = restwindow.rest_tilt(session)
    assert fits is not None and off is not None and fits < 0.1 < slipsolve.CLEAN_DEG < off, (fits, off)
    got = restwindow.gravity_window(session, status)
    assert (
        isinstance(got, tuple) and esp.sent == [] and esp.stream
    )  # (a reader only: the recording's stream is untouched)


def test_the_rest_reader_does_not_stop_a_stream_a_recording_owns(monkeypatch, rig):
    """imuturn.rest ended with `imu 0`, which would end a recording's stream: it listens now."""
    q = np.zeros(6)
    esp = Esp(counts_at(rig, q))
    esp.run_for(0.5)
    live, session, *_ = world(monkeypatch, rig, esp, q)
    r = imuturn.rest(session.machine, rig[1])
    assert np.isclose(np.linalg.norm(r.f), 1.0) and esp.sent == [] and esp.stream
    esp2 = Esp(counts_at(rig, q), stream=False)
    sends_to(monkeypatch, esp2)
    imuturn.rest(SimpleNamespace(esp=esp2.esp, link=esp2), rig[1])
    assert (
        esp2.sent == [IM.RANGE.command, f"imu {imuwindow.STREAM_HZ}", "imu 0"] and not esp2.stream
    )  # (no stream running: asked for, stopped after)


def test_a_stream_a_recording_holds_is_never_taken_over_when_its_samples_stall(monkeypatch, rig, tmp_path):
    """Review of #1065: ownership was read from the heartbeat. A recording that holds the stream (its `Share`) and whose samples stall past STREAM_LIVE_S
    (a link hiccup, the ESP busy) read as no stream: the reader sent `imu cfg`, `imu 100` over the recording's 200 Hz and `imu 0` after, ending the
    recording's stream. The hold is the owner's word, not the samples: nothing is sent, the look is skipped as a stream's, and once the recording lets go
    (and the stream is off) the reader owns the changeover again."""
    q = np.zeros(6)
    esp = Esp(counts_at(rig, q))
    esp.run_for(0.5)
    share = recimu.share_of(esp.on_aux)
    share.n, share.ours = 1, True  # (a recording holds it, and turned it on)
    esp.stream = False  # the samples stall; the recording never sent `imu 0`
    esp.run_for(2 * espaux.STREAM_LIVE_S)
    live, session, status, *_ = world(monkeypatch, rig, esp, q)
    assert espaux.streaming(session.machine) is False  # (the samples alone say: none running)
    assert restwindow.due(live, status) == "stream"
    w = tiltwatch.TiltWatch(live, tmp_path)
    assert w.sample() == tiltwatch.SKIPPED and w.last is not None and w.last["skipped"] == "stream"
    assert restwindow.gravity_window(session, status) == "stream"
    with pytest.raises(Refused, match="holds the stream"):
        imuwindow.read_texts(session.machine)
    assert esp.sent == []  # (nothing: not the ranges, not a rate, not a stop)
    esp.resume(0.5)  # the recording's stream comes back: listened to, as ever
    assert w.sample() == "ok" and esp.sent == [] and esp.stream
    share.n, share.ours = 0, False  # the recording ended and stopped it
    esp.stream = False
    esp.run_for(2 * espaux.STREAM_LIVE_S)
    assert w.sample() == "ok" and esp.sent == [IM.RANGE.command, f"imu {imuwindow.STREAM_HZ}", "imu 0"]


def sends_to(monkeypatch, esp, refuse: str | None = None) -> None:
    """recimu's sends (espaux.send) go to `esp` as the machine's esp() do; `refuse`: a line the G474 has no room for."""

    def send(link, text, wait):
        if text == refuse:
            raise espaux.Full("esp: transmit buffer is full")
        return esp.esp(text, wait)

    monkeypatch.setattr(espaux, "send", send)


def test_observer_starts_and_shares_a_stream_without_recording(monkeypatch):
    esp = Esp([0, 0, 8192], stream=False)
    machine = resting_machine(link=esp, esp=esp.esp)
    sends_to(monkeypatch, esp)
    esp.esp("imu 0")
    esp.sent.clear()
    observer, reason = recimu.begin_observer(machine)
    assert reason is None and observer is not None
    observer.settle()
    assert observer.report["started"] and esp.stream
    texts, _ = imuwindow.read_texts(machine)
    assert sum(IM.parse(text, IM.RANGE) is not None for text in texts) >= imuwindow.MIN_SAMPLES
    assert "imu 0" not in esp.sent
    recorder = recimu.begin(machine)
    assert recorder is not None and recorder.report.get("shared")
    recorder.stop()
    recorder.settle()
    assert esp.stream and "imu 0" not in esp.sent
    observer.stop()
    observer.settle()
    assert esp.sent.count("imu 0") == 1 and not esp.stream


@pytest.mark.parametrize("rate,cfg", [(100, CFG), (200, None), (200, "ok imu accel=2g gyro=250dps dlpf=0")])
def test_observer_never_reconfigures_or_stops_a_foreign_stream(monkeypatch, rate, cfg):
    esp = Esp([0, 0, 8192], rate=rate, cfg=cfg)
    esp.say(f"ok imu rate={rate}")
    esp.run_for(0.1)
    esp.sent.clear()
    sends_to(monkeypatch, esp)
    observer, reason = recimu.begin_observer(SimpleNamespace(link=esp))
    assert observer is None and reason
    assert esp.sent == [] and esp.stream


def test_observer_can_listen_to_a_qualified_foreign_stream_without_stopping_it(monkeypatch):
    esp = Esp([0, 0, 8192])
    esp.say("ok imu rate=200")
    esp.run_for(0.1)
    sends_to(monkeypatch, esp)
    observer, reason = recimu.begin_observer(SimpleNamespace(link=esp))
    assert observer is not None and reason is None
    observer.stop()
    observer.settle()
    assert esp.stream and esp.sent == [] and esp.on_aux.share.n == 0


def test_observer_does_not_write_over_fresh_samples_after_a_stopped_answer(monkeypatch):
    esp = Esp([0, 0, 8192], stream=False)
    esp.esp("imu 0")
    esp.resume(0.1)
    esp.sent.clear()
    sends_to(monkeypatch, esp)
    observer, reason = recimu.begin_observer(SimpleNamespace(link=esp))
    assert observer is None and reason and esp.sent == [] and esp.stream


def test_observer_does_not_treat_unsupported_rate_query_as_stopped(monkeypatch):
    esp = Esp([0, 0, 8192], stream=False)
    esp.query_supported = False
    sends_to(monkeypatch, esp)
    observer, reason = recimu.begin_observer(SimpleNamespace(link=esp))
    assert observer is None and reason and len(esp.sent) == 1 and esp.sent[0].startswith("imu rate ")


def test_observer_rejects_a_rate_reply_for_another_query(monkeypatch):
    esp = Esp([0, 0, 8192], stream=False)
    sent = []
    monkeypatch.setattr(
        espaux,
        "send",
        lambda _link, text, wait: sent.append(text) or {"lines": [{"text": "ok imu rate=0 query=00000000"}]},
    )
    monkeypatch.setattr(recimu.secrets, "token_hex", lambda _: "12345678")
    observer, reason = recimu.begin_observer(SimpleNamespace(link=esp))
    assert observer is None and reason and sent == ["imu rate 12345678"]


def test_observer_does_not_take_over_a_foreign_stream_reported_running(monkeypatch):
    esp = Esp([0, 0, 8192], stream=False)
    sent = []

    def query(_link, text, wait):
        sent.append(text)
        return {"lines": [{"text": f"ok imu rate=100 query={text.split()[-1]}"}]}

    monkeypatch.setattr(espaux, "send", query)
    observer, reason = recimu.begin_observer(SimpleNamespace(link=esp))
    assert observer is None and reason and len(sent) == 1 and sent[0].startswith("imu rate ")


def test_observer_rejects_query_if_session_swaps_before_reply(monkeypatch):
    esp = Esp([0, 0, 8192], stream=False)
    current = [True]
    sent = []

    def query(_link, text, wait):
        sent.append(text)
        current[0] = False
        return {"lines": [{"text": f"ok imu rate=0 query={text.split()[-1]}"}]}

    monkeypatch.setattr(espaux, "send", query)
    observer, reason = recimu.begin_observer(SimpleNamespace(link=esp), current=lambda: current[0])
    assert observer is None and reason == "IMU session changed"
    assert len(sent) == 1 and sent[0].startswith("imu rate ") and esp.on_aux.share.n == 0


def test_observer_cancelled_during_configuration_never_starts_the_stream(monkeypatch):
    esp = Esp([0, 0, 8192], stream=False)
    config_started, finish = threading.Event(), threading.Event()
    allowed = [True]
    sent = []

    def send(_link, text, wait):
        sent.append(text)
        if text.startswith("imu rate "):
            return {"lines": [{"text": f"ok imu rate=0 query={text.split()[-1]}"}]}
        if text == IM.RANGE.command:
            config_started.set()
            assert finish.wait(2)
            return {"lines": [{"text": CFG}]}
        raise AssertionError(f"unexpected command {text}")

    monkeypatch.setattr(espaux, "send", send)
    observer, reason = recimu.begin_observer(SimpleNamespace(link=esp), start_allowed=lambda: allowed[0])
    assert observer is not None and reason is None and config_started.wait(2)
    allowed[0] = False
    finish.set()
    observer.settle()
    assert not observer.report["started"] and "imu 200" not in sent
    observer.stop()
    observer.settle()
    assert esp.on_aux.share.n == 0


def test_recorder_joining_an_observer_start_survives_observer_disable(monkeypatch):
    esp = Esp([0, 0, 8192], stream=False)
    machine = resting_machine(link=esp)
    config_started, finish = threading.Event(), threading.Event()
    allowed = [True]

    def send(_link, text, wait):
        if text == IM.RANGE.command:
            config_started.set()
            assert finish.wait(2)
        return esp.esp(text, wait)

    monkeypatch.setattr(espaux, "send", send)
    observer, reason = recimu.begin_observer(machine, start_allowed=lambda: allowed[0])
    assert observer is not None and reason is None and config_started.wait(2)
    recorder = recimu.begin(machine)
    assert recorder is not None
    allowed[0] = False
    observer.stop()
    finish.set()
    observer.settle()
    recorder.settle()
    try:
        assert esp.stream
    finally:
        recorder.stop()
        recorder.settle()
    assert not esp.stream and esp.on_aux.share.n == 0


def test_joined_recorder_cannot_start_an_observer_after_session_change(monkeypatch):
    esp = Esp([0, 0, 8192], stream=False)
    machine = resting_machine(link=esp)
    config_started, finish = threading.Event(), threading.Event()
    current = [True]

    def send(_link, text, wait):
        if text == IM.RANGE.command:
            config_started.set()
            assert finish.wait(2)
        return esp.esp(text, wait)

    monkeypatch.setattr(espaux, "send", send)
    observer, reason = recimu.begin_observer(machine, current=lambda: current[0])
    assert observer is not None and reason is None and config_started.wait(2)
    recorder = recimu.begin(machine)
    assert recorder is not None
    current[0] = False
    observer.stop()
    finish.set()
    observer.settle()
    recorder.settle()
    try:
        assert not esp.stream and "imu 200" not in esp.sent
    finally:
        recorder.stop()
        recorder.settle()


def test_samples_after_a_stop_overrule_a_stale_rate_of_0(monkeypatch, rig, tmp_path):
    """Pre-deploy review of a8996dbda (4): the ESP's answer to a later `imu N` was lost (ANSWER_S), so `rate` kept the 0 of the stop before it while
    samples flowed: the stream read as off, a reader would send `imu cfg`, `imu 100` and `imu 0` over it, and a recording took it for none running and
    sent `imu 0` at its end, ending someone else's stream. Samples past the stop's tail (espaux.STOP_TAIL_S) are a stream that runs."""
    q = np.zeros(6)
    esp = Esp(counts_at(rig, q), stream=False)
    esp.esp("imu 0")  # a stream stopped, its answer heard
    esp.run_for(1.0)
    esp.resume(0.5)  # turned on again by someone whose answer (`ok imu rate=200`) was lost
    esp.sent.clear()
    sends_to(monkeypatch, esp)
    live, session, *_ = world(monkeypatch, rig, esp, q)
    assert esp.on_aux.rate == 0  # (the stale answer)
    assert espaux.streaming(session.machine) is True and espaux.stream_state(session.machine) == espaux.FLOWING
    w = tiltwatch.TiltWatch(live, tmp_path)
    assert w.sample() == "ok" and esp.sent == []  # listened to, nothing sent over it
    rec = recimu.begin(session.machine)
    assert rec is not None and rec.report["was"] == "on" and rec.starter is None
    rec.stop()
    rec.settle()
    assert esp.sent == [] and esp.stream  # left on: not the recording's to stop


def test_a_stream_a_recording_found_running_is_not_taken_over_when_its_samples_stall(monkeypatch, rig, tmp_path):
    """Pre-deploy review of a8996dbda (5): the hold counted only a recording that turned the stream on (`Share.ours`). One that attached to a stream
    already running (someone else's) was no hold, so when the samples stalled past STREAM_LIVE_S a reader sent `imu cfg`, `imu 100` and `imu 0`, ending
    the stream that recording records: #1072 again. It holds until the stream is said to be off or it lets go. A recording whose start was refused holds
    no stream: the readers are not blinded for its length (the session's recording runs the whole powered time, #1004)."""
    q = np.zeros(6)
    esp = Esp(counts_at(rig, q))
    esp.run_for(0.5)  # a stream someone else turned on
    sends_to(monkeypatch, esp)
    live, session, *_ = world(monkeypatch, rig, esp, q)
    rec = recimu.begin(session.machine)
    assert rec is not None and rec.report["was"] == "on" and rec.starter is None
    esp.stream = False
    esp.run_for(2 * espaux.STREAM_LIVE_S)  # its samples stall
    assert espaux.streaming(session.machine) is False and espaux.stream_state(session.machine) == espaux.TAIL
    w = tiltwatch.TiltWatch(live, tmp_path)
    assert w.sample() == tiltwatch.SKIPPED and w.last is not None and w.last["skipped"] == "stream"
    with pytest.raises(Refused, match="holds the stream"):
        imuwindow.read_texts(session.machine)
    assert esp.sent == []
    esp.esp("imu 0")  # its owner stops it: nothing left to hold
    esp.run_for(2 * espaux.STREAM_LIVE_S)
    assert espaux.stream_state(session.machine) == espaux.OFF
    rec.stop()
    rec.settle()
    sends_to(monkeypatch, esp, refuse=f"imu {recimu.IMU_HZ}")
    esp.sent.clear()
    bad = recimu.begin(session.machine)  # a recording whose start the G474 has no room for
    assert bad is not None and bad.starter is not None
    bad.starter.join(5.0)
    assert bad.report["started"] is False and espaux.stream_state(session.machine) == espaux.OFF
    assert esp.on_aux.share.n == 0  # (#1698: the refused start gave its share back at once, not at its stop)
    sends_to(monkeypatch, esp)  # (the G474 has room again: the reader's own window takes the share and gives it back)
    assert w.sample() == "ok" and esp.sent[-3:] == [IM.RANGE.command, f"imu {imuwindow.STREAM_HZ}", "imu 0"]
    assert not esp.stream  # (the window, the last real holder out, turned it off at its give-back)
    bad.stop()
    bad.settle()
    assert esp.sent.count("imu 0") == 1 and esp.on_aux.share.n == 0  # (already given up: its stop sends nothing more)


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


def _host_word(power: str, enable_until: float | None = None):
    """The host's word on the machine (a real Host: tests/livestub.py host_stub), as the drive hold reads it."""
    return host_stub(power=power, enable_until=enable_until)


def test_the_drive_hold_starts_the_stream_with_no_recording_and_its_release_stops_it(monkeypatch):
    """#1673: an Enable holds the stream the way a recording starts it (the sensor's ranges, then `imu 200`), and the stream goes off when the drive
    gives it up with no recording holding it. One hold, however often it is taken."""
    esp = Esp([0, 0, 8192], stream=False)
    machine = resting_machine(link=esp, esp=esp.esp)
    sends_to(monkeypatch, esp)
    drive = driveimu.DriveHold()
    hold = drive.take(machine)
    assert hold is not None
    hold.settle()
    assert hold.report["started"] and esp.stream
    assert esp.sent == [IM.RANGE.command, f"imu {recimu.IMU_HZ}"]
    assert recimu.share_of(esp.on_aux).n == 1
    assert drive.take(machine) is None and recimu.share_of(esp.on_aux).n == 1
    assert drive.drop() is hold
    hold.settle()
    assert esp.sent[-1] == "imu 0" and not esp.stream
    assert recimu.share_of(esp.on_aux).n == 0


def test_a_recording_during_the_drive_shares_the_stream_and_the_last_one_out_turns_it_off(monkeypatch):
    """The drive and a recording each keep their own share of one stream: it stays on while either holds it, and the last one out turns it off."""
    esp = Esp([0, 0, 8192], stream=False)
    machine = resting_machine(link=esp, esp=esp.esp)
    sends_to(monkeypatch, esp)
    drive = driveimu.DriveHold()
    taken = drive.take(machine)
    assert taken is not None
    taken.settle()
    rec = recimu.begin(machine)
    assert rec is not None and rec.report.get("shared")
    rec.settle()
    assert esp.sent.count(f"imu {recimu.IMU_HZ}") == 1
    dropped = drive.drop()
    assert dropped is not None
    dropped.settle()
    assert esp.stream and "imu 0" not in esp.sent
    rec.stop()
    rec.settle()
    assert not esp.stream and esp.sent.count("imu 0") == 1


def test_a_drive_taken_during_a_recording_keeps_the_stream_until_it_gives_it_up(monkeypatch):
    """The other order: the recording started the stream, the drive shares it, the recording's end leaves it on, and the drive's release turns it off."""
    esp = Esp([0, 0, 8192], stream=False)
    machine = resting_machine(link=esp, esp=esp.esp)
    sends_to(monkeypatch, esp)
    rec = recimu.begin(machine)
    assert rec is not None
    rec.settle()
    assert rec.report["started"]
    drive = driveimu.DriveHold()
    hold = drive.take(machine)
    assert hold is not None
    hold.settle()
    assert hold.report.get("shared")
    rec.stop()
    rec.settle()
    assert esp.stream and "imu 0" not in esp.sent
    dropped = drive.drop()
    assert dropped is not None
    dropped.settle()
    assert not esp.stream and esp.sent.count("imu 0") == 1


def test_the_watch_gives_the_hold_up_only_once_the_host_no_longer_says_driven(monkeypatch):
    """A fault, a reboot or a lost link leaves `on` without a verb: the watch drops the hold then. Not while the machine is `on` or `enabling`, nor
    while an Enable the host took is inside its window (`enable_until` against the session clock). Past the window the deadline stays set on the
    served path (nothing clears it there), so the hold must go on the clock, not on the deadline's presence."""
    esp = Esp([0, 0, 8192], stream=False)
    machine = resting_machine(link=esp, esp=esp.esp)
    sends_to(monkeypatch, esp)
    drive = driveimu.DriveHold()
    hold = drive.take(machine)
    assert hold is not None
    hold.settle()
    assert drive.watch(_host_word("on"), esp.t) is None
    assert drive.watch(_host_word("enabling"), esp.t) is None
    assert drive.watch(_host_word("off", enable_until=esp.t + 2.0), esp.t) is None
    assert esp.stream
    given = drive.watch(_host_word("fault", enable_until=esp.t - 0.1), esp.t)
    assert given is not None and given is hold
    given.settle()
    assert not esp.stream and esp.sent[-1] == "imu 0"
    assert drive.watch(_host_word("fault"), esp.t) is None


def test_a_machine_with_no_esp_link_takes_no_hold():
    """The in-process simulator has no ESP: the drive holds nothing and nothing is sent."""
    drive = driveimu.DriveHold()
    assert drive.take(resting_machine(link=None)) is None
    assert drive.drop() is None
    assert drive.watch(_host_word("off"), 0.0) is None


def _esp_live(esp):
    """The live `realcmd.esp` reads (tests/livestub.py's factories): its session's machine, its lease, its answers."""
    machine = resting_machine(link=esp, esp=esp.esp)
    out: list[dict] = []
    live = real_live(session_stub(machine=machine), out.append, Lease())
    return live, machine, out


def test_a_client_hold_and_release_leaves_the_drives_stream_on(monkeypatch):
    """#1686: a client (imurec's campaign) holds the stream through the hub the way a recording
    does, never by a raw `imu N`: its release gives back only its own share, so the drive's hold
    keeps the stream on (the old raw `imu 0` through `esp send` turned it off under the drive,
    and the gyro alarm read blind with the drives still on)."""
    esp = Esp([0, 0, 8192], stream=False)
    live, machine, out = _esp_live(esp)
    sends_to(monkeypatch, esp)
    drive = driveimu.DriveHold()
    driven = drive.take(machine)
    assert driven is not None
    driven.settle()
    assert esp.stream and esp.sent == [IM.RANGE.command, f"imu {recimu.IMU_HZ}"]
    page = 7
    realcmd.esp(live, page, {"type": "esp", "action": "hold", "id": 1})
    assert out[-1]["data"] == {"held": True}
    held = leasing.imu_hold(live.lease, page)
    assert held is not None
    held.settle()
    assert recimu.share_of(esp.on_aux).n == 2
    esp.run_for(0.1)
    realcmd.esp(live, page, {"type": "esp", "action": "release", "id": 2})
    assert out[-1]["data"] == {"held": False, "released": True}
    assert esp.stream and "imu 0" not in esp.sent and recimu.share_of(esp.on_aux).n == 1
    esp.run_for(0.1)  # the drive's samples keep flowing after the client's release
    assert espaux.flowing(machine)
    dropped = drive.drop()
    assert dropped is not None
    dropped.settle()
    assert not esp.stream and esp.sent.count("imu 0") == 1


def test_a_client_hold_ends_when_its_connection_ends(monkeypatch):
    """#1686: a crashed client cannot leave the stream on: the hub's page-leave hook
    (`hwc` Config.on_page with no request) gives its hold back."""
    esp = Esp([0, 0, 8192], stream=False)
    live, machine, _ = _esp_live(esp)
    sends_to(monkeypatch, esp)
    page = 9
    realcmd.esp(live, page, {"type": "esp", "action": "hold", "id": 1})
    held = leasing.imu_hold(live.lease, page)
    assert held is not None
    held.settle()
    assert esp.stream
    leasing.on_page(live.lease)(page, None)
    assert leasing.imu_hold(live.lease, page) is None
    held.settle()
    assert not esp.stream and esp.sent.count("imu 0") == 1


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
    """#1686: `esp send` no longer lets a client switch the stream (the Share is its one
    owner): refused before anything reaches the ESP, naming the hold/release way. Every form
    the ESP's own parse (`sscanf(c, "imu %lu", &hz)`) would switch on is refused, in any case
    and spacing — a digits-only match let `imu -1`, `imu 0 junk` and `IMU 0` through."""
    esp = Esp([0, 0, 8192])
    live, _, _ = _esp_live(esp)
    sends_to(monkeypatch, esp)
    with pytest.raises(ValueError, match="esp hold"):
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
    live, _, out = _esp_live(esp)
    sends_to(monkeypatch, esp)
    realcmd.esp(live, 7, {"type": "esp", "action": "send", "text": text})
    assert out[-1]["ok"] and esp.sent == [text]


def test_a_window_with_no_stream_running_takes_the_share_and_gives_it_back(monkeypatch, rig):
    """#1686 review: with no stream running the window sends no rate of its own beside the share: it holds the share while it reads (n=1 at the
    read — the old raw `imu 100`/`imu 0` left n=0) and gives it back after, the last holder out stopping the stream."""
    q = np.zeros(6)
    esp = Esp(counts_at(rig, q), stream=False)
    sends_to(monkeypatch, esp)
    machine = resting_machine(link=esp, esp=esp.esp)
    during: list[int] = []
    texts, _ = imuwindow.read_texts(machine, lambda: during.append(recimu.share_of(esp.on_aux).n))
    assert during == [1]
    assert sum(IM.parse(t, IM.RANGE) is not None for t in texts) >= imuwindow.MIN_SAMPLES
    assert esp.sent == [IM.RANGE.command, f"imu {recimu.IMU_HZ}", "imu 0"] and not esp.stream
    assert recimu.share_of(esp.on_aux).n == 0


def test_a_recording_beginning_inside_a_window_keeps_the_stream_the_window_gives_back(monkeypatch, rig):
    """The share is the one owner: a recording that begins while a window holds the stream shares it, and the window's give-back turns nothing off
    under it (the old raw `imu 0` at the window's end did); the recording is the last one out."""
    q = np.zeros(6)
    esp = Esp(counts_at(rig, q), stream=False)
    sends_to(monkeypatch, esp)
    machine = resting_machine(link=esp, esp=esp.esp)
    rec: list = []

    def between():
        if not rec:
            rec.append(recimu.begin(machine))

    imuwindow.read_texts(machine, between)
    assert rec and rec[0] is not None and rec[0].report.get("shared")
    assert esp.stream and "imu 0" not in esp.sent  # (the window gave back only its own share)
    rec[0].stop()
    rec[0].settle()
    assert not esp.stream and esp.sent.count("imu 0") == 1


def test_a_window_whose_share_start_is_refused_holds_nothing_and_starts_nothing(monkeypatch, rig):
    """A start the G474 refuses (no room) is the window's refusal, in the send's own error: no stream was started over it, and the share is given
    back (nothing held, no stop sent for a stream that never started)."""
    q = np.zeros(6)
    esp = Esp(counts_at(rig, q), stream=False)
    sends_to(monkeypatch, esp, refuse=f"imu {recimu.IMU_HZ}")
    machine = resting_machine(link=esp, esp=esp.esp)
    with pytest.raises(espaux.Full, match="transmit buffer is full"):
        imuwindow.read_texts(machine)
    assert esp.sent == [IM.RANGE.command] and not esp.stream and recimu.share_of(esp.on_aux).n == 0


def test_a_refused_recording_start_holds_no_share_and_its_stop_sends_nothing(monkeypatch):
    """#1698: a start the G474 refuses gives the share back where the refusal is known (the starter), not at the
    holder's later stop: `n` is 0 before any stop, and that stop neither counts again nor sends `imu 0` for a
    stream that never started."""
    esp = Esp([0, 0, 8192], stream=False)
    machine = resting_machine(link=esp, esp=esp.esp)
    sends_to(monkeypatch, esp, refuse=f"imu {recimu.IMU_HZ}")
    bad = recimu.begin(machine)
    assert bad is not None and bad.starter is not None
    bad.starter.join(5.0)
    assert not bad.report["started"] and "refused" in bad.report and not esp.stream
    assert esp.on_aux.share.n == 0 and not esp.on_aux.share.ours
    esp.sent.clear()
    bad.stop()
    bad.settle()
    assert esp.sent == [] and esp.on_aux.share.n == 0


def test_a_window_whose_ranges_send_is_refused_starts_nothing_and_holds_nothing(monkeypatch, rig):
    """The ranges send refused: the window refuses with the send's own error before any stream is started (the counts would be
    mis-scaled), and the take is already undone: nothing sent after it, nothing held."""
    q = np.zeros(6)
    esp = Esp(counts_at(rig, q), stream=False)
    sends_to(monkeypatch, esp, refuse=IM.RANGE.command)
    machine = resting_machine(link=esp, esp=esp.esp)
    with pytest.raises(espaux.Full, match="transmit buffer is full"):
        imuwindow.read_texts(machine)
    assert esp.sent == [] and not esp.stream and recimu.share_of(esp.on_aux).n == 0


class _HeldCheck:
    """`_given_up` whose first read on the starter thread waits: the refusal's stop is held between its check and its
    set while the holder's detach stop runs (the two stops come from different threads since #1698)."""

    def __init__(self, starter):
        self.starter_ident = starter.ident
        self.entered, self.release, self.other_checked = threading.Event(), threading.Event(), threading.Event()
        self._held_once = False

    def __bool__(self) -> bool:
        if threading.get_ident() == self.starter_ident and not self._held_once:
            self._held_once = True
            self.entered.set()
            self.release.wait(5)
        else:
            self.other_checked.set()
        return False


def test_a_refusal_and_a_detach_stopping_together_give_the_share_up_once(monkeypatch):
    """The starter's refusal stop and the holder's detach stop race: exactly one of them gives the share up, so `n`
    ends at 0 (not -1) however the check-and-set interleaves."""
    esp = Esp([0, 0, 8192], stream=False)
    machine = resting_machine(link=esp, esp=esp.esp)
    allow_refusal = threading.Event()
    gives: list[int] = []
    gave = threading.Event()
    given = recimu.give

    def send(_link, text, wait):
        if text == f"imu {recimu.IMU_HZ}":
            assert allow_refusal.wait(5)
            raise espaux.Full("esp: transmit buffer is full")
        return esp.esp(text, wait)

    def counting_give(*args, **kwargs):
        gives.append(1)
        gave.set()
        return given(*args, **kwargs)

    monkeypatch.setattr(espaux, "send", send)
    monkeypatch.setattr(recimu, "give", counting_give)
    bad = recimu.begin(machine)
    assert bad is not None and bad.starter is not None
    held = _HeldCheck(bad.starter)
    bad._given_up = cast(Any, held)  # (the swap before the refusal lands: the starter is still held in its send)
    allow_refusal.set()
    assert held.entered.wait(5)  # the starter is between the check and the set
    detach = threading.Thread(target=bad.stop, name="detach-stop", daemon=True)
    detach.start()
    if held.other_checked.wait(0.5):  # (an unchecked race checks at once; a lock-guarded one waits and never checks)
        assert gave.wait(5)  # the detach's give is in: its set is done
    held.release.set()
    detach.join(5)
    bad.settle()
    assert not detach.is_alive()
    assert gives == [1] and esp.on_aux.share.n == 0


def test_settle_waits_for_the_give_thread_the_starter_starts(monkeypatch):
    """`settle` joins the starter first and only then reads `_end`: a refusal whose stop starts the give thread
    (a newer starter holds the share, so ours was not cleared) is waited for, not left sending after settle."""
    share = espaux.Share()
    share.n, share.ours = 1, True  # (begin already counted this hold)
    allow_refuse, stop_entered, stop_finish = threading.Event(), threading.Event(), threading.Event()

    def send(_link, text, wait):
        if text == IM.RANGE.command:
            return {"lines": [{"text": CFG}]}
        if text == f"imu {recimu.IMU_HZ}":
            assert allow_refuse.wait(5)
            raise espaux.Full("esp: transmit buffer is full")
        if text == "imu 0":
            stop_entered.set()
            assert stop_finish.wait(5)
            return {"lines": [{"text": "ok imu rate=0"}]}
        raise AssertionError(text)

    monkeypatch.setattr(espaux, "send", send)
    stream = recimu.ImuStream(SimpleNamespace(on_aux=None), share, was_on=False)
    superseded = threading.Thread(target=lambda: None)
    superseded.start()
    superseded.join()
    share.starter = superseded  # (a newer starter's claim: this refusal does not clear `ours`)
    settling = threading.Thread(target=lambda: stream.settle(timeout=10.0), name="settle-test", daemon=True)
    settling.start()
    allow_refuse.set()
    assert stop_entered.wait(5)  # the starter's give thread is sending `imu 0`
    settling.join(0.5)
    assert settling.is_alive(), "settle returned while the starter's give thread was still sending"
    stop_finish.set()
    settling.join(5)
    assert not settling.is_alive()
    assert stream.report["stopped"] is True and share.n == 0 and not share.ours
