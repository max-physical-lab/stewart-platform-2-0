"""host/link/linkwatch.py and linklog.pin: what the link keeps so that a fault can be explained afterwards. The unit rules against a hand-fed
LinkWatch (health lines on change and on the baseline, the boot event, the snapshot's tail and trend, its rate limit), the raw segments
that survive rotation, and the whole path against the scripted G474 (a host that goes silent: fault, snapshot, pinned bytes)."""

import time
from dataclasses import replace

import pytest

from host.link import wire
from host.link.linkio import Clock
from host.link.linklog import EventLog, read_raw, replay, segments
from host.link.linkwatch import BASELINE, SNAP_GAP, TAIL_S, TREND_S, LinkWatch, row
from tests.fake_g474 import FakeG474
from tests.linkkit import machine
from tests.waiting import holds_within


class Clk(Clock):
    """A link clock the test sets."""

    def __init__(self):
        super().__init__()
        self.t = 0.0

    def now(self) -> float:
        return self.t


BASE = wire.HealthMsg(0, 0, 0, 0, 0, 0, (0, 0), (0, 0), (0,) * 6, (0,) * 6, (0,) * 6, (0,) * 6, (0,) * 6, 0, 0)


def health(seq=1, **kw):
    """A HEALTH frame that has said nothing yet but its sequence (asks climb with it, the uptime counts 100 ms a frame); kw overrides fields."""
    return replace(BASE, seq=seq, **{"asks": (seq,) * 6, "up_ms": seq * 100, **kw})


def watch(frames=()):
    clk = Clk()
    log = EventLog(clock=clk)
    rows = list(frames)
    return clk, log, rows, LinkWatch(log, lambda: list(rows), {"sent": 7})


def feed(clk, w, rows, t, m):
    clk.t = t
    rows.append((t, m))
    w.on_health(t, m)


def kinds(log):
    return [e["kind"] for e in log.events()]


def test_the_first_health_of_a_connection_is_a_boot_report_with_the_cause_and_the_uptime():
    clk, log, rows, w = watch()
    feed(clk, w, rows, 1.0, health(1, reset=3, up_ms=500))
    boot = log.events("g474_boot")[0]
    assert boot["reset"] == "watchdog" and boot["up_ms"] == 500 and boot["first"] is True and log.events("health")  # (and its first line)


def test_a_quiet_link_logs_one_health_line_a_baseline_not_ten_a_second():
    clk, log, rows, w = watch()
    for k in range(int(BASELINE * 10) + 5):  # 10 Hz, only asks and up_ms move
        feed(clk, w, rows, k / 10, health(k + 1, up_ms=k * 100))
    assert len(log.events("health")) == 2  # the first, and one BASELINE s later


def test_a_cumulative_counter_that_moves_is_logged_at_most_once_a_second():
    clk, log, rows, w = watch()
    feed(clk, w, rows, 0.0, health(1))
    n = len(log.events("health"))
    for k in range(1, 8):  # giveups climb every 0.1 s
        feed(clk, w, rows, k * 0.1, health(k + 1, giveups=(k,) * 6))
    assert len(log.events("health")) == n  # inside MIN_GAP of the last line: counted, not logged
    feed(clk, w, rows, 1.2, health(20, giveups=(9,) * 6))
    assert len(log.events("health")) == n + 1 and log.events("health")[-1]["giveups"] == [9] * 6


def test_the_tec_of_a_bus_moving_is_a_change_too():
    clk, log, rows, w = watch()
    feed(clk, w, rows, 0.0, health(1))
    feed(clk, w, rows, 2.0, health(2, tec=(0, 96)))
    assert log.events("health")[-1]["tec"] == [0, 96]


def test_an_uptime_that_goes_back_is_a_reboot_the_link_never_saw():
    clk, log, rows, w = watch()
    feed(clk, w, rows, 0.0, health(1, up_ms=900_000))
    feed(clk, w, rows, 0.1, health(2, up_ms=900_100))
    assert len(log.events("g474_boot")) == 1
    feed(clk, w, rows, 0.2, health(3, reset=3, up_ms=40))  # the board came up again 40 ms ago, by the watchdog
    boot = log.events("g474_boot")[-1]
    assert boot["first"] is False and boot["was_up_ms"] == 900_100 and boot["reset"] == "watchdog"


def test_a_frame_of_the_old_layout_has_no_cause_and_breaks_nothing():
    clk, log, rows, w = watch()
    feed(clk, w, rows, 0.0, health(1, reset=None, up_ms=None))
    assert log.events("g474_boot")[0]["reset"] is None and not log.events("linkwatch_error")


def test_a_new_connection_reports_boot_again():
    clk, log, rows, w = watch()
    feed(clk, w, rows, 0.0, health(1))
    w.connected()
    feed(clk, w, rows, 5.0, health(2))
    assert len(log.events("g474_boot")) == 2


