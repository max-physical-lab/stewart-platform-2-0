"""The live diagnostic uses paired samples and emits a per-motion coverage result."""

from types import SimpleNamespace
import threading
from unittest.mock import MagicMock

import numpy as np
import pytest

from host.calrun import motionprobe, tiltwatch
from host.machine.espaux import GyroArrival
from host.machine import espaux
from host.link import wire
from host.rtclient.protocol import FLAG_LINK_UP, Telemetry
from host.served import recimu
from tests.livestub import live_stub, resting_machine, session_stub
from tests.test_imu_stream_share import Esp, sends_to
from tests.waiting import holds_within


def probe_for(live):
    return motionprobe.MotionProbe(live, begin_stream=recimu.begin_observer)


def telemetry(t: float, moving: bool, frozen_reads: bool = False) -> Telemetry:
    return Telemetry(
        t_s=t,
        state="on",
        board_state="on",
        mode_kind="Trajectory" if moving else "Hold",
        qok=0x3F,
        flags=FLAG_LINK_UP,
        drives=("on",) * 6,
        pose=(0.0,) * 6,
        q_cmd=(0.0,) * 6,
        q_read=(0.0,) * 6,
        theta_s=0.0,
        jitter_p50_ms=0.0,
        jitter_p99_ms=0.0,
        jitter_max_ms=0.0,
        ticks=int(t * 800),
        overruns=0,
        trips=0,
        cfg=1,
        t_read=(1.0 if frozen_reads else t,) * 6,
        board_now_s=t,
        board_off_s=0.0,
        link_s=t,
        relabels=(0,) * 6,
        fw=1,
    )


@pytest.mark.parametrize("frozen_reads", [False, True])
def test_dynamic_diagnostic_requires_fresh_reads_and_preserves_calibration(monkeypatch, tmp_path, frozen_reads):
    calibration = tmp_path / "calibration.json"
    calibration.write_text("{}")
    doc = {
        "imu": {
            "A": np.eye(3).tolist(),
            "accel": {"k": [1, 1, 1], "bias_g": [0, 0, 0]},
            "level_rad": [0, 0],
            "gyro": {"k": [1, 1, 1]},
        }
    }
    monkeypatch.setattr(
        motionprobe, "store", lambda _session: SimpleNamespace(path=calibration, read=lambda: doc, history=list)
    )
    log = []
    session = session_stub(
        machine=resting_machine(host_time=lambda t: t),
        log=SimpleNamespace(add=lambda event, **row: log.append((event, row))),
    )
    probe = probe_for(live_stub(session=session))
    for tick in range(201):
        t = 1.0 + tick * 0.005
        moving = 0.56 <= t - 1.0 < 0.96
        if tick % 4 == 0:
            probe.consume(session, t, t, telemetry(t, moving, frozen_reads))
        rate = np.array([0.1 + (0.12 if moving else 0.0), 0.0, 0.0])
        probe.consume(session, t, t, GyroArrival(t, t, rate))

    assert calibration.read_text() == "{}"
    if frozen_reads:
        assert not any(row["samples"] for _, row in log)
        return
    event, result = log[-1]
    assert event == "imu_motion_probe"
    assert result["samples"] >= 60
    assert 2.0 < result["peak_deg"] < 4.0
    assert result["unavailable"] is None
    assert result["reference"] == "command"


def powered():
    return SimpleNamespace(state="on", drives=("on",) * 6)


