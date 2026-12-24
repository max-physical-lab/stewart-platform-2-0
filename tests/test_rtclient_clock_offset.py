"""host/rtclient/machine.py: a daemon telemetry stamp that is not finite (the daemon's clock file unreadable, #1309) never latches
the host's offsets. Each offset is the minimum over the finite stamps, so the next finite stamp sets it; where the daemon reads the host's own
clock file (SIM), a frame that comes in tells a late host clock the time, so it is never below 0. θ is the daemon's clock fit
moved by the link offset (`link_s`, the clock the fit samples on), never by the wall offset (#1327)."""

import fcntl
import math
import os
from copy import replace
from pathlib import Path

import pytest

from host.base.clock import AHEAD, Clock
from host.link.calmodel import IDENTITY
from host.base.eventlog import EventLog
from host.rtclient.protocol import ENGINE_COUNTS, Telemetry
from tests.rtstub import rt_machine


def _machine():
    clk = Clock(1.0)
    log = EventLog(clock=clk)
    return clk, rt_machine(IDENTITY, clock=clk, log=log)


def _snap(
    t_s: float,
    link_s: float = float("nan"),
    theta_s: float = 0.0,
    spacing_violations: int = 0,
    ticks: int = 0,
) -> Telemetry:
    return Telemetry(
        t_s=t_s,
        state="on",
        board_state="on",
        mode_kind="pose",
        qok=0,
        flags=0,
        drives=(),
        pose=(),
        q_cmd=(),
        q_read=(),
        theta_s=theta_s,
        jitter_p50_ms=0.0,
        jitter_p99_ms=0.0,
        jitter_max_ms=0.0,
        ticks=ticks,
        overruns=0,
        trips=0,
        cfg=0,
        t_read=(),
        board_now_s=float("nan"),
        board_off_s=float("nan"),
        link_s=link_s,
        spacing_violations=spacing_violations,
        relabels=(0,) * 6,
        fw=1,
    )


def test_the_host_keeps_no_wall_offset_that_could_stand_in_for_an_unknown_link_time():
    _, m = _machine()
    assert not hasattr(m, "t_off")


def test_a_nan_first_stamp_does_not_latch_the_link_offset():
    clk, m = _machine()
    m.handle_telemetry(_snap(clk.now(), link_s=float("nan")))
    # no link offset yet: the host time of a tick is unknown (NaN), never a 0 offset
    assert math.isnan(m.host_time(1.0))
    m.handle_telemetry(_snap(clk.now(), link_s=clk.now() - 2.0))
    assert math.isfinite(m.host_time(1.0)) and abs(m.host_time(1.0) - 3.0) < 0.5
    before = m.host_time(1.0)
    m.handle_telemetry(_snap(clk.now(), link_s=float("nan")))
    assert m.host_time(1.0) == before


def test_a_host_clock_that_reads_late_once_moves_no_tick_of_the_daemons(tmp_path: Path) -> None:
    """The hub's clock tries its file's lock once and then gives the last record it read, held at the emulator's world of that record. A frame that
    meets such a reading carries a later link time than the hub's now: that is the hub's lateness, not an offset between the clocks, and the frames
    after it stand where they are. Kept, it aged every tick for as long as the machine was open, and the hub refused every start (`setpoint_moved`)."""
    path, wall = str(tmp_path / "clock"), 0.0
    clk, emulator, daemon = (Clock(1.0, path, mono=lambda: wall) for _ in range(3))
    m = rt_machine(IDENTITY, clock=clk, log=EventLog(clock=clk))
    emulator.publish(0.0)
    m.handle_telemetry(_snap(0.0, link_s=daemon.now()))
    wall = 0.2
    emulator.publish(emulator.linear())
    stamp = daemon.now()
    lock = os.open(path, os.O_RDWR)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)  # (another reader is at the file as the frame arrives)
        assert clk.now() == pytest.approx(AHEAD), "the hub's clock read the file: this run shows nothing"
        m.handle_telemetry(_snap(0.0, link_s=stamp, theta_s=7.0))
        assert clk.now() == stamp
    finally:
        os.close(lock)
    assert m.host_time(stamp) == stamp
    assert m.theta(_snap(0.0, theta_s=7.0)) == 7.0


def test_theta_is_the_daemons_fit_moved_by_the_link_offset_and_unknown_until_a_link_time_arrives():
    clk, m = _machine()
    # the wall stamp runs 10 s off the host, the link time 3 s: θ follows the link clock, the one the daemon's fit is sampled on
    m.handle_telemetry(_snap(clk.now() - 10.0, theta_s=5.0))
    assert math.isnan(m.theta(_snap(0.0, theta_s=5.0)))  # no link time yet: unknown, not the wall offset's −5
    m.handle_telemetry(_snap(clk.now() - 10.0, link_s=clk.now() - 3.0, theta_s=5.0))
    assert abs(m.theta(_snap(0.0, theta_s=5.0)) - 2.0) < 0.5
    before = m.theta(_snap(0.0, theta_s=5.0))
    assert m.stats["link_time_unknown"] is False
    # the clock file went unreadable: the offset holds, said once in the log and in the status while it lasts (rule 13)
    m.handle_telemetry(_snap(clk.now() - 10.0, theta_s=5.0))
    m.handle_telemetry(_snap(clk.now() - 10.0, theta_s=5.0))
    assert m.theta(_snap(0.0, theta_s=5.0)) == before
    assert len(m.log.events("rt_link_time_unknown")) == 2  # (the first NaN before any link time, then this onset)
    assert m.stats["link_time_unknown"] is True
    m.handle_telemetry(
        _snap(clk.now() - 10.0, link_s=clk.now() - 3.0, theta_s=5.0)
    )  # a link time returns: the flag clears
    assert m.stats["link_time_unknown"] is False