def test_the_snapshot_keeps_the_last_seconds_at_full_rate_and_the_minutes_before_at_1_hz():
    clk, log, rows, w = watch()
    for k in range(3200):  # 320 s at 10 Hz
        feed(clk, w, rows, k / 10, health(k + 1, giveups=(k // 100,) * 6))
    w.snapshot("fault", was="on", fault="legs [3]: no reply 3× 150 ms", qok=0x3F)
    ev = log.events("fault_snapshot")[0]
    assert ev["cause"] == "fault" and ev["fault"].startswith("legs [3]") and ev["link"] == {"sent": 7}
    assert len(ev["health_tail"]) in (int(TAIL_S * 10), int(TAIL_S * 10) + 1)
    assert 0.9 * (TREND_S - TAIL_S) <= len(ev["health_trend"]) <= TREND_S - TAIL_S + 1
    assert ev["health_tail"][-1]["giveups"] == [31] * 6 and ev["health_tail"][0]["t"] > ev["health_trend"][-1]["t"]


def test_snapshots_closer_than_the_gap_are_one_event_and_the_second_says_so():
    clk, log, rows, w = watch()
    w.snapshot("fault")
    clk.t += SNAP_GAP / 2
    w.snapshot("lost", why="write timeout")
    assert len(log.events("fault_snapshot")) == 1 and log.events("fault_snapshot_skipped")[0]["cause"] == "lost"
    clk.t += SNAP_GAP
    w.snapshot("lost", why="write timeout")
    assert len(log.events("fault_snapshot")) == 2


def test_a_snapshot_with_no_health_frames_yet_still_says_what_it_can():
    clk, log, rows, w = watch()
    w.snapshot("lost", why="cannot open the device", was=None)
    ev = log.events("fault_snapshot")[0]
    assert ev["health_tail"] == [] and ev["health_trend"] == [] and ev["why"] == "cannot open the device"


def test_row_is_plain_numbers_and_names_the_cause():
    r = row(2.0, health(5, reset=2, up_ms=10))
    assert r["reset"] == "software" and r["giveups"] == [0] * 6 and r["t"] == 2.0 and r["up_ms"] == 10


def test_the_downlink_drops_by_cause_are_in_the_row_and_a_drop_is_logged_once_a_second():
    assert row(2.0, health(5, down=(7, 8, 9, 10)))["down"] == [7, 8, 9, 10]
    assert row(2.0, health(5))["down"] is None  # (a frame of the layout before the downlink tail)
    clk, log, rows, w = watch()
    feed(clk, w, rows, 0.0, health(1, down=(0, 0, 0, 0)))
    n = len(log.events("health"))
    feed(clk, w, rows, 1.5, health(2, down=(0, 1, 0, 0)))  # a bad CRC on the downlink: a change, past MIN_GAP
    assert len(log.events("health")) == n + 1 and log.events("health")[-1]["down"] == [0, 1, 0, 0]


# ---- the raw bytes ----
def test_pinned_segments_survive_the_rotation_that_deletes_the_raw_names(tmp_path):
    log = EventLog(tmp_path / "link.jsonl", Clk(), raw=True, raw_segment=300, raw_keep=2)
    raw = log.raw
    assert raw is not None
    for k in range(20):
        raw.up(bytes([k]) * 40)
    time.sleep(0.3)
    names = log.pin_raw("1")
    assert names and all(".pin1." in n for n in names)
    before = [d for _, _, d in read_raw(tmp_path / "link.jsonl.pin1")]
    for k in range(20, 80):  # many rotations: keep=2 deletes every segment that was there at the pin
        raw.up(bytes([k]) * 40)
    time.sleep(0.5)
    log.close()
    assert [p.name for p in segments(tmp_path / "link.jsonl.raw")] != [n.replace(".pin1.", ".raw.") for n in names]  # the raw names are gone
    pinned = [d for _, _, d in read_raw(tmp_path / "link.jsonl.pin1")]
    assert pinned[: len(before)] == before and len(before) >= 4  # (the segment being written at the pin has grown: its link is the same file)


def test_only_the_newest_pin_sets_are_kept(tmp_path):
    log = EventLog(tmp_path / "link.jsonl", Clk(), raw=True, raw_segment=300, raw_keep=2)
    raw = log.raw
    assert raw is not None
    for k in range(10):
        raw.up(bytes([k]) * 40)
    time.sleep(0.2)
    for n in range(1, 6):
        log.pin_raw(str(n))
    log.close()
    sets = {p.name.split(".pin")[1].split(".")[0] for p in tmp_path.glob("link.jsonl.pin*.*")}
    assert sets == {"3", "4", "5"}


def test_pinning_with_no_raw_log_is_an_empty_list_not_an_error():
    assert EventLog().pin_raw("1") == []


# ---- the whole path against the scripted G474 ----
PATIENT = 0.05  # link s per wall s: the host waits for the G474's answers, not for a speed (#378)


@pytest.fixture
def g():
    f = FakeG474(state="off", usb_fault=0.3)
    yield f
    f.close()


def test_a_host_gone_silent_ends_in_a_snapshot_with_the_health_before_it_and_the_bytes_pinned(g, tmp_path):
    log = EventLog(tmp_path / "link.jsonl", raw=True)
    m = machine(g, log=log, scale=PATIENT).open()  # (the G474's 300 ms is its own wall clock; the host's deadlines wait for it, whatever the load)
    try:
        for k in range(30):  # the G474's HEALTH, 10 Hz, a bus whose TEC climbs
            g._put(health(k + 1, tec=(0, k * 3), reset=3, up_ms=1000 + k * 100))
            time.sleep(0.01)
        m.power("enable")
        # (no TARGET came: the G474 faults in its own 300 ms. Its "on" is not waited for: that window is shorter than a loaded computer's pause
        # between two polls (#378); the snapshot's `was == "on"` below says it was on)
        assert holds_within(lambda: g.state == "fault", 5.0)
        assert holds_within(lambda: log.events("fault_snapshot"), 5.0)
        ev = log.events("fault_snapshot")[0]
        assert ev["cause"] == "fault" and "host silent" in ev["fault"] and ev["was"] == "on"
        assert ev["health_tail"] and ev["health_tail"][-1]["tec"][1] == 87 and ev["health_tail"][-1]["reset"] == "watchdog"
        assert ev["pinned_raw"] and all((tmp_path / n).exists() for n in ev["pinned_raw"])
        assert any(isinstance(msg, wire.HealthMsg) for _, _, msg in replay(tmp_path / "link.jsonl.pin1"))
        assert log.events("g474_boot")[0]["reset"] == "watchdog" and log.events("health")
    finally:
        m.close()
        log.close()
