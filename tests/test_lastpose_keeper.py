"""host/safety/lastpose.py `Keeper`: the reference written from a live link (a steady crank, owed stop writes, slow writes), against a stubbed machine."""

import math
import threading
from types import SimpleNamespace
from typing import Any, cast

import pytest

from hwc.ops import durable
from host.safety import continuity as c
from host.safety.lastpose import HOUSEKEEP, Keeper

from host.calrun.rezero import TURN  # one crank turn (the single definition, host/calrun/rezero.py)
from tests.manualclock import ManualClock


def crank_stub(clock):
    """The machine a Keeper reads: its clock, the link up, a STATUS whose q the test sets."""
    m = SimpleNamespace(
        clock=clock,
        q=[0.0] * 6,
        state="on",
        qok=0x3F,
        lost=None,
        rx=0.0,
        hold_enable=None,
        jumps=0,
        calib=SimpleNamespace(sign=[1] * 6, turns=[0] * 6, rev=0),
    )
    m.status = lambda: SimpleNamespace(state=m.state, q=list(m.q))
    return cast(Any, m)  # a test double: the Keeper's machine, duck-typed


def test_a_steady_crank_keeps_its_reference_current(tmp_path):
    """A crank at 3 deg/s moves 6 deg per write period, more than the 5.6 deg a file-judged write may follow: the file used to freeze there,
    and the stop's write was then refused, so Enable held. Judged against the last sample it follows the crank; the stop writes it."""
    clock = ManualClock()
    m = crank_stub(clock)
    p = str(tmp_path / "last_pose.json")
    k = Keeper(m, p)
    c.seed_last_pose(p, m.q, k.frame(), 1, 0.0, qok=0x3F)
    rate = math.radians(3.0)
    for i in range(1, 301):  # 30 s of housekeeping passes at 10 Hz
        clock.t = m.rx = i * HOUSEKEEP
        m.q = [rate * clock.t] + [0.0] * 5
        k.housekeep()
    assert abs(_file_q(p, k)[0] - m.q[0]) < math.radians(6.5)  # within one period of the crank
    m.state = "stopped"
    clock.t = m.rx = 30.1
    k.housekeep()  # the forced write at the stop
    assert abs(_file_q(p, k)[0] - m.q[0]) < math.radians(0.05)
    k.check()
    assert k.held is None


def _file_q(p, k):
    lp = c.read_last_pose(p, k.frame())
    assert lp is not None
    return lp.q


def test_a_stop_write_is_owed_until_the_reads_are_good_again(tmp_path):
    """The stop's write is not forfeited by a pass whose qok is not ALL: it is made at the first good pass the period allows."""
    clock = ManualClock()
    m = crank_stub(clock)
    p = str(tmp_path / "last_pose.json")
    k = Keeper(m, p)
    c.seed_last_pose(p, m.q, k.frame(), 1, 0.0, qok=0x3F)
    clock.t = m.rx = 0.1
    k.housekeep()  # on: the continuity trail starts
    m.state, m.qok, m.q = "stopped", 0x37, [0.05] + [0.0] * 5  # the stop, with leg 0's angle unknown
    clock.t = m.rx = 0.2
    k.housekeep()
    assert _file_q(p, k)[0] == 0.0
    m.qok = 0x3F
    clock.t = m.rx = 2.5
    k.housekeep()
    assert _file_q(p, k)[0] == pytest.approx(0.05)


