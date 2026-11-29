"""X47b: the USB round trip of the real link (host/rtt.py). Two sources, each an upper bound with one STATUS period (1.25 ms at 800 Hz):

- the TARGET count (STATUS.tgt): every applied TARGET is paired with its write, so a move gives a sample per tick. A lost TARGET is
  found by the in-flight depth (written − applied), whatever its cause; bad_crc is corroboration only;
- the ack (STATUS.ack): a POWER, CONFIG or ORIGIN, timed from its write to the STATUS that names its seq.

Pure: a synthetic G474 (its delay, its drops, its batching and stalls) against the meters; a stub pipe for the link's write path."""

from __future__ import annotations

import types

import numpy as np
import pytest

from host import wire
from host.calib import IDENTITY
from host.linkcore import LinkCore
from host.linkio import Clock, EventLog, LinkClosed
from host.rtt import RES_S, AckRtt, Rtt, TargetRtt
from tests.linkkit import StubPipe

D = 0.00777  # s: the G474's delay (not a multiple of the period, so no sample sits on a tick boundary)
EPS = 1e-9


def simulate(n: int, *, drop: frozenset = frozenset(), batch: int = 1, stall: tuple | None = None) -> Rtt:
    """A G474 for n TARGETs written every RES_S from the second tick on (the first STATUS comes before any TARGET, as the handshake
    guarantees). Write j (1-based) is written at (j+1)·RES_S and arrives D later. The G474 applies what has arrived on every `batch`-th
    tick (USB batching), or not during `stall` = (first tick, ticks) and then applies the backlog. A write in `drop` is never applied
    (its count skips it). One STATUS per tick. Returns the meters after the run."""
    r = Rtt(keep=n + 16)
    m = r.tgt
    applied = 0
    received = 0  # writes arrived at the G474
    applied_upto = 0  # writes the G474 has run through (applied or dropped)
    written = 0
    ticks = n + 200
    for k in range(1, ticks + 1):
        now = k * RES_S
        while written < n and (written + 2) * RES_S <= now + EPS:
            written += 1
            m.sent((written + 1) * RES_S)  # write number `written` is written at (written+1)·RES
        while received < n and (received + 2) * RES_S + D <= now + EPS:
            received += 1
        stalled = stall is not None and stall[0] <= k < stall[0] + stall[1]
        if k % batch == 0 and not stalled:
            while applied_upto < received:
                applied_upto += 1
                if applied_upto not in drop:
                    applied += 1
        m.on_status(applied & 0xFFFF, now)
    return r


def _rtts(meter: TargetRtt) -> list[float]:
    return [r for _, r in meter._samples]


def _in_range(x: float, batch: int = 1) -> bool:
    return D - EPS <= x < D + (batch + 1) * RES_S + EPS


def test_a_known_processing_delay_is_recovered_within_one_status_period():
    r = simulate(400)
    rtts = _rtts(r.tgt)
    assert len(rtts) >= 390 and all(_in_range(x) for x in rtts)
    assert r.tgt.dropped == 0 and r.tgt.realigns == 0
    assert r.fields()["rtt_res_ms"] == pytest.approx(1.25)


def test_a_dropped_target_with_no_crc_witness_is_found_and_its_samples_dropped():
    """The no-witness case: the frame was lost on the wire (or refused for its content) and nothing else in the stream says so."""
    r = simulate(2000, drop=frozenset({500}))
    assert r.tgt.dropped == 1 and r.tgt.realigns == 1
    rtts = _rtts(r.tgt)
    assert all(_in_range(x) for x in rtts), "a sample paired one TARGET off survived the recovery"
    lost = 2000 - 1 - len(rtts)  # the drop itself, and the samples the step cut
    print(f"\nsamples lost per drop (no witness, DEPTH_WIN 40): {lost}")
    assert 0 < lost < 120  # detection in one DEPTH_WIN plus a delay, and the purge margin: a bounded window, not the run


def test_after_detection_every_sample_is_correct_to_the_end_of_the_run():
    r = simulate(3000, drop=frozenset({500, 1500}))
    assert r.tgt.dropped == 2
    rtts = _rtts(r.tgt)
    assert len(rtts) > 2700 and all(_in_range(x) for x in rtts)


def test_jitter_in_the_depth_without_any_drop_is_not_a_step():
    """USB batching: the G474 applies every 4th tick, so the in-flight depth swings by four writes and the floor never moves."""
    r = simulate(2000, batch=4)  # (the falls after the last write are the writes stopping, not a backlog: not asserted)
    assert r.tgt.dropped == 0 and r.tgt.realigns == 0
    assert all(_in_range(x, batch=4) for x in _rtts(r.tgt))


def test_a_stall_shorter_than_the_window_is_not_a_step():
    """A 20 ms backlog (16 ticks) applied in a burst: the depth rises for those ticks and falls back, inside the window."""
    r = simulate(1500, stall=(600, 16))
    assert r.tgt.dropped == 0 and r.tgt.realigns == 0


def test_a_backlog_that_outlasts_the_window_is_undone_when_the_depth_falls_back():
    """A 60 ms stall (longer than DEPTH_WIN) looks like a loss while it lasts; the burst that clears it undoes the step."""
    r = simulate(1500, stall=(600, 48))
    assert r.tgt.dropped == 0, "a backlog was counted as a loss and not undone"
    assert r.tgt.realigns >= 2  # the step and its undo


def test_the_count_wraps_at_65536_without_a_realign():
    r = simulate(66000)
    assert r.tgt.dropped == 0 and r.tgt.realigns == 0 and r.tgt.unmatched == 0
    rtts = _rtts(r.tgt)
    assert rtts and all(_in_range(x) for x in rtts)


