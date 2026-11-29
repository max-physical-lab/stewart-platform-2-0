"""X47b: the USB round trip of the real link (host/rtt.py). Two sources, each an upper bound with one STATUS period (1.25 ms at 800 Hz):

- the TARGET count (STATUS.tgt): every applied TARGET is paired with its write, so a move gives a sample per tick;
- the ack (STATUS.ack): a POWER, CONFIG or ORIGIN, timed from its write to the STATUS that names its seq.

Pure: a synthetic G474 (its processing delay, its drops, its counters) against the meters; a stub pipe for the link's own write path."""

from __future__ import annotations

import math
import types

import numpy as np
import pytest

from host import wire
from host.calib import IDENTITY
from host.linkcore import LinkCore
from host.linkio import Clock, EventLog
from host.rtt import RES_S, AckRtt, Rtt, TargetRtt
from tests.linkkit import StubPipe

D = 0.00777  # s: the G474's processing delay (not a multiple of the period, so no sample sits on a tick boundary)


def simulate(n: int, delay: float = D, drop: frozenset = frozenset(), health_every: int = 80) -> Rtt:
    """A G474 for n TARGETs written every RES_S from the second tick on (the first STATUS comes before any TARGET, as the handshake
    guarantees): write i (1-based) is written at (i+1)·RES_S and applied at (i+1)·RES_S + delay, unless it is in `drop` (the frame is
    rejected: the count skips it, and bad_crc counts it). STATUS every RES_S tick; a health frame every `health_every` ticks hands the
    link the rejected count (LinkCore._count_drops' rule). Returns the meters after the run."""
    r = Rtt(keep=n + 16)  # every sample kept: the window checks below count them
    tgt_m = r.tgt
    applied = 0
    rejected = 0
    next_write = next_apply = 1
    last_bad, since = None, -math.inf
    ticks = int((n * RES_S + delay + 0.3) / RES_S)
    for k in range(1, ticks + 1):
        now = k * RES_S
        while next_write <= n and (next_write + 1) * RES_S <= now + 1e-12:
            tgt_m.sent((next_write + 1) * RES_S)
            next_write += 1
        while next_apply <= n and (next_apply + 1) * RES_S + delay <= now + 1e-12:
            if next_apply in drop:
                rejected += 1
            else:
                applied += 1
            next_apply += 1
        if k % health_every == 0:
            if last_bad is not None and rejected > last_bad:
                tgt_m.dropped_by(rejected - last_bad, since)
            last_bad, since = rejected, now
        tgt_m.on_status(applied & 0xFFFF, now)
    return r


def _rtts(meter: TargetRtt) -> list[float]:
    return [r for _, r in meter._samples]


def test_a_known_processing_delay_is_recovered_within_one_status_period():
    r = simulate(400)
    rtts = _rtts(r.tgt)
    assert len(rtts) >= 390  # every applied TARGET but the last few still in flight at the end of the run
    assert all(D - 1e-9 <= x < D + RES_S + 1e-9 for x in rtts)  # an upper bound, within the resolution
    assert r.fields()["rtt_res_ms"] == pytest.approx(1.25)


def test_one_dropped_target_is_witnessed_realigned_and_its_window_dropped():
    r = simulate(2000, drop=frozenset({500}))
    assert r.tgt.dropped == 1 and r.tgt.realigns >= 1
    rtts = _rtts(r.tgt)
    assert len(rtts) > 1800  # the window around the drop is gone, the rest is not
    assert all(D - 1e-9 <= x < D + RES_S + 1e-9 for x in rtts), "a sample paired one TARGET off survived the drop"


def test_the_count_wraps_at_65536_without_a_realign():
    r = simulate(66000)  # the applied count passes 65536
    assert r.tgt.dropped == 0 and r.tgt.realigns == 0 and r.tgt.unmatched == 0
    rtts = _rtts(r.tgt)
    assert rtts and all(D - 1e-9 <= x < D + RES_S + 1e-9 for x in rtts)


def test_the_first_status_aligns_and_earlier_writes_count_as_applied():
    m = TargetRtt()
    for t in (0.0, 0.00125, 0.0025, 0.00375, 0.005):
        m.sent(t)  # written before the first STATUS: counted as applied
    assert m.on_status(0, 0.00625) == 0 and m._base == 5  # aligned, no sample
    m.sent(0.00625)
    assert m.on_status(1, 0.0075) == 1  # the next applied is the first write after alignment
    assert _rtts(m) == [pytest.approx(0.00125)]


