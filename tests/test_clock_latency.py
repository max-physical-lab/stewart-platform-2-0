"""Each stream's arrival latency (host/clock/latency.py LatencyMeter) and the ESP's stamped lines into it (host/machine/realesp.py Heard):
the stamp's unwrap past micros()'s 1 s wrap, a pong placed whole, a ping's downlink making the latencies absolute, the table the hub
serves (host/tools/latencyinfo.py)."""

from types import SimpleNamespace

import pytest

from host.clock.latency import LatencyMeter, summary
from host.clock.registry import Clocks
from host.link.fwcfg import const
from host.machine.realesp import Heard, _whole
from host.tools import latencyinfo

RISE, REBASE = const("RISE"), const("PLAY_REBASE")


def _line(text):
    return SimpleNamespace(seq=0, text=text)


def _imu(esp_s):
    return _line(f"imu 1 2 3 4 5 6 7 {round(esp_s * 1e6) % 1_000_000:06d}")


def test_a_g474_status_stream_is_tabled_on_the_clock_it_feeds():
    m = LatencyMeter(Clocks(RISE, REBASE))
    for i in range(2000):  # 2 s at 1 kHz: the G474 70 s ahead, 1 ms each way, every 10th 4 ms late
        t = 10.0 + i * 1e-3
        late = 0.004 if i % 10 == 5 else 0.0
        m.heard("status", "g474", t + 70.0 + 0.001, t + 0.002 + late, off=70.001)  # sent at host t + 1 ms: θ 70 s; down 1 ms
    row = m.table()["status"]
    assert row["dev"] == "g474" and row["n"] == 2000 and not row["floor"] and row["lost"] == 0
    assert row["p50_ms"] == pytest.approx(1.0, abs=0.01) and row["max_ms"] == pytest.approx(5.0, abs=0.01)  # absolute: off and up both 1 ms
    assert row["drift_ppm"] == pytest.approx(0.0, abs=1.0)


def test_the_esp_imu_stamp_is_unwrapped_past_its_one_second_wrap_and_a_pong_places_it_whole():
    m = LatencyMeter(Clocks(RISE, REBASE))
    hear = Heard(m)
    esp0 = 123.4  # the ESP's s at host 50.0
    for i in range(3000):  # 3 s at 1 kHz: three wraps of the 6-digit micros
        t = 50.0 + i * 1e-3
        hear(t + 0.0015, _imu(esp0 + i * 1e-3), 0)
    row = m.table()["imu"]
    assert row["n"] == 3000 and row["floor"] and row["max_ms"] == pytest.approx(0.0, abs=0.01)  # the floor: one-way, the least is 0
    assert hear.last is not None and hear.last[1] == pytest.approx(esp0 % 1.0 + 2.999, abs=1e-6)  # the ESP's seconds begun by the first line (no pong yet)
    hear(53.1, _line(f"pong {int((esp0 + 3.0995) * 1e3)} {round((esp0 + 3.0995) * 1e6) % 1_000_000:06d}"), 0)  # its whole time
    assert hear.last is not None and hear.last[1] == pytest.approx(esp0 + 3.0995, abs=1e-6)
    hear(53.2015, _imu(esp0 + 3.2), 2)  # the next line: near the pong's
    assert hear.last is not None and hear.last[1] == pytest.approx(esp0 + 3.2, abs=1e-6) and m.table()["imu"]["lost"] == 2


def test_a_ping_answered_makes_the_esp_latencies_absolute():
    m = LatencyMeter(Clocks(RISE, REBASE))
    hear = Heard(m)

    def esp(t):  # the ESP's clock against the host's
        return t + 73.25

    for i in range(500):
        t = 5.0 + i * 1e-3
        hear(t + 0.002, _imu(esp(t)), 0)  # 2 ms up
    sent = 5.6
    pong = _line(f"pong {int(esp(sent + 0.002) * 1e3)} {round(esp(sent + 0.002) * 1e6) % 1_000_000:06d}")  # 2 ms down
    hear(sent + 0.004, pong, 0)
    hear.pong(sent, [(sent + 0.004, pong)])
    assert not m.table()["imu"]["floor"]
    assert m.model("esp").theta == pytest.approx(73.25, abs=1e-6)
    assert m.heard("imu", "esp", esp(5.7), 5.702) == pytest.approx(0.002, abs=1e-6)


def test_millis_and_micros_read_a_second_apart_land_in_the_second_millis_says():
    assert _whole("1999", "000005") == pytest.approx(2.000005)  # micros wrapped just after millis read
    assert _whole("2000", "999998") == pytest.approx(1.999998)
    assert _whole("x", "000005") != _whole("x", "000005")  # NaN


def test_the_served_table_is_empty_without_a_session_and_the_hosts_with_one():
    assert latencyinfo.table(None) == {} and latencyinfo.table(SimpleNamespace(session=None)) == {}
    m = LatencyMeter(Clocks(RISE, REBASE))
    m.heard("status", "g474", 1.0, 2.0)
    live = SimpleNamespace(session=SimpleNamespace(host=SimpleNamespace(latency=m)))
    assert set(latencyinfo.table(live)) == {"status"}


def test_the_summary_is_the_round_trips_with_its_resolution():
    assert summary([]) == {"n": 0, "p50_ms": None, "p99_ms": None, "max_ms": None}
    assert summary([0.002, 0.001], 0.00125) == {"n": 2, "p50_ms": 1.0, "p99_ms": 2.0, "max_ms": 2.0, "res_ms": 1.25}