def test_monitor_owns_stream_through_powered_stop_and_releases_on_power_off(monkeypatch):
    esp = Esp([0, 0, 8192], stream=False)
    sends_to(monkeypatch, esp)
    power = SimpleNamespace(state="off", drives=("off",) * 6)
    stopped_seen = threading.Event()

    def status():
        if power.state == "stopped":
            stopped_seen.set()
        return power

    machine = resting_machine(link=esp, status=status)
    probe = probe_for(live_stub(session=session_stub(machine=machine)))
    heard = threading.Event()

    def consume(_session, _receipt, _now, event):
        if isinstance(event, GyroArrival):
            heard.set()

    monkeypatch.setattr(probe, "consume", consume)
    probe.start()
    try:
        assert holds_within(lambda: probe.stream_unavailable == "drives are off")
        assert not esp.sent
        power.state, power.drives = "on", ("on",) * 6
        assert holds_within(lambda: esp.stream)
        esp.run_for(0.05)
        assert holds_within(lambda: probe.stream_unavailable is None)
        esp.on_aux.meter.heard = lambda *args, **kwargs: 0.001
        esp.on_aux(esp.t, wire.AuxLine(99, "imu 0 0 8192 1 2 3 0 0000001"), 0, serial_receipt=True)
        assert heard.wait(2)
        recorder = recimu.begin(machine)
        assert recorder is not None
        recorder.stop()
        recorder.settle()
        power.state = "stopped"
        assert stopped_seen.wait(2)
        assert esp.stream and esp.on_aux.share.n == 1
        assert "imu 0" not in esp.sent
        power.state, power.drives = "off", ("off",) * 6
        assert holds_within(lambda: not esp.stream and esp.on_aux.share.n == 0)
        assert esp.sent.count("imu 0") == 1
    finally:
        assert probe.stop()


def test_session_swap_releases_old_share_without_sending_to_old_link(monkeypatch):
    esp = Esp([0, 0, 8192], stream=False)
    sends_to(monkeypatch, esp)
    old = session_stub(machine=resting_machine(link=esp, status=powered))
    live = live_stub(session=old)
    probe = probe_for(live)
    probe.start()
    try:
        assert holds_within(lambda: esp.stream)
        sent_before = list(esp.sent)
        live.session = session_stub(machine=resting_machine(link=None))
        assert holds_within(lambda: probe.stream_unavailable == "no IMU stream")
        assert old.runner.motion_pose_tap is None and esp.on_aux.gyro_tap is None
        assert esp.on_aux.share.n == 0 and esp.sent == sent_before
    finally:
        assert probe.stop()


def test_replaced_link_in_same_session_rebinds_without_old_late_stop(monkeypatch):
    old_esp, new_esp = Esp([0, 0, 8192], stream=False), Esp([0, 0, 8192], stream=False)
    monkeypatch.setattr(espaux, "send", lambda link, text, wait: link.esp(text, wait))
    machine = resting_machine(link=old_esp, status=powered)
    probe = probe_for(live_stub(session=session_stub(machine=machine)))
    probe.start()
    try:
        assert holds_within(lambda: old_esp.stream)
        old_sent = list(old_esp.sent)
        machine.link = new_esp
        assert holds_within(lambda: new_esp.stream)
        assert old_esp.on_aux.share.n == 0 and old_esp.sent == old_sent
        assert old_esp.on_aux.gyro_tap is None and new_esp.on_aux.gyro_tap is not None
    finally:
        assert probe.stop()
    assert holds_within(lambda: new_esp.on_aux.share.n == 0 and not new_esp.stream)


@pytest.mark.parametrize("event", ["stop", "boot"])
def test_stopped_or_rebooted_stream_is_requeried_before_restarting(monkeypatch, event):
    esp = Esp([0, 0, 8192], stream=False)
    sends_to(monkeypatch, esp)
    session = session_stub(machine=resting_machine(link=esp, status=powered))
    probe = probe_for(live_stub(session=session))
    probe.start()
    try:
        assert holds_within(lambda: esp.stream)
        if event == "stop":
            esp.esp("imu 0")
        else:
            esp.stream = False
            esp.say("boot")
        esp.run_for(2 * espaux.STREAM_LIVE_S)
        stop_count = esp.sent.count("imu 0")
        assert holds_within(lambda: "stopped" in (probe.stream_unavailable or ""))
        assert holds_within(lambda: esp.stream, 4)
        assert esp.sent.count("imu 0") == stop_count
        assert len([text for text in esp.sent if text.startswith("imu rate ")]) == 2
    finally:
        assert probe.stop()
    assert holds_within(lambda: not esp.stream)


