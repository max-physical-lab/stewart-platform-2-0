"""The chatter budget (host/plan.py) against the drives' α_cmd ripple on the
machine model: lumped drives (every frame on its own step, one delay) make
the even-step band, KV·KP·ω/(2·rate); the live timing (each drive's tick,
the G474's timer, USB) spreads the frames, and the budget's delivery_spread
must hold the ripple. USB's rare hiccups (LATE, a late PC tick, a lost
frame) are left out: they pile frames up and the drives saturate for a
tick or two, as the budget says."""

import numpy as np
import pytest

import host.usb as usb
from balance.plant import Plant
from host.host import Follow, Host
from host.machine import SimMachine, machine_clocks
from host.plan import RPM_MAX, delivery_spread
from host.runner import Runner
from host.usb import Link

RATE = 800
SMOOTH = 50  # plant steps: the 5 ms the ripple is read about (the loop's bandwidth is ~60 Hz)


def _ripple(live: bool, seed: int = 1) -> tuple[np.ndarray, dict]:
    """|α_cmd − its 5 ms mean| per motor rad/s, where the motors run above half their peak speed."""
    rng = np.random.default_rng(seed)
    clocks, tim = machine_clocks(rng)
    p = Plant(None, clocks=clocks if live else None)
    m = SimMachine(p, speed=RPM_MAX, tim=tim) if live else SimMachine(p, speed=RPM_MAX)
    host = Host(p.rig, RATE)
    link = Link(np.random.default_rng(rng.integers(2**63)), (tim[0], p.t + tim[1]), m.status()) if live else None
    run = Runner(host, m, link=link)
    host.mode = Follow(lambda t: [0, 0, 0, 0, 0, 10 * (1 - np.cos(2 * np.pi * t))])  # yaw, ~330 RPM peak
    a, w, step = [], [], p.step

    def recorded():
        step()
        a.append(list(p.alpha))
        w.append(p.drive["ratio"] * p.d.qvel[p.a_dof])
    p.step = recorded
    run.advance(p.t + 2.5)
    a, w = np.array(a)[5000:], np.abs(np.array(w))[5000:]  # past the first half second
    kernel = np.ones(SMOOTH) / SMOOTH
    mean = np.array([np.convolve(c, kernel, mode="same") for c in a.T]).T
    rip, w = np.abs(a - mean)[SMOOTH:-SMOOTH], w[SMOOTH:-SMOOTH]
    fast = w > 0.5 * w.max()
    return rip[fast] / w[fast], p.servo_p


def test_lumped_drives_chatter_as_even_steps():
    r, s = _ripple(live=False)
    assert r.max() == pytest.approx(s["kv"] * s["kp"] / (2 * RATE), rel=0.05)  # 112.8 vs 109.5 measured


def test_the_live_timing_stays_inside_the_spread_budget(monkeypatch):
    for name, quiet in (("LATE", (0.0, 1e-3, 1e-3)), ("TICK_LATE", (0.0, 0.3e-3, 2e-3)), ("DROP", 0.0)):
        monkeypatch.setattr(usb, name, quiet)
    r, s = _ripple(live=True)
    budget = s["kv"] * s["kp"] * (1 / RATE + delivery_spread()) / 2
    assert np.quantile(r, 0.999) < budget  # 344 of 394 measured (seed 1)
    assert r.max() > 2 * s["kv"] * s["kp"] / (2 * RATE)  # the even-step budget would not hold it (480)
