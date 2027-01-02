"""hwc/motor/readhist.py machine_feed: a camera instant (camd's time.monotonic) finds the read the G474 stamped then, through the session's three
clocks (camera monotonic → link time, hwc/motor/clock.py Clock → G474 time, + θ host/clock/model.py). On the real hub every still said "the plate
moved" and every streamed row "no trusted encoder reads" (11-30): the reads were asked at camd's instants on the G474's clock."""

import time
from types import SimpleNamespace

import pytest
import numpy as np

from hwc.motor.clock import Clock
from hwc.motor.readhist import BACK, ReadHistory
from host.link.sessionfeed import machine_feed

THETA = 1234.5  # s: the G474's clock ahead of the link's (its boot, not the hub's)
LEGS = 6


def _session(clock, reads):
    """A served machine whose status is the last of `reads` [(G474 t, q)], θ fixed."""

    def status():
        t, q = reads[-1]
        return SimpleNamespace(t=np.full(LEGS, t), q=np.full(LEGS, q))

    return SimpleNamespace(
        machine=SimpleNamespace(status=status),
        calib=SimpleNamespace(zero_error=np.zeros(LEGS)),
        clock=clock,
        host=SimpleNamespace(sync=SimpleNamespace(theta=THETA, note=lambda: ""), cal=None),
    )


def test_a_camera_instant_finds_the_read_the_g474_stamped_then():
    clock = Clock()
    time.sleep(0.05)  # (link time is not the machine's monotonic: it starts at 0 when the clock is made)
    reads: list = []
    s = _session(clock, reads)
    feed = machine_feed(lambda: s)
    mono0 = time.monotonic()
    for k in range(5):  # reads 10 ms apart on the G474's clock, q = k
        reads.append((clock.at_monotonic(mono0 + 0.01 * k) + THETA, float(k)))
        feed.feed_once()
    q, v = feed.at([mono0 + 0.025])  # between the 3rd and 4th read
    np.testing.assert_allclose(q[0], 2.5, atol=1e-6)
    np.testing.assert_allclose(v[0], 100.0, rtol=1e-6)
    assert np.isnan(
        feed.hist.at([mono0 + 0.025])[0]
    ).all()  # the instant as it was (the bug): on no clock the reads are on


def test_a_new_session_starts_an_empty_history():
    clock = Clock()
    old: list = []
    new: list = []
    live = [_session(clock, old)]
    feed = machine_feed(lambda: live[0])
    mono0 = time.monotonic()
    for k in range(3):
        old.append((clock.at_monotonic(mono0 + 0.01 * k) + THETA, float(k)))
        feed.feed_once()
    assert np.isfinite(feed.at([mono0 + 0.015])[0]).all()
    live[0] = _session(clock, new)  # the machine was reopened
    new.append((clock.at_monotonic(mono0 + 0.03) + THETA, 9.0))
    feed.feed_once()
    assert np.isnan(feed.at([mono0 + 0.015])[0]).all()  # the closed session's reads answer no instant


@pytest.mark.timing  # a timing claim: clock readings agree within a few ms (a speed; oscar's clock)
def test_link_time_at_a_monotonic_instant_is_link_time_then():
    clock = Clock()
    m = time.monotonic()
    assert abs(clock.at_monotonic(m) - clock.now()) < 5e-3
    clock.set_scale(2.0)  # (a sim's timescale: link time runs at 2 from the change)
    m = time.monotonic()
    t = clock.now()
    assert abs(clock.at_monotonic(m + 1.0) - (t + 2.0)) < 1e-2


def test_the_reads_of_a_g474_that_restarted_are_kept_and_those_of_its_clock_before_are_dropped():
    """A G474 reset under a running hub (a flash, bench 12-11): its clock starts at 0 again. Every read was then older than the newest kept and
    dropped, so no camera row found a read until the board's uptime passed its last one (`t -3826.489 s from the newest read`, 73 min to wait)."""
    hist = ReadHistory(6)

    def status(t, q):
        return SimpleNamespace(t=np.full(LEGS, t), q=np.full(LEGS, q))

    for k in range(5):
        hist.feed(status(4100.0 + 0.01 * k, float(k)))
    for k in range(5):  # the board restarted: 270 s on its new clock
        assert hist.feed(status(270.0 + 0.01 * k, 10.0 + k)) == LEGS
    np.testing.assert_allclose(hist.at([270.025])[0][0], 12.5, atol=1e-9)
    assert np.isnan(hist.at([4100.02])[0]).all()  # the reads of the clock before are no longer anybody's
    assert hist.feed(status(270.04, 14.0)) == 0  # a status seen again is still not a read
    assert hist.feed(status(270.04 - BACK / 2, 99.0)) == 0  # and a stamp a little behind is an old read, not a restart
    np.testing.assert_allclose(hist.at([270.035])[0][0], 13.5, atol=1e-9)


