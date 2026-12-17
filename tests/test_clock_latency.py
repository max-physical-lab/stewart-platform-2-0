"""Each stream's arrival latency (host/clock/latency.py LatencyMeter) and the ESP's stamped lines into it (host/machine/realesp.py Heard):
the stamp placed past its 100 s wrap and through a reader's stall, a boot that restarts the ESP's clock, a pong placed whole, a ping's downlink making the latencies absolute, the table the hub
serves (host/tools/latencyinfo.py)."""

from types import SimpleNamespace

import pytest

from host.clock.latency import LatencyMeter, summary
from host.clock.registry import Clocks
from host.base.fwcfg import const
from host.machine.realesp import Heard
from host.tools import latencyinfo
from tests.livestub import live_stub

RISE, REBASE = const("RISE"), const("PLAY_REBASE")


def _line(text):
    return SimpleNamespace(seq=0, text=text)


def _imu(esp_s):
    return _line(f"imu 1 2 3 4 5 6 7 {round(esp_s * 1e5) % 10_000_000:07d}")


def _pong(esp_s):
    return _line(f"pong {round(esp_s * 1e6)}")


def test_a_g474_status_stream_is_tabled_on_the_clock_it_feeds():
    m = LatencyMeter(Clocks(RISE, REBASE))
    for i in range(2000):  # 2 s at 1 kHz: the G474 70 s ahead, 1 ms each way, every 10th 4 ms late
        t = 10.0 + i * 1e-3
        late = 0.004 if i % 10 == 5 else 0.0
        m.heard(
            "status", "g474", t + 70.0 + 0.001, t + 0.002 + late, off=70.001
        )  # sent at host t + 1 ms: θ 70 s; down 1 ms
    row = m.table()["status"]
    assert row["dev"] == "g474" and row["n"] == 2000 and not row["floor"] and row["lost"] == 0
    assert row["p50_ms"] == pytest.approx(1.0, abs=0.01) and row["max_ms"] == pytest.approx(
        5.0, abs=0.01
    )  # absolute: off and up both 1 ms
    assert row["drift_ppm"] == pytest.approx(0.0, abs=1.0)


def _stream(hear, esp, t0, secs, late=lambda t: 0.0015):
    """A 1 kHz stream from host time t0: each sample taken at host t (the ESP's time esp(t)), in `late(t)` s later."""
    for i in range(round(secs * 1000)):
        t = t0 + i * 1e-3
        hear(t + late(t), _imu(esp(t)), 0)


def test_the_imu_stamp_is_placed_past_its_100_s_wrap_and_a_reader_stall_does_not_move_it():
    """The ESP up 98.5 s at host 50: the stamp wraps 1.5 s in. Before any map the first line's stamp is its time (an ESP up under 100 s);
    the map then places each line. A reader that stalls 1.2 s hands a burst over at once: each line still has its own time (the
    window is 100 s), its latency is the stall's."""
    m = LatencyMeter(Clocks(RISE, REBASE))
    hear = Heard(m)

    def esp(t):
        return t + 48.5

    _stream(hear, esp, 50.0, 3.0)
    assert m.model("esp").now == pytest.approx(esp(52.999), abs=1e-5)  # past the wrap: 101.499, not 1.499
    assert m.table()["imu"]["max_ms"] == pytest.approx(0.0, abs=0.02)  # one-way: above the floor, which is every line's
    _stream(hear, esp, 53.0, 1.0, late=lambda t: 54.2 - t)  # a stall: the second's lines all in at 54.2
    assert m.model("esp").now == pytest.approx(esp(53.999), abs=1e-5)
    assert m.table()["imu"]["max_ms"] == pytest.approx(
        1200 - 1.5 - RISE * 1.2e3, abs=0.02
    )  # less the floor and the leak over the stall