def test_a_daemon_theta_that_is_unknown_stays_unknown_even_with_a_link_offset():
    """#1667: before the daemon engine's first STATUS sample its theta_s is NaN (unknown), and the host's θ must stay
    NaN even once the link offset is known — never the offset's negation, which read as a measured fit."""
    clk, m = _machine()
    m.handle_telemetry(_snap(clk.now(), link_s=clk.now() - 3.0, theta_s=float("nan")))
    assert math.isnan(m.theta(_snap(0.0, theta_s=float("nan"))))
    m.handle_telemetry(_snap(clk.now(), link_s=clk.now() - 3.0, theta_s=5.0))
    assert math.isfinite(m.theta(_snap(0.0, theta_s=5.0)))


def test_the_status_says_the_link_time_is_unknown_from_the_first_telemetry_without_one():
    clk, m = _machine()
    assert m.stats["link_time_unknown"] is False  # (no telemetry yet: nothing is held)
    m.handle_telemetry(_snap(clk.now(), theta_s=5.0))
    assert m.stats["link_time_unknown"] is True and math.isnan(m.theta(_snap(0.0, theta_s=5.0)))


def test_a_rise_of_the_daemons_spacing_violations_is_said_in_the_log_at_most_once_a_second():
    """#1495: the pose filter's stops are proved for a window of tag spacings; a step outside it breaks the proof. The counter reaches the host
    in the telemetry, and a rise of it is a row (the steps since the last row, the total), never only a number in the stats."""
    now = [100.0]
    clk = Clock(1.0, mono=lambda: now[0])
    m = rt_machine(IDENTITY, clock=clk, log=EventLog(clock=clk))

    def tele(n: int, ticks: int = 0) -> None:
        m.handle_telemetry(_snap(clk.now(), link_s=clk.now(), spacing_violations=n, ticks=ticks))

    tele(0)
    assert m.log.events("rt_spacing_violations") == []  # none: no row
    tele(2, ticks=10)
    (row,) = m.log.events("rt_spacing_violations")
    assert (row["total"], row["new"], row["ticks"]) == (2, 2, 10)
    now[0] += 0.5
    tele(5)  # a rise inside the second: held, said with the next row
    assert len(m.log.events("rt_spacing_violations")) == 1
    now[0] += 0.6
    tele(5)
    rows = m.log.events("rt_spacing_violations")
    assert len(rows) == 2 and (rows[1]["total"], rows[1]["new"]) == (5, 3)
    now[0] += 5.0
    tele(5)  # no rise: no row
    assert len(m.log.events("rt_spacing_violations")) == 2
    tele(1)  # a daemon that restarted: its count is the new base, not a rise
    now[0] += 2.0
    tele(1)
    assert len(m.log.events("rt_spacing_violations")) == 2
    tele(3)
    assert m.log.events("rt_spacing_violations")[-1]["new"] == 2


def test_a_pose_stream_that_ran_out_is_said_in_the_log_with_the_age_of_the_command_the_plate_kept():
    """#1876: the daemon braked a stream no target of which came for its TTL (50 ms), and no layer of the host wrote it down. Each rise of the
    count is a row (at most one a second, as above), with the age the plate's command had reached."""
    now = [100.0]
    clk = Clock(1.0, mono=lambda: now[0])
    m = rt_machine(IDENTITY, clock=clk, log=EventLog(clock=clk))

    def tele(n: int, age: float | None) -> None:
        engine = dict.fromkeys(ENGINE_COUNTS, 0) | {"stream_expiries": n}
        m.handle_telemetry(replace(_snap(clk.now(), link_s=clk.now() + 10.0, ticks=7), engine=engine, aim_age_ms=age))

    tele(0, 8.0)
    assert m.log.events("rt_stream_expired") == []
    tele(1, 62.5)
    (row,) = m.log.events("rt_stream_expired")
    assert (row["total"], row["new"], row["ticks"], row["aim_age_ms"]) == (1, 1, 7, 62.5)
    assert abs(row["link_s"] - 10.0) < 1e-9
    now[0] += 0.5
    tele(3, 55.0)
    now[0] += 0.6
    tele(3, 5.0)
    assert [(r["total"], r["new"]) for r in m.log.events("rt_stream_expired")] == [(1, 1), (3, 2)]
