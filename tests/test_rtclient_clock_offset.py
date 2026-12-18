"""host/rtclient/machine.py: a daemon telemetry stamp that is not finite (the daemon's clock file unreadable, #1309) never latches
the host's link-time offset. The offset is the minimum over the finite stamps, so the next finite stamp sets it."""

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


def _snap(t_s: float) -> Telemetry:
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
        theta_s=0.0,
        jitter_p50_ms=0.0,
        jitter_p99_ms=0.0,
        jitter_max_ms=0.0,
        ticks=0,
        overruns=0,
        trips=0,
        cfg=0,
        t_read=(),
        board_now_s=float("nan"),
        board_off_s=float("nan"),
        link_s=float("nan"),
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