def test_a_boot_line_begins_the_esps_clock_anew():
    m = LatencyMeter(Clocks(RISE, REBASE))
    hear = Heard(m)
    _stream(hear, lambda t: t + 5000.0, 10.0, 1.0)  # up 5000 s
    hear(20.0, _line("boot"), 0)
    _stream(hear, lambda t: t - 20.0 + 0.3, 20.0, 1.0)  # restarted at host 19.7
    assert m.model("esp").now == pytest.approx(0.3 + 0.999, abs=1e-5) and m.model("esp").theta == pytest.approx(
        -19.7 - 0.0015, abs=1e-5
    )


def test_a_pong_that_goes_back_is_a_restart_whose_boot_line_was_lost():
    """`boot` is sent once; when it does not arrive the next pong says it: the ESP's µs since boot only rises within one boot."""
    m = LatencyMeter(Clocks(RISE, REBASE))
    hear = Heard(m)
    hear(5.0, _line("ok imu accel=2g gyro=250dps dlpf=3"), 0)
    _stream(hear, lambda t: t + 5000.0, 10.0, 1.0)  # up 5000 s
    hear(11.0, _pong(5011.0), 0)
    assert hear.cfg is not None and hear.pong_us == 5011_000_000
    hear(11.0, _pong(5011.0), 0)  # (the same pong filed again, or paired by the pinger: not a restart)
    hear.pong(11.0, [(11.001, _pong(5011.0))])
    assert hear.cfg is not None and m.model("esp").now == pytest.approx(5011.0, abs=1e-5)
    hear(20.0, _pong(0.3), 0)  # restarted at host 19.7; no `boot` line came
    assert hear.cfg is None and hear.pong_us == 300_000
    _stream(hear, lambda t: t - 20.0 + 0.3, 20.0, 1.0)
    assert m.model("esp").now == pytest.approx(0.3 + 0.999, abs=1e-5) and m.model("esp").theta == pytest.approx(
        -19.7, abs=2e-3
    )  # (the new clock, not 5000 s on)


def test_a_ping_answered_makes_the_esp_latencies_absolute_once_even_with_the_stream_past_its_pong():
    """The reader files the pong (a one-way sample), more imu lines come, then the ping's writer pairs it: the downlink is taken and θ is
    NTP's midpoint, the clock's last sample stays the newest line (the pong is not taken twice)."""
    m = LatencyMeter(Clocks(RISE, REBASE))
    hear = Heard(m)

    def esp(t):
        return t + 73.25

    _stream(hear, esp, 5.0, 0.6, late=lambda t: 0.002)  # 2 ms up
    sent = 5.6
    pong = _pong(esp(sent + 0.002))  # 2 ms down
    hear(sent + 0.004, pong, 0)
    _stream(hear, esp, 5.6005, 0.01, late=lambda t: 0.002)
    newest = m.model("esp").now
    hear.pong(sent, [(sent + 0.004, pong)])
    assert m.model("esp").now == newest and not m.table()["imu"]["floor"]
    assert m.model("esp").theta == pytest.approx(73.25, abs=1e-6)
    assert m.heard("imu", "esp", esp(5.7), 5.702) == pytest.approx(0.002, abs=1e-6)


def test_the_served_table_is_empty_without_a_session_and_the_hosts_with_one():
    assert latencyinfo.table(None) == {} and latencyinfo.table(SimpleNamespace(session=None)) == {}
    m = LatencyMeter(Clocks(RISE, REBASE))
    m.heard("status", "g474", 1.0, 2.0)
    live = live_stub(session=SimpleNamespace(host=SimpleNamespace(latency=m)))
    assert set(latencyinfo.table(live)) == {"status"}


def test_the_summary_is_the_round_trips_with_its_resolution():
    assert summary([]) == {"n": 0, "p50_ms": None, "p99_ms": None, "max_ms": None}
    assert summary([0.002, 0.001], 0.00125) == {"n": 2, "p50_ms": 1.0, "p99_ms": 2.0, "max_ms": 2.0, "res_ms": 1.25}
