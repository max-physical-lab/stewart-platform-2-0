"""A device clock mapped to the host's (host/clock/model.py): restarts, other host clocks' offsets, a fake clock with a known offset,
drift and queueing, pings; and the G474's reads carried (host/session/host.py Reading)."""

import numpy as np
import pytest

from host.clock.model import ClockModel
from hwc.motor.fwcfg import const
from hwc.serve.machine.reading import AGE_MAX, Reading

RISE, REBASE = const("RISE"), const("PLAY_REBASE")


class _G474(ClockModel):
    """The G474's feed as the host gives it: each STATUS's `now` and `off`."""

    def __init__(self):
        super().__init__(RISE, REBASE)

    def status(self, t, now, off=float("nan")):
        self.sample(t, now, off)


def test_theta_is_unknown_until_a_sample_and_a_nonfinite_sample_is_refused():
    """#1667: the initial θ was a guessed 0.0, so camera instants mapped onto the board's clock as if the fit were
    exact (felix 12-15: θ +0.0000 with every read ~1.9 s from the mapped instant). Unknown is NaN, and the note says
    so; a sample with no finite arrival or stamp is not taken (it would poison the least)."""
    import math

    m = ClockModel(RISE, REBASE)
    assert math.isnan(m.theta) and math.isnan(m.local(10.0))
    assert m.note() == "θ unknown (no sample yet)"
    assert not m.sample(float("nan"), 80.0) and not m.sample(10.0, float("nan"))
    assert math.isnan(m.theta)
    m.sample(10.0, 80.0)
    assert m.theta == pytest.approx(70.0)
    mirrored = ClockModel(
        RISE, REBASE
    )  # (the REAL runner mirrors the daemon's fit; up/off stay unsampled on this host)
    mirrored.theta = 151465.69
    assert "mirrored" in mirrored.note() and "nan" not in mirrored.note()


def test_a_g474_that_restarts_moves_the_uplink_offset_but_a_latency_spike_does_not():
    s = _G474()
    s.status(10.0, 80.0)  # the G474 is 70 s ahead: arrival - now = -70
    assert s.up == pytest.approx(-70.0)
    s.status(10.05, 80.0 - 0.5 + 0.05)  # half a second late: latency, the minimum stays (up to its leak)
    assert s.up == pytest.approx(-70.0, abs=1e-3)
    s.status(100.0, 2.0)  # restarted: its clock from 0 again, 90 s on
    assert s.up == pytest.approx(98.0)
    s.status(100.1, 2.1)
    assert s.up == pytest.approx(98.0, abs=RISE * 0.2 + 1e-9)
    assert s.local(100.1) == pytest.approx(2.1)  # theta = -up while the G474 has no offset of its own


def test_an_offset_of_another_host_clock_is_not_this_links():
    """A G474 found on keeps the last host's offset (the emulator's stand-in tags from -1000 s) until this host's frames come, and none go
    while it is stopped: a round trip (off + up) past REBASE is not a latency, so theta is the uplink's alone, not 500 s off."""
    s = _G474()
    s.status(7.50, 7.46, off=1002.04)  # up 0.04: the G474 and the host on one clock; off: the stand-in's epoch
    assert s.theta == pytest.approx(-0.04) and s.local(7.5) == pytest.approx(7.46)
    s.status(7.75, 7.71, off=0.045)  # this host's frames in: its own least down latency, NTP's midpoint again
    assert s.theta == pytest.approx((0.045 - 0.04) / 2, abs=1e-3)


def test_an_offset_of_an_earlier_host_clock_is_not_this_links_either():
    """A hub restarted while the machine is off: the G474 keeps the previous hub's offset, whose link time began 5241 s before this one's
    (its tags larger: off + up = −5241 s, felix 11-30). The guard was one-sided: θ came out the midpoint, 2620 s off, and no camera frame
    found an encoder read near it. theta is the uplink's alone."""
    s = _G474()
    s.status(12.0, 20913.7, off=15660.7967)  # the G474 up 5.8 h; this hub's link time 12 s
    assert s.theta == pytest.approx(20901.7, abs=1e-6) and s.local(12.0) == pytest.approx(20913.7)


