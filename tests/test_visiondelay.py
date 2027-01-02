"""host/camera/visiondelay.py and host/link/readhist.py: the camera's time offset from the motion it saw, on synthetic encoders and rows (no hardware)."""

from types import SimpleNamespace

import numpy as np
import pytest

from host.camera import visiondelay as VD
from host.link.readhist import GAP_MAX, ReadHistory

LEGS = 6
RNG = np.random.default_rng(7)


AMP = np.radians(10.0)  # rad: the test motion's amplitude (velocity up to 63 °/s at 1 Hz)


def truth(t, amp=AMP, f=1.0):
    """The true crank angles (rad) at host time t (N,) -> (N, legs): phases spread over the legs."""
    phase = np.linspace(0.0, 1.3, LEGS)
    return amp * np.sin(2 * np.pi * f * t[:, None] + phase[None, :])


ZERO = np.radians(0.3)  # the encoders' zero offset per leg (constant: the estimate must not depend on it)


def encoders(t_end=5.0, hz=67.0, zero=ZERO):
    """Each drive read at its own stamps (jittered, ~hz each), its zero offset applied as the encoders have it -> a history."""
    hist = ReadHistory(6)
    for k in range(int(t_end * hz)):
        stamps = k / hz + RNG.uniform(-2e-3, 2e-3, LEGS) + np.arange(LEGS) * 1e-3  # drives read at different instants
        q = truth(stamps)[np.arange(LEGS), np.arange(LEGS)] + zero  # drive i's read at its own stamp
        hist.feed(SimpleNamespace(t=stamps, q=q), zero=None)
    return hist


def camera(hist_tau, rows_hz=60.0, t_end=4.5, noise_deg=0.05):  # noise_deg: the judge's per-row noise (deg)
    """Rows: the camera's arrival times and the crank angles it measured (the true angles at exposure = arrival − τ, plus noise)."""
    t_recv = np.arange(0.5, t_end, 1 / rows_hz) + RNG.uniform(-3e-4, 3e-4, int(round((t_end - 0.5) * rows_hz)))
    theta = truth(t_recv - hist_tau) + np.radians(
        RNG.normal(0, noise_deg, (len(t_recv), LEGS))
    )  # (noise in deg, as the judge reports)
    return t_recv, theta


def test_the_offset_is_recovered_from_the_motion():
    hist = encoders()
    # the encoders' zero offset is a constant per leg: the estimate must not depend on it
    t_recv, theta = camera(hist_tau=0.03)
    lag = VD.estimate(t_recv, theta, hist.at)
    assert lag.ok, lag.why
    assert abs(lag.tau - 0.03) < 2e-4 and lag.sd < 5e-4
    assert lag.excitation > 0.5 and lag.n > 200


def test_rows_that_no_delay_explains_are_refused():  # #1056: a 4.2° residual was accepted with a 1.85 ms 1σ and stored 48 ms off
    lag = VD.estimate(*camera(hist_tau=0.03, noise_deg=3.0), encoders().at)
    assert not lag.ok and "do not fit one delay" in (lag.why or "") and lag.rms_rad > VD.MAX_RMS


def test_a_constant_velocity_is_refused_not_guessed():
    hist = ReadHistory(6)
    for k in range(400):
        t = k / 67.0
        hist.feed(SimpleNamespace(t=np.full(LEGS, t), q=np.full(LEGS, 0.5 * t)))  # q = 0.5 t: velocity constant
    t_recv = np.arange(0.5, 5.0, 1 / 60.0)
    theta = 0.5 * (t_recv - 0.03)[:, None] * np.ones(LEGS)
    lag = VD.estimate(t_recv, theta, hist.at)
    assert not lag.ok and "not observable" in (lag.why or "")


def test_a_true_offset_past_the_grid_is_refused():
    hist = encoders()
    t_recv, theta = camera(hist_tau=0.2)  # beyond HI (0.15 s)
    lag = VD.estimate(t_recv, theta, hist.at)
    assert not lag.ok and "edge" in (lag.why or "")


def test_too_few_covered_rows_is_refused():
    hist = ReadHistory(6)
    lag = VD.estimate(np.arange(5.0), np.zeros((5, LEGS)), hist.at)
    assert not lag.ok and lag.n == 0 and "rows" in (lag.why or "")


def test_the_history_interpolates_its_own_stamps_and_refuses_gaps():
    hist = ReadHistory(6)
    for k in range(10):  # 10 reads, 10 ms apart, on every leg
        hist.feed(SimpleNamespace(t=np.full(LEGS, 0.01 * k), q=np.full(LEGS, 0.1 * k)))
    q, v = hist.at(np.array([0.0355, -0.001, 0.2]))
    assert np.allclose(q[0], 0.355) and np.allclose(v[0], 10.0)  # linear between the reads at 0.03 and 0.04
    assert np.isnan(q[1]).all() and np.isnan(q[2]).all()  # outside the kept reads
    gap = ReadHistory(6)
    gap.feed(SimpleNamespace(t=np.full(LEGS, 0.0), q=np.zeros(LEGS)))
    gap.feed(SimpleNamespace(t=np.full(LEGS, GAP_MAX + 0.01), q=np.ones(LEGS)))
    assert np.isnan(gap.at(np.array([0.02]))[0]).all()  # across a gap longer than GAP_MAX: not trusted


def test_a_fast_poll_keeps_every_read_a_slow_one_loses_most():
    """A drive reads every 15 ms: ReadFeed's poll (4 ms) keeps them all; a poll at 50 ms keeps one read in three (why the feed is a thread)."""
    import time as _t

    from host.link.readhist import ReadFeed

    t_start = _t.monotonic()

    def status():  # a new read per drive every 15 ms, stamped on the same clock the feed reads
        k = int((_t.monotonic() - t_start) / 0.015)
        return SimpleNamespace(t=np.full(LEGS, t_start + k * 0.015), q=np.full(LEGS, float(k)))

    fast = ReadFeed(status, lambda: np.zeros(LEGS), LEGS, period=0.004)
    slow = ReadFeed(status, lambda: np.zeros(LEGS), LEGS, period=0.05)
    fast.start()
    slow.start()
    _t.sleep(0.6)
    fast.stop()
    slow.stop()
    n_fast, n_slow = len(fast.hist.t[0]), len(slow.hist.t[0])
    assert n_fast >= 0.9 * (0.6 / 0.015) and n_slow <= 0.5 * n_fast, (n_fast, n_slow)
    q, _ = fast.at(np.array([t_start + 0.3]))
    assert np.isfinite(q).all()


def test_a_status_repeats_add_nothing():
    hist = ReadHistory(6)
    st = SimpleNamespace(t=np.array([1.0, np.nan, 1.0, 1.0, 1.0, 1.0]), q=np.zeros(LEGS))
    assert hist.feed(st) == 5  # NaN stamp (no read yet) is skipped
    assert hist.feed(st) == 0  # the same stamps again: not new reads


@pytest.mark.parametrize("bad", [np.array([]), np.array([np.nan])])
def test_rows_with_nothing_usable(bad):
    hist = encoders(t_end=1.0)
    lag = VD.estimate(bad, np.zeros((bad.size, LEGS)), hist.at)
    assert not lag.ok