def test_a_count_running_past_the_writes_is_a_reset_and_realigns():
    m = TargetRtt()
    m.on_status(0, 0.0)
    m.sent(0.00125)
    assert m.on_status(9, 0.0025) == 0  # counts 9 applied where 1 was written: the G474 reset, not a drop
    assert m.realigns == 1 and m.dropped == 0 and _rtts(m) == []


def test_a_drop_witness_moves_the_pairing_and_drops_the_window_since_its_health_frame():
    m = TargetRtt()
    m.on_status(0, 0.0)
    for i in range(1, 6):
        m.sent(i * RES_S)
    m.on_status(4, 0.0063)  # four applied: samples for writes 1..4
    before = len(_rtts(m))
    m.dropped_by(1, since=0.0)  # the G474 rejected one of ours since the last health frame
    assert m.dropped == 1 and m.realigns == 1
    assert before == 4 and _rtts(m) == []  # the window since 0.0 (less DROP_MARGIN): all four go


def test_fields_carry_both_sources_and_the_resolution():
    r = Rtt()
    f = r.fields()
    assert f["rtt_n"] == 0 and f["rtt_p50_ms"] is None and f["rtt_res_ms"] == pytest.approx(1.25)
    assert f["rtt_dropped"] == 0 and f["rtt_ack_n"] == 0 and f["rtt_ack_dropped"] == 0


def test_the_per_run_window_is_marked_and_summarised():
    m = TargetRtt()
    m.on_status(0, 0.0)
    for i in range(1, 6):
        m.sent(i * 0.001)
        m.on_status(i, i * 0.001 + 0.002)  # round trip 2 ms each
    done = m.mark()
    assert done["n"] == 5 and done["p50_ms"] == pytest.approx(2.0)
    assert m.mark()["n"] == 0  # the next run starts empty


def test_the_ack_source_times_a_command_to_the_status_that_names_it():
    a = AckRtt()
    a.sent(5, 0.0123)
    assert a.on_status(5, 0.0123 + 0.0100) is True
    assert a.summary()["n"] == 1 and 0.0100 <= a._samples[0] < 0.0100 + RES_S + 1e-9


def test_the_ack_source_drops_a_skipped_seq_and_never_guesses():
    a = AckRtt()
    a.sent(1, 0.0)  # lost: never processed
    a.sent(2, 0.001)
    assert a.on_status(2, 0.010) is True
    assert a.dropped == 1 and a.summary()["n"] == 1
    assert a.on_status(2, 0.0108) is False  # no second sample from the same ack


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


def test_the_link_write_path_times_a_target_and_a_power_into_their_sources():
    pipe = StubPipe()
    clock = Clock()
    core = LinkCore(connect=lambda: pipe, calib=IDENTITY, clock=clock, log=EventLog(clock=clock), link_timeout=0.5)
    core.tp = pipe
    core._write(wire.PowerCmd(3, "enable"))
    assert 3 in core.rtt.ack._pending and core.rtt.tgt._n_written == 0  # a POWER is an ack sample, not a TARGET one
    core._write(wire.Target(1.0, np.zeros(6)))
    assert core.rtt.tgt._n_written == 1 and 1 in core.rtt.tgt._writes  # a TARGET is timed after its write
    assert len(pipe.written) == 2


def test_a_health_frame_with_a_higher_bad_crc_is_a_drop_witness_on_the_link():
    pipe = StubPipe()
    clock = Clock()
    core = LinkCore(connect=lambda: pipe, calib=IDENTITY, clock=clock, log=EventLog(clock=clock), link_timeout=0.5)
    core.tp = pipe
    core._count_drops(types.SimpleNamespace(bad_crc=10), 1.0)  # the first health frame sets the baseline
    core._count_drops(types.SimpleNamespace(bad_crc=12), 1.1)  # two frames rejected since
    assert core.rtt.tgt.dropped == 0  # not aligned yet: nothing to rebase
    core.rtt.tgt.on_status(0, 1.0)  # aligned at the first STATUS
    core._count_drops(types.SimpleNamespace(bad_crc=14), 1.2)
    assert core.rtt.tgt.dropped == 2
    core._count_drops(types.SimpleNamespace(bad_crc=3), 1.3)  # a G474 reset: the counter went back, no witness
    assert core.rtt.tgt.dropped == 2