def test_a_read_is_carried_at_its_rate_only_a_little_way_and_never_back():
    r = Reading(np.array([5.0, 5.0]), np.array([1.0, 1.0]), np.array([2.0, 2.0]))
    assert r.at(5.01)[0] == pytest.approx(1.02)
    assert r.at(60.0)[0] == pytest.approx(1.0 + 2.0 * AGE_MAX)  # a clock map off by 55 s: not 110 rad away
    assert r.at(-30.0)[0] == pytest.approx(1.0)  # a map ahead of the read: the read as it is


def _fake(seed, drift, secs=60.0, rate=1000.0, ping_every=0.5, floor=0.5e-3, queue=2e-3):
    """A device whose clock is the host's · (1 + drift) + 3.2 s, each way `floor` s plus an exponential queue (mean `queue`) and a 30 ms
    spike one sample in 20. Yields ("s", t_in, dev) one-way samples at `rate` and ("p", sent, dev, back) pings: with the true θ(t)."""
    rng = np.random.default_rng(seed)

    def lat():
        return floor + rng.exponential(queue) + (0.03 if rng.random() < 0.05 else 0.0)

    def dev(t):
        return t * (1 + drift) + 3.2

    out, next_ping = [], 0.25
    for t in np.arange(0.0, secs, 1 / rate):
        out.append((t + lat(), ("s", dev(t))))
        if t >= next_ping:
            down, up = lat(), lat()
            out.append((t + down + up, ("p", t, dev(t + down))))
            next_ping += ping_every
    out.sort(key=lambda r: r[0])
    return out, (lambda t: dev(t) - t)


@pytest.mark.parametrize("drift", [-40e-6, 0.0, 40e-6])
def test_a_fake_clock_is_tracked_within_its_least_latency(drift):
    """Known offset 3.2 s, drift ±40 ppm (a crystal's; RISE is 200 ppm), queueing and spikes: θ from the one-way samples alone is the
    truth less the uplink floor (its least latency, unseen without a ping), within 0.15 ms (measured ≤ 0.11 ms, 3 seeds × 3 drifts);
    with pings both floors cancel (equal here), but the downlink's least is made of 2 pings a s, and leaks RISE × 0.5 s = 0.1 ms
    between them: θ is half that excess off, measured p50 0.20–0.29 ms, max 0.96 ms (10 pings a s: p50 0.07–0.11, max 0.36). Both drift
    signs: a falling least follows at once, a rising one by the leak."""
    one, two = ClockModel(RISE, REBASE), ClockModel(RISE, REBASE)
    rows, truth = _fake(7, drift)
    err1, err2 = [], []
    for t_in, (kind, *v) in rows:
        if kind == "s":
            one.sample(t_in, v[0])
            two.sample(t_in, v[0])
        else:
            two.ping(v[0], v[1], t_in)
        if t_in > 1.0:
            err1.append(one.theta - truth(t_in))
            err2.append(two.theta - truth(t_in))
    err1, err2 = np.array(err1), np.array(err2)
    assert np.all(np.abs(err1 + 0.5e-3) < 0.15e-3)  # −floor, ± the leak and queue
    assert np.median(np.abs(err2)) < 0.35e-3 and np.all(np.abs(err2) < 1.0e-3)
    assert two.host(two.local(42.0)) == pytest.approx(42.0)


def test_a_device_that_restarts_between_pings_starts_its_downlink_again():
    """A ping answered from a restarted clock (its time from 0: dev − sent drops by far more than REBASE) is not a latency: the downlink
    offset starts again with it, and θ follows the new clock at once."""
    m = ClockModel(RISE, REBASE)
    m.ping(100.0, 600.001, 100.002)  # device 500 s ahead
    assert m.theta == pytest.approx(500.0, abs=1e-6)
    m.ping(200.0, 2.001, 200.002)  # restarted: its clock at 2 s
    assert m.theta == pytest.approx(-198.0, abs=1e-6)
    assert not m.ping(201.0, float("nan"), 201.002) and not m.ping(
        202.0, 4.0, 201.9
    )  # no time; an answer before its ping
