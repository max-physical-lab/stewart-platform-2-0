"""host/link/linkwatch.py and linklog: what the link keeps so that a fault can be explained afterwards. The unit rules against a hand-fed
LinkWatch (health lines on change and on the baseline, the boot event, the snapshot's tail and trend, its rate limit, a follow fault's diagnosis), and the whole path against the scripted G474 (a host that goes silent: fault, snapshot, the bytes)."""

import json
from dataclasses import replace
from pathlib import Path

from host.link import wire
from host.base.clock import Clock
from host.base.eventlog import EventLog
from host.base.linkvocab import DIAG_ENDS, DIAG_HOLDS
from host.link.linkwatch import BASELINE, SNAP_GAP, TAIL_S, TREND_S, LinkWatch, row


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
    assert (
        boot["reset"] == "watchdog" and boot["up_ms"] == 500 and boot["first"] is True and log.events("health")
    )  # (and its first line)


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


# sp2-daemon's event, the same file rtcore/crates/sp2-daemon/src/protocol/events.rs is held to: leg 4, ended at the cap
DIAG = json.loads((Path(__file__).parent / "fixtures" / "ipc_follow_diag_event.json").read_text())


def test_a_follow_diagnosis_is_a_row_with_every_register_its_status_and_its_times():
    _, log, _, w = watch()
    w.on_diag(DIAG)
    (e,) = log.events("follow_diag")
    said = ("n", "leg", "end", "hold", "fault_s", "done_ms", "command_deg", "read_deg")
    assert {k: e[k] for k in said} == {
        "n": 2,
        "leg": 4,
        "end": "cap",
        "hold": "held",
        "fault_s": 12.5,
        "done_ms": 125.0,
        "command_deg": 12.5,
        "read_deg": 10.25,
    }
    none = {"answered_ms": None, "raw": None}
    assert e["reads"] == [
        # -5120 counts of 51200 a motor turn, 16 motor turns a crank turn
        {
            "reg": "0x39",
            "status": "answered",
            "asked_ms": 31.25,
            "answered_ms": 46.875,
            "raw": "ffffec00",
            "value": -2.25,
            "unit": "crank deg, drive direction",
        },
        {
            "reg": "0x35",
            "status": "answered",
            "asked_ms": 62.5,
            "answered_ms": 78.125,
            "raw": "000000001234",
            "value": 10.125,
            "unit": "crank deg",
        },
        {
            "reg": "0x32",
            "status": "timed_out",
            "asked_ms": 93.75,
            **none,
            "value": None,
            "unit": "motor rpm, drive direction",
        },
        {"reg": "0x90", "status": "never_sent", "asked_ms": None, **none},
    ]


def _diag(**kw) -> dict:
    _, log, _, w = watch()
    w.on_diag({**DIAG, **kw})
    return log.events("follow_diag")[0]


def test_a_register_still_out_when_something_else_ended_the_diagnosis_did_not_time_out():
    for code, end in ((3, "second_fault"), (4, "power_command"), (5, "supply_off")):
        e = _diag(end=code, hold=0)
        assert (e["end"], e["hold"], e["reads"][2]["status"]) == (end, "not_held", "cut_short")


def test_a_code_from_a_newer_board_is_kept_as_its_number():
    e = _diag(end=9, hold=7)
    assert (e["end"], e["hold"], e["reads"][0]["value"]) == ("code 9", "code 7", -2.25)


def test_the_first_code_past_the_host_s_names_is_a_number_too():
    n, k = len(DIAG_ENDS), len(DIAG_HOLDS)  # (a new one goes last in fw_core.h: the next board's is exactly this)
    e = _diag(end=n, hold=k)
    assert (e["end"], e["hold"]) == (f"code {n}", f"code {k}")


def test_the_fault_s_time_keeps_its_microseconds():
    assert _diag(t=12.345678)["fault_s"] == 12.345678  # (the number STATUS `now` is compared with)


def test_a_speed_is_signed_and_a_status_byte_is_not():
    reads = [
        {"code": code, "asked": 12.5, "answered": 12.5, "data": data} for code, data in ((0x32, "fff9"), (0x34, "ff"))
    ]
    assert [r["value"] for r in _diag(reads=reads)["reads"]] == [-7, 255]


def test_the_same_diagnosis_sent_again_is_one_row_and_the_next_one_is_another():
    _, log, _, w = watch()
    for ev in (
        DIAG,
        DIAG,
        {**DIAG, "n": 3},
        DIAG | {"n": 3},
        {**DIAG, "n": 3, "t": 99.0},
    ):  # the last: the board restarted and counts anew
        w.on_diag(ev)
    assert [(e["n"], e["fault_s"]) for e in log.events("follow_diag")] == [(2, 12.5), (3, 12.5), (3, 99.0)]


def test_a_diagnosis_sent_again_after_a_reconnect_is_still_one_row():
    _, log, _, w = watch()
    w.on_diag(DIAG)
    w.connected()  # the fault stands: the board sends it to the new connection too
    w.on_diag(DIAG)
    assert len(log.events("follow_diag")) == 1


def test_a_diagnosis_whose_row_could_not_be_written_is_written_when_it_comes_again(monkeypatch):
    _, log, _, w = watch()
    add = log.add

    def full_disk(kind, **kw):
        if kind == "follow_diag":
            raise OSError("no space left")
        return add(kind, **kw)

    monkeypatch.setattr(log, "add", full_disk)
    w.on_diag(DIAG)
    monkeypatch.setattr(log, "add", add)
    w.on_diag(DIAG)
    assert len(log.events("follow_diag")) == 1 and log.events("linkwatch_error")[0]["where"] == "on_diag"


def test_a_diagnosis_that_cannot_be_read_is_an_error_row_not_an_exception():
    _, log, _, w = watch()
    w.on_diag({k: v for k, v in DIAG.items() if k != "reads"})
    (e,) = log.events("linkwatch_error")
    assert e["where"] == "on_diag" and "reads" in e["error"] and log.events("follow_diag") == []
    w.on_diag(DIAG)
    assert len(log.events("follow_diag")) == 1  # (the failed one is not remembered as logged)
