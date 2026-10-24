"""balance/load.py: a load held over the window is found and taken; a push that ends inside it, a shake, a load
already in the bias are not."""

import math

import numpy as np
import pytest

from balance.estimator import KFSpec
from balance.load import Load

FPS, TICK, SIGMA = 120.0, 1 / 800, 0.5  # frames/s, host tick s, frame noise mm


ZERO = np.zeros(2)


def _run(load, seconds=2.5, a_cmd=lambda t: ZERO, bias=ZERO, seed=0, latency=0.025):
    """A ball under the commanded acceleration plus load(t) (mm/s²), seen by frames (noise SIGMA) that arrive
    `latency` late; -> [(t, on, L)] per frame."""
    rng, ld = np.random.default_rng(seed), Load(KFSpec(load_min=300.0))
    p, v, t, out, nf = np.zeros(2), np.zeros(2), 0.0, [], 0
    hist = []  # (exposure t, true p)
    while t < seconds:
        a = a_cmd(t)
        ld.tick(t, a)
        acc = a + load(t)
        p, v, t = p + v * TICK + acc * TICK ** 2 / 2, v + acc * TICK, t + TICK
        if t >= nf / FPS:
            hist.append((t, p.copy()))
            nf += 1
        while hist and hist[0][0] <= t - latency:  # a frame reaches the host
            te, pe = hist.pop(0)
            ld.frame(te, pe + rng.normal(0, SIGMA, 2), bias, SIGMA ** 2)
            out.append((te, ld.on, ld.L.copy()))
    ld.tick(t, a_cmd(t))
    return out


def test_a_load_that_stays_is_taken_after_the_window():
    out = _run(lambda t: np.array([900.0, -300.0]) * (t >= 0.2), a_cmd=lambda t: np.array([-200.0 * math.sin(3 * t), 0]))
    first = next(t for t, on, _ in out if on)
    assert 1.1 < first < 1.4, first  # the window (1 s) after the onset, not before (a change within ~0.07 s of its start goes unseen)
    L = np.array([L for t, on, L in out if t > first + 0.2])
    assert np.all([on for t, on, _ in out if t > first]), "it stays taken while the load holds"
    assert np.abs(L.mean(0) - [900, -300]).max() < 15 and L.std(0).max() < 15, (L.mean(0), L.std(0))


@pytest.mark.parametrize("hold", [0.2, 0.5, 0.8, 0.85])
def test_a_push_that_ends_is_never_taken(hold):
    out = _run(lambda t: np.array([800.0, 0]) * (0.3 <= t < 0.3 + hold), seconds=3.0)
    assert not any(on for _, on, _ in out), hold


def test_a_shake_and_a_learned_load_are_not_taken():
    for f in (0.5, 2.0):
        out = _run(lambda t, f=f: np.array([1500.0 * math.sin(2 * math.pi * f * t), 0]), seconds=3.0)
        assert not any(on for _, on, _ in out), f
    out = _run(lambda t: np.array([600.0, 0]), bias=np.array([500.0, 0]))  # the bias has it: 100 left < load_min
    assert not any(on for _, on, _ in out)


def test_it_lets_go_when_the_load_ends():
    out = _run(lambda t: np.array([700.0, 0]) * (t < 2.0), seconds=3.0)
    on_at = [t for t, on, _ in out if on]
    assert on_at and min(on_at) < 1.3 and 2.0 < max(on_at) < 2.15, (min(on_at), max(on_at))