def test_a_fast_crank_keeps_its_reference_and_a_relabel_stops_it(tmp_path):
    """A Stream at 2 Hz moved a crank past half a turn between two housekeeping passes (the bench, 2026-11-30): judged sample to sample the
    reference stopped there for the session and the next Enable was held. The link judges every STATUS (`jumps`); the reference follows
    any speed while no relabel came, and stops at the first one."""
    clock = ManualClock()
    m = crank_stub(clock)
    m.jumps = 0
    p = str(tmp_path / "last_pose.json")
    k = Keeper(m, p)
    c.seed_last_pose(p, m.q, k.frame(), 1, 0.0, qok=0x3F)
    for i in range(1, 41):  # 4 s, a leg swinging 0.8 turn between passes
        clock.t = m.rx = i * HOUSEKEEP
        m.q = [0.8 * TURN * (i % 2)] + [0.0] * 5
        k.housekeep()
    m.state = "stopped"
    clock.t = m.rx = 4.1
    k.housekeep()  # the stop's write
    assert _file_q(p, k)[0] == pytest.approx(m.q[0])
    k.check()
    assert k.held is None
    m.state, m.jumps, m.q = "on", 1, [TURN] + [0.0] * 5  # a relabel: the reference stays where it was
    clock.t = m.rx = 6.5
    k.housekeep()
    m.state = "stopped"
    clock.t = m.rx = 9.0
    k.housekeep()
    assert _file_q(p, k)[0] == pytest.approx(0.0)


def _slow_writes(monkeypatch):
    """Holds every durable write at its start until `release` is set; `in_write` says one is in progress."""
    in_write, release = threading.Event(), threading.Event()
    real = durable.replace_file

    def slow(path, data, **kw):
        in_write.set()
        assert release.wait(5)
        real(path, data, **kw)

    monkeypatch.setattr(durable, "replace_file", slow)
    return in_write, release


def test_enable_is_not_held_behind_a_slow_reference_write(tmp_path, monkeypatch):
    """The reference's fsync can take hundreds of ms (F_FULLFSYNC's tail): Enable's check takes only the state lock, so it returns while a write is in progress."""
    clock = ManualClock()
    m = crank_stub(clock)
    p = str(tmp_path / "last_pose.json")
    k = Keeper(m, p)
    c.seed_last_pose(p, m.q, k.frame(), 1, 0.0, qok=0x3F)
    clock.t = m.rx = 0.1
    k.housekeep()  # the trail starts
    m.q = [0.02] + [
        0.0
    ] * 5  # (a small move: the check judges the file, which is still the old reference while the write runs)
    clock.t = m.rx = 2.5  # a period later, a leg moved: a write is due
    in_write, release = _slow_writes(monkeypatch)
    writer = threading.Thread(target=k.housekeep)
    writer.start()
    try:
        assert in_write.wait(5)
        enabled = threading.Event()
        threading.Thread(target=lambda: (k.check(), enabled.set()), daemon=True).start()
        assert enabled.wait(2), "Enable's check waited for the durable write"
    finally:
        release.set()
        writer.join(5)
    assert _file_q(p, k)[0] == pytest.approx(0.02) and k.held is None


def test_a_seed_never_lands_inside_a_pass_write(tmp_path, monkeypatch):
    """A rezero seed waits for a pass's write in flight, so the pass cannot overwrite the seeded reference with its older sample."""
    clock = ManualClock()
    m = crank_stub(clock)
    p = str(tmp_path / "last_pose.json")
    k = Keeper(m, p)
    c.seed_last_pose(p, m.q, k.frame(), 1, 0.0, qok=0x3F)
    clock.t = m.rx = 0.1
    k.housekeep()
    m.q = [0.5] + [0.0] * 5
    clock.t = m.rx = 2.5
    in_write, release = _slow_writes(monkeypatch)
    writer = threading.Thread(target=k.housekeep)
    writer.start()
    seeded = threading.Event()
    try:
        assert in_write.wait(5)
        m.q = [1.0] + [0.0] * 5
        threading.Thread(target=lambda: (k.seed(m.calib, 9), seeded.set()), daemon=True).start()
        assert not seeded.wait(0.3), "the seed ran while a pass's write was in flight"
    finally:
        release.set()
        writer.join(5)
    assert seeded.wait(5)
    assert _file_q(p, k)[0] == pytest.approx(1.0)