def test_disabling_probe_releases_stream_and_reenabling_starts_again(monkeypatch):
    esp = Esp([0, 0, 8192], stream=False)
    sends_to(monkeypatch, esp)
    session = session_stub(machine=resting_machine(link=esp, status=powered))
    probe = probe_for(live_stub(session=session))
    probe.start()
    try:
        assert holds_within(lambda: esp.stream)
        probe.set(False)
        assert holds_within(lambda: not esp.stream and esp.on_aux.share.n == 0)
        esp.run_for(2 * espaux.STREAM_LIVE_S)
        probe.set(True)
        assert holds_within(lambda: esp.stream)
    finally:
        assert probe.stop()
    assert holds_within(lambda: esp.on_aux.share.n == 0 and not esp.stream)


def test_tiltwatch_switch_controls_the_supplied_opt_in_diagnostic(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_IMU_MOTION_SHADOW", "1")
    diagnostic = MagicMock()
    factory = MagicMock(return_value=diagnostic)
    monkeypatch.setattr(motionprobe, "MotionProbe", factory)
    live = live_stub()
    watch = tiltwatch.TiltWatch(live, tmp_path, begin_stream=recimu.begin_observer)
    factory.assert_called_once_with(live, begin_stream=recimu.begin_observer)
    watch.set(False)
    assert not watch.on
    watch.set(True)
    assert watch.on and [call.args[0] for call in diagnostic.set.call_args_list] == [False, True]


def test_stream_status_is_checked_once_per_50ms_not_each_input(monkeypatch):
    now = [1.0]
    monkeypatch.setattr(motionprobe, "time", SimpleNamespace(monotonic=lambda: now[0]))
    esp = Esp([0, 0, 8192], stream=False)
    power = MagicMock(return_value=SimpleNamespace(state="off", drives=("off",) * 6))
    session = session_stub(machine=resting_machine(link=esp, status=power))
    probe = probe_for(live_stub(session=session))
    consume = MagicMock()
    monkeypatch.setattr(probe, "consume", consume)
    probe.start()
    try:
        assert holds_within(lambda: probe.stream_unavailable == "drives are off")
        for _ in range(32):
            session.runner.motion_pose_tap(telemetry(1.0, moving=False))
        assert holds_within(lambda: consume.call_count == 32)
        power.assert_called_once_with()
        now[0] += motionprobe.STREAM_POLL_S
        assert holds_within(lambda: power.call_count == 2)
    finally:
        assert probe.stop()


def test_missing_imu_and_another_observer_are_explicitly_unavailable():
    session = session_stub(machine=resting_machine(link=None), log=MagicMock())
    probe = probe_for(live_stub(session=session))
    probe.start()
    try:
        assert holds_within(lambda: probe.stream_unavailable == "no IMU stream")
        assert session.log.add.call_args.kwargs == {"available": False, "reason": "no IMU stream"}
        esp = Esp([0, 0, 8192], stream=False)
        other = MagicMock()
        esp.on_aux.gyro_tap = other
        session.machine.link = esp
        assert holds_within(lambda: probe.stream_unavailable == "motion observation tap already in use")
        assert esp.on_aux.gyro_tap is other
    finally:
        assert probe.stop()


def test_section_without_gyro_gain_is_unavailable(monkeypatch, tmp_path):
    calibration = tmp_path / "calibration.json"
    calibration.write_text("{}")
    doc = {
        "imu": {
            "A": np.eye(3).tolist(),
            "accel": {"k": [1, 1, 1], "bias_g": [0, 0, 0]},
            "level_rad": [0, 0],
            "gyro": {"bias_rad_s": [0, 0, 0]},
        }
    }
    monkeypatch.setattr(
        motionprobe, "store", lambda _session: SimpleNamespace(path=calibration, read=lambda: doc, history=list)
    )
    session = session_stub(
        machine=resting_machine(host_time=lambda t: t), log=SimpleNamespace(add=lambda event, **row: None)
    )
    probe = probe_for(live_stub(session=session))
    probe.consume(session, 1.0, 1.0, telemetry(1.0, False))
    assert probe.cal is None and probe.cal_reason == "no stored gyro calibration"
    assert calibration.read_text() == "{}"
