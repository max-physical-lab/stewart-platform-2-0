"""X47b: the USB round trip of the real link, from the G474's STATUS.ack (host/rtt.py). A POWER, CONFIG or ORIGIN is timed from its write to
the first STATUS that names its seq. The G474 processes it at some moment in between, so a sample is an upper bound with one STATUS
period (1.25 ms at 800 Hz) of resolution. Pure: a fake firmware on a known processing delay, and a stub pipe (tests/linkkit.py)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from host import wire
from host.calib import IDENTITY
from host.linkcore import LinkCore
from host.linkio import Clock, EventLog
from host.rtt import RES_S, RttMeter
from tests.linkkit import StubPipe


def _firmware(meter: RttMeter, seq: int, write_at: float, delay: float, until: float = 0.2) -> None:
    """Feed the meter the STATUS stream of a G474 that processes `seq` at write_at + delay: STATUS at every 800 Hz tick, ack = the seq
    from the first tick at or after the processing, the previous ack before it."""
    meter.sent(seq, write_at)
    ack_prev = 0
    k = math.ceil(write_at / RES_S)
    while (t := k * RES_S) <= until:
        ack = seq if t >= write_at + delay else ack_prev
        meter.on_status(ack, t)
        ack_prev = ack
        k += 1


@pytest.mark.parametrize("delay", [0.0003, 0.0100, 0.0333, 0.0777])
def test_a_known_processing_delay_is_recovered_within_one_status_period(delay):
    m = RttMeter()
    _firmware(m, seq=5, write_at=0.0123, delay=delay)
    assert m.summary()["n"] == 1
    (rtt,) = m._samples  # the exact sample (the summary rounds to 10 µs)
    assert delay <= rtt < delay + RES_S + 1e-9  # an upper bound, within the resolution
    assert m.summary()["res_ms"] == pytest.approx(1.25)


def test_a_skipped_seq_is_dropped_and_never_guessed():
    m = RttMeter()
    m.sent(1, 0.0)  # lost on the wire: the G474 never processes it
    m.sent(2, 0.001)
    assert m.on_status(2, 0.010) is True  # the ack names 2 and has passed 1
    assert m.summary()["n"] == 1 and m.dropped == 1  # 1 is dropped, not timed from 2's ack
    assert m.on_status(2, 0.0108) is False  # no second sample from the same ack


def test_a_command_not_yet_named_stays_pending():
    m = RttMeter()
    m.sent(9, 0.0)
    assert m.on_status(0, 0.001) is False  # an earlier ack says nothing about 9
    assert m.on_status(9, 0.002) is True
    assert m.summary()["n"] == 1


def test_a_failed_write_is_discarded_so_no_ack_is_taken_for_it():
    m = RttMeter()
    m.sent(7, 0.0)
    m.discard(7)
    assert m.on_status(7, 0.005) is False and m.summary()["n"] == 0


def test_the_seq_wraps_at_16_bits():
    m = RttMeter()
    m.sent(0xFFFF, 0.0)  # written before the wrap
    m.sent(1, 0.001)  # the seq wrapped to 1
    assert m.on_status(1, 0.004) is True
    assert m.dropped == 1  # 0xFFFF is behind the ack now: dropped
    assert m.summary()["n"] == 1


def test_percentiles_and_the_per_run_window():
    m = RttMeter()
    for i, d in enumerate([0.002, 0.004, 0.006, 0.008, 0.100]):
        m.sent(i + 1, 0.0)
        m.on_status(i + 1, d)  # round trip d
    s = m.summary()
    assert s["n"] == 5 and s["max_ms"] == pytest.approx(100.0)
    assert s["p50_ms"] == pytest.approx(6.0) and s["p99_ms"] == pytest.approx(100.0)
    done = m.mark()  # the run ends: its window is returned, the next starts empty
    assert done["n"] == 5 and m.mark()["n"] == 0
    assert m.summary()["n"] == 5  # the rolling window keeps them


def test_fields_carry_the_resolution_and_the_drop_count():
    m = RttMeter()
    f = m.fields()
    assert f["rtt_n"] == 0 and f["rtt_p50_ms"] is None and f["rtt_res_ms"] == pytest.approx(1.25) and f["rtt_dropped"] == 0


def test_the_link_write_path_times_a_power_and_the_ack_completes_it_into_the_counters():
    """LinkCore._write records a POWER at its write; a STATUS naming it 10 ms later completes it into the link's rtt_* counters."""
    pipe = StubPipe()
    clock = Clock()
    core = LinkCore(connect=lambda: pipe, calib=IDENTITY, clock=clock, log=EventLog(clock=clock), link_timeout=0.5)
    core.tp = pipe
    core._write(wire.PowerCmd(3, "enable"))
    assert len(pipe.written) == 1 and 3 in core.rtt._pending  # timed at write
    tw = core.rtt._pending[3]
    core.rtt.on_status(3, tw + 0.010)  # the G474 processed it 10 ms later; the STATUS names it
    core.stats.update(core.rtt.fields())
    f = core.stats
    assert f["rtt_n"] == 1 and 9.9 <= f["rtt_p50_ms"] <= 11.3 and f["rtt_res_ms"] == pytest.approx(1.25)


def test_a_target_is_never_timed():
    pipe = StubPipe()
    clock = Clock()
    core = LinkCore(connect=lambda: pipe, calib=IDENTITY, clock=clock, log=EventLog(clock=clock), link_timeout=0.5)
    core.tp = pipe
    core._write(wire.Target(1.0, np.zeros(6)))  # no seq on the wire
    assert core.rtt._pending == {} and core.rtt.dropped == 0
