"""balance/load.py: a load held over the window is found and taken; a push that ends inside it, a shake, a load
already in the bias are not; the tests do not depend on how large C2 (a double integral since the Load began) has grown."""

import math
from types import SimpleNamespace

import numpy as np
import pytest

from balance.ball import BALLS
from balance.camera import Camera
from balance.estimator import KFSpec
from balance.load import FRAMES, LOAD_CHI, STALE, Load, fit
from balance.sensor import Frame
from host.modes import Balance

FPS, TICK, SIGMA = 120.0, 1 / 800, 0.5  # frames/s, host tick s, frame noise mm
HOURS6 = 6 * 3600.0
OFFSETS = {"fresh": None, "c2 1e12": (0.0, 1e12), "6 h of 1000 mm/s2": (1000.0 * HOURS6, 0.5 * 1000.0 * HOURS6 ** 2)}  # (C1, C2) each axis


ZERO = np.zeros(2)


def _run(load, seconds=2.5, a_cmd=lambda t: ZERO, bias=ZERO, seed=0, latency=0.025, c0=None, fault=None, ld=None):
    """A ball under the commanded acceleration plus load(t) (mm/s²), seen by frames (noise SIGMA) that arrive
    `latency` late; -> [(t, on, L)] per frame. c0: (C1, C2) the double integral has already grown to when it begins (an
    hours-old session); fault(t, xy) -> xy | None: a frame spoiled, or lost."""
    rng, ld = np.random.default_rng(seed), ld or Load(KFSpec(load_min=300.0))
    p, v, t, out, nf = np.zeros(2), np.zeros(2), 0.0, [], 0
    hist = []  # (exposure t, true p)
    while t < seconds:
        a = a_cmd(t)
        ld.tick(t, a)
        if c0 is not None and ld.n == 1:
            ld.T[0, 1:5] = c0[0], c0[0], c0[1], c0[1]
        acc = a + load(t)
        p, v, t = p + v * TICK + acc * TICK ** 2 / 2, v + acc * TICK, t + TICK
        if t >= nf / FPS:
            hist.append((t, p.copy()))
            nf += 1
        while hist and hist[0][0] <= t - latency:  # a frame reaches the host
            te, pe = hist.pop(0)
            xy = pe + rng.normal(0, SIGMA, 2)
            xy = fault(te, xy) if fault else xy
            if xy is not None:
                ld.frame(te, xy, bias, SIGMA ** 2)
                out.append((te, ld.on, ld.L.copy()))
    ld.tick(t, a_cmd(t))
    return out


@pytest.mark.parametrize("c0", OFFSETS.values(), ids=OFFSETS.keys())
def test_a_load_that_stays_is_taken_after_the_window(c0):
    out = _run(lambda t: np.array([900.0, -300.0]) * (t >= 0.2), a_cmd=lambda t: np.array([-200.0 * math.sin(3 * t), 0]), c0=c0)
    first = next(t for t, on, _ in out if on)
    assert 1.1 < first < 1.4, first  # the window (1 s) after the onset, not before (a change within ~0.07 s of its start goes unseen)
    L = np.array([L for t, on, L in out if t > first + 0.2])
    assert np.all([on for t, on, _ in out if t > first]), "it stays taken while the load holds"
    assert np.abs(L.mean(0) - [900, -300]).max() < 15 and L.std(0).max() < 15, (L.mean(0), L.std(0))


@pytest.mark.parametrize("c0", OFFSETS.values(), ids=OFFSETS.keys())
def test_a_load_that_changes_inside_the_window_is_not_taken_until_it_holds_again(c0):
    out = _run(lambda t: np.array([400.0 + 900.0 * (t >= 1.6), 0]) * (t >= 0.2), seconds=3.5, c0=c0)
    assert any(on for t, on, _ in out if t < 1.6), "400 mm/s² held for a window is taken ..."
    assert not any(on for t, on, _ in out if 1.8 < t < 2.5), "... the step at 1.6 ends it (let go by 1.8), and the windows holding it are not taken"
    assert out[-1][1] and abs(out[-1][2][0] - 1300) < 20, out[-1]  # a window after the step (it began 0.1 s into one): the new load


@pytest.mark.parametrize("seed", [0, 1, 2])
@pytest.mark.parametrize("onset", [0.1, 0.2, 0.3, 0.4, 0.5])
@pytest.mark.parametrize("hold", [0.5, 0.8])
def test_a_push_that_ends_is_not_taken(hold, onset, seed):
    out = _run(lambda t: np.array([800.0, 0]) * (onset <= t < onset + hold), seconds=3.0, seed=seed)
    assert not any(on for _, on, _ in out), (hold, onset, seed)  # (the Monte Carlo's 0.79 s pushes: 2 of 1000 were: docs/balance-limits.md)


@pytest.mark.parametrize("c0", list(OFFSETS.values())[1:], ids=list(OFFSETS)[1:])
def test_a_push_that_ends_is_not_taken_hours_into_a_session(c0):
    for onset in (0.1, 0.3):  # (the hinge finds a push that began near the window's start)
        out = _run(lambda t, onset=onset: np.array([800.0, 0]) * (onset <= t < onset + 0.8), seconds=3.0, c0=c0)
        assert not any(on for _, on, _ in out), onset