def test_the_first_status_aligns_and_earlier_writes_count_as_applied():
    m = TargetRtt()
    for t in (0.0, 0.00125, 0.0025, 0.00375, 0.005):
        m.sent(t)
    assert m.on_status(0, 0.00625) == 0 and m._base == 5
    m.sent(0.00625)
    assert m.on_status(1, 0.0075) == 1
    assert _rtts(m) == [pytest.approx(0.00125)]


def test_a_count_running_past_the_writes_is_a_reset_and_realigns():
    m = TargetRtt()
    m.on_status(0, 0.0)
    m.sent(0.00125)
    assert m.on_status(9, 0.0025) == 0
    assert m.realigns == 1 and m.dropped == 0 and _rtts(m) == []


def test_a_corrupted_config_is_corroboration_and_never_shifts_the_pairing():
    """bad_crc +1 from a corrupted CONFIG (or POWER) while its ack is awaited: its own loss, the TARGET pairing does not move."""
    pipe = StubPipe()
    clock = Clock()
    core = LinkCore(connect=lambda: pipe, calib=IDENTITY, clock=clock, log=EventLog(clock=clock), link_timeout=0.5)
    core.tp = pipe
    core._crc_witness(types.SimpleNamespace(bad_crc=4))  # the baseline
    core.rtt.ack.sent(7, 0.0)  # a CONFIG awaiting its ack
    core._crc_witness(types.SimpleNamespace(bad_crc=5))
    assert core.rtt.tgt.dropped == 0 and core.rtt.tgt.realigns == 0
    assert core.rtt.crc_frames == 1 and core.rtt.crc_while_waiting == 1
    assert core.stats["rtt_crc_frames"] == 1


def test_a_content_refused_target_with_no_crc_growth_is_still_found():
    """The content-refused case: nothing in the health frame moves; the depth alone finds it (the simulated loss never touches bad_crc)."""
    r = simulate(2000, drop=frozenset({1000}))
    assert r.tgt.dropped == 1 and r.crc_frames == 0


def test_fields_carry_both_sources_the_resolution_and_the_corroboration():
    f = Rtt().fields()
    assert f["rtt_n"] == 0 and f["rtt_p50_ms"] is None and f["rtt_res_ms"] == pytest.approx(1.25)
    assert f["rtt_dropped"] == 0 and f["rtt_fell"] == 0 and f["rtt_crc_frames"] == 0
    assert f["rtt_ack_n"] == 0 and f["rtt_ack_dropped"] == 0


def test_the_per_run_window_is_marked_and_summarised():
    m = TargetRtt()
    m.on_status(0, 0.0)
    for i in range(1, 6):
        m.sent(i * 0.001)
        m.on_status(i, i * 0.001 + 0.002)
    done = m.mark()
    assert done["n"] == 5 and done["p50_ms"] == pytest.approx(2.0)
    assert m.mark()["n"] == 0


def test_the_ack_source_times_a_command_to_the_status_that_names_it():
    a = AckRtt()
    a.sent(5, 0.0123)
    assert a.on_status(5, 0.0123 + 0.0100) is True
    assert a.summary()["n"] == 1 and 0.0100 <= a._samples[0] < 0.0100 + RES_S + EPS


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


def test_the_link_write_path_times_a_target_and_a_power_into_their_sources():
    pipe = StubPipe()
    clock = Clock()
    core = LinkCore(connect=lambda: pipe, calib=IDENTITY, clock=clock, log=EventLog(clock=clock), link_timeout=0.5)
    core.tp = pipe
    core._write(wire.PowerCmd(3, "enable"))
    assert 3 in core.rtt.ack._pending and core.rtt.tgt._n_written == 0
    core._write(wire.Target(1.0, np.zeros(6)))
    assert core.rtt.tgt._n_written == 1 and 1 in core.rtt.tgt._writes
    assert len(pipe.written) == 2


class _FastGate(StubPipe):
    """A G474 that applies a TARGET at once: its STATUS (the hook) is read before the write returns."""

    hook = None

    def write(self, data):
        super().write(data)
        if self.hook is not None:
            self.hook()


def test_a_status_that_counts_a_target_during_its_own_write_is_not_a_reset():
    """The race measured on the logs: recorded after the write, that STATUS counted a TARGET the meter had not seen (a false realign)."""
    pipe = _FastGate()
    clock = Clock()
    core = LinkCore(connect=lambda: pipe, calib=IDENTITY, clock=clock, log=EventLog(clock=clock), link_timeout=0.5)
    core.tp = pipe
    core.rtt.tgt.on_status(0, clock.now())  # aligned
    pipe.hook = lambda: core.rtt.tgt.on_status(1, clock.now() + 0.001)  # applied and read while the write is still in progress
    core._write(wire.Target(1.0, np.zeros(6)))
    assert core.rtt.tgt.realigns == 0 and core.rtt.tgt.dropped == 0
    assert len(core.rtt.tgt._samples) == 1


def test_a_failed_target_write_is_taken_back_out_of_the_count():
    pipe = StubPipe(fail_writes=True)
    clock = Clock()
    core = LinkCore(connect=lambda: pipe, calib=IDENTITY, clock=clock, log=EventLog(clock=clock), link_timeout=0.5)
    core.tp = pipe
    with pytest.raises(LinkClosed):
        core._write(wire.Target(1.0, np.zeros(6)))
    assert core.rtt.tgt._n_written == 0 and core.rtt.tgt._writes == {}
