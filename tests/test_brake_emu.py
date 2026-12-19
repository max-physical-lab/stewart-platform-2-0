"""#347 on the emulated G474 (real host tick, its runtime accel guard): a stop installed while the host drives the cranks at tens of deg/s.
Hold(setpoint) (the old stop) drops the command's speed to 0 in one tick and the guard kills the tick; stop_mode (host/session/brake.py)
brakes from the command's velocity within the cap, and the tick lives, the guard's largest reading under A_LIM, the host at rest after."""

import math

import numpy as np
import pytest

from host.safety.accel import A_LIM, A_TRIM
from host.served.realsession import Session
from host.session import machsel
from host.session.brake import Brake, stop_mode
from host.session.host import Follow, Hold
from tests.emufix import commanded_accel, powered, sent_with_status
from tests.waiting import wait_until


@pytest.fixture
def emu(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    s = Session.open(machsel.parse("emu"), scale=0.25, emu=powered({"seed": 3}), prepare=False)
    try:
        yield s
    finally:
        s.close()


def _readings(s) -> list[float]:
    """The guard's reading of every tick from here (deg/s²), by wrapping its push."""
    got: list[float] = []
    g = s.runner.accel
    push = g.push

    def watched(t, q):
        if g.n >= 2 and t > g.prev_t:
            dq = np.degrees(np.asarray(q, float)) - g.prev_q
            dt = t - g.prev_t
            got.append(float((np.abs(dq / dt - g.prev_v) / ((dt + g.prev_dt) / 2)).max()))
        return push(t, q)

    g.push = watched  # (a test's tap on the guard)
    return got


def _drive(s) -> None:
    """On, then a roll swing from where it holds (12 deg peak to peak at 0.8 Hz, from rest: the cranks at tens of deg/s, its acceleration far
    under the cap) for a quarter period."""
    s.clock.sleep(3.0)
    s.drive_power("enable")
    assert (
        s.wait_driving()
    )  # (on, and the host's tick has taken it in: a motion installed before that tick is dropped, #863)
    with s.runner.lock:
        x0 = np.array(s.host.setpoint, float)

        def swing(u):
            s.swung = u  # (the swing's phase at the newest tick: _fast reads it under the lock)
            return x0 + np.array([0, 0, 0, 6 * (1 - math.cos(2 * math.pi * 0.8 * u)), 0, 0])

        s.host.mode = Follow(swing)
    s.clock.sleep(0.31)  # (its fastest: a quarter period)


def _swap_at_speed(s, mode) -> None:
    """Install `mode()` right after a tick that commands at least 25 of the swing's 30 deg/s. A sleep alone does not place the swap: overshot
    to the turnaround the command stands still, dropping it to 0 is no jump, and the guard rightly reads nothing."""

    def swapped() -> bool:
        with s.runner.lock:  # (no tick runs while it is held: `swung` is the last one's)
            if abs(math.sin(2 * math.pi * 0.8 * s.swung)) < 25 / 30:
                return False
            s.host.mode = mode()
            return True

    wait_until(swapped, 10.0, "a tick at speed", clock=s.clock)


def test_the_old_stop_dropped_the_speed_in_one_tick_the_guard_trips_and_the_hub_serves_on(emu):
    """A guard's trip is a fault, not the host's death (#417; the user 2026-12-07): the drives are told stop, `tripped` says why, the
    tick lives, and the next Enable clears it."""
    s = emu
    _drive(s)
    _swap_at_speed(s, lambda: Hold(s.host.setpoint))
    s.clock.sleep(0.3)
    assert s.runner.failed is None, s.runner.failed
    assert s.runner.tripped is not None and "accelerates" in s.runner.tripped, s.runner.tripped
    assert s.runner.trips == 1 and s.runner.thread is not None and s.runner.thread.is_alive()
    assert s.wait("stopped", 5.0)  # the drives told stop: braked and holding
    assert set(s.machine.status().drives) == {"on"}  # (#953: every drive still enabled after the trip, none released)
    assert s.report()["tripped"] == s.runner.tripped
    s.drive_power("enable")
    assert (
        s.wait_driving()
    )  # (on, and the host's tick has taken it in: a motion installed before that tick is dropped, #863)
    s.clock.sleep(0.1)
    assert s.runner.tripped is None and s.runner.failed is None and s.runner.trips == 1


def test_a_stop_brakes_within_the_cap_and_the_host_lives(emu):
    s = emu
    _drive(s)
    with sent_with_status(s) as rows:  # (the angles sent, on either runner: the daemon's tape on rtcore, #1284)
        with s.runner.lock:
            m = stop_mode(s.host)
            s.host.mode = m
        assert isinstance(m, Brake) and m.T > 0
        s.clock.sleep(0.5)
    got = commanded_accel(rows)
    assert s.runner.failed is None, s.runner.failed
    assert got and max(got) < A_LIM, max(got)
    with s.runner.lock:
        assert stop_mode(s.host) is m  # a second stop keeps the brake (its end does not move)
        a, b = s.host.ticks[-2][1], s.host.ticks[-1][1]
    assert np.abs(np.asarray(a) - np.asarray(b)).max() < 1e-9  # at rest
    s.drive_power("stop")
    assert s.wait("stopped", 10.0)


def test_a_still_host_is_held_not_braked(emu):
    s = emu
    s.clock.sleep(3.0)
    s.drive_power("enable")
    assert (
        s.wait_driving()
    )  # (on, and the host's tick has taken it in: a motion installed before that tick is dropped, #863)
    s.clock.sleep(0.3)
    with s.runner.lock:
        m = stop_mode(s.host)
    assert type(m) is Hold


def test_a_stop_brings_a_moving_trim_to_rest_within_its_share(emu):
    """The Stop's freeze of a trim under way (#347, 2026-12-05 on SIM: 6,020 deg/s², the brake's 4,000 and the trim's RAMP dropped in one
    tick): the held cranks' only motion is the trim's, its acceleration at most RAMP_ACC through the freeze; the trim then at rest."""
    s = emu
    s.clock.sleep(3.0)
    s.drive_power("enable")
    assert (
        s.wait_driving()
    )  # (on, and the host's tick has taken it in: a motion installed before that tick is dropped, #863)
    with s.runner.lock:
        s.host.cal = np.full(
            s.host.ik.n, 0.3
        )  # a far zero error: the trim ramps toward it at its full speed (RAMP) after 50 ms
    s.clock.sleep(0.3)
    with s.runner.lock:
        assert s.host.trim_speed is not None and np.abs(s.host.trim_speed).max() > 0.04  # under way at about RAMP
    got = _readings(s)
    with s.runner.lock:
        s.host.trim_frozen = True
    s.clock.sleep(0.3)
    assert s.runner.failed is None, s.runner.failed
    assert got and max(got) < 10 * A_TRIM, max(got)  # (the instant freeze: ~2,300)
    with s.runner.lock:
        assert s.host.trim_speed is None
        t1 = s.host.trim.copy()
    s.clock.sleep(0.1)
    with s.runner.lock:
        assert np.array_equal(s.host.trim, t1)  # frozen at rest