def test_at_reads_only_around_the_instant_and_says_what_the_whole_history_would():
    """`at` converts only the reads near its instants (the whole history held the tick: 12-12): the same answer as over all of them."""
    rng = np.random.default_rng(0)
    h = ReadHistory(6, keep=300)
    t = np.zeros(6)
    for _ in range(500):  # past `keep`, each drive on its own stamps, with gaps past GAP_MAX
        t = t + rng.choice([0.015, 0.02, 0.09], 6, p=[0.6, 0.35, 0.05])
        h.feed(SimpleNamespace(t=t.copy(), q=rng.normal(size=6)))
    whole = ReadHistory(6, keep=300)
    whole.t, whole.q = h.t, h.q
    whole.around = lambda i, ts: (np.asarray(whole.t[i]), np.asarray(whole.q[i]))
    first, last = min(x[0] for x in h.t), max(x[-1] for x in h.t)
    asks = [
        [first - 1],
        [last + 1],
        [h.t[0][0]],
        [h.t[0][-1]],
        [np.nan],
        [first + 0.5, np.nan],
        rng.uniform(first - 0.1, last + 0.1, 40),
    ]
    asks += [[x] for x in rng.uniform(first - 0.1, last + 0.1, 200)]
    for ts in asks:
        for got, want in zip(h.at(ts), whole.at(ts), strict=True):
            np.testing.assert_array_equal(got, want)


def test_machine_feed_never_pairs_reads_across_sessions():
    clock = Clock()
    base = time.monotonic()
    old_reads = []
    old = _session(clock, old_reads)
    current = [old]
    feed = machine_feed(lambda: current[0])
    for k in range(3):
        old_reads.append((clock.at_monotonic(base + 0.01 * k) + THETA, float(k)))
        feed.feed_once()
    assert np.isfinite(feed.at([base + 0.015])[0]).all()
    new_reads = []
    new = _session(clock, new_reads)
    current[0] = new
    assert np.isnan(feed.at([base + 0.015])[0]).all()
    assert feed.source_current(new)  # independent optical pose remains available without encoder pairs
    for k in range(3):
        new_reads.append((clock.at_monotonic(base + 0.03 + 0.01 * k) + THETA, 10.0 + k))
        feed.feed_once()
    assert np.isnan(feed.at([base + 0.025])[0]).all()
    np.testing.assert_allclose(feed.at([base + 0.045])[0], 11.5, atol=1e-5)


def test_why_names_a_missing_link_time_base_instead_of_drifting_per_leg():
    """#1667: with no board clock fit yet θ is unknown (NaN); the why named that state, not a distance from a
    NaN instant per leg (and not the fit's old guessed 0)."""
    from hwc.motor.fwcfg import const
    from host.clock.model import ClockModel

    clock = Clock()
    s = _session(clock, [(clock.now() + THETA, 0.0)])
    s.host.sync = ClockModel(const("RISE"), const("PLAY_REBASE"))  # unsampled: theta NaN
    feed = machine_feed(lambda: s)
    why = feed.why(time.monotonic())
    assert why.startswith("no link time base")
    assert "θ unknown" in why


def test_machine_feed_drops_poll_when_session_changes_between_status_and_zero():
    clock = Clock()
    reads = [(clock.now() + THETA, 1.0)]
    old = _session(clock, reads)
    new = _session(clock, [(clock.now() + THETA, 2.0)])
    current = [old]
    status = old.machine.status

    def switch_during_status():
        result = status()
        current[0] = new
        return result

    old.machine.status = switch_during_status
    feed = machine_feed(lambda: current[0])
    feed.feed_once()
    assert np.isnan(feed.at([time.monotonic()])[0]).all()
    assert all(not t for t in feed.hist.t)
