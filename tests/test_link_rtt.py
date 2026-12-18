"""The round trip of the real link from frames that carry an ack (host/link/rtt.py). Pure: a stub pipe and the link's own
handlers. The count-based TARGET source is gone; there is no probe (no ack the safety rules allow under power)."""

from __future__ import annotations

import math
import types

import numpy as np
import pytest

from host.link import wire
from host.link.calmodel import IDENTITY
from host.link.linkcore import LinkCore
from host.base.clock import Clock
from host.base.eventlog import EventLog
from host.link.linkrx import crc_witness
from host.link.rtt import RES_S, AckRtt, Rtt
from tests.linkkit import StubPipe

EPS = 1e-9


def _core(pipe: StubPipe | None = None) -> LinkCore:
    pipe = pipe or StubPipe()
    clock = Clock()
    core = LinkCore(connect=lambda: pipe, calib=IDENTITY, clock=clock, log=EventLog(clock=clock), link_timeout=0.5)
    core.tp = pipe
    return core


def test_a_known_processing_delay_is_recovered_within_one_status_period():
    a = AckRtt()
    for i in range(200):
        seq, t = i + 1, i * 0.01
        a.sent(seq, t)
        d = 0.0003 + 0.00037 * (i % 13)  # a fixed set of processing delays, below one period apart
        now = math.ceil((t + d) / RES_S) * RES_S  # the first STATUS tick at or after the processing
        a.on_status(seq, now)
    assert len(a.samples) == 200
    for i, x in enumerate(a.samples):
        d = 0.0003 + 0.00037 * (i % 13)
        assert d - EPS <= x < d + RES_S + EPS, (i, x, d)


def test_a_target_is_not_a_round_trip_sample_and_is_not_counted():
    core = _core()
    core.write(wire.Target(1.0, np.zeros(6)))
    assert core.rtt.ack.pending == {} and core.rtt.ack.summary()["n"] == 0
    assert not hasattr(core.rtt, "tgt")  # the count-based source is gone


def test_fields_carry_the_ack_round_trip_and_the_corroboration():
    f = Rtt().fields()
    assert f["rtt_n"] == 0 and f["rtt_p50_ms"] is None and f["rtt_res_ms"] == pytest.approx(1.25)
    assert f["rtt_dropped"] == 0 and f["rtt_crc_frames"] == 0


def test_the_corroboration_counts_a_bad_crc_growth_and_never_samples_or_shifts():
    core = _core()
    crc_witness(core, types.SimpleNamespace(bad_crc=4))  # pyright: ignore[reportArgumentType]  # (crc_witness reads only bad_crc: a stub, not a full HealthMsg)
    core.rtt.ack.sent(7, 0.0)
    crc_witness(core, types.SimpleNamespace(bad_crc=5))  # pyright: ignore[reportArgumentType]  # (as above)
    assert core.rtt.crc_frames == 1 and core.rtt.crc_while_waiting == 1
    assert core.stats["rtt_crc_frames"] == 1 and core.rtt.ack.summary()["n"] == 0


def test_the_ack_source_times_a_command_to_the_status_that_names_it():
    a = AckRtt()
    a.sent(5, 0.0123)
    assert a.on_status(5, 0.0123 + 0.0100) is True
    assert a.summary()["n"] == 1 and 0.0100 <= a.samples[0] < 0.0100 + RES_S + EPS


def test_the_ack_source_drops_a_skipped_seq_and_never_guesses():
    a = AckRtt()
    a.sent(1, 0.0)
    a.sent(2, 0.001)
    assert a.on_status(2, 0.010) is True
    assert a.dropped == 1 and a.summary()["n"] == 1
    assert a.on_status(2, 0.0108) is False


def test_the_ack_seq_wraps_at_16_bits():
    a = AckRtt()
    a.sent(0xFFFF, 0.0)
    a.sent(1, 0.001)
    assert a.on_status(1, 0.004) is True and a.dropped == 1 and a.summary()["n"] == 1


def test_a_failed_command_write_is_discarded_so_no_ack_is_taken_for_it():
    a = AckRtt()
    a.sent(7, 0.0)
    a.discard(7)
    assert a.on_status(7, 0.005) is False and a.summary()["n"] == 0
