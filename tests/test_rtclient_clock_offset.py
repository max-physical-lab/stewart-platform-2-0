"""host/rtclient/machine.py: a daemon telemetry stamp that is not finite (the daemon's clock file unreadable, #1309) never latches
the host's offsets. Each offset is the minimum over the finite stamps, so the next finite stamp sets it. θ is the daemon's clock fit
moved by the link offset (`link_s`, the clock the fit samples on), never by the wall offset (#1327)."""

import math

from host.base.clock import Clock
from host.link.calmodel import IDENTITY
from host.base.eventlog import EventLog
from host.rtclient.protocol import Telemetry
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
    )


def test_a_nan_first_stamp_does_not_latch_the_offset():
    clk, m = _machine()
    m.handle_telemetry(_snap(float("nan")))
    # t_off reads 0.0 until a finite stamp latches it; a latched NaN would read back as nan.
    assert m.t_off == 0.0
    m.handle_telemetry(_snap(clk.now() - 2.0))
    assert math.isfinite(m.t_off) and abs(m.t_off - 2.0) < 0.5
    before = m.t_off
    m.handle_telemetry(_snap(float("nan")))
    assert m.t_off == before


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
