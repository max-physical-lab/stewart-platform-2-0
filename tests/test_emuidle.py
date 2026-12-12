"""host/served/emuidle.py (#589): an emulated hub nobody uses runs its link time slowly, and gets the user's rate back the moment it is used."""

from types import SimpleNamespace

import pytest

from host.link.linkio import Clock
from host.served import emuidle
from host.served.emuidle import IdleThrottle


def _live(clock: Clock, **over):
    st = SimpleNamespace(state="off", drives=("off",) * 6)
    session = SimpleNamespace(clock=clock, emulator=object(), waiting=None, mode="idle", status=lambda: st, st=st)
    live = SimpleNamespace(session=session, lease=SimpleNamespace(holder=None), started_by=None, recording=None)
    for k, v in over.items():
        setattr(live, k, v)
    return live


def test_an_unused_emulated_hub_slows_after_its_idle_time_and_is_restored_when_used():
    clock = Clock(1.0)
    live = _live(clock)
    t = IdleThrottle(live, idle_s=10.0, k=0.05)
    t.look(0.0)
    t.look(9.0)
    assert clock.scale == 1.0 and not t.slowed  # (not yet idle long enough)
    t.look(10.0)
    assert clock.scale == 0.05 and t.slowed
    live.lease.holder = "page"
    t.look(11.0)
    assert clock.scale == 1.0 and not t.slowed  # a claim: the user's rate again


@pytest.mark.parametrize(
    "use",
    [
        lambda live: setattr(live.lease, "holder", "page"),
        lambda live: setattr(live.session.st, "drives", ("on",) * 6),
        lambda live: setattr(live.session.st, "state", "on"),
        lambda live: setattr(live.session, "mode", "script"),
        lambda live: setattr(live, "started_by", "page"),
        lambda live: setattr(live, "recording", object()),
        lambda live: setattr(live.session, "waiting", object()),
    ],
    ids=["claimed", "drives on", "state on", "mode", "started_by", "recording", "waiting"],
)
def test_anything_in_use_keeps_the_users_rate(use):
    clock = Clock(1.0)
    live = _live(clock)
    use(live)
    t = IdleThrottle(live, idle_s=0.0, k=0.05)
    t.look(0.0)
    t.look(100.0)
    assert clock.scale == 1.0 and not t.slowed


def test_a_real_machine_a_pause_and_the_users_own_rate_are_never_touched():
    real = _live(Clock(1.0))
    real.session.emulator = None  # (a real machine's clock is the world's)
    t = IdleThrottle(real, idle_s=0.0, k=0.05)
    t.look(0.0)
    t.look(5.0)
    assert real.session.clock.scale == 1.0

    paused = Clock(1.0)
    paused.pause(True)
    t = IdleThrottle(_live(paused), idle_s=0.0, k=0.05)
    t.look(0.0)
    t.look(5.0)
    assert paused.scale == 0 and not t.slowed  # (sim.pause is the user's)

    half = Clock(0.5)  # (a user's rate of 0.5 is theirs to run at: slowed from it and given back to it)
    t = IdleThrottle(_live(half), idle_s=0.0, k=0.05)
    t.look(0.0)
    t.look(5.0)
    assert half.scale == 0.05 and t.slowed
    t.live.lease.holder = "page"
    t.look(6.0)
    assert half.scale == 0.5 and not t.slowed


def test_a_rate_the_user_sets_while_slowed_stands():
    clock = Clock(1.0)
    t = IdleThrottle(_live(clock), idle_s=0.0, k=0.05)
    t.look(0.0)
    t.look(1.0)
    assert t.slowed
    clock.rate(0.25)  # (sim.timescale)
    t.look(2.0)
    assert clock.scale == 0.25 and not t.slowed


def test_a_pause_set_while_slowed_stays_and_the_throttle_lets_go():
    clock = Clock(1.0)
    live = _live(clock)
    t = IdleThrottle(live, idle_s=0.0, k=0.05)
    t.look(0.0)
    t.look(1.0)
    assert t.slowed
    clock.pause(True)
    t.look(2.0)
    assert clock.scale == 0 and not t.slowed  # (the user's pause stands; resume gives their k)


def test_the_defaults_are_a_minute_and_a_twentieth():
    assert emuidle.IDLE_S == 60.0 and emuidle.IDLE_K == 0.05