def test_a_shake_and_a_learned_load_are_not_taken():
    for f in (0.5, 2.0):
        out = _run(lambda t, f=f: np.array([1500.0 * math.sin(2 * math.pi * f * t), 0]), seconds=3.0)
        assert not any(on for _, on, _ in out), f
    out = _run(lambda t: np.array([600.0, 0]), bias=np.array([500.0, 0]))  # the bias has it: 100 left < load_min
    assert not any(on for _, on, _ in out)


def test_it_lets_go_when_the_load_ends():
    out = _run(lambda t: np.array([700.0, 0]) * (t < 2.0), seconds=3.0)
    on_at = [t for t, on, _ in out if on]
    assert on_at and min(on_at) < 1.3 and 2.0 < max(on_at) < 2.25, (min(on_at), max(on_at))


@pytest.mark.parametrize("name,fault", [
    ("a stray frame 40 mm out", lambda t, xy: xy + [40.0, 0] if abs(t - 3.0) < 0.5 / FPS else xy),
    ("a 50 ms dropout", lambda t, xy: None if 3.0 <= t < 3.05 else xy),
    ("a 50 ms dropout at the window's far edge", lambda t, xy: None if 2.15 <= t < 2.2 else xy),
])
def test_a_taken_load_is_held_through_a_stray_frame_and_a_dropout(name, fault):
    for seed in range(3):
        out = _run(lambda t: np.array([900.0, 0]) * (t >= 0.2), seconds=5.0, seed=seed, fault=fault)
        first = next(t for t, on, _ in out if on)
        assert all(on for t, on, _ in out if t > first), (name, seed)


def test_a_load_no_frame_has_told_for_a_moment_is_none():
    ld = Load(KFSpec(load_min=300.0))
    _run(lambda t: np.array([900.0, 0]) * (t >= 0.2), seconds=2.0, ld=ld)
    last = ld.F[(ld.m - 1) % FRAMES, 0]
    held = ld.held(last + 0.1)
    assert ld.on and held is not None and abs(held[0] - 900) < 20 and ld.held(last + STALE + 0.01) is None
    assert Load(KFSpec()).held(0.0) is None


def test_balance_gives_the_policy_a_load_only_while_frames_come(rig_json):
    cam, r = Camera(rig_json), BALLS["golf"].radius * 1e3
    R, x = np.eye(3), cam.center + np.array([0.0, 0, 30])
    seen = []
    bal = Balance(lambda t, est: seen.append(est) or np.zeros(6), BALLS["golf"].k, r, cam, base=np.array([0.0, 0, 30, 0, 0, 0]))
    host = SimpleNamespace(setpoint=np.array([0.0, 0, 30, 0, 0, 0]), belief=lambda t: (R, x))
    p = x + np.array([40.0, 10.0, cam.plate_top + r])
    bal.pose(0.0, host)
    bal.frame(Frame(0.02, 0.03, cam.project(p, R), np.zeros(2), d_px=cam.diameter(p, R, r)), host)
    assert bal.load is not None
    bal.load.on, bal.load.L = True, np.array([500.0, 0])
    bal.load.m, bal.load.F[0, 0] = 1, 0.02  # taken, on the frame at 0.02
    bal.pose(0.1, host)
    bal.pose(0.3, host)  # 0.28 s later: no frame, and not yet forgotten (host/modes.py LOST)
    assert np.array_equal(seen[-2]["load"], [500.0, 0]) and "load" not in seen[-1] and seen[-1]["ok"]


def _window(a_of_x, off=0.0, c1=0.0, seed=0):
    """Frames of the last second (x = t − its start) at FPS, y = off + c1·x + the double integral of a(x) + noise, into
    fit(): -> (F, m)."""
    rng, n = np.random.default_rng(seed), int(FPS) + 1
    xs = np.arange(n) / FPS
    y = np.cumsum(np.cumsum([a_of_x(x) for x in xs]) / FPS) / FPS
    F = np.zeros((FRAMES, 3))
    F[:n, 0], F[:n, 1], F[:n, 2] = 100.0 + xs, off + c1 * xs + y + rng.normal(0, SIGMA, n), rng.normal(0, SIGMA, n)
    return F, n


def _fit(a_of_x, taken=0.0, **kw):
    F, n = _window(a_of_x, **kw)
    out = np.zeros(4)
    fit(F, n, 1.0, SIGMA ** 2, 0.3, np.array([0.0, 0.0, 300.0, taken]), out)
    return out


@pytest.mark.parametrize("off,c1", [(0.0, 0.0), (1e12, 0.0), (2.3e11, 2.16e7)], ids=["fresh", "c2 1e12", "6 h of 1000 mm/s2"])
def test_fit_sees_the_quadratic_not_the_offset_of_y(off, c1):
    held = _fit(lambda x: 900.0, off=off, c1=c1)
    assert held[3] == 1.0 and abs(held[0] - 900) < 15, held
    push = lambda x: 800.0 * (0.1 <= x < 0.9)  # noqa: E731 — a push of 0.8 s that began 0.1 s into the window
    start = _fit(push, off=off, c1=c1)
    assert start[2] <= LOAD_CHI * SIGMA ** 2 + 0.3 ** 2 and start[3] == 0.0, start  # the residual passes it: the hinge finds it
    assert _fit(push, taken=1.0, off=off, c1=c1)[3] == 1.0  # taken, a load stays while the residual and newest frames hold
    assert _fit(lambda x: 400.0 + 900.0 * (x >= 0.5), off=off, c1=c1)[3] == 0.0  # a step in the window
